# -*- coding: utf-8 -*-
"""模型路由：统一 OpenAI 兼容接口，API / 本地模型可插拔。

支持 DeepSeek 思考模式（thinking / reasoning_effort）与工具调用（tools）。
"""
import json
import base64
import os
import time
from contextvars import ContextVar

import httpx

import config
from app.atomic_io import atomic_write_json
from app.logging_util import get_logger

log = get_logger()

# 在 ChatEngine 的独立请求 Context 内启用，其他入口（连通测试等）不共享额度。
_turn_limits = ContextVar("model_turn_limits", default=None)


def start_turn_limits():
    _turn_limits.set({"deadline": time.monotonic() + 240, "calls": 16, "remaining": 24000})


def _reserve(payload, tag):
    limits = _turn_limits.get()
    if limits is None:
        return 180
    seconds = limits["deadline"] - time.monotonic()
    if seconds < 1 or limits["calls"] <= 0 or limits["remaining"] < 128:
        return 0
    limit = {"query-expand": 512, "main": 16000, "main-review": 8000,
             "main-summary": 8000, "main-nudge": 8000}.get(tag, 4096)
    payload["max_tokens"] = min(int(payload["max_tokens"]), limit, limits["remaining"])
    limits["calls"] -= 1
    limits["remaining"] -= payload["max_tokens"]
    return min(180, seconds)


def _settle(payload, usage):
    limits = _turn_limits.get()
    used = (usage or {}).get("completion_tokens")
    if limits is not None and isinstance(used, int) and used >= 0:
        limits["remaining"] += max(0, payload["max_tokens"] - used)

# API Key 单独存放在 secrets.json（0600），config.json 不再保存密钥。
SECRETS_FILE = config.DATA_DIR / "secrets.json"
_SECRETS_CACHE = {}


def _load_model_config() -> dict:
    if config.CONFIG_FILE.exists():
        try:
            cfg = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
            return _migrate_keys_to_secrets(cfg)
        except Exception:
            log.warning("config.json 损坏，使用默认配置")
    return json.loads(json.dumps(config.DEFAULT_MODEL_CONFIG))


def _save_model_config(cfg: dict):
    atomic_write_json(config.CONFIG_FILE, cfg)


def _deobfuscate(s: str) -> str:
    try:
        return base64.b64decode(s.encode()).decode() if s else ""
    except Exception:
        return s


def _load_secrets() -> dict:
    """读取密钥文件（0600）。进程内缓存，写入时刷新。"""
    global _SECRETS_CACHE
    if _SECRETS_CACHE:
        return _SECRETS_CACHE
    data = {}
    try:
        if SECRETS_FILE.exists():
            raw = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
    except Exception as e:  # noqa: BLE001
        log.warning("密钥文件读取失败，按空处理: %s", e)
    _SECRETS_CACHE = data
    return data


def _save_secrets(data: dict) -> None:
    global _SECRETS_CACHE
    atomic_write_json(SECRETS_FILE, data)
    try:
        os.chmod(SECRETS_FILE, 0o600)
    except Exception:  # noqa: BLE001
        pass
    _SECRETS_CACHE = data


def _migrate_keys_to_secrets(cfg: dict) -> dict:
    """把 config.json 里旧的混淆密钥搬到 secrets.json，并从配置文件中删除。"""
    secrets = dict(_load_secrets())
    dirty_cfg = False
    dirty_sec = False
    for side in ("api", "local"):
        block = cfg.get(side)
        if not isinstance(block, dict):
            continue
        raw = block.pop("api_key", None)
        if raw:
            dirty_cfg = True
            if not (secrets.get(side) or {}).get("api_key"):
                secrets[side] = {**(secrets.get(side) or {}), "api_key": _deobfuscate(raw)}
                dirty_sec = True
    if dirty_sec:
        _save_secrets(secrets)
    if dirty_cfg:
        _save_model_config(cfg)
    return cfg


def _side_key(side_name: str) -> str:
    entry = _load_secrets().get(side_name) or {}
    return entry.get("api_key", "")


def _msg_chars(messages: list[dict]) -> int:
    """估算请求体规模（字符数），用于把 token 消耗与上下文体积关联起来。"""
    total = 0
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, str):
            total += len(c)
        elif isinstance(c, list):
            for part in c:
                if isinstance(part, dict):
                    total += len(str(part.get("text") or ""))
    return total


