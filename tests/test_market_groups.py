import os, sys, tempfile, secrets, time, hashlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(
    DA_DATA_DIR=tempfile.mkdtemp(),
    DA_DOMAIN="personal",
    DA_LOGIN_USER="tester",
    DA_LOGIN_PASSWORD=secrets.token_hex(),
)
from app.knowledge import KnowledgeBase
from app.bulk_delete import BulkDeleteManager
from app import bulk_delete
from unittest.mock import patch
import config

with patch("secrets.token_bytes", return_value=b"\n" + b"x" * 31):
    assert bulk_delete._server_secret() == bulk_delete._server_secret()
    assert config.DELETE_TOKEN_KEY_FILE.stat().st_size == 32

k = KnowledgeBase()


class Index:
    def sync(self):
        pass


m = BulkDeleteManager(k, Index())
save = k._save_index
k._save_index = lambda: None
k.create_category("交叉 · 测试")
k.create_category("空主题")
for i in range(2001):
    k.add(
        ("关键词 " if i < 9 else "") + str(i) + " 阅读笔记",
        title=f"案例 · {i}",
        source_type="book" if i < 364 else "person",
        source_name="中国居民",
        category="交叉 · 测试" if i < 12 or 364 <= i < 402 else "其他",
    )
k._save_index = save
save()
a = "tester"
g = dict(kind="source", type="book", name="中国居民")
t = dict(kind="theme", name="交叉 · 测试")


def preview(*groups, **kw):
    return m.preview([], a, list(groups), **kw)


def commit(p):
    return m.confirm(p["op_id"], p["token"], p["data_version"], a)


def restore(p):
    q = m.restore_preview(p["op_id"], a)
    assert q["ok"] and not q["conflicts"], str(q)[:120]
    assert not m.restore_confirm(p["op_id"], q["token"], None, "bad")["ok"]
    return m.restore_confirm(p["op_id"], q["token"], None, a)


def digest():
    return {
        p.relative_to(config.DATA_DIR): hashlib.sha256(p.read_bytes()).digest()
        for d in (k.root, config.KNOWLEDGE_IMAGE_DIR)
        for p in d.rglob("*")
        if p.is_file() and p.suffix != ".json"
    }


assert not preview({})["ok"] and not preview(dict(kind="theme", name="空主题"))["ok"]
assert not preview(dict(kind="source", name="中国居民"))["ok"]
assert preview(g, q="关键词")["count"] == 9
p = preview(g, t)
assert p["count"] == 402 and p["duplicates"] == 12
kid = p["items"][0]["id"]
k.update(kid, title="新名称")
assert commit(p)["code"] == 409
k.update(kid, content="修改后的正文")
img = config.KNOWLEDGE_IMAGE_DIR / kid
img.mkdir(parents=True, exist_ok=True)
(img / "test.jpg").write_bytes(b"test")
orig = digest()
p = preview(g)
snapshot = m._snapshot
m._snapshot = lambda *args: (_ for _ in ()).throw(OSError())
assert not commit(p)["ok"] and digest() == orig
m._snapshot = snapshot
p = preview(g, t, action="both")
r = commit(p)
assert r["deleted"] == 402 and "交叉 · 测试" not in k.categories_dict()
assert (
    restore(p)["restored"] == 402
    and "交叉 · 测试" in k.categories_dict()
    and digest() == orig
)
p = preview(t, action="detach")
assert commit(p)["moved"] == 50 and len(k.all_entries()) == 2001
assert restore(p)["restored"] == 50 and digest() == orig
p = preview(dict(kind="type", type="book"), dict(kind="type", type="person"))
assert p["count"] == 2001 and commit(p)["status"] == "running"
for _ in range(600):
    op = next(i for i in m.list_ops(a) if i["op_id"] == p["op_id"])
    if op["status"] != "running":
        break
    time.sleep(0.1)
assert op["status"] == "executed" and not k.all_entries(), str(op.get("result"))[:300]
assert restore(p)["restored"] == 2001 and digest() == orig
print("PASS 9 / 364 + 50 - 12 / 2001, exact restoration")
