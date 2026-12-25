"""Run with python tests/test_personal_plugins.py in an isolated personal space."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(DA_DATA_DIR=tempfile.mkdtemp(prefix="personal-plugins-"),
                  DA_DOMAIN="personal", DA_LOGIN_USER="tester", DA_LOGIN_PASSWORD="test-only")
from fastapi.testclient import TestClient

import main
from app import plugins


def check():
    with TestClient(main.app) as client:
        assert client.get("/api/plugins").status_code == 401
        auth = client.post("/api/login", json={"username": "tester", "password": "test-only"}).json()
        client.headers["Authorization"] = "Bearer " + auth["token"]
        assert auth["plugins"] == {"kb": True, "finance": True, "sched": True, "media": False}
        # Stale settings must not restore a removed plugin.
        (main.config.DATA_DIR / "plugins.json").write_text('{"retired": true}', encoding="utf-8")
        assert client.get("/api/session").json()["plugins"] == auth["plugins"]
        assert client.put("/api/plugins/unknown", json={"enabled": True}).status_code == 404
        assert client.put("/api/plugins/kb", json={"enabled": "false"}).status_code == 422
        assert client.post("/api/finance/assets", json={"name": "demo", "amount": 100}).is_success
        assert client.post("/api/schedule/timelogs/start", json={"title": "test"}).is_success
        assert client.put("/api/plugins/sched", json={"enabled": False}).status_code == 409
        assert client.post("/api/schedule/timelogs/stop", json={}).is_success
        for key, group in main.engine.PLUGIN_TOOLS.items():
            for tool in group:
                assert main.engine.tool_enabled(tool["function"]["name"])
            assert client.put("/api/plugins/" + key, json={"enabled": False}).json()[key] is False
            for tool in group:
                assert not main.engine.tool_enabled(tool["function"]["name"])
        assert client.get("/api/session").json()["plugins"] == dict.fromkeys(plugins.ROUTES, False)
        for path in ["knowledge", "knowledge/overview", "rules", "finance/summary", "schedule",
                     "schedule/month", "schedule/timelogs", "schedule-notes"]:
            assert client.get("/api/" + path).status_code == 403
        assert client.post("/api/finance/assets", json={"name": "demo", "amount": 0}).status_code == 403
        assert client.post("/api/chat/stream", json={"message": "test", "scope": "schedule"}).status_code == 403
        with patch.object(main.engine, "kb") as kb, patch.object(main.engine, "sched") as sched, \
                patch.object(main.engine, "finance") as finance, patch.object(main.engine, "retrieval") as index:
            prompt = main.engine._build_system_prompt([], "", False, use_knowledge=False)
            assert "已关闭的插件" in prompt
            with patch.object(main.engine.llm, "stream_chat", return_value=[{"content": "ok"}]) as model:
                r = client.post("/api/chat/stream",
                                json={"message": "记住这条知识", "use_search": False})
                assert r.is_success and '"done": true' in r.text and "[DONE]" in r.text
                assert model.called and not model.call_args.kwargs["tools"]
            for service in (kb, sched, finance, index):
                assert not service.mock_calls
            for name in ["save_knowledge", "add_schedule", "finance_summary"]:
                call = {"function": {"name": name, "arguments": "{}"}, "id": "test"}
                result = list(main.engine._dispatch_tools([call]))
                assert "未执行" in result[0]["tool_msg"]["content"]
        for key in plugins.ROUTES:
            assert client.put("/api/plugins/" + key, json={"enabled": True}).json()[key]
        assert client.get("/api/finance/summary").json()["total_assets"] == 100
        with patch.object(main.config, "IS_ENTERPRISE", True):
            assert client.put("/api/plugins/finance", json={"enabled": True}).status_code == 404
            assert plugins.states() == {"kb": True, "finance": False, "sched": False, "media": False}
    print("Personal plugin checks passed")


if __name__ == "__main__":
    check()
