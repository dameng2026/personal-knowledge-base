# -*- coding: utf-8 -*-
"""统一数据操作审计（第六轮）。

设计目标（对应第六轮需求「建立统一操作审计体系」）：
  * 所有重要写操作都有记录：操作 ID、操作者、类型、对象、操作前后摘要、
    时间、请求来源、确认记录、执行结果、失败原因、关联备份/版本 ID、
    以及部署版本（Git commit / build 时间）；
  * 批量操作记录**具体涉及的对象 ID 列表**，可反查；
  * 只按天追加 JSONL，不提供删除接口；`/api/data` 清理明确排除本目录；
  * 不落明文秘密与正文：密码/Token/API Key 一律脱敏；知识正文、财务与记忆
    只记摘要（sha256 + 长度 + 少量可辨识字段）；
  * 原子性 + 并发安全：进程内锁 + O_APPEND 单次 write + fsync；
  * 一致性可验证：每条记录带 seq / prev_hash / hash，形成按天哈希链，
    `verify()` 可检出缺失、篡改或乱序（audit 与真实变更一致性校验的基础）。

本模块只依赖标准库，不引入任何外部依赖。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timedelta

import config

_LOCK = threading.RLock()
# 当日文件尾指针缓存：{(路径): (文件字节数, 最后 seq, 最后 hash)}，避免每条审计都全量重读
_TAIL: dict[str, tuple[int, int, str]] = {}

# 需要脱敏的键（小写匹配，含子串即脱敏）
_SECRET_KEYS = ("password", "passwd", "secret", "token", "api_key", "apikey",
                "authorization", "cookie", "private_key", "keystore")
# 只记摘要、不记原文的键（知识正文 / 记忆内容 / 财务备注等）
_BODY_KEYS = ("content", "body", "text", "note", "memo", "source_message",
              "review", "capacity", "optimize", "message")
_MAX_VALUE_CHARS = 240


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_op_id(prefix: str = "op") -> str:
    """生成全局唯一操作 ID：<prefix>-<UTC 时间>-<8 位随机>。"""
    return f"{prefix}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"


def _digest_text(text) -> dict:
    s = "" if text is None else str(text)
    return {"sha256": hashlib.sha256(s.encode("utf-8")).hexdigest()[:32], "chars": len(s)}


def redact(value, depth: int = 0):
    """递归脱敏：秘密字段打码、正文类字段只留摘要、超长值截断。"""
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k).lower()
            if any(s in key for s in _SECRET_KEYS):
                out[k] = "***"
            elif any(key == b or key.endswith("_" + b) for b in _BODY_KEYS):
                out[k] = {**_digest_text(v), "redacted": True} if not isinstance(v, (dict, list)) else "…"
            else:
                out[k] = redact(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v, depth + 1) for v in list(value)[:100]]
    if isinstance(value, str) and len(value) > _MAX_VALUE_CHARS:
        return value[:_MAX_VALUE_CHARS] + "…"
    return value


def summary_knowledge(entry: dict | None, content: str | None = None) -> dict | None:
    """知识条目的审计摘要：定位与分类信息 + 正文摘要（不落正文）。"""
    if not entry:
        return None
    body = content if content is not None else entry.get("content")
    return {
        "id": entry.get("id"),
        "title": entry.get("title"),
        "category": entry.get("category"),
        "source": entry.get("source"),
        "source_type": entry.get("source_type"),
        "source_name": entry.get("source_name"),
        "type": entry.get("type"),
        "importance": entry.get("importance"),
        "updated_at": entry.get("updated_at"),
        "content": _digest_text(body),
    }


def summary_memory(item: dict | None) -> dict | None:
    """记忆摘要：只记类型/状态/敏感标记与内容摘要，不记记忆原文（敏感数据脱敏）。"""
    if not item:
        return None
    return {
        "id": item.get("id"),
        "type": item.get("type"),
        "status": item.get("status"),
        "owner": item.get("owner"),
        "sensitive": item.get("sensitive"),
        "importance": item.get("importance"),
        "content": _digest_text(item.get("content")),
    }


def summary_finance(obj: dict | None) -> dict | None:
    """财务摘要：金额保留（审计需要对账），备注/标题只留摘要。"""
    if not obj:
        return None
    keep = {}
    for k in ("id", "account", "account_name", "kind", "amount", "status",
              "installment_count", "installment_amount", "due_day", "date",
              "period", "paid", "remaining", "name", "txn_type", "category"):
        if k in obj:
            keep[k] = obj.get(k)
    for k in ("title", "note", "payments"):
        if k in obj:
            keep[k] = _digest_text(obj.get(k)) if not isinstance(obj.get(k), list) else f"{len(obj[k])} 项"
    return keep


def deployment_info() -> dict:
    """当前部署版本：优先 data/build_info.json（部署脚本写入），其次环境变量。"""
    info = {}
    try:
        p = config.BUILD_INFO_FILE
        if p.exists():
            info = json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        info = {}
    if not info.get("git_commit"):
        info["git_commit"] = os.environ.get("DA_BUILD_COMMIT", "") or "unknown"
    info.setdefault("domain", config.DOMAIN)
    return info


def _audit_path(day: str | None = None):
    return config.AUDIT_DIR / f"audit-{(day or datetime.now().strftime('%Y-%m-%d'))}.jsonl"


def _read_day(path) -> list[dict]:
    out = []
    try:
        if not path.exists():
            return out
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                out.append({"__broken__": line[:200]})
    except Exception:
        return out
    return out


def _canonical(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k not in ("hash",)}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _tail(path) -> tuple[int, int, str]:
    """返回 (文件字节数, 最后一条的 seq, hash)；文件被外部改动时自动重读。

    只读文件尾部一段即可定位最后一条完整行，避免每条审计都全量解析当日文件。
    """
    key = str(path)
    try:
        size = path.stat().st_size if path.exists() else 0
    except Exception:
        size = 0
    cached = _TAIL.get(key)
    if cached and cached[0] == size:
        return cached
    seq, prev_hash = 0, ""
    try:
        if size:
            with open(path, "rb") as f:
                f.seek(max(0, size - 65536))
                chunk = f.read().decode("utf-8", errors="ignore")
            for line in reversed([x for x in chunk.splitlines() if x.strip()]):
                try:
                    item = json.loads(line[line.find("{"):])
                except Exception:
                    continue
                seq = int(item.get("seq") or 0)
                prev_hash = item.get("hash") or ""
                break
    except Exception:
        seq, prev_hash = 0, ""
    _TAIL[key] = (size, seq, prev_hash)
    return _TAIL[key]


def _append(rec: dict):
    """单次 write + fsync 追加，返回落盘后的完整记录（含 seq / prev_hash / hash）。"""
    path = _audit_path()
    with _LOCK:
        size, last_seq, prev_hash = _tail(path)
        rec = {**rec, "seq": last_seq + 1, "prev_hash": prev_hash}
        rec["hash"] = hashlib.sha256(_canonical(rec).encode("utf-8")).hexdigest()
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            n = os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        _TAIL[str(path)] = (size + n, rec["seq"], rec["hash"])
        return rec


WRITE_FAIL_LOG = config.AUDIT_DIR / "write_failures.log"


def _note_write_failure(action: str, err: Exception):
    """审计写入失败单独落一条轻量日志（仅供异常告警读取，不参与哈希链）。"""
    try:
        config.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"at": now(), "action": action, "error": str(err)[:300]},
                          ensure_ascii=False) + "\n"
        fd = os.open(str(WRITE_FAIL_LOG), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        pass


def recent_write_failures(hours: int = 24) -> list[dict]:
    """最近 N 小时内的审计写入失败记录（异常告警用）。"""
    cutoff = (datetime.now() - timedelta(hours=max(1, hours))).isoformat(timespec="seconds")
    out = []
    try:
        if WRITE_FAIL_LOG.exists():
            for line in WRITE_FAIL_LOG.read_text(encoding="utf-8").splitlines()[-500:]:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if str(rec.get("at") or "") >= cutoff:
                    out.append(rec)
    except Exception:
        pass
    return out


def source_of(request=None, extra: str = "") -> dict:
    """请求来源：接口路径/方法、客户端 IP、UA 摘要（不含 Cookie 等凭据）。"""
    if request is None:
        return {"channel": extra or "internal"}
    try:
        ip = request.client.host if request.client else ""
    except Exception:
        ip = ""
    ua = ""
    try:
        ua = (request.headers.get("user-agent") or "")[:120]
    except Exception:
        ua = ""
    return {"channel": extra or "api", "method": request.method,
            "path": request.url.path, "ip": ip, "ua": ua}


def record(action: str, actor: str = "", target_type: str = "", target_ids=None,
           before=None, after=None, result: str = "ok", error: str = "",
           confirm: dict | None = None, snapshot_id: str = "", op_id: str = "",
           source=None, extra: dict | None = None, sensitive: bool = False,
           request_id: str = "") -> dict:
    """写入一条审计记录。

    action        操作类型，如 knowledge.delete / knowledge.bulk_delete / finance.repay
    actor         操作者（登录用户名；系统任务用 system:<name>）
    target_type   对象类型：knowledge / memory / schedule / finance / user / config / data
    target_ids    具体对象 ID 列表（批量操作必须给出全部受影响 ID）
    before/after  操作前后摘要（调用方用 summary_* 生成，勿传正文）
    result        ok / failed / partial / denied
    confirm       二次确认记录：{"required": True, "token": "...", "confirmed_by": "..."}
    snapshot_id   关联快照/备份/版本 ID，用于恢复追溯
    """
    rec = {
        "op_id": op_id or new_op_id("aud"),
        "at": now(),
        "action": action,
        "actor": actor or "anonymous",
        "target_type": target_type,
        "target_ids": [str(x) for x in (target_ids or [])][:2000],
        "target_count": len(target_ids or []),
        "before": redact(before),
        "after": redact(after),
        "result": result,
        "error": (error or "")[:500],
        "confirm": redact(confirm or {}),
        "snapshot_id": snapshot_id,
        "source": redact(source or {}),
        "sensitive": bool(sensitive),
        "request_id": request_id or "",
        "deployment": deployment_info(),
    }
    if extra:
        rec["extra"] = redact(extra)
    try:
        return _append(rec)
    except Exception as e:  # 审计写入失败不能阻断业务，但必须在服务日志里留痕
        from app.logging_util import get_logger
        get_logger().exception("审计日志写入失败: %s", e)
        _note_write_failure(action, e)
        return {**rec, "write_failed": str(e)}


def query(date: str = "", action: str = "", actor: str = "", target_id: str = "",
          result: str = "", limit: int = 200) -> dict:
    """查询审计记录（最新在前）。date 省略时读最近 3 天；date=all 读全部（最多 30 天）。"""
    if date == "all":
        files = sorted(config.AUDIT_DIR.glob("audit-*.jsonl"))[-30:]
    elif date:
        files = [_audit_path(date)]
    else:
        files = [_audit_path((datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d"))
                 for i in range(3)]
    items = []
    for p in files:
        items.extend(_read_day(p))
    if action:
        items = [x for x in items if str(x.get("action") or "").startswith(action)]
    if actor:
        items = [x for x in items if x.get("actor") == actor]
    if result:
        items = [x for x in items if x.get("result") == result]
    if target_id:
        items = [x for x in items if target_id in (x.get("target_ids") or [])]
    items = [x for x in items if "__broken__" not in x]
    items.sort(key=lambda x: (x.get("at") or "", x.get("seq") or 0), reverse=True)
    return {"items": items[:max(1, min(int(limit or 200), 2000))], "total": len(items)}


def verify(date: str = "") -> dict:
    """校验审计哈希链：检出断链（缺失/篡改/乱序）位置。"""
    day = date or datetime.now().strftime("%Y-%m-%d")
    path = _audit_path(day)
    items = _read_day(path)
    broken = []
    prev_hash = ""
    expect_seq = 1
    for rec in items:
        if "__broken__" in rec:
            broken.append({"seq": expect_seq, "reason": "JSON 行损坏"})
            expect_seq += 1
            continue
        if int(rec.get("seq") or 0) != expect_seq:
            broken.append({"seq": rec.get("seq"), "reason": f"序号不连续（期望 {expect_seq}）"})
        if (rec.get("prev_hash") or "") != prev_hash:
            broken.append({"seq": rec.get("seq"), "reason": "prev_hash 与上一条不一致"})
        calc = hashlib.sha256(_canonical(rec).encode("utf-8")).hexdigest()
        if calc != rec.get("hash"):
            broken.append({"seq": rec.get("seq"), "reason": "记录内容被改动（hash 不匹配）"})
        prev_hash = rec.get("hash") or ""
        expect_seq = int(rec.get("seq") or expect_seq) + 1
    return {"date": day, "records": len(items), "broken": broken[:50],
            "ok": not broken, "checked_at": now()}


def stats(days: int = 7) -> dict:
    by_action: dict[str, int] = {}
    by_result: dict[str, int] = {}
    total = today = 0
    broken: list = []
    today_str = datetime.now().strftime("%Y-%m-%d")
    for i in range(max(1, days)):
        day = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        for rec in _read_day(_audit_path(day)):
            if "__broken__" in rec:
                continue
            total += 1
            if day == today_str:
                today += 1
            by_action[rec.get("action") or "?"] = by_action.get(rec.get("action") or "?", 0) + 1
            by_result[rec.get("result") or "?"] = by_result.get(rec.get("result") or "?", 0) + 1
        v = verify(day)
        if not v.get("ok"):
            broken.extend(v.get("broken") or [])
    return {"days": days, "total": total, "today": today, "failed": by_result.get("failed", 0),
            "by_action": by_action, "by_result": by_result,
            "verify": {"ok": not broken, "broken": broken[:20]},
            "verify_today": verify()}
