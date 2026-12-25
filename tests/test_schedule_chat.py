"""个人版日程对话回归。仅使用临时数据和模拟模型。"""
import json
import logging
import os
import secrets
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sandbox = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
user = "schedule-tester"
os.environ.update(DA_DATA_DIR=sandbox.name, DA_DOMAIN="personal",
                  DA_LOGIN_USER=user, DA_LOGIN_PASSWORD=secrets.token_hex(20),
                  AI_ACTION_GATE="1", HF_HUB_OFFLINE="1")
logging.disable(logging.CRITICAL)
from fastapi.testclient import TestClient
import main
from app import actions, schedule_intent


def call(tool, **args):
    return {"function": {"name": tool, "arguments": json.dumps(args)}}


class ScheduleChat(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.model = stack.enter_context(patch.object(main.llm, "stream_chat"))
        stack.enter_context(patch.object(main.llm, "chat", return_value=None))
        stack.enter_context(patch.object(main.llm, "chat_text", return_value=""))
        stack.enter_context(patch("app.chat_engine.search_web", return_value=[]))
        self.client = stack.enter_context(TestClient(main.app))
        token = self.client.post("/api/login", json={"username": user,
            "password": os.environ["DA_LOGIN_PASSWORD"]}).json()["token"]
        self.client.headers["Authorization"] = "Bearer " + token
        self.cid = main.history.ensure_conversation(user, scope="schedule")
        self.today = main.sched.today()
        self.tomorrow = (datetime.now() + timedelta(days=1)).date().isoformat()

    def send(self, text, *tools, stream=False, scope="schedule", **extra):
        for n, tc in enumerate(tools):
            tc.update(index=n, id=f"call{n}")
        chunks = [[{"tool_calls": tools}]] if tools else []
        self.model.side_effect = chunks + [[{"content": "示例回答"}]] * 4
        r = self.client.post("/api/chat" + ("/stream" if stream else ""),
            json=dict(message=text, scope=scope, use_knowledge=False, use_search=False,
                      conversation_id=self.cid, **extra))
        self.assertEqual(r.status_code, 200)
        if not stream:
            return r.json()
        events = [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: {")]
        self.assertTrue(events[-1].get("done"), events)
        return events[-1]

    def seed(self, ask, proposal):
        main.history.append(user, self.cid, "user", ask)
        main.history.append(user, self.cid, "assistant", proposal)

    def test_schedule_visits_are_independent_of_main_chat(self):
        primary = self.client.post("/api/conversations", json={"title":"讨论日程"}).json()["id"]
        latest = self.client.get("/api/history").json()["conversation_id"]
        self.cid = None
        first = self.send("今天新增日程：检查设备", stream=True)["conversation_id"]
        second = self.send("今天新增日程：核对清单")["conversation_id"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.client.get("/api/history").json()["conversation_id"], latest)
        ids = {item["id"] for item in self.client.get("/api/conversations").json()["items"]}
        self.assertIn(primary, ids)
        self.assertTrue(ids.isdisjoint({first, second}))
        for cid, title in [(first, "检查设备"), (second, "核对清单")]:
            params = {"conversation_id": cid}
            self.assertEqual(self.client.get("/api/history", params=params).status_code, 404)
            messages = self.client.get("/api/schedule/chat/history", params=params).json()["messages"]
            self.assertEqual([m["content"] for m in messages if m["role"] == "user"],
                             ["今天新增日程：" + title])
        self.assertEqual(self.client.get("/api/schedule/chat/history",
                         params={"conversation_id":primary}).status_code, 404)

    def test_tomorrow(self):
        out = self.send("帮我增加明日日程：散步", call("add_schedule", date=self.today, title="散步"))
        self.assertTrue(any(i["title"] == "散步" for i in main.sched.list(self.tomorrow)), out)
        self.assertFalse(out.get("pending_actions"))
        self.assertIn(self.tomorrow, out["response"])

    def test_followup(self):
        self.seed("明天的日程还要加一条投简历", "建议明天上午投简历。回复「写入」或「加进明天」。")
        out = self.send("写入", call("add_schedule", date=self.today, title="投简历", quadrant="q1"),
                        stream=True, scope_date=self.today)
        self.assertTrue(any(i["title"] == "投简历" for i in main.sched.list(self.tomorrow)), out)
        self.assertFalse(out.get("pending_actions"))

    def test_move(self):
        ids = [main.sched.add("任务"+str(i), day=self.today)["id"] for i in range(4)]
        self.seed("今天的四项日程怎么调整？", "建议把这四项日程移到明天，回复「按这个移」。")
        out = self.send("按这个移动", *(call("update_schedule", sid=s, date=self.today) for s in ids), stream=True)
        self.assertEqual(len(out["pending_actions"]), 1)
        self.assertEqual(len(out["pending_actions"][0]["args"]["items"]), 4)
        self.assertTrue(all(x["args"]["date"] == self.tomorrow for x in out["pending_actions"]))
        self.assertTrue(all(main.sched.date_of(s) == self.today for s in ids))
        aid = out["pending_actions"][0]["id"]
        self.assertTrue(self.client.post(f"/api/ai/actions/{aid}/confirm").json()["ok"])
        self.assertTrue(all(main.sched.date_of(s) == self.tomorrow for s in ids))
        self.assertFalse(self.client.post(f"/api/ai/actions/{aid}/confirm").json()["ok"])

    def test_stale_moves(self):
        ids = [main.sched.add("待调整"+str(i), day=self.today)["id"] for i in range(2)]
        out = self.send("把今天的日程移到明天", *(call("update_schedule", sid=s, date=self.tomorrow) for s in ids))
        aid = out["pending_actions"][0]["id"]
        main.sched.update(ids[0], note="新内容")
        self.assertFalse(self.client.post(f"/api/ai/actions/{aid}/confirm").json()["ok"])
        self.assertTrue(all(main.sched.date_of(s) == self.today for s in ids))

    def test_time_everywhere(self):
        for scope in ("chat", "schedule", "finance"):
            self.cid = main.history.ensure_conversation(user, scope=scope)
            self.send("现在几点", stream=scope != "chat", scope=scope)
            rows = main.history.get(user, self.cid)
            stamp = rows[-1]["turn_started_at"]
            self.assertEqual(stamp, rows[-2]["turn_started_at"])
            self.assertIsNotNone(datetime.fromisoformat(stamp).tzinfo)
            system = self.model.call_args.args[0][0]["content"]
            self.assertIn(stamp.replace("T", " "), system)
            self.assertIn(self.tomorrow, system)

    def test_model_bad_date_and_immutable_card(self):
        self.cid = main.history.ensure_conversation(user, scope="chat")
        out = self.send("明天新增两条日程：爬山和写作",
                        call("add_schedule_batch", date=self.today, items=[dict(title="爬山"),dict(title="写作")]),
                        scope="chat")
        card, = out["pending_actions"]
        self.assertEqual(card["args"]["date"], self.tomorrow)
        self.assertTrue(self.client.post("/api/ai/actions/"+card["id"]+"/confirm").json()["ok"])
        self.assertTrue(any(i["title"] == "写作" for i in main.sched.list(self.tomorrow)))

    def test_duplicate_and_failure(self):
        self.send("明天下午3点添加日程：练琴")
        out = self.send("明天下午3点添加日程：练琴", stream=True)
        self.assertIn("没有重复", out["response"])
        item, = [i for i in main.sched.list(self.tomorrow) if i["title"] == "练琴"]
        self.assertEqual(item["start"], "")
        self.assertEqual([b["start"] for b in main.sched.blocks(self.tomorrow) if b["title"]=="练琴"], ["15:00"])
        with patch.object(main.sched, "_save", return_value=None):
            out = self.send("明天增加日程：遛狗")
        self.assertIn("未能核实", out["response"])
        self.assertFalse(any(i["title"] == "遛狗" for i in main.sched.list(self.tomorrow)))
        self.assertEqual(list(actions._load().values())[-1]["status"], "failed")

    def test_denied(self):
        for msg in ("不要移动日程", "可以", "帮我分析是否要移动日程？"):
            out = self.send(msg, call("update_schedule", sid="x", date=self.tomorrow))
            self.assertFalse(out["pending_actions"])
        self.assertFalse(actions.explicit_write_intent("按这个移动", "finance_repay"))

    def test_retry(self):
        sid = main.sched.add("专项", day=self.today)["id"]
        self.model.side_effect = [[{"content":"请回复执行移动"}],
            [{"tool_calls":[call("update_schedule", sid=sid, date=self.today)]}],
            [{"content":"请点确认卡"}]]
        out = main.engine.chat(user, "把专项移动到明天", conversation_id=self.cid, scope="schedule",
                               use_search=False, use_knowledge=False)
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(out["pending_actions"][0]["args"]["date"], self.tomorrow)

    def test_literal_limits(self):
        now = datetime(2026,12,31,23,59,59,tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(schedule_intent.resolve("增加明日日程：登山", now, []).single["date"], "2027-01-01")
        for title in ("模拟散步", "模拟面试", "分析竞品"):
            self.assertEqual(schedule_intent.resolve("增加明日日程："+title, now, []).single["title"], title)
        self.assertIsNone(schedule_intent.resolve("请模拟添加明天的日程：散步", now, []).single)
        self.assertEqual(schedule_intent.resolve("帮我把投简历加进明天的日程", now, []).single["title"], "投简历")
        self.assertIsNone(schedule_intent.resolve("从明天开始连续一周增加日程：看书", now, []).single)
        rows = [{"role":"user", "content":"明天日程加一条：登山", "timestamp":now.isoformat()},
                {"role":"assistant", "content":"登山加进明天？回复写入", "tool_calls":[{"name":"list_schedule"}]}]
        later = schedule_intent.resolve("写入", now+timedelta(minutes=1), rows)
        self.assertEqual(later.day, "2027-01-01")
        self.assertIsNone(later.single)
        for msg in ("明天增加日程：支付订单","增加日程：发送资料","增加日程：密码验证",
                    "明天新增日程：执行脚本","增加日程：删除旧记录","可以","写入","增加日程：转账",
                    "明天日程增加一条","请安排明天的日程","不要添加日程：示例","明天后天加个任务：看书"):
            self.assertIsNone(schedule_intent.resolve(msg, now, []).single, msg)


if __name__ == "__main__":
    unittest.main()
