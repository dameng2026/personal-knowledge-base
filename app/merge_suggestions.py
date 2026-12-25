# -*- coding: utf-8 -*-
"""知识合并建议：AI 判定「同主题但不确定」时不自动合并，落成待用户确认的建议。

设计原则（对应本轮第 3 节验收）：
* 不确定就独立保存，绝不因为「相似度高」直接覆盖既有知识；
* 建议本身只是待办记录，**不移动/不删除任何知识文件**；
* 用户确认后才会把新条目内容追加进目标条目（旧内容由 KnowledgeBase.update 留档
  为 .v<时间戳>.md 可还原），随后归档新条目；
* 拒绝则保持两条独立存在，仅把建议标记为 dismissed。

存储：data/merge_suggestions.json（原子写 + 线程锁），只保留最近 300 条。
"""
import hashlib
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

import config
from app.atomic_io import atomic_write_json

_LOCK = threading.RLock()
_MAX_ITEMS = 300
PENDING = "pending"
CONFIRMING = "confirming"
MERGED = "merged"
DISMISSED = "dismissed"
STALE = "stale"


class MergeSuggestionStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else (config.DATA_DIR / "merge_suggestions.json")
        self._items: list[dict] = []
        self._load()

    def _load(self):
        if not self.path.exists():
            self._items = []
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("items") if isinstance(data, dict) else data
            self._items = [i for i in (items or []) if isinstance(i, dict) and i.get("id")]
        except Exception:
            # 损坏不阻塞主流程：另存坏文件后从空列表开始（建议可重建，不影响知识本身）
            try:
                self.path.replace(self.path.with_suffix(".json.corrupt.bak"))
            except Exception:
                pass
            self._items = []

    def _persist(self):
        self._items = self._items[-_MAX_ITEMS:]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.path, {"items": self._items})
        except Exception:
            pass

    # ---------- 写入 ----------
    def add(self, new_id: str, new_title: str, target_id: str, target_title: str,
            decision: str, reason: str, score: float | None = None,
            target_content: str = "") -> dict | None:
        if not (new_id and target_id) or new_id == target_id:
            return None
        with _LOCK:
            for it in self._items:
                if (it.get("status") == PENDING and it.get("new_id") == new_id
                        and it.get("target_id") == target_id):
                    return it
            item = {
                "id": uuid.uuid4().hex[:12],
                "new_id": new_id,
                "new_title": (new_title or "")[:80],
                "target_id": target_id,
                "target_title": (target_title or "")[:80],
                "target_content_hash": (hashlib.sha1(target_content.encode("utf-8")).hexdigest()
                                        if target_content else ""),
                "decision": decision,
                "reason": (reason or "")[:300],
                "score": round(float(score), 4) if score is not None else None,
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "status": PENDING,
            }
            self._items.append(item)
            self._persist()
            return item

    def resolve(self, sid: str, status: str, note: str = "") -> dict | None:
        with _LOCK:
            for it in self._items:
                if it.get("id") == sid:
                    it["status"] = status
                    it["resolved_at"] = datetime.now().isoformat(timespec="seconds")
                    if note:
                        it["note"] = note[:300]
                    self._persist()
                    return it
        return None

    def claim(self, sid: str) -> tuple[bool, dict]:
        """原子占用建议用于执行合并：并发/重复确认时只有第一个能拿到。

        返回 (ok, 建议快照)；状态先置为 confirming 并落盘，失败再放回 pending，
        避免同一建议被两个请求同时执行合并。
        """
        with _LOCK:
            for it in self._items:
                if it.get("id") != sid:
                    continue
                if it.get("status") != PENDING:
                    return False, dict(it)
                snapshot = dict(it)
                it["status"] = CONFIRMING
                it["claimed_at"] = datetime.now().isoformat(timespec="seconds")
                self._persist()
                return True, snapshot
        return False, {}

    # ---------- 读取 ----------
    def list(self, status: str | None = PENDING, limit: int = 100) -> list[dict]:
        with _LOCK:
            items = [i for i in self._items if status in (None, "", "all") or i.get("status") == status]
            return list(reversed(items))[:max(1, int(limit))]

    def get(self, sid: str) -> dict | None:
        with _LOCK:
            return next((i for i in self._items if i.get("id") == sid), None)

    def pending_count(self) -> int:
        with _LOCK:
            return sum(1 for i in self._items if i.get("status") == PENDING)


_STORE = None


def get_store() -> MergeSuggestionStore:
    global _STORE
    if _STORE is None:
        _STORE = MergeSuggestionStore()
    return _STORE


def record(new_id: str, new_title: str, target_id: str, target_title: str,
           decision: str, reason: str, score: float | None = None,
           target_content: str = "") -> dict | None:
    """供 chat_engine 在「不自动合并」时登记建议；异常不影响入库主流程。"""
    try:
        return get_store().add(new_id, new_title, target_id, target_title,
                               decision, reason, score, target_content)
    except Exception:
        return None


def apply_merge(store: MergeSuggestionStore, sid: str, kb, retrieval, merge_into,
                actor: str = "") -> tuple[bool, dict]:
    """执行「用户确认合并」：追加进目标条目（旧版留档）→ 归档新条目。

    merge_into(kid, content, source, note=...) 由调用方提供（ChatEngine._merge_into），
    以保证向量索引同步逻辑只有一处。返回 (ok, {ok/error, ...})。

    并发/重复确认：先用 store.claim() 原子把状态从 pending 改成 confirming，
    只有一个请求能拿到；失败时回退为 pending，成功后标记 merged。
    """
    claimed, s = store.claim(sid)
    if not claimed:
        if not s:
            return False, {"error": "合并建议不存在", "code": 404}
        return False, {"error": f"该建议已处理（{s.get('status')}）", "code": 400}

    def _revert(note: str):
        store.resolve(sid, PENDING, note)

    target = kb.get(s.get("target_id", ""))
    src = kb.get(s.get("new_id", ""))
    if not target or not src:
        store.resolve(sid, STALE, "条目已不存在")
        return False, {"error": "相关条目已被删除，建议已标记失效", "code": 409}
    if s.get("target_content_hash"):
        current_hash = hashlib.sha1((target.get("content") or "").encode("utf-8")).hexdigest()
        if current_hash != s["target_content_hash"]:
            # 条目在建议生成后被改动过：不直接覆盖，提示重新确认
            _revert("目标条目已变更，已退回待确认")
            return False, {"error": "目标条目内容已变化，请刷新后重新确认", "code": 409}
    try:
        merged = merge_into(s["target_id"], src.get("content", ""),
                            src.get("source") or "合并建议",
                            note=f"用户确认合并（{s.get('reason', '')}）")
    except Exception as e:  # noqa: BLE001
        _revert(f"合并异常，已退回待确认：{e}")
        return False, {"error": f"合并失败，原样保留两条知识（{e}）", "code": 500}
    if not merged:
        _revert("合并失败，已退回待确认")
        return False, {"error": "合并失败，原样保留两条知识", "code": 500}
    kb.delete(s["new_id"])
    try:
        retrieval.remove_entry(s["new_id"])
    except Exception:
        pass
    store.resolve(sid, MERGED, f"已并入《{merged.get('title', '')}》"
                              + (f"（{actor}）" if actor else ""))
    return True, {"ok": True, "target": merged, "merged_from": s["new_id"]}
