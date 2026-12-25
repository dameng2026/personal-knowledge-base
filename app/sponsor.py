"""随个人版发布的赞助资料。无网络请求，不读取旧同步缓存。"""
import json
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

PROFILE = Path(__file__).with_suffix(".json")


def register(app, admin):
    @app.get("/api/sponsor")
    def read(request: Request):
        admin(request)
        profile = json.loads(PROFILE.read_bytes())
        if profile.get("expires", 0) <= time.time():
            profile.get("images", {}).pop("group", None)
        return JSONResponse(profile, headers={"Cache-Control": "no-store"})
