# -*- coding: utf-8 -*-
"""接入层：FastAPI 应用（Web控制台 + REST API）。

启动: python main.py  或  uvicorn main:app --host 127.0.0.1 --port 8000
"""
import base64
import hashlib
import hmac
import json
import queue
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from app import plugins

import config
from app.knowledge import _KB_LOCK, KnowledgeBase, classify, reset_category_store, category_names
from app.retrieval import RetrievalIndex, EmbeddingProvider, VectorStore
from app.rules import RuleEngine
from app.model_router import ModelRouter
from app.history import HistoryStore, ConversationBusy
from app.chat_engine import ChatEngine
from app.schedule import ScheduleStore
from app.finance import FinanceService
from app.logging_util import get_logger
from app.atomic_io import atomic_write_json
from app import actions
from app import audit
from app import bulk_delete
from app import governance, learning, learning_api
from app import chat_images
from app import merge_suggestions
from app.memory_store import memories as memory_store, MEMORY_TYPES, MEMORY_STATUS
from app import stt

log = get_logger()

app = FastAPI(title=config.APP_TITLE, version="0.2.0")


@app.exception_handler(ConversationBusy)
async def conversation_busy(request: Request, exc: ConversationBusy):
    return JSONResponse({"detail": str(exc)}, status_code=409)


# 响应压缩：单页 index.html 约 210KB，gzip 后约 40KB；SSE（text/event-stream）自动跳过。
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

app.add_middleware(
    GZipMiddleware,
    minimum_size=1024,
    compresslevel=6,
    exclude_content_types=(
        "application/gzip", "application/x-gzip", "application/zip",
        "application/vnd.android.package-archive", "application/octet-stream",
        "audio/*", "font/woff", "font/woff2", "image/*", "text/event-stream", "video/*",
    ),
)

# ---------- 组件初始化 ----------
kb = KnowledgeBase()
retrieval = RetrievalIndex(kb)
rules = RuleEngine(kb)
llm = ModelRouter()
history = HistoryStore()

sched = ScheduleStore()
finance = FinanceService()
engine = ChatEngine(kb, retrieval, rules, llm, history, sched, finance)
bulk_delete_mgr = bulk_delete.BulkDeleteManager(kb, retrieval)
governance_mgr = governance.GovernanceService(kb)


@app.on_event("startup")
def startup():
    stats = kb.scan()
    bulk_delete_mgr.reconcile()
    retrieval.sync()
    log.info("系统启动完成: 知识%s条, 向量%s条, 嵌入后端=%s, 向量后端=%s",
             stats["total"], retrieval.store.count(),
             EmbeddingProvider.backend, VectorStore.backend)


# ---------- 数据模型 ----------
class ChatRequest(BaseModel):
    message: str = ""
    domain: str = "personal"
    use_knowledge: bool = True
    use_rules: bool = True
    use_search: bool | None = None
    thinking: bool | None = None
    conversation_id: str | None = None
    images: list[str] = []     # 上传图片 data URL（最多 4 张，服务端落盘后只在历史里存 id）
    scope: Literal["chat", "schedule", "finance"] = "chat"
    scope_date: str = ""       # 日程页当前选中的日期 YYYY-MM-DD


class KnowledgeRequest(BaseModel):
    content: str
    category: str | None = None
    title: str | None = None
    tags: list[str] = []
    source: str | None = None
    source_type: str | None = None
    source_name: str | None = None
    type: str | None = None


class KnowledgeUpdate(BaseModel):
    importance: float | None = Field(default=None, ge=0, le=1)
    content: str | None = None
    category: str | None = None
    title: str | None = None
    tags: list[str] | None = None
    source_type: str | None = None
    source_name: str | None = None
    type: str | None = None


class ClassifyRequest(BaseModel):
    content: str


class CategoryCreate(BaseModel):
    name: str
    keywords: list[str] = []


class CategoryRename(BaseModel):
    new_name: str


class CategoryDelete(BaseModel):
    move_to: str | None = None


class RuleExecuteRequest(BaseModel):
    rule_id: str
    params: dict = {}
    function: str | None = None


class ModelConfigRequest(BaseModel):
    mode: str | None = None
    api: dict | None = None
    local: dict | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    thinking: bool | None = None
    reasoning_effort: str | None = None
    web_search: bool | None = None


class ConversationRequest(BaseModel):
    title: str | None = None


class ConversationRenameRequest(BaseModel):
    title: str


class RegenerateRequest(BaseModel):
    conversation_id: str
    thinking: bool | None = None
    use_search: bool | None = None


class ScheduleItem(BaseModel):
    date: str = ""
    title: str
    quadrant: str = "q2"
    start: str = ""
    end: str = ""
    note: str = ""


class ScheduleBatchAdd(BaseModel):
    date: str = ""
    items: list[dict] = []


class ScheduleUpdate(BaseModel):
    title: str | None = None
    quadrant: str | None = None
    date: str | None = None
    start: str | None = None
    end: str | None = None
    note: str | None = None
    done: bool | None = None


class ScheduleBatchDelete(BaseModel):
    ids: list[str]


class ScheduleReorder(BaseModel):
    date: str = ""
    items: list[dict] = []


class ScheduleNotesUpdate(BaseModel):
    date: str = ""
    memo: str | None = None
    capacity: str | None = None
    optimize: str | None = None
    review: str | None = None


class TaskTimerIn(BaseModel):
    action: Literal["start", "pause", "resume", "stop"]
    version: str


class TimeStartIn(BaseModel):
    title: str
    note: str = ""
    at: str = ""


class TimeStopIn(BaseModel):
    aborted: bool = False
    at: str = ""


class TimeAddIn(BaseModel):
    title: str
    start: str
    end: str
    note: str = ""


class TimeReviewIn(BaseModel):
    value: str | None = None
    delegate: str | None = None
    risk: str | None = None
    verdict: str | None = None


class PlanSave(BaseModel):
    kind: str = "month"
    key: str = ""
    theme: str | None = None
    goals: list[dict] | None = None


# ---------- 财务 ----------
class FinanceAccountIn(BaseModel):
    name: str
    kind: str = "credit_card"


class FinanceAccountUpdate(BaseModel):
    name: str | None = None
    kind: str | None = None


class FinanceDebtIn(BaseModel):
    account: str
    amount: float | None = None
    kind: str = "revolving"
    title: str = ""
    installment_count: int = 0
    installment_amount: float | None = None
    due_day: int | None = None
    start_date: str | None = None
    note: str = ""


class FinanceDebtUpdate(BaseModel):
    amount: float | None = None
    installment_count: int | None = None
    installment_amount: float | None = None
    due_day: int | None = None
    title: str | None = None
    note: str | None = None
    status: str | None = None


class FinanceRepayIn(BaseModel):
    period: int | None = None
    amount: float | None = None
    date: str | None = None


class FinanceAssetIn(BaseModel):
    name: str = "存款"
    amount: float


class FinanceTransactionIn(BaseModel):
    txn_type: str
    amount: float
    category: str = ""
    date: str | None = None
    note: str | None = None


class FinanceRecordAssetIn(BaseModel):
    name: str = "存款"
    amount: float = 0


class FinanceRecordIn(BaseModel):
    """全量盘点：一次提交当前完整资产与负债，系统按记录日存档并整体替换当前状态。"""
    date: str | None = None
    note: str = ""
    assets: list[FinanceRecordAssetIn] = []
    debts: list[FinanceDebtIn] = []


# ---------- 登录认证（固定账号，不可注册 / 不可修改，登录一次长期保持） ----------
class SessionStore:
    """持久化会话：sha256(token) -> {user, last_active}；写盘保存，服务重启后仍有效，
    仅当超过超时时间（默认 30 天，DA_SESSION_DAYS 可调）无操作才自动过期。

    磁盘上只保存 token 的 sha256 摘要，拿到会话文件也无法直接冒充登录；
    旧版本明文 token 键会在启动时自动迁移为摘要，已登录用户无需重新登录。
    """

    def __init__(self, timeout_seconds, file_path=None):
        self._file = file_path
        self._timeout = timeout_seconds
        self._sessions = {}
        self._load()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @classmethod
    def _is_hashed(cls, key: str) -> bool:
        return len(key) == 64 and all(c in "0123456789abcdef" for c in key)

    def _load(self):
        if not self._file:
            return
        try:
            if self._file.exists():
                raw = self._file.read_text(encoding="utf-8")
                data = json.loads(raw) if raw.strip() else {}
                if isinstance(data, dict):
                    migrated = {}
                    changed = False
                    for token, sess in data.items():
                        if self._is_hashed(token):
                            migrated[token] = sess
                        else:
                            migrated[self._key(token)] = sess
                            changed = True
                    self._sessions = migrated
                    if changed:
                        self._persist()
        except Exception as e:
            log.warning("会话文件读取失败，重建会话池: %s", e)
            self._sessions = {}

    def _persist(self):
        if not self._file:
            return
        try:
            atomic_write_json(self._file, self._sessions)
        except Exception as e:
            log.warning("会话文件写入失败: %s", e)

    def create(self, username, role="admin"):
        token = secrets.token_urlsafe(32)
        self._sessions[self._key(token)] = {"user": username, "role": role, "last_active": time.time()}
        self._prune()
        self._persist()
        return token

    def _prune(self):
        """清理已超时会话，避免会话文件随长期使用无限增长。"""
        now = time.time()
        stale = [t for t, s in self._sessions.items()
                 if now - s.get("last_active", 0) > self._timeout]
        for t in stale:
            self._sessions.pop(t, None)

    def invalidate_user(self, username, keep_token=""):
        """让指定账号的其他会话立即失效（删除账号 / 重置或修改密码时调用）。"""
        name = (username or "").strip()
        keep = self._key(keep_token) if keep_token else ""
        removed = False
        for t, s in list(self._sessions.items()):
            if t != keep and s.get("user") == name:
                self._sessions.pop(t, None)
                removed = True
        if removed:
            self._persist()
        return removed

    def invalidate_user_all(self, username):
        """注销该账号的全部会话（含当前会话），用于「退出所有设备」。"""
        return self.invalidate_user(username, keep_token="")

    def user(self, token):
        """校验并刷新会话；无效或超时返回 None。"""
        if not token:
            return None
        key = self._key(token)
        s = self._sessions.get(key)
        if not s:
            return None
        now = time.time()
        if now - s["last_active"] > self._timeout:
            self._sessions.pop(key, None)
            self._persist()
            return None
        s["last_active"] = now
        return s["user"]

    def role(self, token):
        """会话角色：admin（管理者）/ member（使用者）。旧会话无角色字段时按管理者处理。"""
        if not token:
            return None
        key = self._key(token)
        s = self._sessions.get(key)
        if not s:
            return None
        if time.time() - s["last_active"] > self._timeout:
            self._sessions.pop(key, None)
            self._persist()
            return None
        return s.get("role", "admin")

    def invalidate(self, token):
        if token and self._sessions.pop(self._key(token), None) is not None:
            self._persist()


