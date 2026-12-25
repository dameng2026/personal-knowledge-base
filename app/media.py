"""Personal media desk. Video bytes and platform sessions never enter this API."""
import base64
import io
import json
import re
import sqlite3
import zlib
from collections import Counter
from contextlib import contextmanager, closing
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

Platform = Literal["douyin", "bilibili", "xhs", "channels"]
Account = Annotated[str, Field(min_length=1, max_length=48)]
Count = Annotated[int, Field(ge=0, le=10**13, strict=True)]
HOSTS = {"douyin": ("douyin.com",), "bilibili": ("bilibili.com", "b23.tv"),
         "xhs": ("xiaohongshu.com", "xhslink.com"),
         "channels": ("weixin.qq.com", "weixin.com", "weixinbridge.com")}


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Work(Form):
    title: str = Field(min_length=1, max_length=100)
    caption: str = Field(default="", max_length=2000)
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0, strict=True, le=10**12)
    targets: dict[Platform, Account] = Field(min_length=1, max_length=4)


class Receipt(Form):
    revision: int = Field(ge=0)
    state: Literal["pending", "published", "failed"]
    url: str = Field(default="", max_length=1000)


class Metrics(Form):
    views: Count | None = None
    likes: Count | None = None
    comments: Count | None = None
    shares: Count | None = None
    favorites: Count | None = None

    @model_validator(mode="after")
    def has_value(self):
        if not any(v is not None for v in self.model_dump().values()):
            raise ValueError("至少需要一项数据")
        return self


class Audience(Form):
    platform: Platform
    account: Account
    followers: Count


RemoteId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Run = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{12,64}$")]


class Indicator(Form):
    group: str = Field(min_length=1, max_length=60)
    label: str = Field(min_length=1, max_length=80)
    value: float = Field(strict=True, ge=-1e15, le=1e15, allow_inf_nan=False)
    unit: str = Field(default="", max_length=10)
    period: str = Field(default="", max_length=60)


class RemoteWork(Form):
    remote_id: RemoteId
    title: str = Field(min_length=1, max_length=2000)
    metrics: Metrics | None = None
    published: int | None = Field(default=None, ge=1, le=10**10, strict=True)
    duration_ms: int | None = Field(default=None, ge=0, le=10**9, strict=True)
    indicators: list[Indicator] = Field(default_factory=list, max_length=80)


class Sync(Form):
    platform: Platform
    account: Account
    uid: str = Field(default="", max_length=128, pattern=r"^[\w.-]*$")
    followers: Count | None = None
    items: list[RemoteWork] = Field(default_factory=list, max_length=500)
    run: Run | None = None


class Insight(Form):
    run: Run
    account: Account
    remote_id: RemoteId
    cover: str = Field(default="", max_length=256000)
    indicators: list[Indicator] = Field(default_factory=list, max_length=1500)
    status: Literal["read", "partial", "unavailable", "login", "failed"]


def pack(indicators):
    return zlib.compress(json.dumps([i.model_dump() for i in indicators], ensure_ascii=False).encode())


def append_snapshot(con, post, values):
    """Cache a merged reading for the desk without changing the original sparse history."""
    row = con.execute("SELECT metrics FROM current_readings WHERE post=?", (post,)).fetchone()
    merged = json.loads(row[0]) if row else {}
    if not row:
        for old in con.execute("SELECT metrics FROM snapshots WHERE post=? ORDER BY id DESC", (post,)):
            for key, value in json.loads(old[0]).items():
                merged.setdefault(key, value)
            if len(merged) == 5:
                break
    merged.update(values)
    key = con.execute("INSERT INTO snapshots(post,metrics) VALUES(?,?)", (post, json.dumps(values))).lastrowid
    con.execute("INSERT OR REPLACE INTO current_readings(post,id,metrics) VALUES(?,?,?)",
                (post, key, json.dumps(merged)))


