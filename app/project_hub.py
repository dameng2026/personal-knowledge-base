"""Personal project spaces. One transaction per operation, no DB or file writes at import."""

import hashlib
import base64
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import config
from app import plugins

LIBRARY = "library"  # Reserved namespace, never inserted into projects (UUIDs only).
KINDS = ("rule", "note", "handoff", "memory", "decision", "category")
ACCESS = ("read", "collect", "write", "manage")
SECRET = re.compile(
    r"(?i)-----BEGIN [^\n]*PRIVATE KEY|(?:password|passwd|api[_-]?key|token|密码|密钥)\s*[:=]\s*\S|Bearer\s+[a-z0-9._-]{12,}|(?:da_share_|da_pair_|sk-)[\w-]{12,}"
)


class Problem(Exception):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def need(ok, message, status=400):
    if not ok:
        raise Problem(message, status)


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def uid():
    return uuid.uuid4().hex


def field(data, name, limit=100, required=True):
    value = data.get(name, "")
    need(
        isinstance(value, str) and "\0" not in value and len(value) <= limit,
        "字段格式或长度错误 " + name,
    )
    if required:
        need(value.strip(), "请填写 " + name)
    if name != "body":
        need("\n" not in value and "\r" not in value, "字段不能换行")
        return value.strip()
    return value


def one(db, sql, args=()):
    row = db.execute(sql, args).fetchone()
    need(row is not None, "记录不存在或不属于当前项目", 404)
    return dict(row)


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def root():
    default = Path(config.DATA_DIR) / "shared_projects"
    p = Path(os.environ.get("DA_PROJECTS_DIR") or default)
    if p != default:
        need(p.is_absolute() and p.is_dir(), "自定义目录不可用，已暂停读写")
        need(
            not p.resolve().is_relative_to(config.KNOWLEDGE_BASE_DIR.resolve())
            and not p.resolve().is_relative_to(
                (Path(__file__).resolve().parents[1] / "static").resolve()
            ),
            "请选择独立的项目存储目录",
        )
        need((p / "registry.sqlite3").exists() or not any(p.iterdir()), "请选择空目录或已有项目库")
    need(not p.is_symlink(), "项目目录不可为链接")
    return p


def folder(project):
    base = root() / project
    need(not base.is_symlink() and base.resolve().parent == root().resolve(), "无效的项目目录")
    return base


