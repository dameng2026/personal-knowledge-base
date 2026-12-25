from __future__ import annotations
import json
import logging
import threading
import time
from pathlib import Path

import config
from app.atomic_io import atomic_write_json

log = logging.getLogger("users")

_LOCK = threading.RLock()


class ProfileStore:
    """用户身份档案存储（用户自报的称呼/身份，与企业共享知识库隔离）。

    - 存于 DATA_DIR/user_profiles.json，key = username，value = {nickname, updated_at}。
    - 覆盖所有账号（含不在 users.json 中的管理者账号），与密码存储解耦。
    """

    def __init__(self, file_path: Path | None = None):
        self._file = file_path
        self._profiles: dict[str, dict] = {}
        self._load()

    def _load(self):
        if not self._file:
            return
        with _LOCK:
            try:
                if self._file.exists():
                    raw = self._file.read_text(encoding="utf-8")
                    data = json.loads(raw) if raw.strip() else {}
                    if isinstance(data, dict):
                        self._profiles = data
            except Exception as e:
                log.warning("身份档案文件读取失败，重建: %s", e)
                self._profiles = {}

    def _persist(self):
        if not self._file:
            return
        try:
            atomic_write_json(self._file, self._profiles)
        except Exception as e:
            log.warning("身份档案文件写入失败: %s", e)

    def get(self, username: str) -> dict:
        with _LOCK:
            return dict(self._profiles.get((username or "").strip(), {}))

    def set_nickname(self, username: str, nickname: str) -> dict:
        name = (username or "").strip()
        nick = (nickname or "").strip()[:30]
        if not name or not nick:
            return {}
        with _LOCK:
            rec = self._profiles.setdefault(name, {})
            rec["nickname"] = nick
            rec["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._profiles[name] = rec
            self._persist()
        log.info("更新用户身份称呼: %s -> %s", name, nick)
        return dict(rec)


profiles = ProfileStore(config.USER_PROFILES_FILE)
