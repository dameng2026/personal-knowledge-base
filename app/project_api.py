"""HTTP adapters for administrator management, REST and stateless MCP."""

import json
import re
import tempfile
import zipfile
import time
from collections import deque
from pathlib import Path
from threading import Lock

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from app import da_bridge, project_hub as hub

_lock = Lock()
_recent = {}
PRIVATE = {"Cache-Control": "no-store"}


def register(app, admin, username):
    def local(request):
        return bool(
            request.client
            and request.client.host in ("127.0.0.1", "::1", "testclient")
            and request.url.hostname in ("127.0.0.1", "::1", "localhost", "testserver")
        )

    def secure(request):
        if request.url.scheme != "https" and not local(request):
            raise HTTPException(403, "连接密钥仅可通过 HTTPS 或本机回环地址使用")

    @app.get("/share/bridge.py")
    def bridge():
        return FileResponse(Path(da_bridge.__file__), filename="da_bridge.py", media_type="text/plain")

    @app.get("/share/cli.py")
    def cli():
        return FileResponse(Path(__file__).with_name("da_cli.py"), filename="da_cli.py", media_type="text/plain")

    @app.post("/api/projects")
    def panel(request: Request, data: dict):
        admin(request)
        if data.get("cmd") == "key":
            secure(request)
        try:
            return JSONResponse(
                hub.panel(username(request), data, secure_link=request.url.scheme == "https"),
                headers=PRIVATE,
            )
        except hub.Problem as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.get("/api/projects/export/{project}")
    def export(request: Request, project: str):
        admin(request)
        try:
            archive = tempfile.SpooledTemporaryFile(max_size=4194304)
            with hub.transaction() as db, zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
                info = hub.space_info(db, project)
                docs = hub.rows(db, "SELECT * FROM docs WHERE p=? AND deleted=0", (project,))
                seen = set()
                for item in docs:
                    title = item["title"]
                    name = re.sub(r"[^\w .-]", "_", title)[:50]
                    path = "资料/" + title
                    if (
                        item["kind"] != "note"
                        or not title.lower().endswith(".md")
                        or not hub.safe_path(title)
                        or path.casefold() in seen
                    ):
                        path = item["kind"] + "/" + name + "_" + item["id"] + ".md"
                    seen.add(path.casefold())
                    item["file"] = path
                    out.writestr(item["file"], hub.body_for(item))
                for a in hub.rows(db, "SELECT * FROM assets WHERE p=?", (project,)):
                    file = hub.folder(project) / (a["hash"] + ".asset")
                    hub.need(not file.is_symlink() and hub.safe_path(a["path"]), "附件路径异常")
                    raw = file.read_bytes()
                    hub.need(hub.digest(raw) == a["hash"], "附件校验失败")
                    out.writestr("资料/" + a["path"], raw)
                out.writestr(
                    "project.json",
                    json.dumps(dict(project=info, docs=docs), ensure_ascii=False, indent=2),
                )
                hub.log(db, project, username(request), "export")
            from fastapi.responses import StreamingResponse

            def chunks():
                with archive:
                    archive.seek(0)
                    while chunk := archive.read(65536):
                        yield chunk

            return StreamingResponse(chunks(), media_type="application/zip", headers=PRIVATE)
        except hub.Problem as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def allow(request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "跨域请求被拒绝")
        secure(request)
        bearer = request.headers.get("authorization", "")
        if not bearer.startswith("Bearer da_share_") or len(bearer) > 160:
            raise HTTPException(401, "请使用独立密钥")
        now = time.monotonic()
        with _lock:
            ip = request.client.host
            if ip not in _recent and len(_recent) > 1024:
                _recent.pop(next(iter(_recent)))
            recent = _recent.setdefault(ip, deque(maxlen=180))
            if len(recent) >= 180 and now - recent[0] < 60:
                raise HTTPException(429, "请求过于频繁")
            recent.append(now)
        return bearer[7:]

    async def read_body(request):
        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > 900000:
                raise HTTPException(413, "请求内容过长")
        try:
            data = json.loads(buf)
            if isinstance(data, dict):
                return data
        except (ValueError, RecursionError):
            pass
        raise HTTPException(400, "需要 JSON 对象")

    @app.post("/share/pair")
    async def redeem(request: Request):
        secure(request)
        if request.headers.get("origin"):
            raise HTTPException(403, "仅允许工具客户端进行配对")
        data = await read_body(request)
        try:
            result = await run_in_threadpool(
                hub.redeem, data.get("code"), data.get("label"), local(request)
            )
            return JSONResponse(result, headers=PRIVATE)
        except hub.Problem as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.post("/share/v1/{cmd}")
    async def api(request: Request, cmd: str):
        key = allow(request)
        data = await read_body(request)
        try:
            result = await run_in_threadpool(hub.external, key, cmd, data)
            return JSONResponse(result, headers=PRIVATE)
        except hub.Problem as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @app.post("/share/mcp")
    async def mcp(request: Request):
        key = allow(request)
        data = await read_body(request)

        def call(name, args):
            try:
                return hub.external(key, name, args)
            except hub.Problem as exc:
                raise ValueError(str(exc)) from exc

        try:
            await run_in_threadpool(hub.external, key, "identify", {})
            reply = await run_in_threadpool(da_bridge.rpc, data, call)
            if reply is None:
                return Response(status_code=202)
            return JSONResponse(reply, headers=PRIVATE)
        except hub.Problem as exc:
            raise HTTPException(exc.status, str(exc)) from exc