sessions = SessionStore(config.SESSION_TIMEOUT_SECONDS, config.SESSION_STORE_FILE)
AUTH_PUBLIC_PATHS = {"/api/login", "/api/session"}
# 无需登录会话即可访问的 /api/* 前缀（知识库配图渲染）
AUTH_PUBLIC_PREFIXES = ("/api/knowledge/image/",)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """除登录 / 会话状态 / 显式公开的导出同步端点外的所有 /api/* 接口都必须携带有效登录会话。"""
    path = request.url.path
    public = path in AUTH_PUBLIC_PATHS or any(path.startswith(p) for p in AUTH_PUBLIC_PREFIXES)
    if path.startswith("/api/") and not public:
        token = request.headers.get("Authorization", "")
        if token.startswith("Bearer "):
            token = token[7:]
        user = sessions.user(token)
        if user is None:
            return JSONResponse({"error": "未登录或登录已过期"}, status_code=401)
        plugin = plugins.for_path(path)
        if plugin and not plugins.states()[plugin]:
            return JSONResponse({"detail": "功能已关闭，请在插件中心开启"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def mutation_audit_middleware(request: Request, call_next):
    """兜底审计：所有 /api/* 的写方法（POST/PUT/PATCH/DELETE）无论成功失败都留痕。

    第六轮的教训：719 条书籍笔记通过 bulk-delete 删除却没有任何审计记录。
    域名级审计（路由内调用 audit.record）提供语义化的前后摘要；本层只记录
    「方法 + 路径 + 状态码 + 请求体摘要 + 操作者」，保证不存在漏网写操作
    （包括参数校验失败、权限 403、异常 500 等未走到业务逻辑的情况）。
    请求体只存 sha256 与顶层键名，绝不明文落盘（登录密码等敏感字段不外泄）。
    """
    path = request.url.path
    if path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        # 请求级关联 ID：兜底审计与路由层语义审计共用，一个请求的两条记录可据此关联，
        # 不会被误认为发生了两次业务变更。
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = rid
        body_info = {"chars": 0}
        try:
            raw = await request.body()
            if raw:
                body_info = {"sha256": hashlib.sha256(raw).hexdigest()[:32], "chars": len(raw)}
                ctype = (request.headers.get("content-type") or "").lower()
                if len(raw) < 65536 and "multipart/form-data" not in ctype:
                    try:
                        parsed = json.loads(raw.decode("utf-8"))
                        if isinstance(parsed, dict):
                            body_info["keys"] = sorted(list(parsed.keys()))[:20]
                    except Exception:
                        pass
        except Exception:
            pass
        response = await call_next(request)
        try:
            token = _token_of(request)
            audit.record(
                "http.mutation",
                actor=sessions.user(token) or (request.headers.get("x-forwarded-for") or "anonymous"),
                target_type="http", target_ids=[path],
                before=body_info,
                result="ok" if response.status_code < 400 else "failed",
                error="" if response.status_code < 400 else f"HTTP {response.status_code}",
                source=audit.source_of(request),
                extra={"status": response.status_code},
                request_id=rid,
            )
        except Exception:
            log.exception("兜底审计写入失败: %s", path)
        return response
    return await call_next(request)


class LoginRequest(BaseModel):
    username: str
    password: str


# 登录失败限流：同一账号 + 来源 IP 在窗口内失败过多次后暂时拒绝，避免密码被暴力枚举
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_FAIL_WINDOW = 300      # 统计窗口（秒）
_LOGIN_FAIL_LIMIT = 5         # 窗口内允许的最大失败次数
_LOGIN_LOCK = threading.Lock()


def _login_key(request: Request, username: str) -> str:
    ip = (request.client.host if request.client else "") or ""
    return f"{(username or '').strip().lower()}|{ip}"


def _login_blocked(key: str) -> bool:
    now = time.time()
    with _LOGIN_LOCK:
        hits = [t for t in _LOGIN_FAILS.get(key, []) if now - t < _LOGIN_FAIL_WINDOW]
        _LOGIN_FAILS[key] = hits
        return len(hits) >= _LOGIN_FAIL_LIMIT


def _record_login_failure(key: str):
    with _LOGIN_LOCK:
        _LOGIN_FAILS.setdefault(key, []).append(time.time())


def _clear_login_failures(key: str):
    with _LOGIN_LOCK:
        _LOGIN_FAILS.pop(key, None)


def _token_of(request: Request) -> str:
    token = request.headers.get("Authorization", "")
    return token[7:] if token.startswith("Bearer ") else ""


def _authenticate(username: str, password: str):
    """本机管理者账号。"""
    if username == config.LOGIN_USER and hmac.compare_digest(password.encode(), config.LOGIN_PASSWORD.encode()):
        return "admin"
    return None


def _require_admin(request: Request):
    """管理者专属操作；使用者（member）一律 403。"""
    if sessions.role(_token_of(request)) != "admin":
        raise HTTPException(403, "仅管理者可执行该操作")


def _current_user(request: Request) -> str:
    """当前登录用户名（作为会话/历史的命名空间）；未登录返回空串。"""
    return sessions.user(_token_of(request)) or ""


def _audit(request: Request, action: str, target_type: str, target_ids=None,
           before=None, after=None, result: str = "ok", error: str = "",
           confirm: dict | None = None, snapshot_id: str = "", op_id: str = "",
           extra: dict | None = None, sensitive: bool = False) -> dict:
    """路由层语义审计：自动带上当前操作者与请求来源（兜底层见 mutation_audit_middleware）。"""
    return audit.record(action, actor=_current_user(request) or "anonymous",
                        target_type=target_type, target_ids=target_ids,
                        before=before, after=after, result=result, error=error,
                        confirm=confirm, snapshot_id=snapshot_id, op_id=op_id,
                        source=audit.source_of(request), extra=extra, sensitive=sensitive,
                        request_id=getattr(request.state, "request_id", ""))


@app.post("/api/login")
def login(req: LoginRequest, request: Request):
    key = _login_key(request, req.username)
    if _login_blocked(key):
        raise HTTPException(429, "登录失败次数过多，请 5 分钟后再试")
    username = req.username.strip()
    role = _authenticate(username, req.password)
    if not role:
        _record_login_failure(key)
        raise HTTPException(401, "账号或密码错误")
    _clear_login_failures(key)
    token = sessions.create(username, role)
    # 认证成功属于「事件审计」：不伪造业务 before/after，只记录谁在何时以何身份登录
    audit.record("auth.login", actor=username, target_type="user", target_ids=[username],
                 result="ok", source=audit.source_of(request), extra={"role": role},
                 request_id=getattr(request.state, "request_id", ""))
    return {"token": token, "plugins": plugins.states(), "user": username, "role": role, "domain": config.DOMAIN,
            "profile": {},
            "expires_in": config.SESSION_TIMEOUT_SECONDS}


@app.post("/api/logout")
def logout(request: Request):
    token = request.headers.get("Authorization", "")
    actor = sessions.user(token[7:] if token.startswith("Bearer ") else "") or "anonymous"
    if token.startswith("Bearer "):
        sessions.invalidate(token[7:])
    audit.record("auth.logout", actor=actor, target_type="user", target_ids=[actor],
                 result="ok", source=audit.source_of(request),
                 request_id=getattr(request.state, "request_id", ""))
    return {"ok": True}


@app.post("/api/logout-all")
def logout_all(request: Request):
    """退出该账号的全部设备（含当前会话），用于怀疑 token 泄露时一键失效。"""
    user = sessions.user(_token_of(request))
    if not user:
        raise HTTPException(401, "未登录")
    sessions.invalidate_user_all(user)
    audit.record("auth.logout_all", actor=user, target_type="user", target_ids=[user],
                 result="ok", source=audit.source_of(request),
                 request_id=getattr(request.state, "request_id", ""))
    return {"ok": True, "user": user}


@app.get("/api/session")
def session_status(request: Request):
    token = _token_of(request)
    user = sessions.user(token)
    return {"app_title": config.APP_TITLE, "plugins": plugins.states() if user else None, "authenticated": user is not None, "user": user,
            "role": sessions.role(token) if user else None, "domain": config.DOMAIN,
            "profile": {} if user else None}


class PluginChange(BaseModel):
    enabled: StrictBool


@app.get("/api/plugins")
def plugin_states(request: Request):
    _require_admin(request)
    if config.IS_ENTERPRISE:
        raise HTTPException(404, "仅个人版可管理插件")
    return plugins.states()


@app.put("/api/plugins/{key}")
def change_plugin(key: str, req: PluginChange, request: Request):
    _require_admin(request)
    if config.IS_ENTERPRISE or key not in plugins.ROUTES:
        raise HTTPException(404, "未找到该插件")
    if key == "sched" and not req.enabled and sched.time_active():
        raise HTTPException(409, "请先在日程的时间记录中结束计时")
    result = plugins.set_enabled(key, req.enabled)
    _audit(request, "plugin.change", "plugin", [key], after={"enabled": req.enabled})
    return result


# ---------- 对话 ----------
DEFAULT_IMAGE_PROMPT = "请详细描述并分析这张图片的内容。"
# 单个对话允许的用户消息上限：达到后不再追加，自动新建对话；旧对话仅可查看
CHAT_MAX_USER_TURNS = int(getattr(config, "CHAT_MAX_USER_TURNS", 50) or 50)


def _conversation_user_turns(user: str, cid: str) -> int:
    """统计某个对话里的用户消息条数（即问答轮次）。"""
    return sum(1 for m in history.get(user, cid, 100000) if m.get("role") == "user")


def _check_chat_scope(user: str, cid: str | None, scope: str = "chat"):
    """校验场景与会话归属。客户端可为全新会话预先分配 ID。"""
    if scope == "finance" and not plugins.states()["finance"]:
        raise HTTPException(403, "财务已关闭")
    if scope == "schedule" and not plugins.states()["sched"]:
        raise HTTPException(403, "日程已关闭")
    if cid and (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cid) or cid == "sessions"
                or history.conversation_scope(user, cid) not in (None, scope)):
        raise HTTPException(404, "会话不存在")


def _resolve_chat_conversation(user: str, cid: str | None,
                               scope: str = "chat") -> tuple[str, str | None]:
    """满 50 条用户消息的旧对话不再追加消息，自动新建对话继续。

    主对话、日程助手、财务助手分别在自己的工作区内续聊。
    返回（本轮实际使用的对话 id, 被接替的旧对话 id 或 None）。
    """
    cid = history.ensure_conversation(user, cid, scope=scope)
    if _conversation_user_turns(user, cid) >= CHAT_MAX_USER_TURNS:
        old = cid
        cid = history.ensure_conversation(user, scope=scope)
        return cid, old
    return cid, None


def _prepend_notice(notice: dict, gen):
    """在流式事件前插入一条会话切换提示。"""
    yield notice
    yield from gen


def _prepare_chat_input(req: ChatRequest, user: str) -> tuple[str, list[str]]:
    """校验并落盘本轮上传图片，返回（发给模型的文本, 图片 id 列表）。

    只有图片、没有文字时自动补一句默认提问，保证检索与标题逻辑正常运行。
    """
    _check_chat_scope(user, req.conversation_id, req.scope)
    message = (req.message or "").strip()
    if len(req.images) > chat_images.MAX_IMAGES_PER_MESSAGE:
        raise HTTPException(400, f"单次最多上传 {chat_images.MAX_IMAGES_PER_MESSAGE} 张图片")
    images = chat_images.save_data_urls(user, req.images)
    if req.images and not images:
        raise HTTPException(400, "图片格式不支持或图片过大（仅支持 jpg/png/webp/gif）")
    if not message and not images:
        raise HTTPException(400, "message 不能为空")
    if not message:
        message = DEFAULT_IMAGE_PROMPT
    return message, images


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request):
    user = _current_user(request)
    message, images = _prepare_chat_input(req, user)
    cid, replaced = _resolve_chat_conversation(user, req.conversation_id, req.scope)
    role = sessions.role(_token_of(request))
    d = engine.chat(user, message, req.domain, req.use_knowledge, req.use_rules,
                    req.use_search, cid, thinking=req.thinking, role=role,
                    images=images, scope=req.scope, scope_date=req.scope_date)
    d["conversation_id"] = cid
    if replaced:
        d["new_conversation"] = True
        d["previous_conversation_id"] = replaced
    return d