def store_sync(con, form):
    """Only append observed public records. Never promote a draft or change a receipt."""
    platform, account = form.platform, form.account
    key = (platform, account)
    prior = con.execute("SELECT uid FROM profiles WHERE platform=? AND account=?", key).fetchone()
    if prior and prior[0] and form.uid and prior[0] != form.uid:
        raise HTTPException(409, "同名账号标识不同，已停止同步，防止混入其他账号的数据")
    con.execute("""INSERT INTO profiles(platform,account,uid) VALUES(?,?,?)
                   ON CONFLICT(platform,account) DO UPDATE SET synced=CURRENT_TIMESTAMP,
                   uid=coalesce(nullif(excluded.uid,''),profiles.uid)""", (*key, form.uid))
    if form.run:
        con.execute("""INSERT OR IGNORE INTO media_runs(platform,account,run,followers,uid)
                        VALUES(?,?,?,?,?)""", (*key, form.run, form.followers, form.uid))
    if form.followers is not None:
        last = con.execute("SELECT followers FROM fans WHERE platform=? AND account=? ORDER BY id DESC LIMIT 1",
                           key).fetchone()
        if not last or last[0] != form.followers:
            con.execute("INSERT INTO fans(platform,account,followers) VALUES(?,?,?)", (*key, form.followers))

    candidates = con.execute("""SELECT p.id,p.url,w.title FROM posts p JOIN works w ON w.id=p.work
        WHERE platform=? AND account=? AND state='published'
        AND NOT EXISTS(SELECT 1 FROM sources s WHERE s.post=p.id)""", key).fetchall()
    titles = Counter(item.title for item in form.items)
    urls = {"douyin": "https://www.douyin.com/video/", "bilibili": "https://www.bilibili.com/video/",
            "xhs": "https://www.xiaohongshu.com/explore/"}
    stored, covered, recent = 0, [], []
    for item in form.items:
        identity = (*key, item.remote_id)
        row = con.execute("""SELECT post,state FROM sources s JOIN posts p ON p.id=s.post
                         WHERE s.platform=? AND s.account=? AND remote_id=?""", identity).fetchone()
        if row:
            if row["state"] != "published":
                continue
            post = row["post"]
        else:
            matches = [r for r in candidates if r["url"] and
                       urlsplit(r["url"]).path.rstrip("/").split("/")[-1] == item.remote_id]
            if not matches and titles[item.title] == 1:
                matches = [r for r in candidates if not r["url"] and r["title"] == item.title]
            if len(matches) == 1:
                post = matches[0]["id"]
                candidates.remove(matches[0])
            else:
                work = con.execute("""INSERT INTO works(title,caption,filename,size)
                                    VALUES(?,'','平台同步',0)""", (item.title,)).lastrowid
                link = urls[platform] + item.remote_id if platform in urls else ""
                post = con.execute("""INSERT INTO posts(work,platform,account,state,url)
                                    VALUES(?,?,?,'published',?)""", (work, *key, link)).lastrowid
            con.execute("INSERT INTO sources(platform,account,remote_id,post) VALUES(?,?,?,?)",
                        (*identity, post))
        values = item.metrics.model_dump(exclude_none=True) if item.metrics else {}
        if form.run:
            if con.execute("SELECT 1 FROM covers WHERE post=? AND at>datetime('now','-1 day')",
                           (post,)).fetchone():
                covered.append(item.remote_id)
            previous = con.execute("SELECT detail_at FROM observations WHERE post=? ORDER BY id DESC LIMIT 1",
                                   (post,)).fetchone()
            if previous and previous[0]:
                recent.append(item.remote_id)
            if not con.execute("""INSERT OR IGNORE INTO observations
                    (post,run,title,published,duration_ms,metrics,indicators) VALUES(?,?,?,?,?,?,?)""",
                    (post, form.run, item.title, item.published, item.duration_ms,
                     json.dumps(values), pack(item.indicators))).rowcount:
                continue
            con.execute("""UPDATE works SET title=? WHERE size=0 AND id=(
                        SELECT work FROM posts WHERE id=?)""", (item.title, post))
        if not values:
            continue
        last = con.execute("SELECT metrics FROM snapshots WHERE post=? ORDER BY id DESC LIMIT 1",
                           (post,)).fetchone()
        if not last or json.loads(last[0]) != values:
            append_snapshot(con, post, values)
            stored += 1
    return {"ok": True, "updated": stored, "covered": covered, "recent": recent}


