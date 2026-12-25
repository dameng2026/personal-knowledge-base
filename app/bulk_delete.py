# -*- coding: utf-8 -*-
"""知识批量删除的六步安全流程（第六轮）。

流程（严格串行，前端不能跳过任何一步）：
  1) preview   —— 返回预计删除数量、目标 ID/标题/分类/来源、重要知识标记、
                  重复/历史版本信息、当前数据版本标识，并签发一次性操作令牌；
  2) 用户确认  —— 前端展示上述范围，用户勾选/确认；
  3) 后端校验  —— confirm 重新校验：登录身份、管理者权限（路由层）、操作 ID、
                  令牌、目标集合、数据版本、确认状态、幂等性；
  4) 执行      —— 先落快照（正文 + 元数据 + 历史版本 + 图片），再逐条删除，
                  记录逐条结果与失败原因，更新索引与向量，最后写审计；
  5) 结果反馈  —— 返回成功/失败数量、失败对象与恢复入口；
  6) 恢复      —— 基于快照恢复（同样需要预览 + 确认 + 冲突检查），
                  绝不覆盖删除后新增或修改过的数据。

设计约束：只用标准库；ops 文件与快照目录都在 data/ 下，部署上传时被排除。
"""

from __future__ import annotations

import json
import os
import hashlib
import base64
from app.knowledge import (
    _KB_LOCK,
    VERSION_FILE_RE,
    _save_category_store,
    parse_front_matter,
    build_front_matter,
    _atomic_write,
)
import threading
import uuid
from datetime import datetime

import config
from app import audit
from app.atomic_io import atomic_write_json
from app.logging_util import get_logger

log = get_logger()

_LOCK = threading.RLock()