def _sse(gen):
    """将引擎事件生成器包装为 SSE 流（带心跳）。

    引擎在等待模型首字、加载嵌入模型或联网检索时可能长时间没有任何输出，
    中间网关/代理会把长时间静默的流判为超时并返回 502。这里用后台线程驱动
    生成器，静默超过 10 秒就下发 SSE 注释行心跳，保证连接上始终有数据流动。
    """
    q = queue.Queue()

    def _pump():
        try:
            for chunk in gen:
                q.put(("data", chunk))
        except ConversationBusy as e:
            q.put(("data", {"error": str(e)}))
        except Exception:
            log.exception("流式对话异常")
            q.put(("data", {"error": "对话未完成，请核对历史记录后重试。"}))
        finally:
            q.put(("end", None))

    threading.Thread(target=_pump, daemon=True, name="sse-pump").start()
    while True:
        try:
            kind, payload = q.get(timeout=10)
        except queue.Empty:
            yield ": keep-alive\n\n"
            continue
        if kind == "end":
            break
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    """流式对话（SSE）：逐块输出思考过程 / 工具状态 / 回答内容（支持图片）。"""
    user = _current_user(request)
    message, images = _prepare_chat_input(req, user)
    cid, replaced = _resolve_chat_conversation(user, req.conversation_id, req.scope)
    role = sessions.role(_token_of(request))
    gen = engine.stream_chat(user, message, req.domain, req.use_knowledge, req.use_rules,
                             req.use_search, cid, req.thinking, role,
                             images=images, scope=req.scope, scope_date=req.scope_date)
    if replaced:
        gen = _prepend_notice({"conversation_new": cid, "previous_conversation_id": replaced,
                               "max_user_turns": CHAT_MAX_USER_TURNS}, gen)
    return StreamingResponse(_sse(gen), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/chat/regenerate/stream")
def regenerate_stream(req: RegenerateRequest, request: Request):
    """流式重新生成（SSE）。"""
    user = _current_user(request)
    _check_chat_scope(user, req.conversation_id)
    if req.conversation_id and _conversation_user_turns(
            user, history.ensure_conversation(user, req.conversation_id)) >= CHAT_MAX_USER_TURNS:
        raise HTTPException(409, f"该对话已达 {CHAT_MAX_USER_TURNS} 条上限，仅可查看")
    role = sessions.role(_token_of(request))
    gen = engine.stream_regenerate(user, req.conversation_id, req.thinking, req.use_search, role=role)
    return StreamingResponse(_sse(gen), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/chat/regenerate")
def regenerate(req: RegenerateRequest, request: Request):
    """重新生成成功后才替换最后一条 AI 回复。"""
    user = _current_user(request)
    _check_chat_scope(user, req.conversation_id)
    cid = history.ensure_conversation(user, req.conversation_id)
    if _conversation_user_turns(user, cid) >= CHAT_MAX_USER_TURNS:
        raise HTTPException(409, f"该对话已达 {CHAT_MAX_USER_TURNS} 条上限，仅可查看")
    msgs = history.get(user, cid, 2)
    if not msgs or msgs[-1]["role"] != "assistant":
        raise HTTPException(400, "没有可重新生成的回复")
    if len(msgs) != 2 or msgs[0]["role"] != "user":
        raise HTTPException(400, "历史中缺少用户消息")
    d = engine.chat(user, msgs[0]["content"], conversation_id=cid, append_user=False,
                    thinking=req.thinking, use_search=req.use_search,
                    role=sessions.role(_token_of(request)), images=msgs[0].get("images"))
    return d


# ---------- AI 写操作确认（权限门控） ----------
@app.get("/api/ai/actions")
def list_ai_actions(request: Request, scope: Literal["chat", "finance", "schedule"] | None = None,
                    conversation_id: str | None = None):
    """当前账号所有待确认的 AI 写操作。"""
    user = _current_user(request)
    return {"items": actions.pending_payload([
        a for a in actions.list_pending(user) if engine.tool_enabled(a.get("tool"))
        and (conversation_id is None or a.get("cid") == conversation_id)
        and (scope is None or (history.conversation_scope(user, a.get("cid")) or "chat") == scope)
    ])}


@app.post("/api/ai/actions/{aid}/confirm")
def confirm_ai_action(aid: str, request: Request):
    """确认并执行一条待确认动作：按动作 id 精确执行，参数指纹一致才放行。"""
    user = _current_user(request)
    rec = actions.get(aid)
    if not rec or rec.get("user") != user:
        raise HTTPException(404, "待确认操作不存在")
    if rec.get("status") != "pending":
        return {"ok": False, "status": rec.get("status"),
                "message": {"executed": "该操作已执行，无需重复确认",
                            "failed": "该操作此前执行失败",
                            "cancelled": "该操作已取消",
                            "expired": "该操作已超时失效"}.get(rec.get("status"), "该操作不可确认")}
    if rec.get("tool") in ("delete_knowledge", "delete_category"):
        raise HTTPException(428, "请在知识库预览范围并确认删除")
    if not engine.tool_enabled(rec.get("tool")):
        raise HTTPException(403, "请先在插件中心开启对应功能")
    if rec.get("resource") == "schedule":
        _require_admin(request)
        from app import schedule_intent
        if rec["tool"].startswith("add_schedule") and schedule_intent.correction(rec.get("source_message","")):
            actions.cancel(aid, user)
            return {"ok": False, "status":"cancelled", "message":"此旧卡没有可靠的目标日期，已失效。"}
    if not actions.mark_running(aid):
        raise HTTPException(409, "该操作正在执行或已被处理")

    engine._active_role = sessions.role(_token_of(request))
    tc = [{"id": f"confirm_{aid}", "type": "function",
           "function": {"name": rec.get("tool"),
                        "arguments": json.dumps(rec.get("args") or {}, ensure_ascii=False)}}]
    approved = dict(rec)
    record_ids = []
    verified = False if rec.get("tool") in ("save_knowledge", "update_knowledge", "add_schedule", "add_schedule_batch", "add_time_block",
                                            "change_schedules", "delete_schedules") else None
    tool_out, statuses = "", []
    try:
        for ev in engine._dispatch_tools(tc, created_by=user, approved=approved,
                                         user=user, cid=rec.get("cid") or "",
                                         user_message=rec.get("source_message") or ""):
            if "tool_msg" in ev:
                tool_out = ev["tool_msg"].get("content") or ""
                if verified is not None:
                    verified = ev.get("verified") is True
                    record_ids = ev.get("record_ids") or []
            elif ev.get("status"):
                statuses.append(ev["status"])
    except Exception as e:
        log.exception("确认操作执行异常：%s", aid)
        actions.reopen(aid)
        return JSONResponse({"ok": False, "status": "error",
                             "message": f"执行异常：{e}"}, status_code=500)
    fin = actions.finish(aid, tool_out, verified=verified, record_ids=record_ids) or {}
    ok = fin.get("status") == "executed"
    _audit(request, "ai_action.confirm", "ai_action", [aid],
           after={"tool": rec.get("tool"), "status": fin.get("status")},
           confirm={"confirmed_by": user, "action_id": aid})
    return {"ok": ok, "status": fin.get("status"), "result": tool_out,
            "statuses": statuses, "action": actions.pending_payload([fin])[:1]}


@app.post("/api/ai/actions/{aid}/cancel")
def cancel_ai_action(aid: str, request: Request):
    """取消一条待确认动作，不产生任何数据变更。"""
    user = _current_user(request)
    rec = actions.cancel(aid, user)
    if not rec:
        raise HTTPException(404, "待确认操作不存在")
    _audit(request, "ai_action.cancel", "ai_action", [aid], after={"status": rec.get("status")})
    return {"ok": True, "status": rec.get("status")}


@app.get("/api/admin/merge_eval")
def admin_merge_eval(request: Request, sample: int = 120):
    """知识合并阈值在线评估（管理者）：用服务进程内已加载的嵌入模型跑正负样本。"""
    _require_admin(request)
    from app import kb_merge
    sample = max(20, min(int(sample), 300))
    return kb_merge.evaluate(engine.kb, sample=sample)


# ---------- 会话管理 ----------
@app.get("/api/conversations")
def list_conversations(request: Request):
    return {"items": history.list_conversations(_current_user(request))}


@app.post("/api/conversations")
def create_conversation(request: Request, req: ConversationRequest = None):
    title = (req.title if req else None) or "新对话"
    cid = history.ensure_conversation(_current_user(request), title=title)
    _audit(request, "history.conversation_create", "history", [cid], after={"title": title})
    return {"id": cid, "title": title}


@app.put("/api/conversations/{cid}")
def rename_conversation(cid: str, req: ConversationRenameRequest, request: Request):
    _check_chat_scope(_current_user(request), cid)
    if not history.rename(_current_user(request), cid, req.title):
        raise HTTPException(404, "会话不存在")
    _audit(request, "history.conversation_rename", "history", [cid],
           after={"title": req.title})
    return {"ok": True}


@app.put("/api/conversations/{cid}/pin")
def toggle_pin(cid: str, request: Request):
    _check_chat_scope(_current_user(request), cid)
    pinned = history.toggle_pin(_current_user(request), cid)
    if pinned is None:
        raise HTTPException(404, "会话不存在")
    _audit(request, "history.conversation_pin", "history", [cid], after={"pinned": pinned})
    return {"ok": True, "pinned": pinned}


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: str, request: Request):
    user = _current_user(request)
    _check_chat_scope(user, cid)
    with history.turn(user, cid):
        if not history.delete(user, cid):
            raise HTTPException(404, "会话不存在")
    _audit(request, "history.conversation_delete", "history", [cid])
    return {"ok": True}


@app.get("/api/history")
def get_history(request: Request, conversation_id: str = None, limit: int = 200):
    user = _current_user(request)
    _check_chat_scope(user, conversation_id)
    cid = history.latest_conversation(user) if not conversation_id else history.ensure_conversation(user, conversation_id)
    turns = _conversation_user_turns(user, cid)
    return {"conversation_id": cid, "messages": history.get(user, cid, limit),
            "user_turns": turns, "max_user_turns": CHAT_MAX_USER_TURNS,
            "read_only": turns >= CHAT_MAX_USER_TURNS}


@app.get("/api/chat/images/{image_id}")
def get_chat_image(image_id: str, request: Request):
    """对话上传图片预览（仅当前登录用户自己的图片）。"""
    fpath = chat_images.path_for(_current_user(request), image_id)
    if not fpath:
        raise HTTPException(404, "图片不存在")
    return FileResponse(str(fpath), media_type=chat_images.media_type(fpath))


@app.delete("/api/history/{conversation_id}")
def clear_history(conversation_id: str, request: Request):
    user = _current_user(request)
    _check_chat_scope(user, conversation_id)
    with history.turn(user, conversation_id):
        history.clear(user, conversation_id)
    _audit(request, "history.clear", "history", [conversation_id])
    return {"ok": True}


# ---------- 每日日程（按天 + 四象限 + 复盘笔记） ----------
@app.get("/api/schedule")
def list_schedule(date: str = ""):
    """查看某天日程与复盘笔记；date 省略为今天。"""
    try:
        return sched.day(date)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/schedule/timers")
def schedule_timers(date: str):
    try:
        return {"date": date, "timers": sched.task_timers(date)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/schedule/items/{sid}/timer")
def change_task_timer(sid: str, req: TaskTimerIn, request: Request):
    _require_admin(request)
    try:
        result = sched.task_timer(sid, req.action, req.version)
    except KeyError:
        raise HTTPException(404, "日程不存在")
    except ValueError as e:
        raise HTTPException(409, str(e))
    except (OSError, RuntimeError):
        raise HTTPException(503, "计时保存结果未核实，请刷新查看。")
    timer = result["timers"][sid]
    _audit(request, "schedule.timer_" + req.action, "schedule", [sid],
           after={"state":timer["state"], "elapsed_ms":timer["elapsed_ms"], "paused":result["paused"]})
    return result


@app.get("/api/schedule/month")
def schedule_month(year: int = 0, month: int = 0):
    """某月每天的安排数量与完成数，供日历打点。"""
    now = datetime.now()
    y, m = (year or now.year), (month or now.month)
    if not (1 <= m <= 12):
        raise HTTPException(400, "month 应为 1~12")
    return {"year": y, "month": m, "days": sched.month(y, m)}


@app.get("/api/schedule/range")
def schedule_range(days: int = 7, end: str = ""):
    """最近 N 天（含当天）的全部日程与笔记，供 AI 做长周期分析。"""
    days = max(1, min(int(days or 7), 90))
    try:
        end_d = datetime.strptime(end, "%Y-%m-%d").date() if end else datetime.now().date()
    except ValueError:
        raise HTTPException(400, "end 格式应为 YYYY-MM-DD")
    out = []
    for i in range(days - 1, -1, -1):
        day = (end_d - timedelta(days=i)).strftime("%Y-%m-%d")
        d = sched.day(day)
        out.append({"date": day, "items": d["items"], "notes": d["notes"],
                    "total": len(d["items"]),
                    "done": sum(1 for x in d["items"] if x.get("done"))})
    return {"days": days, "items": out}


class TimeBlock(BaseModel):
    date: str
    title: str
    start: str
    end: str = ""
    end_date: str = ""
    id: str = ""
    version: str = ""


@app.post("/api/schedule/blocks")
def save_time_block(req: TimeBlock, request: Request):
    _require_admin(request)
    try:
        block = sched.change_block(day=req.date, title=req.title, start=req.start, end=req.end,
                                   end_date=req.end_date, bid=req.id, version=req.version)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not block:
        raise HTTPException(409, "时间线已有相同安排")
    _audit(request, "schedule.block.update" if req.id else "schedule.block.create",
           "schedule", [block["id"]], after={"date":block["date"]})
    return {"saved":block}


@app.delete("/api/schedule/blocks/{bid}")
def remove_time_block(bid: str, version: str, request: Request):
    _require_admin(request)
    if not sched.remove_block(bid, version):
        raise HTTPException(409, "时间安排已变化，请刷新后再试")
    _audit(request, "schedule.block.delete", "schedule", [bid])
    return {"ok":True}


@app.post("/api/schedule")
def add_schedule(req: ScheduleItem, request: Request):
    title = (req.title or "").strip()
    if not title:
        raise HTTPException(400, "title 不能为空")
    try:
        item = sched.add(title, req.quadrant, req.date, req.start, req.end, req.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.create", "schedule", [(item or {}).get("id")],
           after={"title": title, "date": (item or {}).get("date"),
                  "quadrant": req.quadrant})
    return {"saved": item}


@app.post("/api/schedule/batch")
def add_schedule_batch(req: ScheduleBatchAdd, request: Request):
    if not req.items:
        raise HTTPException(400, "items 不能为空")
    try:
        saved = sched.add_many(req.items, req.date)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.batch_create", "schedule",
           [x.get("id") for x in (saved or []) if isinstance(x, dict)],
           after={"count": len(saved or []), "date": req.date})
    return {"saved": saved}


@app.put("/api/schedule/reorder")
def reorder_schedule(req: ScheduleReorder, request: Request):
    """按前端拖拽结果重排当天事项，并同步象限变更。"""
    try:
        res = sched.reorder(req.items, req.date)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.reorder", "schedule",
           [x.get("id") for x in req.items if isinstance(x, dict)],
           after={"date": req.date})
    return res