def register(app, root, require_admin):
    api = APIRouter(prefix="/api/media", dependencies=[Depends(require_admin)])
    path = Path(root) / "media.sqlite"

    @contextmanager
    def db(write=False):
        with closing(sqlite3.connect(path, timeout=5)) as con, con:
            con.row_factory = sqlite3.Row
            con.executescript("""
                CREATE TABLE IF NOT EXISTS works(
                    id INTEGER PRIMARY KEY, title TEXT, caption TEXT, filename TEXT,
                    size INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS posts(
                    id INTEGER PRIMARY KEY, work INTEGER REFERENCES works(id),
                    platform TEXT, account TEXT, state TEXT DEFAULT 'pending',
                    url TEXT DEFAULT '', revision INTEGER DEFAULT 0, UNIQUE(work,platform));
                CREATE TABLE IF NOT EXISTS snapshots(
                    id INTEGER PRIMARY KEY, post INTEGER REFERENCES posts(id),
                    metrics TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS fans(
                    id INTEGER PRIMARY KEY, platform TEXT, account TEXT, followers INTEGER,
                    at TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE IF NOT EXISTS profiles(
                    platform TEXT, account TEXT, uid TEXT, synced TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(platform,account));
                CREATE TABLE IF NOT EXISTS sources(
                    platform TEXT, account TEXT, remote_id TEXT, post INTEGER UNIQUE,
                    PRIMARY KEY(platform,account,remote_id));
                CREATE INDEX IF NOT EXISTS snapshots_by_post ON snapshots(post,id);
                CREATE TABLE IF NOT EXISTS media_runs(
                    platform TEXT, account TEXT, run TEXT, followers INTEGER, uid TEXT,
                    at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(platform,account,run));
                CREATE TABLE IF NOT EXISTS observations(
                    id INTEGER PRIMARY KEY, post INTEGER REFERENCES posts(id), run TEXT,
                    at TEXT DEFAULT CURRENT_TIMESTAMP, title TEXT, published INTEGER,
                    duration_ms INTEGER, metrics TEXT, indicators BLOB,
                    detail BLOB, status TEXT, detail_at TEXT, UNIQUE(post,run));
                CREATE INDEX IF NOT EXISTS observations_by_post ON observations(post,id);
                CREATE INDEX IF NOT EXISTS observations_by_time ON observations(post,at);
                CREATE TABLE IF NOT EXISTS current_readings(
                    post INTEGER PRIMARY KEY, id INTEGER, metrics TEXT);
                CREATE TABLE IF NOT EXISTS covers(post INTEGER PRIMARY KEY REFERENCES posts(id),
                    jpeg BLOB NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
            """)
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con

    @api.get("")
    def overview(compact: bool = False):
        with db() as con:
            result = {key: [dict(row) for row in con.execute(query)] for key, query in (
                ("profiles", "SELECT platform,account,synced FROM profiles ORDER BY synced DESC,rowid DESC"),
                ("works", "SELECT * FROM works ORDER BY id DESC"),
                ("posts", """SELECT p.*,s.remote_id,o.published,o.duration_ms,o.at sampled,o.title remote_title,
                            o.status,o.detail_at,c.at cover_at
                            FROM posts p LEFT JOIN sources s ON s.post=p.id
                            LEFT JOIN covers c ON c.post=p.id
                            LEFT JOIN observations o ON o.id=(SELECT max(id) FROM observations WHERE post=p.id)
                            ORDER BY p.id DESC"""),
                ("fans", "SELECT * FROM fans ORDER BY id DESC"))}
            # Preserve retired platforms on disk, without offering them for distribution.
            for name in ("profiles", "posts", "fans"):
                result[name] = [r for r in result[name] if r["platform"] in HOSTS]
            active = {p["work"] for p in result["posts"]}
            result["works"] = [w for w in result["works"] if w["id"] in active]
            if compact:
                snapshots = []
                for post in result["posts"]:
                    if post["remote_id"]:
                        current = con.execute("""SELECT c.*,s.at FROM current_readings c
                            JOIN snapshots s ON s.id=c.id WHERE c.post=? AND
                            c.id=(SELECT MAX(id) FROM snapshots WHERE post=c.post)""", (post["id"],)).fetchone()
                        if current:
                            snapshots.append(dict(current))
                            continue
                    snapshots.extend(dict(r) for r in con.execute(
                        "SELECT * FROM snapshots WHERE post=? ORDER BY id DESC", (post["id"],)))
                result["snapshots"] = snapshots
            else:
                posts = {p["id"] for p in result["posts"]}
                result["snapshots"] = [dict(r) for r in con.execute("SELECT * FROM snapshots ORDER BY id DESC")
                                       if r["post"] in posts]
            return result

    @api.get("/posts/{post}/history")
    def history(post: int, before: int | None = None):
        with db() as con:
            rows = [dict(r) for r in con.execute("""SELECT s.* FROM snapshots s JOIN posts p ON p.id=s.post
                         WHERE s.post=? AND p.platform IN (?,?,?,?) AND s.id<?
                         ORDER BY s.id DESC LIMIT 101""", (post, *HOSTS, before or 2**63-1))]
            return {"items": rows[:100], "before": rows[99]["id"] if len(rows)>100 else None}

    @api.post("/sync")
    def sync(form: Sync):
        with db(write=True) as con:
            return store_sync(con, form)

    @api.post("/insights")
    def save_insight(form: Insight):
        jpeg = None
        if form.cover:
            try:
                jpeg = base64.b64decode(form.cover, validate=True)
            except ValueError:
                raise HTTPException(422, "封面解码失败")
            if not jpeg.startswith(b"\xff\xd8\xff") or not jpeg.endswith(b"\xff\xd9"):
                raise HTTPException(422, "封面必须为 JPEG")
        if form.status == "read" and not form.indicators:
            raise HTTPException(422, "缺少详情指标")
        with db(write=True) as con:
            row = con.execute("""SELECT o.id,o.post FROM observations o JOIN sources s ON s.post=o.post
                       JOIN posts p ON p.id=s.post WHERE s.platform='douyin' AND s.account=? AND s.remote_id=?
                       AND o.run=? AND p.state='published'""", (form.account, form.remote_id, form.run)).fetchone()
            if not row:
                raise HTTPException(409, "找不到对应的抖音采样记录")
            con.execute("""UPDATE observations SET detail=?,status=?,detail_at=CURRENT_TIMESTAMP
                        WHERE id=? AND (detail IS NULL OR status!='read')""",
                        (pack(form.indicators) if form.indicators else None, form.status, row["id"]))
            if jpeg:
                con.execute("""INSERT INTO covers(post,jpeg) VALUES(?,?)
                            ON CONFLICT(post) DO UPDATE SET jpeg=excluded.jpeg,at=CURRENT_TIMESTAMP""",
                            (row["post"], jpeg))
        return {"ok": True}

    @api.get("/covers/{post}")
    def cover(post: int):
        with db() as con:
            row = con.execute("SELECT jpeg FROM covers WHERE post=?", (post,)).fetchone()
            if not row:
                raise HTTPException(404, "封面尚未同步")
            return Response(row[0], media_type="image/jpeg",
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @api.get("/observations")
    def observations(platform: Platform | None = None, account: Account | None = None,
                     post: int | None = None, work: int | None = None,
                     days: int = Query(0, ge=0, le=3650), before: int | None = None,
                     limit: int = Query(50, ge=1, le=200), full: bool = True, chart: bool = False):
        """UTC collection window, newest first. Counters are levels, never additive across samples."""
        where, args = ["p.platform IN (?,?,?,?)"], list(HOSTS)
        for column, value in (("p.platform", platform), ("p.account", account),
                              ("o.post", post), ("p.work", work)):
            if value is not None:
                where.append(column + "=?")
                args.append(value)
        if days:
            where.append("o.at>=datetime('now',?)")
            args.append(f"-{days} days")
        # Keep the trend independent of the current page in the sample picker.
        window, params = " AND ".join(where), list(args)
        if before is not None:
            where.append("o.id<?")
            args.append(before)
        fields = ",o.indicators,o.detail" if full else ""
        sql = """SELECT o.id,o.post,p.work,p.platform,p.account,s.remote_id,o.run,o.at,o.title,
                 o.published,o.duration_ms,o.metrics,o.status,o.detail_at,r.followers,r.uid""" + fields + """
                 FROM observations o JOIN posts p ON p.id=o.post JOIN sources s ON s.post=o.post
                 JOIN media_runs r ON r.run=o.run AND r.account=p.account AND r.platform=p.platform
                 WHERE """ + " AND ".join(where) + " ORDER BY o.id DESC LIMIT ?"
        series = []
        with db() as con:
            rows = [dict(row) for row in con.execute(sql, (*args, limit + 1))]
            if chart and not full and post and days in (0, 7, 30):
                # Compare numeric readings from the same source. Detail panels can mix
                # periods and units, so fetch those separately for the chosen sample.
                for key, at, metrics, blob in con.execute(
                    """SELECT o.id,o.at,o.metrics,o.indicators FROM observations o
                       JOIN posts p ON p.id=o.post WHERE """ + window + " ORDER BY o.id DESC", params):
                    indicators = json.loads(zlib.decompress(blob)) if blob else []
                    series.append({"id": key, "at": at, "data": json.loads(metrics),
                                   "values": {i["label"]: i["value"] for i in indicators if not i.get("period")}})
            elif not full and post and 0 < days <= 30:
                series = [{"at": at, "data": json.loads(metrics)} for at, metrics in con.execute(
                    """SELECT o.at,o.metrics FROM observations o JOIN posts p ON p.id=o.post WHERE """
                    + window + " ORDER BY o.id DESC", params)]
        more = len(rows) > limit
        rows = rows[:limit]
        for row in rows:
            row["metrics"] = json.loads(row["metrics"])
            if full:
                for key in ("indicators", "detail"):
                    row[key] = json.loads(zlib.decompress(row[key])) if row[key] else []
        return {"items": rows, "before": rows[-1]["id"] if more else None, "series": series}

    @api.post("/works")
    def create(form: Work):
        with db() as con:
            key = con.execute("INSERT INTO works(title,caption,filename,size) VALUES(?,?,?,?)",
                              (form.title, form.caption, form.filename, form.size)).lastrowid
            con.executemany("INSERT INTO posts(work,platform,account) VALUES(?,?,?)",
                            [(key, p, name) for p, name in form.targets.items()])
            return {"id": key}

    @api.put("/posts/{key}")
    def receipt(key: int, form: Receipt):
        with db() as con:
            row = con.execute("""SELECT p.platform,w.size FROM posts p JOIN works w ON p.work=w.id
                                 WHERE p.id=?""", (key,)).fetchone()
            if not row or row["platform"] not in HOSTS:
                raise HTTPException(404, "分发记录不存在")
            if not row["size"]:
                raise HTTPException(409, "已同步作品的发布结果由平台提供")
            if form.url:
                try:
                    u = urlsplit(form.url)
                    valid = (u.scheme == "https" and not u.username and not u.password
                             and u.port in (None, 443) and "\\" not in form.url
                             and any(u.hostname == h or (u.hostname or "").endswith("." + h)
                                     for h in HOSTS[row["platform"]]))
                except ValueError:
                    valid = False
                if not valid:
                    raise HTTPException(422, "请填写该平台的 HTTPS 作品链接")
            if not con.execute("UPDATE posts SET state=?,url=?,revision=revision+1 WHERE id=? AND revision=?",
                               (form.state, form.url, key, form.revision)).rowcount:
                raise HTTPException(409, "记录已更新，请刷新后重试")
            return {"ok": True}

    @api.post("/posts/{key}/metrics")
    def snapshot(key: int, form: Metrics):
        with db() as con:
            row = con.execute("SELECT platform FROM posts WHERE id=? AND state='published'", (key,)).fetchone()
            if not row or row[0] not in HOSTS:
                raise HTTPException(409, "请先确认已发布")
            append_snapshot(con, key, form.model_dump(exclude_none=True))
            return {"ok": True}

    @api.post("/fans")
    def audience(form: Audience):
        with db() as con:
            con.execute("INSERT INTO fans(platform,account,followers) VALUES(?,?,?)",
                        (form.platform, form.account, form.followers))
            return {"ok": True}

    @api.get("/bridge.zip")
    def download(request: Request):
        # Bind the installed extension to the downloading site, including its exact port.
        host = request.url.hostname or ""
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or request.url.scheme not in ("http","https"):
            raise HTTPException(400, "请从个人知识库地址下载")
        origin = f"{request.url.scheme}://{host}"
        pattern = origin + "/*"
        if request.url.port and request.url.port != (443 if request.url.scheme=="https" else 80):
            origin += f":{request.url.port}"
        folder = Path(__file__).with_name("media_bridge")
        manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
        manifest["host_permissions"].append(pattern)
        manifest["content_scripts"] = [{"matches":[pattern], "include_globs":[origin+"/*"],
                                        "js":["client.js"]}]
        out = io.BytesIO()
        with ZipFile(out, "w", ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
            for name in ("worker.js", "popup.html", "popup.js", "adapters.js", "LICENSE",
                         "autosync.js", "client.js", "douyin.js"):
                z.write(folder / name, name)
        return Response(out.getvalue(), media_type="application/zip", headers={"Cache-Control":"no-store"})

    app.include_router(api)