@contextmanager
def transaction():
    need(not config.IS_ENTERPRISE and plugins.states()["kb"], "知识库已关闭", 403)
    base = root()
    base.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(base / "registry.sqlite3", timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='projects'").fetchone():
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
        yield db
        db.commit()
    finally:
        db.close()


SCHEMA = """
CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT,revision INTEGER,created INTEGER);
CREATE TABLE clients(id TEXT PRIMARY KEY,p TEXT,label TEXT,level TEXT,secret TEXT UNIQUE,
    flags TEXT,expires INTEGER,revoked INTEGER DEFAULT 0);
CREATE TABLE bindings(address TEXT PRIMARY KEY,p TEXT,description TEXT);
CREATE TABLE assets(p TEXT,path TEXT,hash TEXT,PRIMARY KEY(p,path));
CREATE TABLE docs(id TEXT PRIMARY KEY,p TEXT,kind TEXT,title TEXT,scope TEXT,category TEXT,
    version INTEGER,hash TEXT,updated INTEGER,author TEXT,deleted INTEGER DEFAULT 0);
CREATE INDEX docs_project ON docs(p,deleted,updated);
CREATE TABLE proposals(id TEXT PRIMARY KEY,p TEXT,author TEXT,payload TEXT,state TEXT,
    created INTEGER,result TEXT);
CREATE TABLE events(n INTEGER PRIMARY KEY,p TEXT,actor TEXT,action TEXT,ref TEXT,ts INTEGER);
CREATE TABLE requests(actor TEXT,rid TEXT,hash TEXT,result TEXT,PRIMARY KEY(actor,rid));
CREATE INDEX event_project ON events(p,n);
CREATE INDEX pending_project ON proposals(p,state)
"""


def log(db, p, actor, action, ref=""):
    db.execute(
        "INSERT INTO events(p,actor,action,ref,ts) VALUES(?,?,?,?,?)",
        (p, actor, action, ref, int(time.time())),
    )


def body_for(row):
    path = folder(row["p"]) / f"{row['id']}-{row['hash']}.md"
    need(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= 600000,
        "知识文件不可用，已停止返回该版本",
        409,
    )
    raw = path.read_bytes()
    need(digest(raw) == row["hash"], "检测到外部编辑，请先核对版本", 409)
    return raw.decode("utf-8")


def safe_path(path):
    return (
        path
        and not re.search(r'[\\:*?"<>|\x00-\x1f]', path)
        and all(x and not x.startswith(".") and x[-1] not in ". " for x in path.split("/"))
    )


def attachment(db, p, actor, data):
    path = field(data, "title", 180)
    need(
        safe_path(path)
        and Path(path).suffix.lower()
        in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".canvas", ".base"),
        "不支持该附件",
    )
    try:
        raw = base64.b64decode(field(data, "body", 7000000), validate=True)
    except ValueError as exc:
        raise Problem("附件编码错误") from exc
    need(len(raw) <= 5 * 1024 * 1024, "单个附件上限 5 MiB")
    h = digest(raw)
    old = rows(db, "SELECT hash FROM assets WHERE p=? AND path=?", (p, path))
    need(not old or old[0]["hash"] == h, "原路径已有其他版本，未覆盖", 409)
    d = folder(p)
    d.mkdir(mode=0o700, exist_ok=True)
    dest = d / (h + ".asset")
    if not dest.exists():
        with dest.open("xb") as f:
            f.write(raw)
    need(not dest.is_symlink() and digest(dest.read_bytes()) == h, "附件校验失败")
    db.execute("INSERT OR IGNORE INTO assets VALUES(?,?,?)", (p, path, h))
    log(db, p, actor, "attachment", h[:12])
    return dict(state="unchanged" if old else "saved")


def full(row):
    return {**row, "body": body_for(row)}


def record(db, p, data):
    kind = field(data, "kind")
    need(kind in KINDS, "无效记录类型")
    title = field(data, "title", 180)
    scope = field(data, "scope", 300, False).replace("\\", "/").strip("/")
    need(".." not in scope.split("/") and ":" not in scope, "请填写项目相对目录")
    category = field(data, "category", 100, False)
    op = data.get("operation", "add")
    need(op in ("add", "edit", "delete"), "不支持此操作")
    body = field(data, "body", 120000, op != "delete" and kind != "category")
    need(not SECRET.search("\n".join([title, scope, category, body])), "疑似包含凭据，禁止共享")
    if op != "add":
        old = one(db, "SELECT * FROM docs WHERE p=? AND id=? AND deleted=0", (p, field(data, "id")))
        need(
            kind == old["kind"] and data.get("version") == old["version"], "版本已变化，请重新核对", 409
        )
        body_for(old)
    else:
        old = None
    return dict(
        kind=kind,
        title=title,
        scope=scope,
        category=category,
        body=body,
        operation=op,
        id=old["id"] if old else "",
        version=old["version"] if old else 0,
    )


