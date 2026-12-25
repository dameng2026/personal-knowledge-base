# -*- coding: utf-8 -*-
"""对话历史：本地 JSON 文件，按「用户 → conversation_id」二级存储。

多用户（企业版管理者/使用者、个人版单账号）会话物理隔离：
- 每个用户一个子目录：history/<user>/sessions.json + history/<user>/<cid>.json
- 会话列表、消息历史、置顶/重命名/删除均只作用于当前用户，互不可见、互不干扰。
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from contextlib import contextmanager
import threading
import re
import uuid
from datetime import datetime
from pathlib import Path

from app.atomic_io import atomic_write_json

import config
from app import chat_images
from app.logging_util import get_logger

log = get_logger()

MAX_CONTEXT_MESSAGES = 40  # 上下文携带的历史消息数（约20轮，确保长期会话上下文完整）
_replacement = ContextVar("history_replacement", default=None)
_started = ContextVar("turn_started", default=None)


def turn_time():
    return _started.get() or datetime.now().astimezone()


class ConversationBusy(RuntimeError):
    """同一会话的写请求冲突。"""


class HistoryStore:

    def __init__(self):
        self.dir = config.HISTORY_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, dict] = {}   # user -> sessions dict（惰性加载）
        self._busy = set()
        self._guard = threading.Lock()
        self._migrate_legacy()

    @contextmanager
    def turn(self, user, cid, regenerate=False):
        """同一会话只生成一轮。重新生成先在请求内隐藏旧回答，成功才替换。"""
        key = (user, cid)
        with self._guard:
            if key in self._busy:
                raise ConversationBusy("此会话仍在处理上一条请求，请稍后再试。")
            self._busy.add(key)
        clock = _started.set(datetime.now().astimezone())
        try:
            if not regenerate:
                yield None
                return
            before = self.get(user, cid, 2)
            if [m["role"] for m in before] != ["user", "assistant"]:
                raise ValueError("当前没有可重新生成的回答")
            state = {"key": key, "before": before}
            tag = _replacement.set(state)
            try:
                yield state
            finally:
                _replacement.reset(tag)
        finally:
            _started.reset(clock)
            with self._guard:
                self._busy.discard(key)

    def commit_answer(self, user, cid, state):
        path = self._file(user, cid)
        rows = json.loads(path.read_text(encoding="utf-8"))
        if rows[-2:] != state["before"]:
            raise RuntimeError("对话已变化，请重新打开核对。")
        answer = state["answer"]
        if rows[-1].get("task"):
            answer["task"] = rows[-1]["task"]
        # 重新生成只能改回答，不能抹去原有的写入凭据，否则后续重试可能恢复已删除的知识。
        receipts = [call for call in rows[-1].get("tool_calls") or []
                    if call.get("name") == "save_knowledge" and call.get("saved")]
        if receipts and not any(call.get("saved") for call in answer.get("tool_calls") or []):
            answer["tool_calls"] = [*(answer.get("tool_calls") or []), *receipts]
        rows[-1] = answer
        atomic_write_json(path, rows)
        self._touch(user, cid)

    # ---------- 用户命名空间 ----------
    @staticmethod
    def _sanitize_user(user: str) -> str:
        """把用户名归一为安全的目录名（保留中文/字母/数字及 _ @ . -）。"""
        user = (user or "").strip()
        if not user:
            return "default"
        return re.sub(r"[^A-Za-z0-9_\u4e00-\u9fa5@.\-]", "_", user)[:64] or "default"

    def _user_dir(self, user: str) -> Path:
        d = self.dir / self._sanitize_user(user)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _migrate_legacy(self):
        """把历史版本「扁平结构」的会话数据迁移到管理者（config.LOGIN_USER）命名空间。

        旧版本会话文件直接平铺在 history/ 根目录下；升级后改为按用户分目录。
        此处一次性把旧数据归入管理者名下，避免升级后历史会话凭空消失。
        """
        legacy_sessions = self.dir / "sessions.json"
        if not legacy_sessions.exists():
            return
        target = self._user_dir(config.LOGIN_USER)
        try:
            for f in self.dir.glob("*.json"):
                dest = target / f.name
                if dest.exists():
                    f.unlink(missing_ok=True)   # 目标已有更新数据，丢弃旧扁平文件
                else:
                    f.rename(dest)
            log.info("历史会话已迁移到用户命名空间: %s", target.name)
        except Exception as e:
            log.warning("历史会话迁移失败: %s", e)

    def _sessions_file(self, user: str) -> Path:
        return self._user_dir(user) / "sessions.json"

    def _load_sessions(self, user: str) -> dict:
        if user in self._cache:
            return self._cache[user]
        data: dict = {}
        f = self._sessions_file(user)
        if f.exists():
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
            except Exception:
                log.warning("sessions.json 损坏，已重建: %s", user)
        self._cache[user] = data
        return data

    def _sessions(self, user: str) -> dict:
        return self._load_sessions(user)

    def _save_sessions(self, user: str):
        atomic_write_json(self._sessions_file(user), self._sessions(user))

    def _file(self, user: str, cid: str) -> Path:
        return self._user_dir(user) / f"{cid}.json"

    def _user_messages(self, user: str) -> list[tuple[str, str]]:
        """跨会话收集该用户全部提问（role=user），按时间升序。

        只取用户自己说的话，不含 AI 回复，避免模型自我强化。
        """
        items: list[tuple[str, str]] = []
        s = self._sessions(user)
        for cid in s.keys():
            f = self._file(user, cid)
            if not f.exists():
                continue
            try:
                msgs = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            for m in msgs:
                if m.get("role") != "user":
                    continue
                content = (m.get("content") or "").strip()
                if content:
                    items.append((m.get("timestamp", ""), content))
        items.sort(key=lambda x: x[0])
        return items

    def recent_user_messages(self, user: str, limit: int = 100) -> list[str]:
        """该用户最近 limit 条提问，按时间升序返回。"""
        return [c for _, c in self._user_messages(user)[-limit:]]

    def count_user_messages(self, user: str) -> int:
        """该用户历史累计提问条数（含全部会话）。"""
        return len(self._user_messages(user))

    # ---------- 会话管理 ----------
    def ensure_conversation(self, user: str, cid: str = None, title: str = None,
                            scope: str = "chat") -> str:
        s = self._sessions(user)
        cid = cid or uuid.uuid4().hex[:12]
        if cid not in s:
            s[cid] = {
                "id": cid, "title": title or "新对话",
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "pinned": False,
                "scope": scope or "chat",
            }
            self._save_sessions(user)
        elif title:
            self.rename(user, cid, title)
        return cid

    def latest_conversation(self, user: str, scope: str = "chat") -> str:
        """返回当前用户在指定场景（chat / schedule / finance）最近活跃的会话，没有则新建。"""
        s = {k: v for k, v in self._sessions(user).items()
             if (v.get("scope") or "chat") == scope}
        if s:
            return max(s.items(),
                       key=lambda kv: kv[1].get("updated_at") or kv[1].get("created_at", ""))[0]
        return self.ensure_conversation(user, scope=scope)

    def conversation_scope(self, user: str, cid: str) -> str | None:
        c = self._sessions(user).get(cid)
        # 未创建的客户端会话可按请求指定场景，旧会话没有 scope 时归入主对话。
        return None if c is None else c.get("scope") or "chat"

    def list_conversations(self, user: str, scope: str = "chat") -> list[dict]:
        out = []
        for s in self._sessions(user).values():
            if (s.get("scope") or "chat") != scope:
                continue
            out.append({
                "id": s["id"], "title": s.get("title") or "新对话",
                "created_at": s.get("created_at", ""),
                "updated_at": s.get("updated_at") or s.get("created_at", ""),
                "pinned": bool(s.get("pinned", False)),
            })
        # 置顶会话排在前，其余按最近活跃排序
        out.sort(key=lambda x: (1 if x["pinned"] else 0, x["updated_at"]), reverse=True)
        return out

    def toggle_pin(self, user: str, cid: str) -> bool | None:
        """切换置顶状态，返回新的置顶状态；会话不存在返回 None。"""
        s = self._sessions(user).get(cid)
        if not s:
            return None
        s["pinned"] = not s.get("pinned", False)
        self._save_sessions(user)
        return s["pinned"]

    def rename(self, user: str, cid: str, title: str) -> bool:
        s = self._sessions(user)
        if cid not in s:
            return False
        s[cid]["title"] = title.strip()[:40] or "新对话"
        s[cid]["updated_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_sessions(user)
        return True

    def set_title_if_empty(self, user: str, cid: str, title: str):
        """会话尚无有效标题时用首条用户消息设置标题。"""
        s = self._sessions(user).get(cid)
        if s and (not s.get("title") or s["title"] == "新对话") and title.strip():
            s["title"] = title.strip().splitlines()[0][:20]
            self._save_sessions(user)

    def _touch(self, user: str, cid: str):
        s = self._sessions(user)
        if cid in s:
            s[cid]["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._save_sessions(user)

    # ---------- 消息 ----------
    def append(self, user: str, cid: str, role: str, content: str,
               reasoning: str | None = None, tool_calls: list | None = None,
               images: list | None = None, task: dict | None = None) -> dict:
        msg = {"role": role, "content": content,
               "timestamp": datetime.now().isoformat(timespec="seconds")}
        if _started.get() is not None:
            msg["turn_started_at"] = turn_time().isoformat(timespec="seconds")
        if role == "assistant" and task:
            msg["task"] = task
        if reasoning:
            msg["reasoning_content"] = reasoning
        if tool_calls:
            msg["tool_calls"] = tool_calls
        if images:
            msg["images"] = images
        state = _replacement.get()
        if role == "assistant" and state and state["key"] == (user, cid):
            state["answer"] = msg
            return msg
        f = self._file(user, cid)
        msgs = []
        if f.exists():
            # 文件损坏时禁止用单条新消息覆盖整段历史。
            msgs = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(msgs, list):
                raise ValueError("会话历史格式异常，已保留原文件")
        msgs.append(msg)
        atomic_write_json(f, msgs)
        self._touch(user, cid)
        return msg

    def pop_last(self, user: str, cid: str) -> dict | None:
        """删除最后一条消息（重新生成用）。"""
        f = self._file(user, cid)
        if not f.exists():
            return None
        try:
            msgs = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not msgs:
            return None
        msg = msgs.pop()
        atomic_write_json(f, msgs)
        return msg

    def get(self, user: str, cid: str, limit: int = 50) -> list[dict]:
        f = self._file(user, cid)
        if not f.exists():
            return []
        try:
            msgs = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return []
        state = _replacement.get()
        if state and state["key"] == (user, cid) and msgs[-2:] == state["before"]:
            msgs = msgs[:-1]
        return msgs[-limit:]

    def context(self, user: str, cid: str, include_reasoning: bool = False,
                with_images: bool = True) -> list[dict]:
        """供模型使用的最近历史（截断）。

        include_reasoning=True 时（携带 tools 的请求），回传 assistant 消息中的
        reasoning_content（DeepSeek 思考模式支持）。

        注意：本地记录里的 tool_calls 只是「执行过哪些工具」的展示用元数据，
        并不是 OpenAI 协议要求的完整 tool_calls，原样回传会触发 422，因此这里绝不回传。

        用户上传的图片以多模态 content 数组回传：最近两条带图消息、合计最多
        MAX_IMAGES_PER_MESSAGE 张，更早的图片只保留文字占位，避免请求体积膨胀。
        with_images=False（当前模型不支持视觉）时只保留文字说明。
        """
        msgs = self.get(user, cid, MAX_CONTEXT_MESSAGES)
        # 历史轮次的思考过程对后续回答几乎没有价值，却会成倍放大每轮请求；
        # 同轮工具循环的 reasoning 由 chat_engine 在请求内自行维护。
        keep_reasoning = include_reasoning and getattr(config, "AI_HISTORY_REASONING", False)
        img_map: dict[int, list[str]] = {}
        if with_images:
            budget = chat_images.MAX_IMAGES_PER_MESSAGE
            for idx in range(len(msgs) - 1, -1, -1):
                m = msgs[idx]
                if m.get("role") != "user" or not m.get("images"):
                    continue
                ids = [x for x in m["images"] if chat_images.is_valid_id(x)][:budget]
                if ids:
                    img_map[idx] = ids
                    budget -= len(ids)
                if budget <= 0 or len(img_map) >= 2:
                    break

        out = []
        for idx, m in enumerate(msgs):
            item = {"role": m["role"], "content": m["content"]}
            if keep_reasoning and m["role"] == "assistant":
                if m.get("reasoning_content"):
                    item["reasoning_content"] = m["reasoning_content"]
            if m.get("role") == "user" and m.get("images"):
                if idx in img_map:
                    parts = []
                    if m["content"]:
                        parts.append({"type": "text", "text": m["content"]})
                    for image_id in img_map[idx]:
                        data_url = chat_images.to_data_url(user, image_id)
                        if data_url:
                            parts.append({"type": "image_url",
                                          "image_url": {"url": data_url}})
                    if parts:
                        item["content"] = parts
                else:
                    note = "（用户此前上传过图片，已超出图片上下文窗口）" if with_images \
                        else "（用户上传了图片，但当前模型不支持图片理解）"
                    item["content"] = f"{m['content']}\n\n{note}".strip()
            out.append(item)
        if getattr(config, "AI_HISTORY_SLIM", True):
            out = self._slim_context(out)
        return out

    @staticmethod
    def _slim_context(msgs: list[dict]) -> list[dict]:
        """当前问题完整保留。先给最近问答预留位置，再分配长文和更早历史。"""
        if len(msgs) < 2:
            return msgs
        budget = int(getattr(config, "AI_HISTORY_TOKEN_BUDGET", 6000))
        recent = max(2, int(getattr(config, "AI_HISTORY_KEEP_RECENT", 6)))
        current = msgs[-1]
        # 长文之后的短追问只给最近一份原文额外空间，上限约 1.6 万字。
        # 当前问题本身很长时仍要保留上轮提议，不能让长文阻断更早的任务。
        current_text = current.get("content")
        short = isinstance(current_text, str) and len(current_text) <= 160
        available = max(2400, budget - int(len(current_text) * .86)) if isinstance(current_text, str) else budget

        def clip(item, limit):
            text = item.get("content") or ""
            if isinstance(text, list):
                # 避免丢弃多模态消息中携带的文字，也不重复复制图片。
                parts = [dict(part, text=trim(part["text"], limit))
                         if part.get("type") == "text" else part for part in text]
                return dict(item, content=parts)
            return dict(item, content=trim(text, limit))

        def trim(text, limit):
            if len(text) <= limit:
                return text
            half = (limit - 24) // 2
            return text[:half] + "\n…（中段省略，首尾保留）…\n" + text[-half:]

        def cost(item):
            text = item.get("content") or ""
            if isinstance(text, list):
                return sum(800 if p.get("type") == "image_url" else len(p.get("text", "")) * .86
                           for p in text)
            return len(text) * .86

        prior = msgs[:-1]
        start = max(0, len(prior) - recent)
        if start and prior[start]["role"] != "user":
            start -= 1
        window = prior[start:]
        # 先保证每条至少保留开头、结论和末尾提问。充足时按从近到远扩展。
        minimum = max(160, min(600, int(available / max(len(window), 1))))
        kept = [clip(item, minimum) for item in window]
        available -= sum(map(cost, kept))
        extra = min(10000, budget * 1.65) if short else 0
        for i in range(len(window) - 1, -1, -1):
            item = window[i]
            old = cost(kept[i])
            bonus = extra if item["role"] == "user" and cost(item) > budget / 2 else 0
            limit = min(16000, int((old + max(0, available) + bonus) / .86))
            if limit > minimum:
                kept[i] = clip(item, limit)
                increase = max(0, cost(kept[i]) - old)
                available -= max(0, increase - bonus)
                extra -= min(increase, bonus)
        for item in reversed(prior[:start]):
            limit = (getattr(config, "AI_HISTORY_ASSISTANT_CHARS", 800)
                     if item["role"] == "assistant" else getattr(config, "AI_HISTORY_USER_CHARS", 500))
            small = clip(item, limit)
            if cost(small) > available:
                break
            kept.insert(0, small)
            available -= cost(small)
        while kept and kept[0]["role"] != "user":
            kept.pop(0)
        return kept + [current]

    def _delete_message_images(self, user: str, cid: str):
        """会话删除/清空前清理其上传图片文件。"""
        f = self._file(user, cid)
        if not f.exists():
            return
        try:
            msgs = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return
        for m in msgs:
            if m.get("role") == "user" and m.get("images"):
                chat_images.delete_ids(user, m["images"])

    def delete(self, user: str, cid: str) -> bool:
        self._delete_message_images(user, cid)
        f = self._file(user, cid)
        if f.exists():
            f.unlink()
        s = self._sessions(user)
        if cid in s:
            del s[cid]
            self._save_sessions(user)
            return True
        return f.exists()

    def clear(self, user: str, cid: str) -> bool:
        self._delete_message_images(user, cid)
        f = self._file(user, cid)
        if f.exists():
            f.unlink()
            return True
        return False
