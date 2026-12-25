# -*- coding: utf-8 -*-
"""语音转文本（STT）：调用 OpenAI 兼容的 /audio/transcriptions 接口。

前端优先使用浏览器原生语音识别（Edge/Chrome 的 webkitSpeechRecognition），
不可用时把录制的音频（16k 单声道 WAV）发到 /api/stt，由本模块转发到云端识别服务。
配置存 data/config.json 的 stt 段：{base_url, model}；API Key 单独存 data/secrets.json（0600）。
"""
from __future__ import annotations

import base64
import json

import httpx

import config
from app.atomic_io import atomic_write_json
from app.logging_util import get_logger
from app.model_router import _load_secrets, _save_secrets

log = get_logger()

DEFAULT_MODEL = "FunAudioLLM/SenseVoiceSmall"
MAX_AUDIO_BYTES = 8 * 1024 * 1024  # 约 4 分钟 16k 单声道 WAV


def _obfuscate(s: str) -> str:
    return base64.b64encode(s.encode()).decode() if s else ""


def _deobfuscate(s: str) -> str:
    try:
        return base64.b64decode(s.encode()).decode() if s else ""
    except Exception:
        return s


def _stt_key() -> str:
    return (_load_secrets().get("stt") or {}).get("api_key", "")


def _read_cfg() -> dict:
    cfg = {}
    if config.CONFIG_FILE.exists():
        try:
            cfg = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            log.warning("config.json 损坏，语音识别配置按未配置处理")
    stt = cfg.get("stt")
    if isinstance(stt, dict) and stt.get("api_key"):
        # 旧版本把 Key 混淆存在 config.json，读取时迁移到 secrets.json
        key = _deobfuscate(stt.pop("api_key", "") or "")
        if key:
            sec = dict(_load_secrets())
            sec["stt"] = {**(sec.get("stt") or {}), "api_key": key}
            _save_secrets(sec)
        _write_cfg(cfg)
    return cfg


def _write_cfg(cfg: dict):
    atomic_write_json(config.CONFIG_FILE, cfg)


def current() -> dict:
    """当前语音识别配置（Key 只回传掩码，避免泄露）。"""
    stt = _read_cfg().get("stt") or {}
    has_key = bool(_stt_key())
    return {
        "base_url": stt.get("base_url") or "",
        "model": stt.get("model") or DEFAULT_MODEL,
        "api_key": "****" if has_key else "",
        "configured": bool((stt.get("base_url") or "").strip() and has_key),
    }


def update(base_url: str | None = None, api_key: str | None = None,
           model: str | None = None) -> dict:
    cfg = _read_cfg()
    stt = dict(cfg.get("stt") or {})
    if base_url is not None:
        stt["base_url"] = (base_url or "").strip().rstrip("/")
    if model is not None:
        stt["model"] = (model or "").strip() or DEFAULT_MODEL
    if api_key:
        sec = dict(_load_secrets())
        sec["stt"] = {**(sec.get("stt") or {}), "api_key": api_key.strip()}
        _save_secrets(sec)
    cfg["stt"] = stt
    _write_cfg(cfg)
    return current()


def transcribe(wav: bytes) -> str:
    """把 16k 单声道 WAV 转成文字；未配置或服务异常时抛 ValueError。"""
    stt = _read_cfg().get("stt") or {}
    base = (stt.get("base_url") or "").strip().rstrip("/")
    key = _stt_key()
    if not base or not key:
        raise ValueError("未配置云端语音识别，请在「设置 → 语音输入」填写接口与 Key")
    if not wav:
        raise ValueError("音频为空")
    if len(wav) > MAX_AUDIO_BYTES:
        raise ValueError("录音过长，请控制在 2 分钟以内")
    url = base + "/audio/transcriptions"
    data = {"model": stt.get("model") or DEFAULT_MODEL, "language": "zh",
            "response_format": "json"}
    try:
        with httpx.Client(timeout=90) as client:
            resp = client.post(url, headers={"Authorization": "Bearer " + key},
                               files={"file": ("voice.wav", wav, "audio/wav")}, data=data)
    except Exception as e:
        log.warning("stt 请求失败: %s", e)
        raise ValueError("语音识别服务连接失败，请检查 Base URL 或网络")
    if resp.status_code >= 400:
        log.warning("stt 返回 %s: %s", resp.status_code, resp.text[:200])
        raise ValueError(f"语音识别服务返回 {resp.status_code}，请检查 Key 与模型名")
    try:
        return (resp.json().get("text") or "").strip()
    except Exception:
        return (resp.text or "").strip()