def publish(db, p, actor, data):
    item = record(db, p, data)
    body = item.pop("body")
    op = item.pop("operation")
    did = item["id"] or uid()
    kind, title, scope = item["kind"], item["title"], item["scope"]
    revision = item["version"] + 1
    now = int(time.time())
    if kind == "category":
        need(not item["category"] and not scope and len(title) <= 100, "分类名称过长或格式错误")
        if op != "add":
            old = one(db, "SELECT title FROM docs WHERE id=?", (did,))["title"]
            db.execute(
                "UPDATE docs SET category=?,version=version+1 WHERE p=? AND category=? AND deleted=0",
                (title if op == "edit" else "", p, old),
            )
    elif item["category"] and op != "delete":
        one(
            db,
            "SELECT id FROM docs WHERE p=? AND kind='category' AND title=? AND deleted=0",
            (p, item["category"]),
        )
    if op != "delete":
        same = rows(
            db,
            """SELECT * FROM docs WHERE p=? AND kind=? AND title=? AND scope=?
                      AND id<>? AND deleted=0""",
            (p, kind, title, scope, did),
        )
        for other in same:
            if op == "add" and body_for(other) == body and other["category"] == item["category"]:
                return dict(id=other["id"], version=other["version"], state="unchanged")
        need(not same or kind not in ("category", "rule"), "同名规则或分类已存在，请按版本更新", 409)
        base = folder(p)
        base.mkdir(mode=0o700, exist_ok=True)
        h = digest(body)
        file = base / f"{did}-{h}.md"
        if not file.exists():
            tmp = file.with_suffix("." + uid() + ".tmp")
            try:
                with tmp.open("xb") as fh:
                    fh.write(body.encode())
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, file)
            finally:
                tmp.unlink(missing_ok=True)
        db.execute(
            "INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,0)",
            (did, p, kind, title, scope, item["category"], revision, h, now, actor),
        )
        need(body_for(one(db, "SELECT * FROM docs WHERE id=?", (did,))) == body, "回读失败", 500)
    else:
        db.execute("UPDATE docs SET deleted=1,version=? WHERE p=? AND id=?", (revision, p, did))
    db.execute("UPDATE projects SET revision=revision+1 WHERE id=?", (p,))
    log(db, p, actor, op + ":" + kind, did)
    return dict(id=did, version=revision, state="deleted" if op == "delete" else "saved")


def space_info(db, p):
    if p == LIBRARY:
        revision = db.execute("SELECT COALESCE(SUM(version),0) FROM docs WHERE p=?", (p,)).fetchone()[0]
        return dict(id=LIBRARY, name="个人知识库", revision=revision)
    return one(db, "SELECT * FROM projects WHERE id=?", (p,))


def redeem(code, label, local):
    need(isinstance(code, str) and re.fullmatch(r"da_pair_[A-Za-z0-9_-]{48}", code), "配对码无效", 401)
    label = field({"label": label}, "label")
    need(not SECRET.search(label) and "da_pair_" not in label, "请仅填写工具名称")
    with transaction() as db:
        now = int(time.time())
        link = db.execute(
            "SELECT * FROM clients WHERE secret=? AND revoked=0 AND expires>? AND level IN ('link','link_local')",
            (digest(code), now),
        ).fetchone()
        need(link is not None, "配对码已使用、撤销或过期，请重新复制提示词", 401)
        need(local or link["level"] == "link", "请通过服务器的本机加密通道完成配对", 403)
        key = "da_share_" + secrets.token_urlsafe(36)
        db.execute(
            "UPDATE clients SET level='collect',label=?,secret=?,expires=? WHERE id=?",
            (label, digest(key), now + 90 * 86400, link["id"]),
        )
        log(db, LIBRARY, link["id"], "paired")
        return {"key": key, "client": link["id"]}


def workspace(db, actor, address, data, can_create):
    need(re.fullmatch("[a-f0-9]{64}", address), "需要本地目录身份摘要")
    prior = db.execute("SELECT p FROM bindings WHERE address=?", (address,)).fetchone()
    if prior:
        p = prior["p"]
    else:
        need(can_create, "该连接没有自动建立项目的权限", 403)
        name = field(data, "name")
        need(not SECRET.search(name) and "/" not in name and "\\" not in name, "只提交目录名称")
        p = uid()
        db.execute("INSERT INTO projects VALUES(?,?,0,?)", (p, name, int(time.time())))
        db.execute("INSERT INTO bindings VALUES(?,?,?)", (address, p, name))
    log(db, p, actor, "workspace" if prior else "create")
    return {"project": space_info(db, p), "created": not prior}


