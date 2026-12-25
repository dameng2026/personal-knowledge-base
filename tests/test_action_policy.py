"""个人版批量操作离线集成回归。测试账号和临时目录在导入应用前创建。"""
import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import test_schedule_chat as lab
from app import actions, action_policy
from app.schedule import ScheduleStore

REQUEST = "将为未来关于普通板块的安排全部移除"


class Policy(unittest.TestCase):
    send = lab.ScheduleChat.send

    def setUp(self):
        lab.ScheduleChat.setUp(self)
        self.store = ScheduleStore(lab.Path(lab.sandbox.name) / (self._testMethodName + ".json"))
        for obj in (lab.main, lab.main.engine):
            swap = patch.object(obj, "sched", self.store)
            swap.start()
            self.addCleanup(swap.stop)

    def add(self, title, delta=1, q="q3"):
        return self.store.add(title, q, (date.today()+timedelta(days=delta)).isoformat())["id"]

    def test_stream_future(self):
        keep = [self.add("保留", n, q) for n, q in [(0,"q3"),(-1,"q3"),(1,"q2"),(3,"q4"),(1,"q1")]]
        ids = [self.add("例会", i+1) for i in range(18)] + [self.add("远期", 500)]
        self.store.change_block(day=self.tomorrow, title="例会", start="08:00", end="09:00")
        r = self.send(REQUEST, lab.call("delete_schedule", sid=keep[0]), stream=True)
        self.assertEqual(r["pending_actions"], [])
        self.assertEqual(r["action_receipt"]["count"], len(ids))
        self.assertNotIn("id=", r["response"])
        loaded = ScheduleStore(self.store._file)
        self.assertEqual([x["title"] for x in loaded.blocks(self.tomorrow)], ["例会"])
        self.assertTrue(all(loaded.get(x) for x in keep))
        self.assertFalse(any(loaded.get(x) for x in ids))
        self.assertIn("已执行", self.send("执行了吗")["response"])
        self.assertIn("没有符合", self.send(REQUEST)["response"])
        self.model.assert_not_called()
        logs = [json.loads(l) for l in actions.AUDIT_FILE.read_text(encoding="utf8").splitlines()]
        self.assertEqual([x["decision"] for x in logs if x["cid"] == self.cid], ["execute","executed"])

    def test_chat_changes(self):
        self.cid = lab.main.history.ensure_conversation(lab.user)
        sid = self.add("健身")
        for text in ["把明天的健身改名为跑步", "把明天的跑步标记为已完成", "把明天的普通日程全部改为重要"]:
            self.assertTrue(self.send(text, scope="chat")["action_receipt"]["ok"])
        item = self.store.get(sid)
        self.assertEqual((item["title"],item["done"],item["quadrant"]), ("跑步",True,"q2"))
        self.send("删除明天的日程「跑步」", scope="chat")
        self.assertIsNone(self.store.get(sid))
        self.model.assert_not_called()

    def test_compound_goal(self):
        sid = self.add("安排甲", 0)
        done = self.add("安排乙", 0)
        self.store.update(done, done=True)
        self.send("把今天没做完的任务顺延到明天")
        self.assertEqual(self.store.date_of(sid), self.tomorrow)
        self.assertEqual(self.store.date_of(done), self.today)
        self.assertEqual(self.send("明天批量添加日程：阅读、散步")["action_receipt"]["count"], 2)
        self.assertFalse(self.send("明天批量添加日程：阅读、骑车")["action_receipt"]["ok"])
        self.assertEqual(len(self.store.list(self.tomorrow)), 3)
        self.model.assert_not_called()

    def test_hold(self):
        sid = self.add("不能删")
        for msg in ("不要删除未来所有普通日程", "帮我分析是否删除未来所有普通日程？", "预览删除明天的日程"):
            r = self.send(msg, lab.call("delete_schedule",sid=sid))
            self.assertFalse(r["pending_actions"], msg)
        for msg in ("示例："+REQUEST, "用户说“"+REQUEST+"”", REQUEST+"，除了开会", "取消删除明天的日程",
                    "先给出方案再删除", "明天添加日程：跑步、转账", "明天添加日程：跑步、执行代码"):
            self.assertIsNone(action_policy.plan(self.store, msg, date.today()),msg)
        self.assertTrue(self.store.get(sid))

    def test_permission_and_regeneration(self):
        sid = self.add("保留")
        self.model.return_value = [{"content":"只读回复"}]
        for opts in [dict(role="viewer"),dict(scope="finance"),dict(images=["dummy"])]:
            with patch.object(lab.main.engine, "_stream_inference", wraps=lab.main.engine._stream_inference):
                lab.main.engine.chat(lab.user, REQUEST, use_knowledge=False, use_search=False, **opts)
        self.assertTrue(self.store.get(sid))
        self.cid = lab.main.history.ensure_conversation(lab.user)
        self.send(REQUEST, scope="chat")
        added = self.add("新日程")
        self.client.post("/api/chat/regenerate",json={"conversation_id":self.cid,"use_search":False})
        self.assertTrue(self.store.get(added))

    def test_review_stale_and_cancel(self):
        ids = [self.add("历史", -1), self.add("旧项目")]
        def card():
            r = self.send("清空所有日程")
            self.assertEqual(len(r["pending_actions"]), 1)
            return "/api/ai/actions/"+r["pending_actions"][0]["id"]
        path = card()
        self.assertEqual(self.client.post(path+"/cancel").json()["status"], "cancelled")
        self.assertFalse(self.client.post(path+"/confirm").json()["ok"])
        path = card()
        self.store.update(ids[0], note="已变化")
        self.assertFalse(self.client.post(path+"/confirm").json()["ok"])
        self.assertTrue(all(self.store.get(x) for x in ids))
        path = card()
        self.assertTrue(self.client.post(path+"/confirm").json()["ok"])
        self.assertFalse(self.client.post(path+"/confirm").json()["ok"])
        self.assertFalse(any(self.store.get(x) for x in ids))

    def test_sensitive_and_duplicate(self):
        sid = self.add("银行转账")
        self.assertEqual(len(self.send(REQUEST)["pending_actions"]),1)
        self.assertTrue(self.store.get(sid))
        ids = [self.add("同名") for _ in range(2)]
        self.assertIn("同名", self.send("删除明天的同名")["response"])
        self.assertTrue(all(self.store.get(x) for x in ids))

    def test_failure(self):
        ids = [self.add("事项"+str(i)) for i in range(4)]
        with patch.object(self.store,"_save",side_effect=OSError):
            r = self.send(REQUEST,stream=True)
        self.assertFalse(r["action_receipt"]["ok"])
        self.assertNotIn("已删除",r["response"])
        self.assertTrue(all(self.store.get(x) for x in ids))
        self.assertEqual(list(actions._load().values())[-1]["status"], "failed")

    def test_model_groups(self):
        ids = [self.add("模型提案"+str(i)) for i in range(18)]
        tools = [lab.call("delete_schedule",sid=s) for s in ids]
        out = self.send("帮我删除之前说的那些日程",*tools,stream=True)
        card, = out["pending_actions"]
        self.assertEqual(len(card["args"]["items"]),18)
        self.assertNotIn("id=", out["response"])
        self.assertTrue(all(self.store.get(x) for x in ids))
        restored = self.client.get("/api/ai/actions?conversation_id="+self.cid).json()["items"]
        self.assertEqual(len(restored),1)
        self.assertEqual(len(restored[0]["args"]["items"]),18)
        self.store.update(ids[7], title="修改后")
        self.assertFalse(self.client.post("/api/ai/actions/"+card["id"]+"/confirm").json()["ok"])
        self.assertTrue(all(self.store.get(x) for x in ids))

    def test_other_groups(self):
        ids = [self.add("提案"+str(i)) for i in range(4)]
        tools = [lab.call("set_schedule_done",sid=s,done=True) for s in ids]
        out = self.send("帮我把这些日程标记完成",*tools)
        card, = out["pending_actions"]
        self.assertEqual(len(card["members"]),4)
        self.assertIn("4 项",self.send("执行了吗")["response"])
        self.assertTrue(all(not self.store.get(x)["done"] for x in ids))


if __name__ == "__main__":
    unittest.main()