def _log_usage(kind: str, tag: str, model: str, usage: dict | None,
               messages: list[dict]) -> None:
    """记录每次调用的 token 消耗与缓存命中（DeepSeek 自动上下文缓存）。"""
    u = usage or {}
    prompt = int(u.get("prompt_tokens") or 0)
    completion = int(u.get("completion_tokens") or 0)
    total = int(u.get("total_tokens") or (prompt + completion))
    hit = int(u.get("prompt_cache_hit_tokens") or u.get("cache_hit_tokens") or 0)
    miss = int(u.get("prompt_cache_miss_tokens") or 0)
    # 兼容部分服务商放在 prompt_tokens_details 里的缓存字段
    details = u.get("prompt_tokens_details") or {}
    if not hit:
        hit = int(details.get("cached_tokens") or 0)
    if not usage:
        log.info("TOKEN_USAGE %s tag=%s model=%s usage=missing chars=%d msgs=%d",
                 kind, tag or "-", model or "-", _msg_chars(messages), len(messages or []))
        return
    hit_rate = (hit / prompt * 100) if prompt else 0.0
    log.info("TOKEN_USAGE %s tag=%s model=%s prompt=%d completion=%d total=%d "
             "cache_hit=%d cache_miss=%d hit_rate=%.1f%% chars=%d msgs=%d",
             kind, tag or "-", model or "-", prompt, completion, total,
             hit, miss, hit_rate, _msg_chars(messages), len(messages or []))


def _error_detail(exc: Exception) -> str:
    """把模型接口返回的错误体带进日志，便于定位 422 等参数问题。"""
    resp = getattr(exc, "response", None)
    if resp is None:
        return ""
    body = ""
    try:
        raw = resp.read()
        body = (raw or b"").decode("utf-8", "ignore")
    except Exception:
        try:
            body = resp.text or ""
        except Exception:
            body = ""
    body = body.strip().replace("\n", " ")
    return (" | " + body[:400]) if body else ""