@app.put("/api/schedule/plan")
def save_schedule_plan(req: PlanSave, request: Request):
    try:
        res = sched.save_plan(req.kind, req.key or None, req.theme, req.goals)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.plan_save", "schedule", [f"{req.kind}:{req.key or ''}"],
           after={"kind": req.kind})
    return res


@app.put("/api/schedule/{sid}")
def update_schedule(sid: str, req: ScheduleUpdate, request: Request):
    before = sched.get(sid)
    try:
        item = sched.update(
            sid,
            title=req.title,
            quadrant=req.quadrant,
            day=req.date,
            start=req.start,
            end=req.end,
            note=req.note,
            done=req.done,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not item:
        _audit(request, "schedule.update", "schedule", [sid], result="failed", error="日程不存在")
        raise HTTPException(404, "日程不存在")
    _audit(request, "schedule.update", "schedule", [sid],
           before={"title": (before or {}).get("title"), "done": (before or {}).get("done")},
           after={"title": item.get("title"), "done": item.get("done")})
    return {"saved": item, "date": sched.date_of(sid)}


@app.delete("/api/schedule/{sid}")
def delete_schedule(sid: str, request: Request):
    before = sched.get(sid)
    if not sched.delete(sid):
        _audit(request, "schedule.delete", "schedule", [sid], result="failed", error="日程不存在")
        raise HTTPException(404, "日程不存在")
    _audit(request, "schedule.delete", "schedule", [sid],
           before={"title": (before or {}).get("title"), "date": (before or {}).get("date")})
    return {"ok": True}


@app.post("/api/schedule/toggle/{sid}")
def toggle_schedule_done(sid: str, request: Request):
    item = sched.get(sid)
    if not item:
        raise HTTPException(404, "日程不存在")
    new_done = not item.get("done", False)
    sched.update(sid, done=new_done)
    _audit(request, "schedule.toggle", "schedule", [sid],
           before={"done": item.get("done", False)}, after={"done": new_done})
    return {"ok": True, "done": new_done}


@app.post("/api/schedule/batch-delete")
def batch_delete_schedule(req: ScheduleBatchDelete, request: Request):
    if not req.ids:
        raise HTTPException(400, "ids 不能为空")
    before = [{"id": i, "title": (sched.get(i) or {}).get("title")} for i in req.ids]
    n = sched.batch_delete(req.ids)
    _audit(request, "schedule.batch_delete", "schedule", list(req.ids),
           before={"items": before}, after={"deleted": n},
           extra={"requested": len(req.ids), "deleted": n})
    return {"ok": True, "deleted": n}


@app.put("/api/schedule-notes")
def update_schedule_notes(req: ScheduleNotesUpdate, request: Request):
    """保存某天的四栏复盘笔记。"""
    notes = {k: getattr(req, k) for k in ("memo", "capacity", "optimize", "review")}
    try:
        saved = sched.save_notes(notes, req.date)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.notes_save", "schedule", [f"notes:{req.date or sched.today()}"],
           after={"keys": [k for k, v in notes.items() if v]})
    return {"date": req.date or sched.today(), "notes": saved}


# ---------- 实际耗时记录（独立于日程象限） ----------
@app.get("/api/schedule/timelogs")
def list_time_logs(date: str = ""):
    try:
        return sched.timelog_day(date)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/schedule/timelogs/active")
def active_time_log():
    """当前进行中的计时（用于前端秒级刷新）。"""
    a = sched.time_active()
    if not a:
        return {"active": None}
    try:
        a["elapsed"] = max(0, int((datetime.now() - datetime.fromisoformat(
            str(a.get("start")))).total_seconds()))
    except Exception:
        a["elapsed"] = 0
    return {"active": a}


@app.post("/api/schedule/timelogs/start")
def start_time_log(req: TimeStartIn, request: Request):
    try:
        item = sched.time_start(req.title, req.note, req.at or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.timelog_start", "schedule", [(item or {}).get("id")],
           after={"title": req.title})
    return {"saved": item}


@app.post("/api/schedule/timelogs/stop")
def stop_time_log(req: TimeStopIn, request: Request):
    try:
        item = sched.time_stop(at=req.at or None, aborted=req.aborted)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not item:
        raise HTTPException(404, "当前没有进行中的时间记录")
    _audit(request, "schedule.timelog_stop", "schedule", [(item or {}).get("id")],
           after={"title": (item or {}).get("title"), "aborted": req.aborted})
    return {"saved": item}


@app.post("/api/schedule/timelogs")
def add_time_log(req: TimeAddIn, request: Request):
    """补录一段已发生的耗时。"""
    try:
        item = sched.time_add(req.title, req.start, req.end, req.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "schedule.timelog_add", "schedule", [(item or {}).get("id")],
           after={"title": req.title, "start": req.start, "end": req.end})
    return {"saved": item}


@app.put("/api/schedule/timelogs/{tid}/review")
def review_time_log(tid: str, req: TimeReviewIn, request: Request):
    """为一条时间记录写价值复盘批注（价值/可否交办/不做的后果/评级）。"""
    item = sched.time_review(tid, req.value, req.delegate, req.risk, req.verdict)
    if not item:
        raise HTTPException(404, "时间记录不存在")
    _audit(request, "schedule.timelog_review", "schedule", [tid],
           after={"verdict": req.verdict})
    return {"saved": item}


