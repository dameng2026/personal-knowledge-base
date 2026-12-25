# -*- coding: utf-8 -*-
"""结构化长期记忆（第四轮）。

与「把聊天记录整段存下来」不同：这里只保存**一条可独立判定真伪的信息**
（事实 / 偏好 / 目标 / 计划 / 事件 / 习惯 / AI 推测 / 已失效），每条都带
来源会话、时间、有效期、重要性、可信度与状态，支持：

  * 跨会话召回（按提问相关性 + 新近度 + 重要性打分，不注入全量）
  * 来源追踪（source_session / source_message）
  * 冲突检测（同类型同主题但内容不同 → 生成待确认冲突，不覆盖旧记忆）
  * 更新而非追加（旧条目标 superseded 并指向新条目，只有一条处于 active）
  * 过期标记（valid_to 到期自动转 expired，不再参与召回）
  * 用户确认 / 修改 / 删除（删除即 revoked，召回立即失效）
  * 敏感记忆（含身份证、账号、账单等）单独打标，只在本人上下文召回
  * 防止错误记忆被反复强化：完全相同的陈述重复写入直接 noop，不累计权重
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta

import config
from app import learning
from app.atomic_io import atomic_write_json
from app.logging_util import get_logger
from app.retrieval import _jaccard, tokens

log = get_logger()

# 记忆类型（与需求一一对应）
MEMORY_TYPES = {
    "fact": "用户明确声明的事实",
    "preference": "用户偏好",
    "goal": "长期目标",
    "plan": "临时计划",
    "event": "历史事件",
    "decision": "个人决策",
    "outcome": "实际结果",
    "lesson": "复盘经验",
    "habit": "用户习惯",
    "inference": "AI 推测",
    "expired": "已失效信息",
}
MEMORY_STATUS = {
    "active": "生效中",
    "pending_confirm": "待用户确认",
    "superseded": "已被更新替代",
    "expired": "已过期",
    "revoked": "已删除/撤销",
}

# 类型识别线索（按优先级从高到低匹配）
_TYPE_HINTS = [
    ("preference", ("我喜欢", "我不喜欢", "我讨厌", "我偏好", "我更愿意", "我宁愿",
                    "别给我", "不要给我", "少给我", "我习惯用", "我一般用", "请以后")),
    ("goal", ("我的目标", "我打算", "我计划在", "我要在", "明年", "半年内", "三年内",
              "长期目标", "我想做到", "我要做到")),
    ("plan", ("明天", "后天", "下周", "这个月", "本周内", "月底前", "临时计划")),
    ("habit", ("我习惯", "我每天", "我每周", "通常我", "我一般都")),
    ("event", ("昨天", "上周", "上个月", "去年", "已经发生", "当时")),
    ("fact", ("我是", "我叫", "我有", "我的", "我住在", "我在", "我从事", "我负责")),
]

# 敏感信息线索：命中即标记 sensitive（仍保存，但只在本人上下文召回）
_SENSITIVE = ("身份证", "护照", "银行卡", "卡号", "密码", "手机号", "电话", "住址",
              "家庭住址", "工资", "收入", "存款", "负债", "欠款", "病历", "用药", "病情")


def classify_type(text: str) -> str:
    """按线索判定记忆类型；无法判定时归为 fact（用户自述）。"""
    t = text or ""
    if not config.IS_ENTERPRISE and os.getenv("DA_AI_LEARNING", "1").lower() not in ("0", "false", "off"):
        if t.startswith(("我的决定", "我的决策", "我决定", "决策记录", "决定：")):
            return "decision"
        if t.startswith(("实际结果", "执行结果", "复盘结果", "结果反馈", "结果：")):
            return "outcome"
        if t.startswith(("我的经验", "我的教训", "复盘经验", "经验总结", "复盘心得")):
            return "lesson"
    for mtype, words in _TYPE_HINTS:
        if any(w in t for w in words):
            return mtype
    return "fact"


def is_sensitive(text: str) -> bool:
    return any(w in (text or "") for w in _SENSITIVE)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class MemoryStore:
    """记忆存储：单 JSON 文件 + 进程内锁 + 原子写（无外部依赖）。"""

    def __init__(self, path=None):
        self.path = path or (config.DATA_DIR / "memories.json")
        self._lock = threading.RLock()
        self.data: dict = {"version": 1, "items": {}}
        self._load()

    # ---------- 持久化 ----------
    def _load(self):
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
                    self.data = raw
        except Exception as e:
            log.warning("记忆库读取失败(%s)，按空库启动", e)
            self.data = {"version": 1, "items": {}}

    def _save(self):
        with self._lock:
            atomic_write_json(self.path, self.data)

    def learning_enabled(self, owner):
        settings = self.data.get("learning", {})
        return learning.available() and isinstance(settings, dict) and settings.get(owner, True) is True

    def _check_current(self):
        # 自动学习不得用损坏文件的空库兜底值，或旧进程快照覆盖磁盘。
        if self.path.exists():
            if json.loads(self.path.read_text(encoding="utf-8")) != self.data:
                raise RuntimeError("记忆文件已发生变化")
        elif self.data["items"] or self.data.get("learning"):
            raise RuntimeError("记忆文件缺失")

    def set_learning(self, owner, enabled):
        with self._lock:
            self._check_current()
            before = self.data
            self.data = {**before, "learning": {**before.get("learning", {}), owner: enabled}}
            try:
                self._save()
                self._check_current()
            except Exception:
                self.data = before
                raise

    # ---------- 内部工具 ----------
    def _items(self) -> list[dict]:
        return list(self.data["items"].values())

    def _touch_expired(self):
        """把 valid_to 已到期的记忆标记为 expired（惰性执行，无需定时任务）。"""
        changed = False
        today = datetime.now().date().isoformat()
        for it in self._items():
            if it.get("status") != "active":
                continue
            vt = (it.get("valid_to") or "").strip()
            if vt and vt[:10] < today:
                it["status"] = "expired"
                it["updated_at"] = _now()
                changed = True
        if changed:
            self._save()

    @staticmethod
    def _norm(text: str) -> str:
        return " ".join((text or "").split()).strip()

    def _similar(self, content: str, mtype: str, owner: str) -> list[tuple[float, dict]]:
        """同类型、同用户下与 content 主题相近的生效记忆（token Jaccard 排序）。"""
        base = set(tokens(content))
        out = []
        for it in self._items():
            if it.get("owner") != owner or it.get("type") != mtype:
                continue
            if it.get("status") not in ("active", "pending_confirm"):
                continue
            sim = _jaccard(base, set(tokens(it.get("content") or "")))
            if sim > 0:
                out.append((sim, it))
        out.sort(key=lambda x: -x[0])
        return out

    # ---------- 写入 ----------
    def add(self, owner: str, content: str, mtype: str | None = None,
            source_session: str = "", source_message: str = "",
            importance: float = 0.6, confidence: float = 0.8,
            valid_from: str = "", valid_to: str = "",
            needs_confirm: bool | None = None, tags: list | None = None,
            actor: str = "", *, automatic: bool = False) -> dict:
        """新增一条记忆。返回 {action, item, conflict_with}。

        action 取值：created（新建）/ noop（重复陈述，不强化）/ conflict（与旧记忆冲突，
        已生成待确认条目）/ updated（同类型同主题且旧条目更弱时，更新替代旧条目）。
        """
        content = self._norm(content)
        if not content:
            return {"action": "noop", "item": None, "conflict_with": None}
        mtype = mtype or classify_type(content)
        if mtype not in MEMORY_TYPES:
            mtype = "fact"
        # AI 推测类内容默认待用户确认，避免猜测被当成事实反复强化
        if needs_confirm is None and mtype == "inference":
            needs_confirm = True
        sens = is_sensitive(content)
        with self._lock:
            if automatic:
                if (not self.learning_enabled(owner) or learning.unsafe(content)
                        or any(it.get("owner") == owner and learning.key(it.get("content") or "") == learning.key(content)
                               for it in self._items())):
                    # 已拒绝、过期或被替代的陈述也不能悄悄复活。
                    return {"action": "noop", "item": None, "conflict_with": None}
                self._check_current()
            else:
                self._touch_expired()
            near = self._similar(content, mtype, owner)
            # 完全重复：不累计权重，避免错误记忆被反复强化
            for _, it in near:
                if self._norm(it.get("content") or "") == content and it.get("status") == "active":
                    return {"action": "noop", "item": it, "conflict_with": None}
            conflict_with = None
            strong = [(s, it) for s, it in near if s >= config.MEMORY_CONFLICT_JACCARD]
            if automatic:
                today = _now()[:10]
                strong = [(s, it) for s, it in near
                          if it["status"] == "active" and (it.get("valid_to") or "9999")[:10] >= today
                          and (s >= config.MEMORY_CONFLICT_JACCARD or learning.same_subject(content, it["content"]))]
                if content.startswith(("更正", "纠正")):
                    needs_confirm = True
            if strong:
                top_sim, top = strong[0]
                same = self._norm(top.get("content") or "") == content
                if same:
                    return {"action": "noop", "item": top, "conflict_with": None}
                conflict_with = top["id"]
                needs_confirm = True if needs_confirm is None else needs_confirm
            item = {
                "id": uuid.uuid4().hex[:12], "owner": owner, "type": mtype,
                "content": content, "source_session": source_session,
                "source_message": (source_message or "")[:200],
                "created_at": _now(), "updated_at": _now(),
                "valid_from": valid_from or _now()[:10], "valid_to": valid_to or "",
                "importance": max(0.0, min(1.0, float(importance))),
                "confidence": max(0.0, min(1.0, float(confidence))),
                "status": "pending_confirm" if needs_confirm else "active",
                "needs_confirm": bool(needs_confirm),
                "sensitive": sens, "tags": tags or [],
                "supersedes": conflict_with, "superseded_by": "",
                "actor": actor or owner,
            }
            if conflict_with:
                item["conflict_sim"] = round(float(strong[0][0]), 3)
                if not automatic:
                    for _, it in strong:
                        it["needs_confirm"] = True
            if automatic:
                item["origin"] = "chat"
            self.data["items"][item["id"]] = item
            try:
                self._save()
                if automatic:
                    self._check_current()
            except Exception:
                self.data["items"].pop(item["id"], None)
                raise
            log.info("记忆新增: %s type=%s status=%s conflict=%s",
                     item["id"], mtype, item["status"], conflict_with)
            return {"action": "conflict" if conflict_with else "created",
                    "item": item, "conflict_with": conflict_with}

    def update(self, mid: str, owner: str, content: str | None = None,
               mtype: str | None = None, importance: float | None = None,
               valid_to: str | None = None, status: str | None = None,
               tags: list | None = None) -> dict | None:
        """修改记忆：生成新版本并把旧条目标记为 superseded（保留可追溯链）。"""
        with self._lock:
            old = self.data["items"].get(mid)
            if not old or old.get("owner") != owner:
                return None
            if content is None and mtype is None and importance is None \
                    and valid_to is None and status is None and tags is None:
                return old
            new_content = self._norm(content) if content is not None else old.get("content")
            if not new_content:
                return None
            new = {
                **old,
                "id": uuid.uuid4().hex[:12],
                "content": new_content,
                "type": (mtype or old.get("type")),
                "importance": old.get("importance") if importance is None else max(0.0, min(1.0, importance)),
                "valid_to": old.get("valid_to", "") if valid_to is None else valid_to,
                "tags": old.get("tags", []) if tags is None else tags,
                "created_at": _now(), "updated_at": _now(),
                "status": status or "active",
                "needs_confirm": False if (status or "active") == "active" else old.get("needs_confirm", False),
                "supersedes": old["id"], "superseded_by": "",
                "sensitive": is_sensitive(new_content),
            }
            old["status"] = "superseded"
            old["superseded_by"] = new["id"]
            old["updated_at"] = _now()
            self.data["items"][new["id"]] = new
            self._save()
            log.info("记忆更新: %s -> %s", mid, new["id"])
            return new

    def confirm(self, mid: str, owner: str) -> dict | None:
        """用户确认（待确认 → 生效）；若该条替代了旧记忆，旧记忆转 superseded。"""
        with self._lock:
            it = self.data["items"].get(mid)
            if not it or it.get("owner") != owner:
                return None
            if it.get("origin") == "chat":
                if it["status"] == "active":
                    return it
                previous = self.get(it.get("supersedes"), owner)
                if (it["status"] != "pending_confirm" or
                        it.get("supersedes") and (not previous or previous["status"] != "active")):
                    return None
            it["status"] = "active"
            it["needs_confirm"] = False
            it["updated_at"] = _now()
            old_id = it.get("supersedes")
            if old_id and old_id in self.data["items"]:
                old = self.data["items"][old_id]
                if old.get("status") != "revoked":
                    old["status"] = "superseded"
                    old["superseded_by"] = mid
                    old["updated_at"] = _now()
            self._save()
            return it

    def revoke(self, mid: str, owner: str) -> bool:
        """删除（软删除）：立即失效，召回不再返回；保留审计痕迹。"""
        with self._lock:
            it = self.data["items"].get(mid)
            if not it or it.get("owner") != owner:
                return False
            it["status"] = "revoked"
            it["needs_confirm"] = False
            it["updated_at"] = _now()
            # 用户拒绝新版本：旧记忆内容与状态本来就没被动过（始终 active），
            # 这里把冲突时打上的「待确认」标记清掉，避免设置页一直显示待裁决。
            old_id = it.get("supersedes")
            old = self.data["items"].get(old_id) if old_id else None
            if old and old.get("status") == "active" and it.get("origin") != "chat":
                old["needs_confirm"] = False
                old["updated_at"] = _now()
            self._save()
            log.info("记忆撤销: %s", mid)
            return True

    def purge(self, mid: str, owner: str) -> bool:
        """彻底删除（含审计痕迹），用于用户明确要求删除敏感记忆。"""
        with self._lock:
            it = self.data["items"].get(mid)
            if not it or it.get("owner") != owner:
                return False
            self.data["items"].pop(mid, None)
            for other in self._items():
                if other.get("superseded_by") == mid:
                    other["superseded_by"] = ""
                if other.get("supersedes") == mid:
                    other["supersedes"] = ""
            self._save()
            return True

    # ---------- 读取 ----------
    def get(self, mid: str, owner: str) -> dict | None:
        it = self.data["items"].get(mid)
        if not it or it.get("owner") != owner:
            return None
        return it

    def list(self, owner: str, status: str = "all", mtype: str = "") -> list[dict]:
        self._touch_expired()
        out = []
        for it in self._items():
            if it.get("owner") != owner:
                continue
            if status != "all" and it.get("status") != status:
                continue
            if mtype and it.get("type") != mtype:
                continue
            out.append(it)
        out.sort(key=lambda x: (x.get("status") == "active", x.get("updated_at") or ""), reverse=True)
        return out

    def recall(self, owner: str, query: str, k: int = None, *, include_learned: bool = True) -> list[dict]:
        """跨会话召回：只取 active 且未过期的记忆，按相关度 + 新近度 + 重要性排序。"""
        k = k or config.MEMORY_RECALL_K
        self._touch_expired()
        q = set(tokens(query))
        terms = learning.topics(query)
        use_learned = include_learned and self.learning_enabled(owner)
        scored = []
        for it in self._items():
            if it.get("owner") != owner or it.get("status") != "active":
                continue
            if it.get("origin") == "chat" and (
                    not use_learned or it.get("sensitive") or it.get("needs_confirm")
                    or not learning.relevant(it, terms, query)):
                continue
            it_toks = set(tokens(it.get("content") or ""))
            rel = _jaccard(q, it_toks) if q else 0.0
            imp = float(it.get("importance") or 0.5)
            conf = float(it.get("confidence") or 0.8)
            try:
                age = (datetime.now() - datetime.fromisoformat(it["updated_at"])).days
            except Exception:
                age = 999
            rec = 1.0 / (1.0 + max(0, age) / 120.0)
            score = rel * 0.6 + imp * 0.25 + conf * 0.1 + rec * 0.05
            if it.get("type") in ("goal", "preference", "fact"):
                score += 0.02      # 长期有效的记忆优先于一次性计划
            if it.get("type") in learning.REVIEW_TYPES and (
                    it.get("needs_confirm") or it.get("sensitive") or
                    os.getenv("DA_AI_LEARNING", "1").lower() in ("0", "false", "off")):
                continue
            if rel <= 0 and it.get("type") in ("plan", "event", *learning.REVIEW_TYPES) and it.get("origin") != "chat":
                continue           # 与提问无关的临时计划/历史事件不注入
            scored.append((round(score, 4), it))
        scored.sort(key=lambda x: -x[0])
        out = []
        used = 0
        for score, it in scored[:k * 2]:
            est = int(len(it.get("content") or "") / 1.5) + 12
            if out and used + est > config.MEMORY_BUDGET_TOKENS:
                break
            used += est
            out.append({**it, "recall_score": score})
            if len(out) >= k:
                break
        return out

    def stats(self, owner: str) -> dict:
        self._touch_expired()
        out = {"total": 0, "active": 0, "pending_confirm": 0,
               "expired": 0, "revoked": 0, "superseded": 0, "by_type": {}}
        for it in self._items():
            if it.get("owner") != owner:
                continue
            out["total"] += 1
            st = it.get("status") or "active"
            if st in out:
                out[st] += 1
            tp = it.get("type") or "fact"
            out["by_type"][tp] = out["by_type"].get(tp, 0) + 1
        return out


    def integrity_report(self) -> dict:
        """只读完整性报告（第七轮）：真实统计 + 结构校验，绝不做任何修改。

        说明：长期记忆是**单文件 + owner 字段隔离**（data/memories.json），
        不是「每个用户一个文件」。文件不存在 = 从未产生过记忆，属于正常空态，
        但必须显式报告 storage.exists=false，不能被当成「一切正常」的绿灯。
        """
        import json as _json
        raw_exists = self.path.exists()
        size = 0
        parse_ok = True
        parse_error = ""
        if raw_exists:
            try:
                size = self.path.stat().st_size
                parsed = _json.loads(self.path.read_text(encoding="utf-8"))
                if not (isinstance(parsed, dict) and isinstance(parsed.get("items"), dict)):
                    parse_ok = False
                    parse_error = "顶层结构不是 {items: {...}}"
            except Exception as e:
                parse_ok = False
                parse_error = str(e)[:200]
        items = self._items()
        by_status = {k: 0 for k in MEMORY_STATUS}
        owners: dict[str, int] = {}
        issues: list[dict] = []
        last_updated = ""
        for key, it in (self.data.get("items") or {}).items():
            if not isinstance(it, dict):
                issues.append({"id": str(key), "issue": "条目不是对象"})
                continue
            mid = it.get("id")
            if not mid or str(mid) != str(key):
                issues.append({"id": str(key), "issue": f"id 与键不一致（{mid}）"})
            st = it.get("status")
            if st in by_status:
                by_status[st] += 1
            else:
                issues.append({"id": str(mid or key), "issue": f"非法状态 {st!r}"})
            owner = (it.get("owner") or "").strip()
            if not owner:
                issues.append({"id": str(mid or key), "issue": "缺少 owner（无法做用户隔离）"})
            else:
                owners[owner] = owners.get(owner, 0) + 1
            if not (it.get("content") or "").strip():
                issues.append({"id": str(mid or key), "issue": "内容为空"})
            if st == "pending_confirm" and not it.get("created_at"):
                issues.append({"id": str(mid or key), "issue": "待确认记忆缺少创建时间"})
            sup_by = it.get("superseded_by") or ""
            if st == "superseded":
                if not sup_by:
                    issues.append({"id": str(mid or key), "issue": "已替代但缺少 superseded_by"})
                elif sup_by not in (self.data.get("items") or {}):
                    issues.append({"id": str(mid or key), "issue": f"superseded_by 指向不存在的记忆 {sup_by}"})
            sup = it.get("supersedes") or ""
            if sup and sup not in (self.data.get("items") or {}):
                issues.append({"id": str(mid or key), "issue": f"supersedes 指向不存在的记忆 {sup}"})
            up = str(it.get("updated_at") or "")
            if up > last_updated:
                last_updated = up
        active_owners = sum(1 for o in owners
                            if any((x.get("owner") == o and x.get("status") == "active")
                                   for x in items if isinstance(x, dict)))
        if not raw_exists and not items:
            status = "empty"          # 从未产生记忆：不是 ok，也不是故障
        elif not parse_ok:
            status = "fail"
        elif issues:
            status = "warn"
        else:
            status = "ok"
        return {
            "storage": {"path": str(self.path), "exists": raw_exists, "bytes": size,
                        "parse_ok": parse_ok, "parse_error": parse_error},
            "total": len(items),
            "users": len(owners),
            "users_with_active": active_owners,
            "by_status": by_status,
            "per_user": dict(sorted(owners.items(), key=lambda kv: -kv[1])[:200]),
            "last_updated": last_updated,
            "issues": issues[:200],
            "issue_count": len(issues),
            "status": status,
            "ok": status == "ok",
            "checked_at": _now(),
        }


def default_valid_to(mtype: str) -> str:
    """按类型给出默认有效期：临时计划 14 天，其他不设自动过期。"""
    if mtype == "plan":
        return (datetime.now() + timedelta(days=14)).date().isoformat()
    return ""


# 进程级单例（main.py 与 chat_engine 共用；测试可自行构造 MemoryStore 注入）
memories = MemoryStore()

