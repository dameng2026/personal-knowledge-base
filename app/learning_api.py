"""个人对话学习设置、复盘笔记、知识库体检与逐条确认。"""
from __future__ import annotations

import hmac
import json
import secrets
import time
from contextlib import nullcontext
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, StrictBool

import config
from app import kb_care, knowledge_intake, learning, plugins
from app.knowledge import _KB_LOCK, classify, normalize_title
from app.logging_util import get_logger
from app.memory_store import MEMORY_TYPES

log = get_logger()
_Mode = Literal["organize", "clean", "undo", "review"]
# 预览不落盘，服务重启后旧预览失效。
_PREVIEW_KEY = secrets.token_bytes(32)


class LearningSetting(BaseModel):
    enabled: StrictBool


class Confirmation(BaseModel):
    model_config = {"extra": "forbid"}
    id: str
    mode: _Mode
    expires: int
    signature: str
    confirmed: StrictBool


def _sign(user, plan, expires):
    data = json.dumps([user, plan, expires], sort_keys=True, ensure_ascii=False)
    return hmac.digest(_PREVIEW_KEY, data.encode("utf-8"), "sha256").hex()


def _review(engine, user, mid):
    if not learning.available():
        raise ValueError("对话学习已停用")
    items = learning.review_items(engine.memory, user, mid)
    if not items:
        raise ValueError("这条记忆需要先核对内容、状态或敏感信息")
    title = normalize_title("复盘 · " + items[0]["content"][:28])
    body = "\n\n".join(f"【{MEMORY_TYPES[it['type']]} · {it['created_at'][:10]}】\n{it['content']}"
                     for it in items)
    if knowledge_intake._risk(knowledge_intake.Draft("", body, title), engine._is_rule_entry_title):
        raise ValueError("请在长期记忆中核对原话后再整理")
    category = classify(body)
    return {"mode": "review", "id": mid, "sources": [x["id"] for x in items],
            "title": title, "before": {}, "after": {"content": body, "category": category}}


def _save_review(engine, user, plan):
    after = plan["after"]
    for entry in engine.kb.all_entries():
        if entry["title"] != plan["title"]:
            continue
        existing = engine.kb.get(entry["id"])
        if not existing or existing["content"] != after["content"]:
            raise ValueError("同名笔记已存在，未覆盖。请先核对知识库中的版本。")
    result = knowledge_intake.confirm_add(engine, {**after, "title": plan["title"]}, user)
    if not result.get("saved"):
        raise ValueError("未能核实笔记，请检查知识库后再试")
    return {k: result[k] for k in ("created", "indexed")} | {"id": result["saved"]["id"]}


def register(app, engine, require_admin, current_user, audit):
    kb, memory = engine.kb, engine.memory

    def actor(request):
        if config.IS_ENTERPRISE:
            raise HTTPException(404)
        require_admin(request)
        if not plugins.states()["kb"]:
            raise HTTPException(403, "知识库已关闭")
        return current_user(request)

    @app.put("/api/memories/learning/settings")
    def settings(req: LearningSetting, request: Request):
        user = actor(request)
        if not learning.available():
            raise HTTPException(403, "服务已停用对话学习")
        try:
            memory.set_learning(user, req.enabled)
        except Exception:
            raise HTTPException(409, "记忆设置未能保存，请刷新核对")
        audit(request, "memory.learning", "memory", after={"enabled": req.enabled})
        return {"enabled": memory.learning_enabled(user)}

    @app.get("/api/knowledge/care/report")
    def report(request: Request):
        actor(request)
        return kb_care.report(kb)

    def plan_for(user, mode, key):
        try:
            if mode == "review":
                return _review(engine, user, key)
            return kb_care.preview(kb, key, mode)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, KeyError, TypeError):
            raise HTTPException(409, "条目读取异常，请刷新后核对原文") from None

    @app.get("/api/knowledge/care/preview/{mode}/{key}")
    def preview(mode: _Mode, key: str, request: Request):
        user = actor(request)
        with _KB_LOCK:
            plan = plan_for(user, mode, key)
            expires = int(time.time()) + config.DELETE_TOKEN_TTL
            return {**plan, "expires": expires, "signature": _sign(user, plan, expires)}

    @app.post("/api/knowledge/care/apply")
    def apply(req: Confirmation, request: Request):
        user = actor(request)
        if not req.confirmed:
            raise HTTPException(400, "请先查看差异并确认")
        mode = req.mode
        with _KB_LOCK, (memory._lock if mode == "review" else nullcontext()):
            if req.expires <= time.time():
                raise HTTPException(410, "预览已过期，请重新核对")
            plan = plan_for(user, mode, req.id)
            if not hmac.compare_digest(req.signature.encode(), _sign(user, plan, req.expires).encode()):
                raise HTTPException(409, "预览或来源已变化，请重新核对")
            try:
                if mode == "review":
                    result = _save_review(engine, user, plan)
                else:
                    actual = kb_care.revise(kb, plan)
                    result = {"id": req.id, "indexed": kb_care.reindex(engine.retrieval, actual)}
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            except Exception as exc:
                log.warning("知识处理未核实 mode=%s type=%s", mode, type(exc).__name__)
                audit(request, "knowledge." + mode, "knowledge", [req.id], result="failed")
                raise HTTPException(500, "未能核实处理结果，请刷新核对原文和历史版本") from None
            audit(request, "knowledge." + mode, "knowledge", [result["id"]],
                  before={"revision": plan.get("revision")}, after=result,
                  confirm={"confirmed_by": user}, extra={"memory_ids": plan.get("sources", [])})
            return result
