"""个人空间的功能开关。每个 DA_DATA_DIR 拥有独立设置，不影响企业实例。"""
import json
from threading import Lock

import config

# 功能 ID 同时用于导航、API 和模型工具。新功能需要显式登记其路由。
ROUTES = {
    "kb": ("/api/knowledge", "/api/rules"),
    "finance": ("/api/finance",),
    "sched": ("/api/schedule", "/api/schedule-notes"),
    "media": ("/api/media",),
}
_LOCK = Lock()


def for_path(path):
    return next((key for key, prefixes in ROUTES.items()
                 if any(path == p or path.startswith(p + "/") for p in prefixes)), None)


def states():
    if config.IS_ENTERPRISE:
        return {k: k == "kb" for k in ROUTES}
    try:
        data = json.loads((config.DATA_DIR / "plugins.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    # 损坏时禁止静默重启已停用的插件。
    if not isinstance(data, dict) or not all(type(v) is bool for v in data.values()):
        raise ValueError("插件设置损坏")
    return {key: data.get(key, key != "media") for key in ROUTES}


def set_enabled(key, enabled):
    if config.IS_ENTERPRISE or key not in ROUTES or type(enabled) is not bool:
        raise ValueError("未知插件或状态")
    with _LOCK:
        data = states()
        data[key] = enabled
        target = config.DATA_DIR / "plugins.json"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(target)
        return data
