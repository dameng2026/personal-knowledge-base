"""隔离接口与重启回归。不得连接真实服务。"""

import os, sys, tempfile, secrets, json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(
    DA_DOMAIN="personal",
    DA_DATA_DIR=folder.name,
    DA_LOGIN_USER="editor",
    DA_LOGIN_PASSWORD=secrets.token_hex(),
    DA_APP_TITLE="第二大脑",
    HF_HUB_OFFLINE="1",
)
from fastapi.testclient import TestClient
import main, config
from app import bulk_delete as bulk
from app.retrieval import EmbeddingProvider, _HashEmbedder

EmbeddingProvider._instance = _HashEmbedder()
EmbeddingProvider.backend = "hash-embedder(降级)"
kb = main.kb
actor = config.LOGIN_USER


def check():
    with TestClient(main.app) as c:
        path = "/api/knowledge/bulk-delete"
        assert (
            c.get("/api/session").json()["app_title"] == main.app.title == "个人知识库"
        )
        assert c.post(path + "/preview", json={"ids": ["unknown"]}).status_code == 401
        token = main.sessions.create("guest", "member")
        c.headers["Authorization"] = "Bearer " + token
        for url in (
            path + "/preview",
            path,
            path + "/id/restore/preview",
            path + "/id/restore",
        ):
            assert c.post(url, json={}).status_code == 403
        c.headers["Authorization"] = "Bearer " + main.sessions.create(actor)
        kb.create_category("复查")
        kb.create_category("空白")
        ids = []
        for i, (st, name, cat) in enumerate(
            [
                ("book", "T · U", "复查"),
                ("person", "T · U", "其他"),
                ("other", "T · U", "复查"),
                ("other", "T · U", "其他"),
            ]
        ):
            ids.append(
                kb.add(
                    "正文 " + str(i),
                    title="原文 · " + str(i),
                    source_type=st,
                    source_name=name,
                    category=cat,
                )["id"]
            )
        assert c.delete("/api/data").status_code == 428
        assert c.delete("/api/knowledge/" + ids[0]).status_code == 428
        assert c.delete("/api/knowledge/categories/复查").status_code == 428
        for bad in [
            {},
            {"ids": []},
            {"groups": [{}]},
            {"groups": [{"kind": "theme", "name": "其他"}], "action": "both"},
            {"groups": [{"kind": "type", "type": "invalid"}]},
            {"q": "    "},
            {"conditions": [{}]},
        ]:
            assert c.post(path + "/preview", json=bad).status_code >= 400

        def req(body):
            r = c.post(path + "/preview", json=body)
            assert r.is_success
            return r.json()

        def confirm(p):
            return c.post(
                path,
                json={
                    **{k: p[k] for k in ("op_id", "token", "data_version")},
                    "confirmed": True,
                },
            )

        groups = [
            dict(kind="source", type="book", name="T · U"),
            dict(kind="type", type="book"),
            dict(kind="source", type="other", name="复查"),
        ]
        body = dict(groups=groups)
        p = req(body)
        assert {x["id"] for x in p["items"]} == {ids[0], ids[2]} and p[
            "duplicates"
        ] == 1
        assert (
            c.post(path + "/preview", json=dict(body, expected=ids)).status_code == 400
        )
        assert (
            c.post(
                path, json={k: p[k] for k in ("op_id", "token", "data_version")}
            ).status_code
            == 400
        )
        assert len(kb.all_entries()) == 4
        kb.update(ids[0], category="其他")
        assert confirm(p).status_code == 409
        p = req(body)
        kb.add("新增", title="新增条目", source_type="book", source_name="T · U")
        assert confirm(p).status_code == 409
        p = req(body)
        op = bulk._get(p["op_id"])
        op["scope"]["action"] = "both"
        op["scope_hash"] = bulk._hash(op["scope"])
        bulk._store(op)
        assert confirm(p).status_code == 403
        p = req(body)
        op = bulk._get(p["op_id"])
        op["expires_ts"] = 1
        bulk._store(op)
        assert confirm(p).status_code == 410
        p = req(body)
        with patch.object(
            main.bulk_delete_mgr, "_sync", side_effect=OSError("simulated")
        ):
            assert confirm(p).json()["status"] == "partial"
        assert set(x["id"] for x in kb.all_entries()) == {ids[1], ids[3]}
        op = bulk._get(p["op_id"])
        op["status"] = "running"
        bulk._store(op)
        kb.scan()
        main.bulk_delete_mgr.reconcile()
        assert bulk._get(p["op_id"])["status"] == "partial"
        assert confirm(p).json()["idempotent"]
        restore = path + "/" + p["op_id"] + "/restore"
        q = c.post(restore + "/preview", json={}).json()
        assert q["restore_count"] == 3
        assert c.post(restore, json={"token": q["token"]}).status_code == 428
        assert (
            c.post(
                restore, json={"token": q["token"], "ids": [ids[0]], "confirmed": True}
            ).status_code
            == 409
        )
        kb.update(ids[1], title="后来的更新")
        assert (
            c.post(restore, json={"token": q["token"], "confirmed": True}).status_code
            == 409
        )
        q = c.post(restore + "/preview", json={}).json()
        assert (
            c.post(restore, json={"token": q["token"], "confirmed": True}).json()[
                "restored"
            ]
            == 3
        )
        assert kb.get(ids[1])["title"] == "后来的更新"
        p = req(dict(groups=[dict(kind="theme", name="空白")], action="both"))
        assert confirm(p).is_success and "空白" not in kb.categories_dict()
        r = path + "/" + p["op_id"] + "/restore"
        q = c.post(r + "/preview", json={}).json()
        assert (
            c.post(r, json={"token": q["token"], "confirmed": True}).is_success
            and "空白" in kb.categories_dict()
        )
        assert main.retrieval.store.ids() == {e["id"] for e in kb.all_entries()}
        # 同 ID 多份主文件的历史冲突不能导致其他范围不可用。
        first = kb._entry_path(kb._index[ids[1]])
        other = first.with_name("同ID冲突.md")
        other.write_text(
            first.read_text(encoding="utf8").replace("category: 其他", "category: 复查")
            + "独立正文",
            encoding="utf8",
        )
        digest = other.read_bytes()
        assert bulk.data_version(kb)["count"] == 5
        assert not main.bulk_delete_mgr.preview([ids[1]], actor)["ok"]
        assert not main.bulk_delete_mgr.preview(
            [], actor, [dict(kind="theme", name="复查")], action="both"
        )["ok"]
        safe = req(dict(ids=[ids[3]]))
        assert confirm(safe).json()["deleted"] == 1 and other.read_bytes() == digest
        restore = path + "/" + safe["op_id"] + "/restore"
        rp = c.post(restore + "/preview", json={}).json()
        assert (
            c.post(restore, json={"token": rp["token"], "confirmed": True}).json()[
                "restored"
            ]
            == 1
        )
        assert other.read_bytes() == digest and first.exists()
        assert "token_digest" not in c.get(path + "/ops").text
        print(
            "PASS admin, cancel, stale, scope, expiry, interruption, empty definition, vector IDs"
        )


if __name__ == "__main__":
    check()