@app.get("/api/schedule/timereview/report")
def time_review_report(days: int = 7, end_date: str = ""):
    """最近 N 天的价值复盘汇总（可撇出去的时间占比与事项）。"""
    try:
        return sched.time_review_report(days, end_date or None)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/schedule/timelogs/{tid}")
def delete_time_log(tid: str, request: Request):
    if not sched.time_delete(tid):
        raise HTTPException(404, "时间记录不存在")
    _audit(request, "schedule.timelog_delete", "schedule", [tid])
    return {"ok": True}


# ---------- 月度 / 周规划 ----------
@app.get("/api/schedule/plan")
def get_schedule_plan(kind: str = "month", key: str = ""):
    try:
        return sched.plan(kind, key or None)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/schedule/chat/history")
def schedule_chat_history(request: Request, conversation_id: str = ""):
    """日程页 AI 的会话历史（仅 schedule 作用域，与主对话隔离）。"""
    user = _current_user(request)
    if not conversation_id:
        return {"conversation_id": "", "messages": []}
    if history.conversation_scope(user, conversation_id) != "schedule":
        raise HTTPException(404, "会话不存在")
    pending = [a for a in actions.list_pending(user)
               if a.get("cid") == conversation_id and engine.tool_enabled(a.get("tool"))]
    return {"conversation_id": conversation_id,
            "messages": history.get(user, conversation_id, 200),
            "pending_actions": actions.pending_payload(pending)}


# ---------- 财务数据库 ----------
@app.get("/api/finance/chat/history")
def finance_chat_history(request: Request, conversation_id: str = ""):
    """财务对话仅在财务助手可见，刷新后仍可操作本会话的待确认卡片。"""
    user = _current_user(request)
    if not conversation_id:
        return {"conversation_id": "", "messages": [], "pending_actions": []}
    if history.conversation_scope(user, conversation_id) != "finance":
        raise HTTPException(404, "会话不存在")
    pending = [a for a in actions.list_pending(user)
               if a.get("cid") == conversation_id and a.get("resource") == "finance"]
    return {"conversation_id": conversation_id,
            "messages": history.get(user, conversation_id, 200),
            "pending_actions": actions.pending_payload(pending)}


def _opt(value: str | None) -> str | None:
    """空字符串归一为 None，避免把 '' 当成有效过滤条件。"""
    s = (value or "").strip()
    return s or None


@app.get("/api/finance/summary")
def finance_summary():
    return finance.summary()


@app.get("/api/finance/projection")
def finance_projection(months: int = 6):
    return {"months": months, "items": finance.projection(months)}


@app.get("/api/finance/accounts")
def finance_list_accounts():
    return {"items": finance.list_accounts()}


@app.post("/api/finance/accounts")
def finance_add_account(req: FinanceAccountIn, request: Request):
    try:
        acc = finance.add_account(req.name, req.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "finance.account_create", "finance", [(acc or {}).get("id")],
           after=audit.summary_finance(acc))
    return {"saved": acc}