# 快照身份：涉及书籍/人物/个人档案，或显式高重要度的条目，删除前必须展示警告
_PROTECTED_SOURCE_TYPES = ("book", "person", "self", "enterprise")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _load_ops() -> dict:
    try:
        if config.BULK_DELETE_OPS_FILE.exists():
            raw = json.loads(config.BULK_DELETE_OPS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
                return raw
            raise ValueError("记录格式错误")
    except Exception as e:
        raise RuntimeError("批量操作记录无法读取，已停止写入") from e
    return {"version": 1, "items": {}}


def _save_ops(data: dict):
    atomic_write_json(config.BULK_DELETE_OPS_FILE, data)


def _token(*parts) -> str:
    """【第七轮已废弃】旧令牌：仅对可见参数做 SHA-256，任何拿到参数的人都能自行算出，
    不能作为防伪机制。保留函数体只为兼容历史 op 文件的读取判断（token_version 缺省即旧版）。"""
    import hashlib

    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


_TOKEN_VERSION = 2
_SECRET_LOCK = threading.RLock()


def _server_secret() -> bytes:
    """服务器端令牌签名密钥：32 字节随机，存 data/delete_token.key（0600），首次使用生成。

    密钥只存在于服务器数据目录，不进 Git、不随部署上传，普通用户无法读取，
    因此由它签出的 HMAC 令牌不可能被客户端用可见参数自行推算。
    """
    p = config.DELETE_TOKEN_KEY_FILE
    with _SECRET_LOCK:
        try:
            if p.exists():
                raw = p.read_bytes()
                if len(raw) >= 32:
                    return raw[:64]
        except Exception as e:
            log.warning("令牌密钥读取失败: %s", e)
        import secrets as _secrets

        secret = _secrets.token_bytes(32)
        p.parent.mkdir(parents=True, exist_ok=True)
        # Windows 文本模式会把随机字节中的 LF 转成 CRLF，导致首次确认失败。
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
        fd = os.open(str(p), flags, 0o600)
        try:
            os.write(fd, secret)
        finally:
            os.close(fd)
        return secret


def _ids_digest(ids) -> str:
    import hashlib

    joined = ",".join(sorted(str(x) for x in (ids or [])))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _sign(
    kind: str, op_id: str, actor: str, fingerprint: str, ids, expires_ts: int
) -> str:
    """签发令牌：v2.<exp>.<hmac>；签名覆盖 操作类型/操作 ID/操作者/数据版本/目标集合/过期时间。"""
    import base64
    import hashlib
    import hmac

    msg = "|".join(
        [
            f"v{_TOKEN_VERSION}",
            kind,
            op_id,
            actor,
            fingerprint or "",
            _ids_digest(ids),
            str(int(expires_ts)),
        ]
    )
    sig = hmac.new(_server_secret(), msg.encode("utf-8"), hashlib.sha256).digest()
    return f"v{_TOKEN_VERSION}.{int(expires_ts)}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"


def _token_digest(token: str) -> str:
    import hashlib

    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def verify_token(kind: str, op: dict, token: str) -> tuple[bool, str]:
    """校验令牌：签名 + 绑定参数 + 过期时间 + 存档摘要。返回 (是否有效, 失败原因)。"""
    import hmac

    if int(op.get("token_version") or 0) != _TOKEN_VERSION:
        return False, "旧版令牌已失效（安全升级），请重新预览"
    if not token or not str(token).startswith(f"v{_TOKEN_VERSION}."):
        return False, "令牌格式不正确"
    try:
        _, exp_s, _sig = str(token).split(".", 2)
        exp = int(exp_s)
    except Exception:
        return False, "令牌格式不正确"
    if exp != int(op.get("expires_ts") or 0):
        return False, "令牌与操作记录不一致"
    if exp < datetime.now().timestamp():
        return False, "令牌已过期"
    fp = op.get("data_version", {}).get("fingerprint", "")
    if kind == "delete" and op.get("scope_bound"):
        fp = _hash([fp, op["scope"]])
    expect = _sign(
        kind, op.get("op_id") or "", op.get("actor") or "", fp, op.get("ids") or [], exp
    )
    if not hmac.compare_digest(expect, str(token)):
        return False, "令牌签名无效"
    digest = (
        op.get("restore_token_digest" if kind == "restore" else "token_digest") or ""
    )
    if digest and not hmac.compare_digest(digest, _token_digest(token)):
        return False, "令牌与存档摘要不符"
    return True, ""


def _hash(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _safe(root, rel):
    f = root / rel
    if (
        not rel
        or f.is_symlink()
        or f.resolve() == root.resolve()
        or not f.resolve().is_relative_to(root.resolve())
    ):
        raise ValueError("快照路径异常")
    return f


def _files(kb, kid, meta, versions):
    if not kid or "/" in kid or "\\" in kid or kid in (".", "..") or ":" in kid:
        raise ValueError("知识 ID 无效")
    yield "entry", _safe(kb.root, meta["file"].replace("\\", "/"))
    for v in versions:
        yield "version", _safe(kb.root, v)
    d = _safe(config.KNOWLEDGE_IMAGE_DIR, kid)
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.is_symlink():
                raise ValueError("附件路径异常")
            yield "image", p


def inventory(kb, targets=(), definitions=()):
    """保留扫描器按 ID 选择的结果。歧义主文件只阻止涉及该 ID 或分类定义的写入。"""
    targets = set(targets)
    versions, seen = {}, {}
    for f in kb.root.rglob("*.md"):
        if f.name.startswith("."):
            continue
        meta, _ = parse_front_matter(f.read_text(encoding="utf8"))
        kid = meta.get("id") or f.stem
        if VERSION_FILE_RE.search(f.stem):
            versions.setdefault(kid, []).append(f.relative_to(kb.root).as_posix())
        elif not meta.get("deprecated"):
            seen.setdefault(kid, []).append((f, meta.get("category")))
    state = {}
    for m in kb.all_entries():
        kid = m["id"]
        paths = sorted(versions.get(kid, []))
        files = [
            (_kind, f.name, hashlib.sha256(f.read_bytes()).hexdigest())
            for _kind, f in _files(kb, kid, m, paths)
        ]
        copies = seen.get(kid, [])
        if len(copies) > 1:
            if kid in targets or any(cat in definitions for _, cat in copies):
                raise ValueError(
                    "选中范围存在同 ID 的多个主文件，已停止整批操作，请先核对冲突"
                )
            for f, _ in sorted(copies):
                files.append(
                    (
                        "conflict",
                        f.relative_to(kb.root).as_posix(),
                        hashlib.sha256(f.read_bytes()).hexdigest(),
                    )
                )
        state[kid] = _hash([m, paths, files])
    if set(state) != set(seen):
        raise ValueError("文件与索引不一致，请刷新索引并重新预览")
    return (
        versions,
        state,
        {"count": len(state), "fingerprint": _hash([state, kb.categories_dict()])[:32]},
    )


def data_version(kb):
    with _KB_LOCK:
        return inventory(kb)[2]


def error(msg, code=409):
    return dict(ok=False, code=code, error=msg)


def resolve(kb, ids, groups, q, action):
    if action not in ("entries", "both", "detach") or (
        ids and (groups or q or action != "entries")
    ):
        raise ValueError("不能混用条目和分类")
    q = q.strip()
    if action != "entries" and (not groups or q):
        raise ValueError("删除分类定义必须选中完整主题")
    rows = kb.list(q=q)
    keys = {e["id"] for e in rows}
    selected, counts, definitions = set(ids), [], {}
    if selected - keys:
        raise ValueError("所选知识已变化，请刷新")
    if q and not groups:
        selected = keys
    for g in groups:
        kind, st, name = g.get("kind"), g.get("type"), g.get("name")
        if kind == "theme" and set(g) == {"kind", "name"} and name:
            members = {e["id"] for e in rows if (e.get("category") or "未整理") == name}
            if action != "entries":
                if name == config.DEFAULT_CATEGORY or name not in kb.categories_dict():
                    raise ValueError("默认主题或自动分组不能删除定义")
                definitions[name] = kb.categories_dict()[name]
        elif kind == "type" and set(g) == {"kind", "type"} and st:
            members = {e["id"] for e in rows if e["source_type"] == st}
        elif kind == "source" and set(g) == {"kind", "type", "name"} and name and st:
            field = "category" if st == "other" else "source_name"
            members = {
                e["id"]
                for e in rows
                if e["source_type"] == st and (e.get(field) or "未整理") == name
            }
        else:
            raise ValueError("分类条件无效")
        if action == "detach" and kind != "theme":
            raise ValueError("只能移除独立主题定义")
        if not members and name not in definitions:
            raise ValueError("分类为空或已失效")
        selected.update(members)
        counts.append(dict(group=g, count=len(members)))
    if action == "both" and not definitions:
        raise ValueError("没有可移除的主题定义")
    if not selected and not definitions:
        raise ValueError("没有选中知识")
    return sorted(selected), counts, definitions


def _store(op):
    with _LOCK:
        data = _load_ops()
        data["items"][op["op_id"]] = op
        _save_ops(data)


def _get(oid):
    with _LOCK:
        return _load_ops()["items"].get(oid)


def _paths(kb, ent):
    for file in ent["files"]:
        root = config.KNOWLEDGE_IMAGE_DIR if file["kind"] == "image" else kb.root
        yield _safe(root, file["rel"]), base64.b64decode(file["raw"], validate=True)


def _detached(ent):
    meta, body = parse_front_matter(
        base64.b64decode(ent["files"][0]["raw"]).decode().replace("\r\n", "\n")
    )
    meta.update(category=config.DEFAULT_CATEGORY)
    return build_front_matter(meta) + "\n\n" + body


class BulkDeleteManager:
    """同一进程内与知识写入共用锁。长批次进度另用记录锁，查询不等待删除完成。"""

    def __init__(self, kb, retrieval):
        self.kb, self.retrieval = kb, retrieval

    def preview(self, ids, actor, groups=None, q="", action="entries", expected=None):
        with _KB_LOCK:
            try:
                scope = dict(ids=ids, groups=groups or [], q=q, action=action)
                targets, counts, defs = resolve(self.kb, **scope)
                if expected is not None and sorted(set(expected)) != targets:
                    return error("范围已变化，请刷新后重新选择")
                versions, state, ver = inventory(self.kb, targets, defs)
            except (OSError, ValueError) as exc:
                return error(
                    str(exc) if isinstance(exc, ValueError) else "读取知识失败，已取消"
                )
            items, cats, sources, bodies = [], {}, {}, {}
            wanted = set(targets)
            for e in self.kb.list():
                kid = e["id"]
                body = self.kb.get(kid)["content"]
                fp = _hash("".join(body.split()))
                bodies.setdefault(fp, []).append(kid)
                if kid not in wanted:
                    continue
                reason = []
                if e["source_type"] in _PROTECTED_SOURCE_TYPES:
                    reason.append("重要来源")
                try:
                    if float(e.get("importance") or 0) >= 0.8:
                        reason.append("高重要度")
                except ValueError:
                    reason.append("已标记")
                n = len(versions.get(kid, []))
                images = sum(
                    1
                    for f in (config.KNOWLEDGE_IMAGE_DIR / kid).glob("*")
                    if f.is_file()
                )
                if n or images or e.get("is_product"):
                    reason.append("版本或附件")
                cat = e.get("category") or "未整理"
                src = e["source_name"]
                cats[cat] = cats.get(cat, 0) + 1
                sources[src] = sources.get(src, 0) + 1
                items.append(
                    dict(
                        id=kid,
                        title=e["title"],
                        category=cat,
                        source_name=src,
                        source_type=e["source_type"],
                        source=e.get("source"),
                        chars=len(body),
                        versions=n,
                        images=images,
                        fp=fp,
                        protected=bool(reason),
                        protected_reason=reason,
                    )
                )
            for x in items:
                x["duplicate_ids"] = [
                    k for k in bodies[x.pop("fp")][:10] if k != x["id"]
                ]
            oid = "del-" + uuid.uuid4().hex
            exp = int(datetime.now().timestamp() + config.DELETE_TOKEN_TTL)
            bound = bool(groups or q or action != "entries")
            fp = _hash([ver["fingerprint"], scope]) if bound else ver["fingerprint"]
            token = _sign("delete", oid, actor, fp, targets, exp)
            op = dict(
                op_id=oid,
                actor=actor,
                kind="delete",
                created_at=_now(),
                status="pending",
                data_version=ver,
                scope=scope,
                scope_bound=bound,
                scope_hash=_hash(scope),
                ids=targets,
                token_digest=_token_digest(token),
                expires_ts=exp,
                token_version=_TOKEN_VERSION,
                protected=[x["id"] for x in items if x["protected"]],
                fingerprints={k: state[k] for k in targets},
            )
            _store(op)
            audit.record(
                "knowledge.bulk_delete.preview",
                actor=actor,
                target_type="knowledge",
                target_ids=targets,
                op_id=oid,
                result="ok",
                extra={"count": len(items), "action": action},
            )
            return dict(
                ok=True,
                op_id=oid,
                token=token,
                data_version=ver,
                expires_in=config.DELETE_TOKEN_TTL,
                items=items,
                count=len(items),
                groups=counts,
                definitions=list(defs),
                action=action,
                duplicates=max(0, sum(g["count"] for g in counts) - len(items)),
                missing=[],
                protected_count=len(op["protected"]),
                by_category=cats,
                by_source=sources,
            )

    def confirm(self, op_id, token, data_version_input, actor):
        with _LOCK:
            op = _get(op_id)
            if not op:
                return error("操作不存在", 404)
            if op["actor"] != actor:
                return error("仅预览者可以确认", 403)
            if op["status"] in ("executed", "running", "partial"):
                return dict(
                    ok=True,
                    idempotent=True,
                    status=op["status"],
                    op_id=op_id,
                    **{k: v for k, v in op.get("result", {}).items() if k != "op_id"},
                )
            if op["status"] != "pending" or not op.get("scope"):
                return error("请重新预览")
            if op["expires_ts"] < datetime.now().timestamp():
                return error("预览已过期", 410)
            valid, reason = verify_token("delete", op, token)
            if not valid or op["scope_hash"] != _hash(op["scope"]):
                return error(reason or "范围无效", 403)
            if (data_version_input or {}).get("fingerprint") != op["data_version"][
                "fingerprint"
            ]:
                return error("版本不一致，请重新预览")
            op.update(
                status="running",
                confirmed_at=_now(),
                progress=0,
                confirm=dict(token_verified=True, confirmed_by=actor),
            )
            _store(op)
        if len(op["ids"]) > 2000:
            threading.Thread(target=self._run, args=(op,), daemon=True).start()
            return dict(ok=True, status="running", op_id=op_id)
        return self._run(op)

    def _snapshot(self, op, versions, defs):
        root = config.BULK_DELETE_SNAPSHOT_DIR / op["op_id"]
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        entries = []
        for kid in op["ids"]:
            meta = self.kb._index[kid]
            files = []
            for kind, f in _files(self.kb, kid, meta, versions.get(kid, [])):
                base = config.KNOWLEDGE_IMAGE_DIR if kind == "image" else self.kb.root
                files.append(
                    dict(
                        kind=kind,
                        rel=f.relative_to(base).as_posix(),
                        raw=base64.b64encode(f.read_bytes()).decode(),
                    )
                )
            entries.append(
                dict(meta=meta, content=self.kb.get(kid)["content"], files=files)
            )
        snap = dict(
            op_id=op["op_id"], entries=entries, definitions=defs, created_at=_now()
        )
        path = root / "entries.json"
        atomic_write_json(path, snap)
        op["snapshot_hash"] = _hash(snap)
        if self._read(op) != snap:
            raise ValueError("快照回读失败")
        return snap

    def _read(self, op):
        path = config.BULK_DELETE_SNAPSHOT_DIR / op["op_id"] / "entries.json"
        snap = json.loads(path.read_text(encoding="utf8"))
        if op.get("snapshot_hash") and _hash(snap) != op["snapshot_hash"]:
            raise ValueError("快照损坏")
        return snap

    def _sync(self, ids, restore=False):
        self.kb._save_index()
        if hasattr(self.retrieval, "sync"):
            self.retrieval.sync()
        else:
            for kid in ids:
                (self.retrieval.add_entry if restore else self.retrieval.remove_entry)(
                    kid
                )

    def _run(self, op):
        try:
            return self._execute(op)
        except Exception:
            # 写入中断时保留原快照。只恢复索引和进度，不在异常路径继续删除。
            with _KB_LOCK:
                self.kb.scan()
                self.retrieval.sync()
                self._reconcile_one(op)
            return error("写入中断，请从删除记录核对本批并预览恢复")

    def _execute(self, op):
        with _KB_LOCK:
            oid = op["op_id"]
            try:
                targets, _, defs = resolve(self.kb, **op["scope"])
                versions, state, ver = inventory(self.kb, targets, defs)
                original = set(op["ids"])
                if targets != op["ids"] or ver != op["data_version"]:
                    changed = sum(
                        state.get(k) != v
                        for k, v in op["fingerprints"].items()
                        if k in state
                    )
                    raise ValueError(
                        f"范围或数据已变化，新增 {len(set(targets) - original)}，移出 {len(original - set(targets))}，修改 {changed}，请重新预览"
                    )
                snap = self._snapshot(op, versions, defs)
                if inventory(self.kb)[2] != ver:
                    raise ValueError("快照期间数据发生变化，请重新预览")
                _store(op)
            except Exception as exc:
                msg = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "快照或数据校验失败，未删除任何知识"
                )
                op.update(status="failed", error=msg)
                _store(op)
                audit.record(
                    "knowledge.bulk_delete",
                    actor=op["actor"],
                    op_id=oid,
                    result="failed",
                    error=msg,
                )
                return error(msg)
            detach = op["scope"]["action"] == "detach"
            done, failed = [], []
            for i, ent in enumerate(snap["entries"], 1):
                kid = ent["meta"]["id"]
                try:
                    paths = list(_paths(self.kb, ent))
                    path = paths[0][0]
                    if detach:
                        _atomic_write(path, _detached(ent))
                        self.kb._index[kid] = {
                            **ent["meta"],
                            "category": config.DEFAULT_CATEGORY,
                        }
                    else:
                        path.unlink()
                        self.kb._index.pop(kid)
                    done.append(kid)
                    if not detach:
                        for f, _ in paths[1:]:
                            f.unlink()
                except Exception:
                    failed.append(dict(id=kid, reason="文件处理失败，请核对快照"))
                if i % 200 == 0:
                    op.update(progress=i, deleted_ids=done)
                    self.kb._save_index()
                    _store(op)
            try:
                self._sync(done, detach)
                if not failed and defs:
                    if any(e["category"] in defs for e in self.kb.all_entries()):
                        raise ValueError("分类仍在使用")
                    for name in defs:
                        del self.kb.categories_dict()[name]
                    _save_category_store()
            except Exception:
                self.kb.categories_dict().update(defs)
                failed.append(
                    dict(id="", reason="分类或索引保存失败，请核对并恢复本批")
                )
            result = dict(
                op_id=oid,
                deleted=0 if detach else len(done),
                moved=len(done) if detach else 0,
                failed=failed,
                failed_count=len(failed),
                snapshot_id=oid,
            )
            op.update(
                progress=len(targets),
                deleted_ids=done,
                status="partial" if failed else "executed",
                result=result,
                executed_at=_now(),
            )
            _store(op)
            audit.record(
                "knowledge.bulk_delete",
                actor=op["actor"],
                target_type="knowledge",
                target_ids=targets,
                op_id=oid,
                result="partial" if failed else "ok",
                confirm=op["confirm"],
                snapshot_id=oid,
                after=result,
                extra={"action": op["scope"]["action"]},
            )
            return dict(ok=True, status=op["status"], **result)

    def reconcile(self):
        # 先由启动扫描确认磁盘真实状态。中断后只开放恢复，不重放删除。
        with _KB_LOCK, _LOCK:
            for op in _load_ops()["items"].values():
                if not op.get("scope") or op["status"] not in ("running", "restoring"):
                    continue
                self._reconcile_one(op)

    def _reconcile_one(self, op):
        if op.get("snapshot_hash"):
            snap = self._read(op)
            done = [e["meta"]["id"] for e in snap["entries"] if self._available(e, op)]
            op.update(
                status="partial",
                deleted_ids=done,
                progress=len(done),
                error="操作中断，请预览恢复",
            )
        else:
            op.update(status="failed", error="未完成快照，请重新预览")
        _store(op)
        audit.record(
            "knowledge.bulk_delete.interrupted",
            actor=op["actor"],
            op_id=op["op_id"],
            result="partial",
            target_ids=op.get("deleted_ids", []),
        )

    def _available(self, ent, op):
        kid = ent["meta"]["id"]
        if not ent.get("files"):
            dest = _safe(config.KNOWLEDGE_IMAGE_DIR, kid)
            return kid not in self.kb._index and not (
                dest.is_dir() and any(dest.iterdir())
            )
        paths = list(_paths(self.kb, ent))
        if op["scope"]["action"] == "detach":
            return (
                kid in self.kb._index
                and self.kb._entry_path(self.kb._index[kid]) == paths[0][0]
                and paths[0][0].is_file()
                and paths[0][0].read_text(encoding="utf8") == _detached(ent)
                and all(f.exists() and f.read_bytes() == data for f, data in paths[1:])
            )
        return (
            kid not in self.kb._index
            and not paths[0][0].exists()
            and all(not f.exists() or f.read_bytes() == data for f, data in paths[1:])
        )

    def restore_preview(self, op_id, actor):
        with _KB_LOCK:
            op = _get(op_id)
            if not op or op["actor"] != actor:
                return error("记录不存在", 404)
            if op["status"] not in ("executed", "partial", "restored"):
                return error("无可恢复的快照")
            try:
                snap = self._read(op)
                fp = data_version(self.kb)["fingerprint"]
            except (ValueError, OSError):
                return error("快照或知识文件校验失败")
            plan, conflicts = [], []
            defs = snap.get("definitions", {})
            for name, definition in defs.items():
                if (
                    name in self.kb.categories_dict()
                    and self.kb.categories_dict()[name] != definition
                ):
                    return error("主题定义已被重新创建，未覆盖")
            for e in snap["entries"]:
                m = e["meta"]
                row = dict(id=m["id"], title=m["title"], category=m["category"])
                if not self._available(e, op):
                    conflicts.append(
                        dict(**row, reason="已有同 ID、同路径或内容已变化")
                    )
                else:
                    plan.append(row)
            exp = int(datetime.now().timestamp() + config.DELETE_TOKEN_TTL)
            ids = [r["id"] for r in plan]
            token = _sign("restore", op_id, actor, fp, ids, exp)
            op.update(
                restore_ids=ids,
                restore_fingerprint=fp,
                restore_expires_ts=exp,
                token_version=_TOKEN_VERSION,
                restore_token_digest=_token_digest(token),
                restore_conflicts=conflicts,
            )
            _store(op)
            audit.record(
                "knowledge.bulk_delete.restore_preview",
                actor=actor,
                op_id=op_id,
                target_ids=ids,
                result="ok",
            )
            return dict(
                ok=True,
                op_id=op_id,
                token=token,
                items=plan,
                restore_count=len(plan),
                conflicts=conflicts,
                definitions=list(defs),
            )

    def restore_confirm(self, op_id, token, ids, actor):
        with _KB_LOCK:
            op = _get(op_id)
            if not op or op["actor"] != actor:
                return error("无权恢复", 403)
            if op["status"] == "restored":
                return dict(
                    ok=True,
                    idempotent=True,
                    restored=op["restored_count"],
                    skipped=[],
                    failed=[],
                )
            if op["status"] not in ("partial", "executed") or not op.get(
                "restore_token_digest"
            ):
                return error("请先预览恢复")
            fp = op["restore_fingerprint"]
            wanted = set(op["restore_ids"])
            valid, why = verify_token(
                "restore",
                {
                    **op,
                    "ids": sorted(wanted),
                    "data_version": {"fingerprint": fp},
                    "expires_ts": op["restore_expires_ts"],
                },
                token,
            )
            if not valid:
                return error(why, 403)
            if (ids is not None and set(ids) != wanted) or data_version(self.kb)[
                "fingerprint"
            ] != fp:
                return error("恢复范围变化，请重新预览")
            try:
                snap = self._read(op)
            except (OSError, ValueError):
                return error("快照校验失败，已停止恢复")
            op.update(status="restoring", restore_token_digest="")
            _store(op)
            restored, failed = [], []
            defs = snap.get("definitions", {})
            if defs:
                self.kb.categories_dict().update(defs)
                _save_category_store()
            for ent in snap["entries"]:
                m = ent["meta"]
                kid = m["id"]
                if kid not in wanted:
                    continue
                try:
                    if not self._available(ent, op):
                        raise ValueError("冲突")
                    if "files" not in ent:
                        if not self.kb.restore_entry(
                            m, ent["content"], ent.get("versions")
                        ):
                            raise ValueError("旧快照冲突")
                        for f in (
                            config.BULK_DELETE_SNAPSHOT_DIR / op_id / "images" / kid
                        ).glob("*"):
                            dst = _safe(config.KNOWLEDGE_IMAGE_DIR, kid + "/" + f.name)
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            with dst.open("xb") as out:
                                out.write(f.read_bytes())
                    else:
                        paths = list(_paths(self.kb, ent))
                        if op["scope"]["action"] == "detach":
                            path, data = paths[0]
                            tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
                            try:
                                tmp.write_bytes(data)
                                os.replace(tmp, path)
                            finally:
                                tmp.unlink(missing_ok=True)
                        else:
                            for f, data in reversed(paths):
                                if (
                                    f != paths[0][0]
                                    and f.exists()
                                    and f.read_bytes() == data
                                ):
                                    continue
                                f.parent.mkdir(parents=True, exist_ok=True)
                                tmp = f.with_name("." + uuid.uuid4().hex + ".tmp")
                                try:
                                    with tmp.open("xb") as out:
                                        out.write(data)
                                        out.flush()
                                        os.fsync(out.fileno())
                                    os.link(tmp, f)
                                finally:
                                    tmp.unlink(missing_ok=True)
                        self.kb._index[kid] = m
                    restored.append(kid)
                except Exception:
                    failed.append(
                        dict(id=kid, reason="文件冲突或写入失败，未覆盖现有记录")
                    )
            try:
                self._sync(restored, True)
            except Exception:
                failed.append(dict(id="", reason="索引同步失败，请检查磁盘后重启同步"))
            result = dict(
                restored=len(restored),
                restored_ids=restored,
                failed=failed,
                skipped=op["restore_conflicts"],
            )
            op.update(
                status="partial" if failed else "restored",
                restore_result=result,
                restored_count=len(restored),
                restored_at=_now(),
            )
            _store(op)
            audit.record(
                "knowledge.bulk_delete.restore",
                actor=actor,
                target_ids=restored,
                op_id="restore-" + op_id,
                result="partial" if failed else "ok",
                snapshot_id=op_id,
                after=result,
            )
            return dict(ok=True, **result)

    def list_ops(self, actor="", limit=50):
        with _LOCK:
            rows = [
                x
                for x in _load_ops()["items"].values()
                if not actor or x["actor"] == actor
            ]
        return [
            {
                k: v
                for k, v in x.items()
                if "token" not in k and k not in ("fingerprints", "scope_hash")
            }
            for x in reversed(rows[-max(1, min(limit, 200)) :])
        ]
