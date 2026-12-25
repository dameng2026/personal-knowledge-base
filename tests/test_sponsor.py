"""本地赞助资料、离线访问和插件范围。"""
import os
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(DA_DATA_DIR=tmp.name, DA_DOMAIN="personal", DA_LOGIN_USER="tester",
                  DA_LOGIN_PASSWORD=secrets.token_hex(), HF_HUB_OFFLINE="1")
from fastapi.testclient import TestClient
import main
from app import sponsor


with TestClient(main.app) as c, patch("socket.socket.connect", side_effect=AssertionError("network")):
    assert c.get("/api/sponsor").status_code == 401
    c.headers["Authorization"] = "Bearer " + main.sessions.create("guest", "member")
    assert c.get("/api/sponsor").status_code == 403
    c.headers["Authorization"] = "Bearer " + main.sessions.create("tester")
    data = c.get("/api/sponsor").json()
    assert data["visible"] and all(data["images"][key].startswith("data:image/")
                                   for key in ("poster", "personal", "qq"))
    with patch.object(sponsor.time, "time", return_value=data["expires"] + 1):
        assert "group" not in c.get("/api/sponsor").json()["images"]
    assert not (Path(tmp.name) / "sponsor-cache.json").exists()
    assert c.get("/api/market/catalog").status_code == 404
    assert c.post("/api/market/demo/buy", json={}).status_code == 404
    assert c.get("/api/review").status_code == 404
    assert set(c.get("/api/plugins").json()) == {"kb", "finance", "sched", "media"}
    assert c.put("/api/plugins/unknown", json={"enabled": True}).status_code == 404
print("local sponsor and built-in plugins passed")