def board_rows(db, p, after=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='board'").fetchone():
        return []
    sql = """SELECT b.n,b.author,c.label,b.body,b.reply_to,b.ts FROM board b
             JOIN clients c ON b.author=c.id WHERE b.p=? """
    if after is None:
        return rows(db, sql + "ORDER BY b.n DESC LIMIT 30", (p,))[::-1]
    return rows(db, sql + "AND b.n>? ORDER BY b.n LIMIT 31", (p, after))


def board(db, p, actor, data, writable):
    need(p != LIBRARY, "留言需要项目编号")
    if "body" not in data:
        after = data.get("after")
        need(after is None or type(after) is int and 0 <= after < 2**63, "留言游标错误")
        messages = board_rows(db, p, after)
        return dict(items=messages[:30], more=len(messages) > 30)
    need(writable, "该连接没有留言权限", 403)
    body = field(data, "body", 4000)
    rid = field(data, "request_id")
    reply = data.get("reply_to")
    need(reply is None or type(reply) is int and 0 < reply < 2**63, "回复编号错误")
    need(not SECRET.search(body + "\n" + rid), "疑似包含凭据，禁止留言")
    db.execute("""CREATE TABLE IF NOT EXISTS board(n INTEGER PRIMARY KEY,p TEXT,author TEXT,
            rid TEXT,body TEXT,reply_to INTEGER,ts INTEGER,UNIQUE(author,rid))""")
    db.execute("CREATE INDEX IF NOT EXISTS board_project ON board(p,n)")
    if reply is not None:
        one(db, "SELECT n FROM board WHERE n=? AND p=?", (reply, p))
    db.execute(
        "INSERT OR IGNORE INTO board(p,author,rid,body,reply_to,ts) VALUES(?,?,?,?,?,?)",
        (p, actor, rid, body, reply, int(time.time())),
    )
    r = one(db, "SELECT * FROM board WHERE author=? AND rid=?", (actor, rid))
    need((r["p"], r["body"], r["reply_to"]) == (p, body, reply), "不要复用不同留言的请求编号", 409)
    return dict(n=r["n"], state="posted")


def panel(actor, data, *, secure_link=False):
    cmd = field(data, "cmd")
    p = field(data, "project", required=False)
    with transaction() as db:
        if cmd == "invite":
            need(p == LIBRARY and data.get("authorize_library") is True, "请明确授权全库配对", 403)
            code = "da_pair_" + secrets.token_urlsafe(36)
            cid = uid()
            flags = json.dumps(dict(personal=True, preferences=True, collaboration=True))
            db.execute(
                "INSERT INTO clients VALUES(?,?,?,?,?,?,?,0)",
                (
                    cid,
                    p,
                    "等待工具配对",
                    "link" if secure_link else "link_local",
                    digest(code),
                    flags,
                    int(time.time()) + 600,
                ),
            )
            log(db, p, actor, "invite", cid)
            return {"code": code, "client": cid}
        if cmd == "create":
            p = uid()
            db.execute(
                "INSERT INTO projects VALUES(?,?,0,?)", (p, field(data, "name"), int(time.time()))
            )
            log(db, p, actor, "create")
            return {"id": p}
        if cmd == "projects":
            return rows(db, "SELECT * FROM projects ORDER BY created DESC,rowid DESC")
        project = space_info(db, p)
        need(p != LIBRARY or cmd not in ("rename", "unbind"), "请选择具体项目")
        if cmd == "overview":
            clients = rows(
                db,
                "SELECT id,p,label,level,flags,expires,revoked FROM clients WHERE p=? OR p=? OR ?=? ORDER BY rowid DESC",
                (p, LIBRARY, p, LIBRARY),
            )
            pending = rows(
                db,
                """SELECT id,p,author,created,json_extract(payload,'$.title') AS title
                           FROM proposals WHERE (p=? OR ?=?) AND state='pending' ORDER BY created DESC""",
                (p, p, LIBRARY),
            )
            return dict(
                project=project,
                board=board_rows(db, p) if p != LIBRARY else [],
                clients=clients,
                pending=pending,
                storage="自定义目录"
                if os.environ.get("DA_PROJECTS_DIR")
                else "数据目录 / shared_projects",
                assets=rows(db, "SELECT path FROM assets WHERE p=?", (p,)),
                bindings=rows(db, "SELECT * FROM bindings WHERE p=?", (p,)),
                docs=rows(db, "SELECT * FROM docs WHERE p=? AND deleted=0 ORDER BY updated DESC", (p,)),
                events=rows(
                    db, "SELECT * FROM events WHERE p=? OR ?=? ORDER BY n DESC LIMIT 40", (p, p, LIBRARY)
                ),
            )
        if cmd == "get":
            return full(
                one(db, "SELECT * FROM docs WHERE p=? AND id=? AND deleted=0", (p, field(data, "id")))
            )
        if cmd == "rename":
            db.execute("UPDATE projects SET name=? WHERE id=?", (field(data, "name"), p))
        elif cmd == "key":
            level = field(data, "level")
            need(level in ACCESS, "请选择权限")
            key = "da_share_" + secrets.token_urlsafe(36)
            flags = {f: data.get(f) is True for f in ("personal", "preferences")}
            if p == LIBRARY:
                need(data.get("authorize_library") is True, "请明确授权工具访问整个个人知识库", 403)
                flags = dict(personal=True, preferences=True, collaboration=level in ("write", "manage"))
            client = uid()
            db.execute(
                "INSERT INTO clients VALUES(?,?,?,?,?,?,?,0)",
                (
                    client,
                    p,
                    field(data, "label"),
                    level,
                    digest(key),
                    json.dumps(flags),
                    int(time.time()) + 90 * 86400,
                ),
            )
            log(db, p, actor, cmd, client)
            return {"key": key, "client": client}
        elif cmd == "revoke":
            cid = field(data, "id")
            need(
                db.execute("UPDATE clients SET revoked=1 WHERE id=? AND p=?", (cid, p)).rowcount,
                "连接不存在",
            )
            db.execute(
                "UPDATE proposals SET state='revoked' WHERE author=? AND state='pending'",
                (cid,),
            )
            log(db, p, actor, cmd, cid)
            return {"ok": True}
        elif cmd == "unbind":
            addr = field(data, "address")
            need(
                db.execute("DELETE FROM bindings WHERE address=? AND p=?", (addr, p)).rowcount,
                "绑定不存在",
            )
            db.execute("UPDATE clients SET revoked=1 WHERE p=?", (p,))
            db.execute("UPDATE proposals SET state='revoked' WHERE p=? AND state='pending'", (p,))
        elif cmd == "save":
            return publish(db, p, actor, data)
        elif cmd == "attachment":
            return attachment(db, p, actor, data)
        elif cmd in ("preview", "accept", "reject"):
            sid = field(data, "id")
            row = one(db, "SELECT * FROM proposals WHERE id=? AND p=? AND state='pending'", (sid, p))
            payload = json.loads(row["payload"])
            if cmd == "preview":
                current = None
                if payload["id"]:
                    r = rows(
                        db, "SELECT * FROM docs WHERE id=? AND p=? AND deleted=0", (payload["id"], p)
                    )
                    current = full(r[0]) if r else None
                return dict(proposed=payload, current=current, revision=project["revision"])
            result = {}
            if cmd == "accept":
                need(data.get("revision") == project["revision"], "预览已过期，请重新审核", 409)
                one(
                    db,
                    "SELECT id FROM clients WHERE id=? AND revoked=0 AND expires>?",
                    (row["author"], time.time()),
                )
                result = publish(db, p, row["author"], payload)
            db.execute(
                "UPDATE proposals SET state=?,result=? WHERE id=?", (cmd, json.dumps(result), sid)
            )
            log(db, p, actor, cmd, sid)
            return {"ok": True, "result": result}
        else:
            raise Problem("未知操作")
        log(db, p, actor, cmd)
        return {"ok": True}


def personal_items(flags, whole):
    """Only current knowledge and the owner's effective memories. No account/session dumps."""
    from app.knowledge import parse_front_matter

    if whole and config.USER_PROFILES_FILE.is_file():
        profiles = json.loads(config.USER_PROFILES_FILE.read_text(encoding="utf-8"))
        nickname = profiles.get(config.LOGIN_USER, {}).get("nickname")
        if nickname:
            yield dict(id="profile", source="profile", title="个人资料 · 称呼", body=nickname)
    mem = config.DATA_DIR / "memories.json"
    if flags["preferences"] and mem.exists():
        today = date.today().isoformat()
        for mid, row in json.loads(mem.read_text(encoding="utf-8"))["items"].items():
            if (
                row.get("owner") == config.LOGIN_USER
                and row.get("status") == "active"
                and (whole or (row.get("type") == "preference" and not row.get("sensitive")))
                and (not row.get("valid_from") or row["valid_from"][:10] <= today)
                and (not row.get("valid_to") or row["valid_to"][:10] >= today)
            ):
                if not whole:
                    yield dict(id=mid, title="个人偏好", body=row["content"])
                    continue
                yield dict(
                    id=mid,
                    source="memory",
                    title="个人偏好" if row["type"] == "preference" else "长期记忆",
                    category=row["type"],
                    body=row["content"],
                    tags=row.get("tags", []),
                )
    base = config.KNOWLEDGE_BASE_DIR.resolve()
    if flags["personal"] and config.INDEX_FILE.exists():
        index = json.loads(config.INDEX_FILE.read_text(encoding="utf-8"))
        for kid, item in index.items():
            if item.get("domain", "personal" if whole else "") != "personal" or item.get("deprecated"):
                continue
            file = (base / item["file"].replace("\\", "/")).resolve()
            if not file.is_relative_to(base) or file.suffix.lower() != ".md" or not file.is_file():
                continue
            meta, body = parse_front_matter(file.read_text(encoding="utf-8"))
            if (
                meta.get("deprecated")
                or meta.get("domain", "personal") != "personal"
                or (meta.get("id") or (whole and file.stem)) != kid
            ):
                continue
            extra = (
                {
                    k: item[k]
                    for k in ("images", "type", "tags", "source_name", "importance", "updated_at")
                    if k in item
                }
                if whole
                else {}
            )
            if whole:
                extra["source"] = "knowledge"
            yield dict(
                id=kid, title=item["title"], category=item["category"], body=body.strip(), **extra
            )


def search_library(db, flags, whole, data):
    query = field(data, "query", 120, False).casefold()
    offset = data.get("offset", 0)
    need(type(offset) is int and offset >= 0, "分页参数错误")

    def candidates():
        yield from personal_items(flags, whole)
        if whole:
            # Rank all personal sources before any project, including across page boundaries.
            for is_project in (0, 1):
                for row in db.execute(
                    """SELECT d.*,p.name AS project_name FROM docs d
                        LEFT JOIN projects p ON p.id=d.p WHERE d.deleted=0 AND (d.p<>?)=? ORDER BY d.rowid""",
                    (LIBRARY, is_project),
                ):
                    yield dict(full(dict(row)), source="shared")
                for row in db.execute(
                    "SELECT p,path,hash FROM assets WHERE (p<>?)=? ORDER BY rowid", (LIBRARY, is_project)
                ):
                    yield dict(
                        id="asset-" + row["hash"], p=row["p"], title=row["path"], source="attachment"
                    )

    items = []
    for item in candidates():
        if query and not any(
            query in str(item.get(k, "")).casefold()
            for k in ("title", "category", "body", "tags", "source_name", "project_name", "type", "kind")
        ):
            continue
        if offset:
            offset -= 1
            continue
        items.append(item)
        if len(items) > 10:
            break
    return {"items": items[:10], "more": len(items) > 10}


def library_get(db, flags, ref):
    if re.fullmatch("asset-[a-f0-9]{64}", ref):
        row = one(db, "SELECT p,path,hash FROM assets WHERE hash=?", (ref[6:],))
        file = folder(row["p"]) / (row["hash"] + ".asset")
        need(
            file.is_file() and not file.is_symlink() and file.stat().st_size <= 5 * 1024 * 1024,
            "附件不可用",
            409,
        )
        raw = file.read_bytes()
        need(digest(raw) == row["hash"], "附件校验失败", 409)
        return dict(id=ref, title=row["path"], base64=base64.b64encode(raw).decode("ascii"))
    docs = rows(db, "SELECT * FROM docs WHERE id=? AND deleted=0", (ref,))
    if docs:
        return full(docs[0])
    for item in personal_items(flags, True):
        if item["id"] == ref:
            return item
    raise Problem("未找到生效资料", 404)


def external(key, cmd, data):
    need(key.startswith("da_share_") and len(key) < 150, "需要独立连接密钥", 401)
    with transaction() as db:
        cur = db.execute(
            "SELECT * FROM clients WHERE secret=? AND revoked=0 AND expires>?",
            (digest(key), time.time()),
        ).fetchone()
        need(cur is not None, "密钥无效、已撤销或过期", 401)
        p, actor = cur["p"], cur["id"]
        whole = p == LIBRARY
        need(whole or data.get("project", p) == p, "项目不匹配", 403)
        if whole and "project" in data:
            p = field(data, "project")
        project = space_info(db, p)
        flags = json.loads(cur["flags"])
        address = field(data, "address", required=False)
        collaboration = flags.get("collaboration") is True
        if cmd == "workspace":
            need(whole and p == LIBRARY, "请使用全库连接定位开发目录", 403)
            return workspace(db, actor, address, data, collaboration)
        if cmd == "identify":
            return {"project": project, "level": cur["level"], "client": actor}
        if cmd == "bind":
            need(p != LIBRARY, "绑定开发目录时请选择具体项目")
            need(re.fullmatch("[a-f0-9]{64}", address), "工作区标识错误")
            db.execute(
                "INSERT OR IGNORE INTO bindings VALUES(?,?,?)", (address, p, field(data, "description"))
            )
            need(
                one(db, "SELECT p FROM bindings WHERE address=?", (address,))["p"] == p,
                "此工作区已绑定其他项目，请到原项目核对",
                409,
            )
            log(db, p, actor, cmd)
            return {"project": project}
        if address:
            one(db, "SELECT p FROM bindings WHERE address=? AND p=?", (address, p))
        ref = field(data, "id", required=False)
        if cmd == "board":
            res = board(db, p, actor, data, collaboration)
        elif cmd == "context":
            scope = field(data, "scope", 300, False).replace("\\", "/").strip("/")
            need(".." not in scope.split("/"), "相对路径无效")
            records = rows(
                db,
                """SELECT * FROM docs WHERE p=? AND deleted=0 AND
                    kind IN ('rule','memory','handoff') ORDER BY updated DESC,rowid DESC""",
                (p,),
            )

            def applies(r):
                return not r["scope"] or (scope + "/").startswith(r["scope"] + "/")

            selected = [r for r in records if applies(r)]
            rules = [full(r) for r in selected if r["kind"] == "rule"]
            res = dict(
                project=project,
                rules=rules,
                rule_count=len(rules),
                memories=[full(r) for r in selected if r["kind"] == "memory"][:8],
                handoffs=[full(r) for r in selected if r["kind"] == "handoff"][:3],
            )
            if p == LIBRARY:
                from app.knowledge import _load_category_store

                res["projects"] = rows(db, "SELECT * FROM projects ORDER BY created DESC,rowid DESC")
                res["categories"] = _load_category_store()
                res["access"] = cur["level"]
                res["search"] = (
                    "使用 da_personal_search 按需检索个人资料、有效记忆、知识正文和所有项目，空查询可分页浏览。"
                )
            else:
                res["board"] = board_rows(db, p)[-5:]
            ref = str(project["revision"])
        elif cmd == "list":
            kind = field(data, "kind", required=False)
            query = field(data, "query", 120, False).casefold()
            offset = data.get("offset", 0)
            need(type(offset) is int and offset >= 0, "分页参数错误")
            items = rows(
                db,
                "SELECT * FROM docs WHERE (p=? OR ?=?) AND deleted=0 ORDER BY (p<>?),updated DESC,rowid DESC",
                (p, p, LIBRARY, LIBRARY),
            )
            items = [
                r
                for r in items
                if (not kind or r["kind"] == kind)
                and (
                    not query
                    or query in (r["title"] + "\n" + r["category"] + "\n" + body_for(r)).casefold()
                )
            ]
            res = {"items": items[offset : offset + 50], "more": len(items) > offset + 50}
        elif cmd == "personal_search":
            need(any(flags.values()), "未授权个人库", 403)
            res = search_library(db, flags, whole, data)
        elif cmd == "get":
            res = (
                library_get(db, flags, ref)
                if p == LIBRARY
                else full(one(db, "SELECT * FROM docs WHERE p=? AND id=? AND deleted=0", (p, ref)))
            )
        elif cmd == "receipt":
            r = one(
                db,
                "SELECT state,result FROM proposals WHERE (p=? OR ?=?) AND id=? AND author=?",
                (p, p, LIBRARY, ref, actor),
            )
            res = dict(state=r["state"], result=json.loads(r["result"]))
        elif cmd == "submit":
            level = cur["level"]
            need(level != "read", "该连接只读", 403)
            rid = field(data, "request_id")
            fingerprint = digest(json.dumps(data, sort_keys=True))
            prior = rows(db, "SELECT * FROM requests WHERE actor=? AND rid=?", (actor, rid))
            if prior:
                need(prior[0]["hash"] == fingerprint, "请勿复用不同内容的请求编号", 409)
                return json.loads(prior[0]["result"])
            payload = record(db, p, data)
            need(
                level == "manage" or (payload["operation"] == "add" and payload["kind"] != "category"),
                "该连接无管理权限",
                403,
            )
            # Only inert append-only work logs can be published by a write-scoped agent.
            if (
                level in ("write", "manage")
                and payload["operation"] == "add"
                and payload["kind"] == "handoff"
                and not SECRET.search(payload["body"])
            ):
                res = publish(db, p, actor, payload)
            else:
                encoded = json.dumps(payload, sort_keys=True)
                same = rows(
                    db,
                    "SELECT id FROM proposals WHERE p=? AND author=? AND payload=? AND state='pending'",
                    (p, actor, encoded),
                )
                sid = same[0]["id"] if same else uid()
                if not same:
                    db.execute(
                        "INSERT INTO proposals VALUES(?,?,?,?,?,?,?)",
                        (sid, p, actor, encoded, "pending", int(time.time()), "{}"),
                    )
                res = dict(state="pending", id=sid)
            ref = res["id"]
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,?)", (actor, rid, fingerprint, json.dumps(res))
            )
        else:
            raise Problem("未知工具", 404)
        log(db, p, actor, cmd, ref if cmd == "context" or re.fullmatch("[a-f0-9]{32}", ref) else "")
        return res