class ModelRouter:
    """按配置选择 API 或本地模型，均通过 OpenAI 兼容 /chat/completions 接口调用。"""

    def __init__(self):
        self.cfg = _load_model_config()
        # 新字段默认值归一化（思考模式默认开启，effort 默认 high，联网搜索默认开启）
        defaults = {"thinking": True, "reasoning_effort": "high", "web_search": True}
        changed = False
        for k, v in defaults.items():
            if k not in self.cfg:
                self.cfg[k] = v
                changed = True
        if changed:
            _save_model_config(self.cfg)

    # ---------- 配置 ----------
    def current(self) -> dict:
        """返回脱敏配置（API Key 仅显示前 4 位）。"""
        c = json.loads(json.dumps(self.cfg))
        for side in ("api", "local"):
            key = _side_key(side)
            c.setdefault(side, {})
            c[side].pop("api_key", None)
            if key:
                c[side]["api_key"] = key[:4] + "****"
        return c

    def update(self, new_cfg: dict) -> dict:
        """合并更新。api_key 为空或'****'时保留原值；新密钥写入 secrets.json（0600）。"""
        merged = json.loads(json.dumps(self.cfg))
        secrets = dict(_load_secrets())
        secrets_dirty = False
        for k, v in new_cfg.items():
            if k in ("api", "local") and isinstance(v, dict):
                for sk, sv in v.items():
                    if sk == "api_key":
                        if sv and "****" not in sv:
                            secrets[k] = {**(secrets.get(k) or {}), "api_key": sv}
                            secrets_dirty = True
                        merged.get(k, {}).pop("api_key", None)
                    else:
                        merged[k][sk] = sv
            elif k in ("mode", "temperature", "max_tokens", "thinking", "reasoning_effort", "web_search", "vision"):
                merged[k] = v
        self.cfg = merged
        if secrets_dirty:
            _save_secrets(secrets)
        _save_model_config(merged)
        return self.current()

    def thinking_enabled(self) -> bool:
        return bool(self.cfg.get("thinking", True))

    def supports_vision(self) -> bool:
        """当前模型是否支持图片理解（仅 API 模式；可在 config.json 用 vision=false 关闭）。"""
        return self.cfg.get("mode", "api") == "api" and bool(self.cfg.get("vision", True))

    # ---------- 调用 ----------
    def _endpoint(self) -> tuple[str, dict]:
        side_name = "local" if self.cfg.get("mode", "api") == "local" else "api"
        side = self.cfg.get(side_name) or self.cfg.get("api", {})
        base = side.get("base_url", "").rstrip("/")
        url = base if base.endswith("/v1") else base + "/v1"
        key = _side_key(side_name)
        return url + "/chat/completions", {"Authorization": f"Bearer {key}"} if key else {}

    def chat(self, messages: list[dict], temperature: float = None,
             tools: list | None = None, thinking: bool | None = None,
             tag: str = "") -> dict | None:
        """调用模型。返回 {"content", "reasoning_content", "tool_calls"}，失败返回 None。

        携带 tools 时按 DeepSeek 思考模式规范，历史 assistant 消息中的
        reasoning_content 会被完整回传。thinking 为 None 时使用全局配置，
        否则按本次请求覆盖思考模式开关。
        """
        eff_thinking = self.thinking_enabled() if thinking is None else bool(thinking)
        url, headers = self._endpoint()
        side = self.cfg.get(self.cfg.get("mode", "api")) or self.cfg["api"]
        payload = {
            "model": side.get("model", ""),
            "messages": messages,
            "max_tokens": self.cfg.get("max_tokens", 4096),
        }
        # 思考模式下 temperature 不生效（文档说明设置不报错但不生效），常规模式仍传递
        if not eff_thinking:
            payload["temperature"] = temperature if temperature is not None else self.cfg.get("temperature", 0.7)
        if eff_thinking:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = self.cfg.get("reasoning_effort", "high")
        else:
            payload["thinking"] = {"type": "disabled"}
        if tools:
            payload["tools"] = tools
        try:
            timeout = _reserve(payload, tag)
            if not timeout:
                return None
            resp = httpx.post(url, json=payload, headers=headers, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            _settle(payload, data.get("usage"))
            msg = data["choices"][0]["message"]
            _log_usage("chat", tag, payload.get("model", ""), data.get("usage"), messages)
            return {
                "content": msg.get("content") or "",
                "reasoning_content": msg.get("reasoning_content"),
                "tool_calls": msg.get("tool_calls"),
            }
        except Exception as e:
            log.warning("模型调用失败(%s): %s%s", url, e, _error_detail(e))
            return None

    def stream_chat(self, messages: list[dict], temperature: float = None,
                    tools: list | None = None, thinking: bool | None = None,
                    tag: str = ""):
        """流式调用模型。逐块 yield {"content", "reasoning_content", "tool_calls"}，
        失败时 yield {"error": ...}。

        tool_calls 为增量片段（按 index 聚合、arguments 逐段拼接），由调用方组装。
        thinking 为 None 时使用全局配置，否则按本次请求覆盖思考模式开关。
        """
        eff_thinking = self.thinking_enabled() if thinking is None else bool(thinking)
        url, headers = self._endpoint()
        side = self.cfg.get(self.cfg.get("mode", "api")) or self.cfg["api"]
        payload = {
            "model": side.get("model", ""),
            "messages": messages,
            "max_tokens": self.cfg.get("max_tokens", 4096),
            "stream": True,
            # 让服务端在流末尾回传 usage（含缓存命中），用于 token 计量与优化验证
            "stream_options": {"include_usage": True},
        }
        if not eff_thinking:
            payload["temperature"] = temperature if temperature is not None else self.cfg.get("temperature", 0.7)
        if eff_thinking:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = self.cfg.get("reasoning_effort", "high")
        else:
            payload["thinking"] = {"type": "disabled"}
        if tools:
            payload["tools"] = tools
        usage = None
        finished = False
        try:
            timeout = _reserve(payload, tag)
            if not timeout:
                yield {"error": "本轮已达到模型调用预算", "budget": True}
                return
            with httpx.stream("POST", url, json=payload, headers=headers, timeout=timeout) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if _turn_limits.get() and time.monotonic() >= _turn_limits.get()["deadline"]:
                        yield {"error": "本轮已达到时间上限", "budget": True}
                        return
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    if not data:
                        continue
                    try:
                        chunk = json.loads(data)
                    except Exception:
                        yield {"error": "模型返回的数据不完整"}
                        return
                    if chunk.get("error"):
                        yield {"error": json.dumps(chunk["error"], ensure_ascii=False)[:300]}
                        return
                    # usage 通常在最后一个 choices 为空的块里（include_usage）
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    reason = choices[0].get("finish_reason")
                    if reason:
                        if reason in ("length", "content_filter", "error", "insufficient_system_resource"):
                            yield {"error": "模型未完成输出", "incomplete": True}
                            return
                        finished = True
                    delta = choices[0].get("delta") or {}
                    out = {}
                    if delta.get("content"):
                        out["content"] = delta["content"]
                    if delta.get("reasoning_content"):
                        out["reasoning_content"] = delta["reasoning_content"]
                    if delta.get("tool_calls"):
                        out["tool_calls"] = delta["tool_calls"]
                    if out:
                        yield out
                if not finished:
                    yield {"error": "模型响应提前结束", "incomplete": True}
        except Exception as e:
            log.warning("流式模型调用失败(%s): %s%s", url, e, _error_detail(e))
            transient = isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)) or (
                isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (502, 503, 504))
            if transient and not usage:
                # 连接失败或网关直接拒绝，未开始生成，释放本次预留，仍计入调用次数。
                _settle(payload, {"completion_tokens": 0})
            yield {"error": str(e), "retryable": transient}
        finally:
            _settle(payload, usage)
            _log_usage("stream", tag, payload.get("model", ""), usage, messages)

    def chat_text(self, messages: list[dict], temperature: float = None,
                  tag: str = "") -> str | None:
        """简单文本调用（无工具），返回 content 字符串。"""
        out = self.chat(messages, temperature, tag=tag)
        return out["content"] if out else None

    def test(self) -> dict:
        """连通性测试（含思考模式检测）。"""
        url, _ = self._endpoint()
        out = self.chat([{"role": "user", "content": "回复：OK"}], temperature=0.1)
        return {
            "ok": bool(out and out["content"]),
            "endpoint": url,
            "reply": (out["content"] if out else "")[:50],
            "thinking": self.thinking_enabled(),
            "reasoning_returned": bool(out and out.get("reasoning_content")),
        }