@app.put("/api/finance/accounts/{aid}")
def finance_update_account(aid: str, req: FinanceAccountUpdate, request: Request):
    try:
        acc = finance.update_account(aid, _opt(req.name), req.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not acc:
        _audit(request, "finance.account_update", "finance", [aid], result="failed", error="账户不存在")
        raise HTTPException(404, "账户不存在")
    _audit(request, "finance.account_update", "finance", [aid], after=audit.summary_finance(acc))
    return {"saved": acc}


@app.delete("/api/finance/accounts/{aid}")
def finance_delete_account(aid: str, request: Request):
    if not finance.delete_account(aid):
        _audit(request, "finance.account_delete", "finance", [aid], result="failed", error="账户不存在")
        raise HTTPException(404, "账户不存在")
    _audit(request, "finance.account_delete", "finance", [aid])
    return {"ok": True}


@app.get("/api/finance/debts")
def finance_list_debts(status: str | None = None):
    return {"items": finance.list_debts(_opt(status))}


@app.post("/api/finance/debts")
def finance_add_debt(req: FinanceDebtIn, request: Request):
    if req.amount is None:
        raise HTTPException(400, "amount 不能为空")
    try:
        d = finance.add_debt(req.account, req.amount, req.kind, req.title,
                             req.installment_count, req.installment_amount,
                             req.due_day, req.start_date, req.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "finance.debt_create", "finance", [(d or {}).get("id")],
           after=audit.summary_finance(d), sensitive=True)
    return {"saved": d}


@app.get("/api/finance/debts/{did}")
def finance_get_debt(did: str):
    d = finance.get_debt(did)
    if not d:
        raise HTTPException(404, "负债不存在")
    return d


@app.put("/api/finance/debts/{did}")
def finance_update_debt(did: str, req: FinanceDebtUpdate, request: Request):
    before = finance.get_debt(did)
    try:
        d = finance.update_debt(did, req.amount, req.installment_count,
                                req.installment_amount, req.due_day,
                                req.title, req.note, req.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not d:
        _audit(request, "finance.debt_update", "finance", [did], result="failed", error="负债不存在")
        raise HTTPException(404, "负债不存在")
    _audit(request, "finance.debt_update", "finance", [did],
           before=audit.summary_finance(before), after=audit.summary_finance(d), sensitive=True)
    return {"saved": d}


@app.delete("/api/finance/debts/{did}")
def finance_delete_debt(did: str, request: Request):
    before = finance.get_debt(did)
    if not finance.delete_debt(did):
        _audit(request, "finance.debt_delete", "finance", [did], result="failed", error="负债不存在")
        raise HTTPException(404, "负债不存在")
    _audit(request, "finance.debt_delete", "finance", [did],
           before=audit.summary_finance(before), sensitive=True)
    return {"ok": True}


@app.post("/api/finance/debts/{did}/repay")
def finance_repay(did: str, req: FinanceRepayIn, request: Request):
    r = finance.repay(did, req.period, req.amount, req.date)
    if not r.get("ok"):
        _audit(request, "finance.repay", "finance", [did], result="failed",
               error=r.get("error", "还款失败"), sensitive=True)
        raise HTTPException(400, r.get("error", "还款失败"))
    _audit(request, "finance.repay", "finance", [did],
           after={"period": req.period, "amount": req.amount, "date": req.date},
           sensitive=True)
    return r


@app.post("/api/finance/debts/{did}/close")
def finance_close_debt(did: str, request: Request):
    before = finance.get_debt(did)
    r = finance.close_debt(did)
    if not r.get("ok"):
        _audit(request, "finance.debt_close", "finance", [did], result="failed",
               error=r.get("error", "负债不存在"), sensitive=True)
        raise HTTPException(404, r.get("error", "负债不存在"))
    _audit(request, "finance.debt_close", "finance", [did],
           before=audit.summary_finance(before), after={"status": "closed"}, sensitive=True)
    return r


@app.get("/api/finance/payments")
def finance_payments(debt_id: str | None = None):
    if debt_id:
        d = finance.get_debt(debt_id)
        if not d:
            raise HTTPException(404, "负债不存在")
        return {"items": d["payments"]}
    items = []
    for d in finance.list_debts(status="active"):
        for p in d["payments"]:
            if not p["paid"] and p.get("due_date"):
                items.append({"debt_id": d["id"], "account": d["account_name"],
                              "title": d.get("title") or "", "period": p["period"],
                              "due_date": p["due_date"], "amount": p["amount"]})
    items.sort(key=lambda x: x["due_date"])
    return {"items": items}


@app.get("/api/finance/assets")
def finance_list_assets():
    return {"items": finance.list_assets()}


@app.post("/api/finance/assets")
def finance_add_asset(req: FinanceAssetIn, request: Request):
    try:
        a = finance.add_asset(req.name, req.amount)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "finance.asset_create", "finance", [(a or {}).get("id")],
           after=audit.summary_finance(a), sensitive=True)
    return {"saved": a}


@app.delete("/api/finance/assets/{aid}")
def finance_delete_asset(aid: str, request: Request):
    if not finance.delete_asset(aid):
        _audit(request, "finance.asset_delete", "finance", [aid], result="failed", error="资产不存在")
        raise HTTPException(404, "资产不存在")
    _audit(request, "finance.asset_delete", "finance", [aid], sensitive=True)
    return {"ok": True}


@app.get("/api/finance/transactions")
def finance_list_transactions(limit: int = 50):
    return {"items": finance.list_transactions(limit)}


@app.post("/api/finance/transactions")
def finance_add_transaction(req: FinanceTransactionIn, request: Request):
    try:
        t = finance.add_transaction(req.txn_type, req.amount, req.category,
                                    req.date, req.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "finance.transaction_create", "finance", [(t or {}).get("id")],
           after=audit.summary_finance(t), sensitive=True)
    return {"saved": t}


@app.get("/api/finance/snapshots")
def finance_list_snapshots(limit: int = 30):
    return {"items": finance.list_snapshots(limit)}


@app.post("/api/finance/snapshots")
def finance_make_snapshot(request: Request, date: str | None = None):
    saved = finance.snapshot(date)
    _audit(request, "finance.snapshot", "finance", [str(date or "today")],
           after=audit.summary_finance(saved if isinstance(saved, dict) else None), sensitive=True)
    return {"saved": saved}


@app.get("/api/finance/records")
def finance_list_records(limit: int = 30):
    return finance.records(limit)


@app.post("/api/finance/records")
def finance_apply_record(req: FinanceRecordIn, request: Request):
    try:
        res = finance.apply_record(
            assets=[a.model_dump() for a in req.assets],
            debts=[d.model_dump() for d in req.debts],
            record_date=req.date, note=req.note,
        )
    except ValueError as e:
        _audit(request, "finance.record_apply", "finance", [], result="failed",
               error=str(e)[:200], sensitive=True)
        raise HTTPException(400, str(e))
    _audit(request, "finance.record_apply", "finance", [str(req.date or "today")],
           after={"assets": len(req.assets), "debts": len(req.debts)}, sensitive=True)
    return res


# ---------- 知识库 ----------
@app.get("/api/knowledge")
def list_knowledge(category: str = None, q: str = None):
    # 摘要列表；正文按需通过 GET /api/knowledge/{kid} 获取
    return {"items": kb.list(category, q)}


@app.get("/api/knowledge/search")
def search_knowledge(q: str, k: int = None):
    if not q.strip():
        raise HTTPException(400, "q 不能为空")
    return {"items": retrieval.search(q, k)}


@app.get("/api/knowledge/overview")
def knowledge_overview():
    """来源树概览 + 类型分布，供知识库页面左侧树与统计面板使用。"""
    return {
        "overview": kb.source_overview(),
        "type_stats": kb.type_stats(),
        "categories": kb.categories(),
        "merge_suggestions": merge_suggestions.get_store().pending_count(),
    }


# ---------- 知识合并建议（不确定时的用户确认机制） ----------
@app.get("/api/knowledge/merge-suggestions")
def list_merge_suggestions(status: str = "pending", limit: int = 100):
    """列出待确认的合并建议；status 传 all 可看历史。"""
    store = merge_suggestions.get_store()
    return {"items": store.list(status, limit), "pending": store.pending_count()}


@app.post("/api/knowledge/merge-suggestions/{sid}/confirm")
def confirm_merge_suggestion(sid: str, request: Request):
    """用户确认合并：把新条目内容追加进目标条目（旧内容留档可还原），再归档新条目。"""
    actor = _current_user(request)
    ok, payload = merge_suggestions.apply_merge(
        merge_suggestions.get_store(), sid, kb, retrieval, engine._merge_into, actor=actor)
    if not ok:
        raise HTTPException(payload.get("code", 400), payload.get("error", "合并失败"))
    log.info("合并建议 %s 已确认：%s -> %s（操作者 %s）",
             sid, payload.get("merged_from"), (payload.get("target") or {}).get("id"), actor)
    _audit(request, "knowledge.merge", "knowledge",
           [payload.get("merged_from"), (payload.get("target") or {}).get("id")],
           after={"target": (payload.get("target") or {}).get("id"),
                  "merged_from": payload.get("merged_from"), "sid": sid},
           extra={"suggestion": sid})
    return payload


@app.post("/api/knowledge/merge-suggestions/{sid}/reject")
def reject_merge_suggestion(sid: str, request: Request):
    """保持两条独立存在，仅关闭建议（不触碰任何知识文件）。"""
    store = merge_suggestions.get_store()
    s = store.get(sid)
    if not s:
        raise HTTPException(404, "合并建议不存在")
    if s.get("status") != merge_suggestions.PENDING:
        raise HTTPException(400, f"该建议已处理（{s.get('status')}）")
    store.resolve(sid, merge_suggestions.DISMISSED, "用户选择保留独立")
    log.info("合并建议 %s 已忽略（操作者 %s）", sid, _current_user(request))
    _audit(request, "knowledge.merge_reject", "knowledge", [sid],
           after={"status": merge_suggestions.DISMISSED})
    return {"ok": True}


@app.get("/api/knowledge/persona")
def search_persona(q: str, persona: str = "", k: int = 6):
    """人物思维召回：代入某位人物/书籍视角检索相关条目。"""
    if not q.strip():
        raise HTTPException(400, "q 不能为空")
    return {"persona": persona, "items": retrieval.search_persona(q, persona, k)}


# ---------- 知识分类（动态管理） ----------
@app.get("/api/knowledge/categories")
def list_categories():
    return {"items": kb.categories()}


@app.post("/api/knowledge/categories")
def create_category(req: CategoryCreate, request: Request):
    _require_admin(request)          # 分类体系由管理者维护
    try:
        cfg = kb.create_category(req.name, req.keywords)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _audit(request, "knowledge.category_create", "knowledge", [req.name],
           after={"keywords": req.keywords})
    return {"category": cfg}


@app.put("/api/knowledge/categories/{name}")
def rename_category(name: str, req: CategoryRename, request: Request):
    _require_admin(request)          # 分类体系由管理者维护
    try:
        kb.rename_category(name, req.new_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    retrieval.sync()
    _audit(request, "knowledge.category_rename", "knowledge", [name],
           before={"name": name}, after={"name": req.new_name})
    return {"ok": True}


@app.delete("/api/knowledge/categories/{name}")
def delete_category(name: str, request: Request, req: CategoryDelete = None):
    _require_admin(request)          # 使用者不可删除知识库分类
    raise HTTPException(428, "请在知识库预览范围并确认操作")


@app.post("/api/knowledge")
def add_knowledge(req: KnowledgeRequest, request: Request):
    entry = kb.add(req.content, req.category, source=req.source or "手动导入", title=req.title,
                   tags=req.tags, source_type=req.source_type, source_name=req.source_name,
                   type=req.type, created_by=_current_user(request))
    retrieval.add_entry(entry["id"])
    _audit(request, "knowledge.create", "knowledge", [entry["id"]],
           after=audit.summary_knowledge(entry))
    return {"saved": {k: v for k, v in entry.items() if k != "content"}}


@app.get("/api/knowledge/classify")
def classify_get(content: str):
    return {"category": classify(content)}


@app.post("/api/knowledge/classify")
def classify_post(req: ClassifyRequest):
    return {"category": classify(req.content)}


@app.get("/api/knowledge/image/{kid}/{filename}")
def get_knowledge_image(kid: str, filename: str):
    """知识条目产品图片预览（<img> 无法携带 Authorization 头，故列入公开路径）。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", kid):
        raise HTTPException(404, "图片不存在")
    fpath = config.KNOWLEDGE_IMAGE_DIR / kid / Path(filename).name
    if not fpath.is_file():
        raise HTTPException(404, "图片不存在")
    return FileResponse(str(fpath))


IMAGE_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
IMAGE_MAX_BYTES = 10 * 1024 * 1024


def _remove_image_file(kid: str, url: str):
    """删除槽位旧图片文件（仅限本条目图片目录内的文件）。"""
    if not url or "/api/knowledge/image/" not in url:
        return
    fname = Path(url.split("/")[-1]).name
    if not fname:
        return
    old = config.KNOWLEDGE_IMAGE_DIR / kid / fname
    if old.is_file():
        try:
            old.unlink()
        except OSError:
            log.warning("旧图片删除失败: %s", old)


@app.post("/api/knowledge/{kid}/images")
async def upload_knowledge_image(kid: str, request: Request, slot: int = Form(...),
                                label: str = Form(""), file: UploadFile = File(...)):
    """上传/替换产品图片到指定槽位（0-8）。使用者可增（与知识库新增权限一致）。"""
    _current_user(request)
    item = kb.get(kid)
    if not item:
        raise HTTPException(404, "知识条目不存在")
    if not 0 <= slot <= 8:
        raise HTTPException(400, "图片槽位必须在 0-8 之间")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "图片为空")
    if len(raw) > IMAGE_MAX_BYTES:
        raise HTTPException(413, f"图片过大（上限 {IMAGE_MAX_BYTES // 1024 // 1024}MB）")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMAGE_ALLOWED_EXT:
        raise HTTPException(400, "仅支持 jpg / png / webp / gif 图片")
    with _KB_LOCK:
        item = kb.get(kid)
        if not item:
            raise HTTPException(404, "知识条目不存在")
        fname = f"{uuid.uuid4().hex}{ext}"
        fpath = kb.images_dir(kid) / fname
        fpath.write_bytes(raw)
        images = item.get("images") or []
        old = images[slot].get("url") if slot < len(images) and isinstance(images[slot], dict) else ""
        url = f"/api/knowledge/image/{kid}/{fname}"
        updated = kb.set_image(kid, slot, url, label)
        if not updated:
            raise HTTPException(404, "知识条目不存在")
        _remove_image_file(kid, old)
    _audit(request, "knowledge.image_upload", "knowledge", [kid],
           before={"images": item.get("images") or []}, after={"images": updated.get("images", [])},
           extra={"slot": slot, "bytes": len(raw), "label": label})
    return {"url": url, "images": updated.get("images", []), "label": label}


@app.delete("/api/knowledge/{kid}/images/{slot}")
def delete_knowledge_image(kid: str, slot: int, request: Request):
    """删除指定槽位图片（删除属管理者权限）。"""
    _require_admin(request)
    with _KB_LOCK:
        item = kb.get(kid)
        if not item:
            raise HTTPException(404, "知识条目不存在")
        if not 0 <= slot <= 8:
            raise HTTPException(400, "图片槽位必须在 0-8 之间")
        images = item.get("images") or []
        old = images[slot].get("url") if slot < len(images) and isinstance(images[slot], dict) else ""
        updated = kb.remove_image(kid, slot)
        _remove_image_file(kid, old)
    _audit(request, "knowledge.image_delete", "knowledge", [kid],
           before={"images": item.get("images") or []},
           after={"images": (updated or {}).get("images", [])}, extra={"slot": slot})
    return {"images": (updated or {}).get("images", [])}


@app.get("/api/knowledge/manifest")
def knowledge_manifest(request: Request):
    """只读知识数据清单：主知识/历史版本/索引/孤儿/丢失/同 id 冲突（管理者）。

    必须注册在 /api/knowledge/{kid} 之前，否则会被动态路由当成知识 ID 匹配。
    """
    _require_admin(request)
    m = kb.manifest()
    m["vector_count"] = retrieval.store.count()
    return m


@app.get("/api/knowledge/{kid}")
def get_knowledge(kid: str):
    item = kb.get(kid)
    if not item:
        raise HTTPException(404, "知识条目不存在")
    return item


@app.put("/api/knowledge/{kid}")
def update_knowledge(kid: str, req: KnowledgeUpdate, request: Request):
    _require_admin(request)          # 使用者不可编辑知识库条目（可增、可查、可让 AI 记录/添加）
    before = kb.get(kid)
    item = kb.update(kid, req.content, req.category, req.title, req.tags, importance=req.importance,
                     source_type=req.source_type, source_name=req.source_name, type=req.type)
    if not item:
        _audit(request, "knowledge.update", "knowledge", [kid], result="failed",
               error="知识条目不存在")
        raise HTTPException(404, "知识条目不存在")
    # 星图仅改变排序权重。_entry 按重要度刷新缓存，无需删除或重建原向量。
    if req.importance is None or any(v is not None for k, v in req.model_dump().items() if k != "importance"):
        retrieval.remove_entry(kid)
        retrieval.add_entry(kid)
    _audit(request, "knowledge.update", "knowledge", [kid],
           before=audit.summary_knowledge(before), after=audit.summary_knowledge(item))
    return item


@app.delete("/api/knowledge/{kid}")
def delete_knowledge(kid: str, request: Request):
    _require_admin(request)          # 使用者不可删除知识库条目（可增、可查，不可改删）
    raise HTTPException(428, "请在知识库预览范围并确认操作")


@app.get("/api/knowledge/{kid}/versions")
def list_knowledge_versions(kid: str, request: Request):
    """条目历史版本（合并/编辑前的内容都会留档），供误合并后还原。"""
    _require_admin(request)
    if not kb.get(kid):
        raise HTTPException(404, "知识条目不存在")
    return {"items": kb.versions(kid)}


class VersionRestoreRequest(BaseModel):
    version: str


@app.post("/api/knowledge/{kid}/versions/restore")
def restore_knowledge_version(kid: str, req: VersionRestoreRequest, request: Request):
    _require_admin(request)
    before = kb.get(kid)
    item = kb.restore_version(kid, req.version)
    if not item:
        _audit(request, "knowledge.version_restore", "knowledge", [kid], result="failed",
               error=f"版本不存在: {req.version}")
        raise HTTPException(404, "版本不存在")
    retrieval.remove_entry(kid)
    retrieval.add_entry(kid)
    _audit(request, "knowledge.version_restore", "knowledge", [kid],
           before=audit.summary_knowledge(before), after=audit.summary_knowledge(item),
           extra={"version": req.version})
    return item


class BulkDeleteRequest(BaseModel):
    model_config = {"extra": "forbid"}
    groups: list[dict[str, str]] = []
    q: str = ""
    action: str = "entries"
    expected: list[str] | None = None
    ids: list[str] = []
    op_id: str = ""
    token: str = ""
    data_version: dict | None = None
    confirmed: StrictBool = False


class BulkRestoreRequest(BaseModel):
    confirmed: StrictBool = False
    token: str = ""
    ids: list[str] | None = None


@app.post("/api/knowledge/bulk-delete/preview")
def preview_bulk_delete(req: BulkDeleteRequest, request: Request):
    """第一步：预览删除范围（不删任何数据），返回范围明细、重要标记与一次性令牌。"""
    _require_admin(request)
    res = bulk_delete_mgr.preview(req.ids, _current_user(request), req.groups, req.q, req.action, req.expected)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "预览失败"))
    return res


@app.post("/api/knowledge/bulk-delete")
def bulk_delete_knowledge(req: BulkDeleteRequest, request: Request):
    """第三/四步：后端重新校验身份、令牌、目标集合、数据版本后执行（带快照与审计）。

    不再接受「只传 ids」的调用：必须先 preview 取得 op_id + token，
    并在请求里回传预览时的 data_version。仅凭前端 confirmed=true 不足以删除。
    """
    _require_admin(request)
    if not req.op_id or not req.token:
        raise HTTPException(428, "批量删除需要先预览并确认：请调用 bulk-delete/preview 获取操作 ID 与令牌")
    if not req.confirmed:
        raise HTTPException(400, "缺少确认标记（confirmed=true）")
    res = bulk_delete_mgr.confirm(req.op_id, req.token, req.data_version,
                                  _current_user(request))
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("error", "删除失败"))
    return res


@app.get("/api/knowledge/bulk-delete/ops")
def list_bulk_delete_ops(request: Request, limit: int = 50):
    """批量删除操作历史（含恢复入口），管理者可查。"""
    _require_admin(request)
    return {"items": bulk_delete_mgr.list_ops(_current_user(request), limit)}


@app.post("/api/knowledge/bulk-delete/{op_id}/restore/preview")
def preview_bulk_restore(op_id: str, request: Request):
    """第六步（预览）：按删除快照列出可恢复对象与冲突（已存在同 ID 不覆盖）。"""
    _require_admin(request)
    res = bulk_delete_mgr.restore_preview(op_id, _current_user(request))
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("error", "恢复预览失败"))
    return res


@app.post("/api/knowledge/bulk-delete/{op_id}/restore")
def confirm_bulk_restore(op_id: str, req: BulkRestoreRequest, request: Request):
    """第六步（执行）：恢复同样需要令牌与显式确认；绝不覆盖删除后新增的数据。"""
    _require_admin(request)
    if not req.confirmed:
        raise HTTPException(428, "请预览并确认恢复")
    res = bulk_delete_mgr.restore_confirm(op_id, req.token, req.ids, _current_user(request))
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("error", "恢复失败"))
    return res


# ---------- 知识治理工作台（第六轮：只读建议 + 人工确认后仅改元数据） ----------
class GovernancePlanRequest(BaseModel):
    ids: list[str] = []


class GovernanceApplyRequest(BaseModel):
    op_id: str = ""
    token: str = ""
    confirmed: bool = False


class GovernanceDecisionRequest(BaseModel):
    ids: list[str] = []
    action: str = "defer"          # ignore / defer
    note: str = ""


class GovernanceRollbackRequest(BaseModel):
    apply_id: str = ""
    confirmed: bool = False


@app.get("/api/knowledge/governance/report")
def governance_report(request: Request, refresh: int = 0):
    """治理视图：分类统计、元数据缺失、重复、冲突、过期、财务/日程误分类、逐条建议。"""
    _require_admin(request)
    return governance_mgr.report(refresh=bool(refresh))


@app.get("/api/knowledge/quality/report")
def knowledge_quality_report(request: Request, refresh: int = 0):
    """知识质量只读分析：标题/别名/摘要/关键词建议（不修改任何数据）。"""
    _require_admin(request)
    from app import kb_quality
    if not refresh:
        cached = kb_quality.load_cached()
        if cached.get("items"):
            cached["cached"] = True
            return cached
    rep = kb_quality.analyze(kb)
    kb_quality.save(rep)
    return rep


@app.get("/api/knowledge/governance/batches")
def governance_batches(request: Request):
    """分批治理准备（只读）：三档置信度批次 + 财务/日程/同标题冲突单列，不执行任何修改。"""
    _require_admin(request)
    return governance_mgr.batches()


@app.post("/api/knowledge/governance/plan")
def governance_plan(req: GovernancePlanRequest, request: Request):
    """第一步：生成元数据治理计划（展示修改前后差异），不改任何数据。"""
    _require_admin(request)
    res = governance_mgr.plan(req.ids, _current_user(request))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "生成计划失败"))
    return res


@app.post("/api/knowledge/governance/apply")
def governance_apply(req: GovernanceApplyRequest, request: Request):
    """第二步：确认执行（服务端令牌 + 管理员 + 审计），只改元数据，不碰正文。"""
    _require_admin(request)
    if not req.op_id or not req.token:
        raise HTTPException(428, "请先调用 governance/plan 获取计划与令牌")
    res = governance_mgr.apply(req.op_id, req.token, _current_user(request), req.confirmed)
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("error", "执行失败"))
    return res


@app.get("/api/knowledge/governance/history")
def governance_history(request: Request, limit: int = 50):
    """治理执行历史（含回滚入口与每次改动的条目与前后值）。"""
    _require_admin(request)
    return {"items": governance_mgr.history(limit)}


@app.post("/api/knowledge/governance/decision")
def governance_decision(req: GovernanceDecisionRequest, request: Request):
    """拒绝或暂缓某条治理建议（只记录决策，不改数据）。"""
    _require_admin(request)
    res = governance_mgr.decide(req.ids, req.action, _current_user(request), req.note)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "记录失败"))
    return res


@app.post("/api/knowledge/governance/rollback")
def governance_rollback(req: GovernanceRollbackRequest, request: Request):
    """按治理记录回滚元数据；执行后又被修改的条目不覆盖。"""
    _require_admin(request)
    res = governance_mgr.rollback(req.apply_id, _current_user(request), req.confirmed)
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("error", "回滚失败"))
    return res


# ---------- 第八轮：知识增强层 / 关联网络 / 质量审计（全部只读） ----------
@app.get("/api/knowledge/enhance/status")
def enhance_status(request: Request):
    """增强层状态：条数、状态分布、版本快照（不修改任何知识正文）。"""
    _require_admin(request)
    from app import kb_enhance
    return {**kb_enhance.status(), "enabled": config.KB_ENHANCE_ENABLED}


@app.get("/api/knowledge/enhance/items")
def enhance_items_api(request: Request, offset: int = 0, limit: int = 50, status: str = ""):
    """分页查看建议态增强记录（默认全部），供人工抽查。"""
    _require_admin(request)
    from app import kb_enhance
    layer = kb_enhance.load()
    rows = list((layer.get("items") or {}).values())
    if status:
        rows = [r for r in rows if (r.get("status") or "") == status]
    total = len(rows)
    return {"version": layer.get("version", 0), "total": total,
            "offset": offset, "limit": limit, "items": rows[offset:offset + limit]}


@app.get("/api/knowledge/graph/map")
def knowledge_map(request: Request):
    _require_admin(request)
    from app import kb_graph, memory_map
    entries = kb.list()
    graph = memory_map.project(entries, kb_graph.load(), retrieval.store)
    today = datetime.now().date().isoformat()
    visible = {node["id"] for node in graph["nodes"]}
    graph["added_today"] = sum(
        row["id"] in visible and str(row.get("created_at") or "")[:10] == today
        for row in entries
    )
    return graph


@app.get("/api/knowledge/graph/summary")
def graph_summary(request: Request, sample: int = 10):
    """关联网络摘要：边数/关系分布/高置信样例（候选关系需人工确认）。"""
    _require_admin(request)
    from app import kb_graph
    g = kb_graph.load()
    acc = [e for e in (g.get("edges") or []) if e.get("status") == "accepted"]
    acc.sort(key=lambda x: -(x.get("confidence") or 0))
    return {**kb_graph.status(), "accepted_sample": acc[:sample],
            "conflicts": [e for e in (g.get("edges") or [])
                          if e.get("relation_type") == "conflict"][:sample]}


@app.get("/api/knowledge/graph/neighbors/{kid}")
def graph_neighbors(kid: str, request: Request, limit: int = 5):
    """单条知识的高置信邻居（只返回 accepted）。"""
    _require_admin(request)
    from app import kb_graph
    return {"id": kid, "neighbors": kb_graph.neighbors(kid, max_n=limit)}


@app.get("/api/knowledge/audit/report")
def audit_report(request: Request, refresh: int = 0):
    """第八轮质量审计报告（七维评分 + 逐条问题），只读缓存。"""
    _require_admin(request)
    from app import kb_audit
    rep = kb_audit.load_cached()
    if refresh or not rep.get("items"):
        rep = kb_audit.audit(kb)
        kb_audit.save(rep)
    return rep


# ---------- 长期记忆（结构化记忆链） ----------
class MemoryCreate(BaseModel):
    content: str
    type: str | None = None
    importance: float = 0.6
    confidence: float = 0.8
    valid_to: str = ""
    tags: list[str] = []


class MemoryUpdate(BaseModel):
    content: str | None = None
    type: str | None = None
    importance: float | None = None
    valid_to: str | None = None
    tags: list[str] | None = None


@app.get("/api/memories")
def list_memories(request: Request, status: str = "all", type: str = ""):
    """列出当前用户的记忆（含待确认/已过期/已删除），并返回统计。"""
    user = _current_user(request)
    return {"items": memory_store.list(user, status, type),
            "stats": memory_store.stats(user),
            "learning_available": learning.available() and plugins.states()["kb"],
            "learning_enabled": memory_store.learning_enabled(user) and plugins.states()["kb"],
            "types": MEMORY_TYPES, "status_labels": MEMORY_STATUS}


if not config.IS_ENTERPRISE:
    learning_api.register(app, engine, _require_admin, _current_user, _audit)


@app.post("/api/memories")
def create_memory(req: MemoryCreate, request: Request):
    """手动新增记忆（用户主动维护，直接生效，不需二次确认）。"""
    user = _current_user(request)
    if not req.content.strip():
        raise HTTPException(400, "content 不能为空")
    res = memory_store.add(user, req.content, mtype=req.type or None,
                           importance=req.importance, confidence=req.confidence,
                           valid_to=req.valid_to, needs_confirm=False,
                           tags=req.tags, actor=user)
    if not res.get("item"):
        raise HTTPException(400, "记忆内容为空")
    _audit(request, "memory.create", "memory", [(res.get("item") or {}).get("id")],
           after=audit.summary_memory(res.get("item")), sensitive=True)
    return res


@app.put("/api/memories/{mid}")
def update_memory(mid: str, req: MemoryUpdate, request: Request):
    """修改记忆：生成新版本，旧版本保留为「已被更新替代」，召回只用新版本。"""
    user = _current_user(request)
    before = memory_store.get(mid, user) if hasattr(memory_store, "get") else None
    item = memory_store.update(mid, user, content=req.content, mtype=req.type,
                               importance=req.importance, valid_to=req.valid_to,
                               tags=req.tags)
    if not item:
        _audit(request, "memory.update", "memory", [mid], result="failed", error="记忆不存在",
               sensitive=True)
        raise HTTPException(404, "记忆不存在")
    _audit(request, "memory.update", "memory", [mid], before=audit.summary_memory(before),
           after=audit.summary_memory(item), sensitive=True)
    return {"item": item}


@app.post("/api/memories/{mid}/confirm")
def confirm_memory(mid: str, request: Request):
    """确认一条待确认记忆（通常在冲突时使用）：确认后新记忆生效，旧记忆转替代。"""
    user = _current_user(request)
    item = memory_store.confirm(mid, user)
    if not item:
        _audit(request, "memory.confirm", "memory", [mid], result="failed", error="记忆不存在",
               sensitive=True)
        raise HTTPException(404, "记忆不存在")
    _audit(request, "memory.confirm", "memory", [mid], after=audit.summary_memory(item),
           confirm={"confirmed_by": user}, sensitive=True)
    return {"item": item}


@app.post("/api/memories/{mid}/reject")
def reject_memory(mid: str, request: Request):
    """驳回/删除一条记忆：立即从召回中失效。"""
    user = _current_user(request)
    if not memory_store.revoke(mid, user):
        _audit(request, "memory.reject", "memory", [mid], result="failed", error="记忆不存在",
               sensitive=True)
        raise HTTPException(404, "记忆不存在")
    _audit(request, "memory.reject", "memory", [mid], after={"status": "revoked"}, sensitive=True)
    return {"ok": True}


@app.delete("/api/memories/{mid}")
def delete_memory(mid: str, request: Request, purge: bool = False):
    """删除记忆。默认软删除（可审计）；purge=true 时彻底清除（敏感信息用）。"""
    user = _current_user(request)
    ok = memory_store.purge(mid, user) if purge else memory_store.revoke(mid, user)
    if not ok:
        _audit(request, "memory.purge" if purge else "memory.delete", "memory", [mid],
               result="failed", error="记忆不存在", sensitive=True)
        raise HTTPException(404, "记忆不存在")
    _audit(request, "memory.purge" if purge else "memory.delete", "memory", [mid],
           after={"purged": bool(purge)}, sensitive=True)
    return {"ok": True, "purged": bool(purge)}


# ---------- 规则 ----------
@app.get("/api/rules")
def list_rules(request: Request):
    _require_admin(request)
    return {"items": rules.list_rules()}


@app.post("/api/rules/execute")
def execute_rule(req: RuleExecuteRequest, request: Request):
    _require_admin(request)          # 规则可写知识库/执行代码，仅管理者
    result = rules.execute(req.rule_id, req.params, req.function)
    if not result.get("ok"):
        _audit(request, "rule.execute", "rule", [req.rule_id], result="failed",
               error=str(result.get("error") or "")[:300])
        raise HTTPException(400, result.get("error", "执行失败"))
    _audit(request, "rule.execute", "rule", [req.rule_id],
           after={"function": req.function, "ok": True})
    return result


# ---------- 配置与状态 ----------
@app.get("/api/config/model")
def get_model_config(request: Request):
    _require_admin(request)          # 模型配置含 API Key，仅管理者可读
    return llm.current()


@app.put("/api/config/model")
def update_model_config(req: ModelConfigRequest, request: Request):
    _require_admin(request)          # 修改模型/API Key 仅管理者
    payload = {k: v for k, v in req.model_dump().items() if v is not None}
    res = llm.update(payload)
    _audit(request, "config.model_update", "config", ["model"],
           after={"mode": payload.get("mode"),
                  "model": ((payload.get("api") or {}).get("model")
                            or (payload.get("local") or {}).get("model"))})
    return res


@app.post("/api/config/model/test")
def test_model(request: Request):
    _require_admin(request)
    res = llm.test()
    ok = bool((res or {}).get("ok"))
    _audit(request, "config.model_test", "config", ["model"], result="ok" if ok else "failed",
           error="" if ok else str((res or {}).get("error") or "模型测试失败")[:200],
           extra={"model": str((res or {}).get("model") or (llm.current().get("api") or {}).get("model") or "")})
    return res


# ---------- 语音输入（浏览器原生识别不可用时的云端兜底） ----------
class SttConfigRequest(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None


class SttRequest(BaseModel):
    audio: str  # 16k 单声道 WAV 的 base64


@app.get("/api/config/stt")
def get_stt_config(request: Request):
    _require_admin(request)          # 含 Key 掩码，仅管理者可读
    return stt.current()


@app.put("/api/config/stt")
def update_stt_config(req: SttConfigRequest, request: Request):
    _require_admin(request)
    key = req.api_key
    if key and "****" in key:        # 前端回传掩码表示不修改
        key = None
    res = stt.update(base_url=req.base_url, api_key=key, model=req.model)
    _audit(request, "config.stt_update", "config", ["stt"],
           after={"base_url": req.base_url, "model": req.model})
    return res


@app.post("/api/stt")
def speech_to_text(req: SttRequest, request: Request):
    try:
        wav = base64.b64decode(req.audio)
    except Exception:
        _audit(request, "stt.transcribe", "config", ["stt"], result="failed", error="音频数据无效")
        raise HTTPException(400, "音频数据无效")
    try:
        text = stt.transcribe(wav)
    except ValueError as e:
        _audit(request, "stt.transcribe", "config", ["stt"], result="failed", error=str(e))
        raise HTTPException(400, str(e))
    if not text:
        raise HTTPException(400, "没有识别到语音内容")
    # 事件审计：只记音频字节数与识别字数，不落音频、不落识别正文
    _audit(request, "stt.transcribe", "config", ["stt"],
           extra={"audio_bytes": len(wav), "chars": len(text)})
    return {"text": text}


@app.get("/api/status")
def status(request: Request):
    token = _token_of(request)
    role = sessions.role(token)
    today = datetime.now().strftime("%Y-%m-%d")
    payload = {
        "mode": config.MODE,
        "domain": config.DOMAIN,
        "user": sessions.user(token),
        "role": role,
        "admin": config.LOGIN_USER,
        "knowledge_count": len(kb.all_entries()),
        "categories_count": len(kb.categories()),
        "today_added": sum(1 for e in kb.all_entries()
                           if (e.get("created_at") or "")[:10] == today),
        "vector_count": retrieval.store.count(),
        "embedding_backend": EmbeddingProvider.backend,
        "vector_backend": VectorStore.backend,
        # 是否已配置云端语音识别：前端据此决定录音兜底是否可用（不暴露 Key）
        "stt_configured": stt.current()["configured"],
    }
    cfg = llm.current()
    if role == "admin":
        payload["model"] = cfg
    else:
        # 使用者不需要也不应看到 API Key：只暴露当前模型名与温度
        payload["model"] = {
            "mode": cfg.get("mode"),
            "temperature": cfg.get("temperature"),
            "api": {"model": (cfg.get("api") or {}).get("model")},
            "local": {"model": (cfg.get("local") or {}).get("model")},
        }
    return payload


# ---------- 数据导出 / 完全删除（安全需求） ----------
@app.get("/api/export")
def export_data(request: Request):
    _require_admin(request)          # 含全部知识库与配置（API Key），仅管理者可导出
    import zipfile, io
    from fastapi.responses import StreamingResponse
    _audit(request, "data.export", "data", ["export.zip"],
           extra={"knowledge_count": len(kb.all_entries())})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in config.KNOWLEDGE_BASE_DIR.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(config.DATA_DIR))
        if config.CONFIG_FILE.exists():
            z.write(config.CONFIG_FILE, "config.json")
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": "attachment; filename=export.zip"})


@app.get("/api/data/version")
def data_version_endpoint(request: Request):
    """数据版本与清单：知识/记忆/日程/财务数量 + 知识指纹 + 部署版本（只读）。"""
    _require_admin(request)
    ver = bulk_delete.data_version(kb)
    info = audit.deployment_info()
    try:
        mem = memory_store.integrity_report()
    except Exception as e:
        mem = {"ok": False, "error": str(e)[:200], "storage": {"exists": False}}
    return {
        "knowledge": ver,
        "vector_count": retrieval.store.count(),
        # 长期记忆是「单文件 + owner 隔离」：这里给出真实计数与完整性结果，
        # 文件不存在时明确标注 exists=false（空态），不再用 0 掩盖存储问题。
        "memory": {k: mem.get(k) for k in ("total", "users", "users_with_active",
                                          "by_status", "last_updated", "ok", "issue_count")},
        "memory_storage": mem.get("storage"),
        "memory_count": mem.get("total", 0),
        "deployment": info,
        "data_dir": str(config.DATA_DIR),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


@app.get("/api/audit")
def query_audit(request: Request, date: str = "", action: str = "", actor: str = "",
                target_id: str = "", result: str = "", limit: int = 200):
    """审计查询（管理者）：可按日期/动作/操作者/对象/结果过滤，批量操作可反查具体 ID。"""
    _require_admin(request)
    return audit.query(date=date, action=action, actor=actor, target_id=target_id,
                       result=result, limit=limit)


@app.get("/api/audit/stats")
def audit_stats(request: Request, days: int = 7):
    """审计统计与哈希链校验结果（管理者）。"""
    _require_admin(request)
    return audit.stats(days=max(1, min(int(days or 7), 90)))


@app.get("/api/audit/alerts")
def audit_alerts(request: Request, days: int = 1):
    """异常操作告警（管理者）：只记录与提示，不封号、不阻断。"""
    _require_admin(request)
    from app import alerts as alerts_mod
    return alerts_mod.detect(days=max(1, min(int(days or 1), 7)),
                             kb_count=len(kb.all_entries()))


@app.delete("/api/data")
def delete_all_data(request: Request):
    _require_admin(request)          # 清空数据属管理者专属操作
    # 全库知识同样由批量接口按预览范围处理，旧版直删请求拒绝执行。
    if request.headers.get("X-Confirm-History") != "clear-history-only":
        raise HTTPException(428, "知识删除请使用批量预览。清空对话需另行确认")
    import shutil
    _audit(request, "history.purge", "history", ["history"], confirm={"confirmed_by": _current_user(request)})
    if config.HISTORY_DIR.exists():
        shutil.rmtree(config.HISTORY_DIR)
    config.HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    return {"ok": True}


if not config.IS_ENTERPRISE:
    from app.project_api import register as register_project_api
    register_project_api(app, _require_admin, _current_user)
    from app.sponsor import register as register_sponsor
    register_sponsor(app, _require_admin)
    from app.media import register as register_media
    register_media(app, config.DATA_DIR, _require_admin)


# ---------- 前端 ----------
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def index():
    return FileResponse(static_dir / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=config.PORT, reload=False)
