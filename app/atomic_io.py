"""原子写工具：JSON / 文本落盘的统一实现。

先写同目录临时文件并 fsync，再 os.replace 覆盖目标文件。
进程在写入中途被杀时，磁盘上的旧文件仍然完整可读，不会出现半截 JSON。
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def atomic_write_text(path, text: str):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass


def atomic_write_json(path, obj, indent: int = 2):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent))
