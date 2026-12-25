# -*- coding: utf-8 -*-
"""对话上传图片：接收前端 data URL、落盘保存、按用户隔离、按需还原为 data URL。

历史消息中只保存图片 id（uuid.扩展名），避免 base64 撑大 history JSON；
模型调用时再把 id 还原为 data URL 传入多模态消息。
"""
from __future__ import annotations

import base64
import binascii
import re
import uuid
from pathlib import Path

import config
from app.logging_util import get_logger

log = get_logger()

MAX_IMAGES_PER_MESSAGE = 4                 # 单条消息最多 4 张（控制请求体积与视觉 token）
MAX_IMAGE_BYTES = 8 * 1024 * 1024          # 单张上限（前端已压缩到 1600px，通常 < 300KB）

_DATA_URL_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif);base64,(.+)$", re.I | re.S)
_EXT_BY_TYPE = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "webp": ".webp", "gif": ".gif"}
_MEDIA_BY_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
_ID_RE = re.compile(r"^[0-9a-f]{32}(\.jpg|\.png|\.webp|\.gif)$")


def _is_real_image(raw: bytes, ext: str) -> bool:
    """按文件头校验图片内容，拒绝伪造扩展名的无效数据。"""
    if ext == ".jpg":
        return raw[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return raw[:8] == b"\x89PNG\r\n\x1a\n"
    if ext == ".gif":
        return raw[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".webp":
        return raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def _sanitize_user(user: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fa5@.\-]", "_", (user or "").strip())[:64]
    return name or "default"


def user_dir(user: str) -> Path:
    d = config.CHAT_IMAGE_DIR / _sanitize_user(user)
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_valid_id(image_id: str) -> bool:
    return bool(_ID_RE.fullmatch(image_id or ""))


def save_data_urls(user: str, data_urls: list[str] | None) -> list[str]:
    """把前端 data URL 保存为图片文件，返回图片 id 列表；超出数量或非法内容直接丢弃。"""
    saved: list[str] = []
    for raw in (data_urls or [])[:MAX_IMAGES_PER_MESSAGE]:
        m = _DATA_URL_RE.match((raw or "").strip())
        if not m:
            continue
        ext = _EXT_BY_TYPE[m.group(1).lower()]
        try:
            raw_bytes = base64.b64decode(m.group(2), validate=False)
        except (binascii.Error, ValueError):
            continue
        if not raw_bytes or len(raw_bytes) > MAX_IMAGE_BYTES or not _is_real_image(raw_bytes, ext):
            continue
        image_id = f"{uuid.uuid4().hex}{ext}"
        try:
            (user_dir(user) / image_id).write_bytes(raw_bytes)
        except OSError as e:
            log.warning("对话图片保存失败: %s", e)
            continue
        saved.append(image_id)
    return saved


def path_for(user: str, image_id: str) -> Path | None:
    """按当前用户目录定位图片文件；非法 id / 不存在返回 None。"""
    if not is_valid_id(image_id):
        return None
    fpath = user_dir(user) / image_id
    return fpath if fpath.is_file() else None


def media_type(fpath: Path) -> str:
    return _MEDIA_BY_EXT.get(fpath.suffix.lower(), "application/octet-stream")


def to_data_url(user: str, image_id: str) -> str | None:
    """图片 id 还原成 data URL，供多模态消息使用。"""
    fpath = path_for(user, image_id)
    if not fpath:
        return None
    try:
        raw = fpath.read_bytes()
    except OSError:
        return None
    return f"data:{media_type(fpath)};base64,{base64.b64encode(raw).decode()}"


def delete_ids(user: str, image_ids: list[str] | None):
    """删除消息关联的图片文件（会话删除/清空时调用）。"""
    for image_id in (image_ids or []):
        fpath = path_for(user, image_id)
        if not fpath:
            continue
        try:
            fpath.unlink()
        except OSError:
            log.warning("对话图片删除失败: %s", fpath)
