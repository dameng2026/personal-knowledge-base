"""使用合成数据验证上下文、流式消息、写入边界及会话隔离。"""
import copy
import json
import logging
import os
import secrets
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sandbox = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
user = "test-editor"
os.environ.update(DA_DATA_DIR=sandbox.name, DA_DOMAIN="personal",
                  DA_LOGIN_USER=user, DA_LOGIN_PASSWORD=secrets.token_hex(20),
                  AI_ACTION_GATE="1", HF_HUB_OFFLINE="1")
logging.disable(logging.CRITICAL)
from fastapi.testclient import TestClient
import main
from app import actions, knowledge_intake
from app.retrieval import EmbeddingProvider


class Continuity(unittest.TestCase):
    def setUp(self):
        self.cid = main.history.ensure_conversation(user)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.search = self.stack.enter_context(patch("app.chat_engine.search_web", return_value=[]))
        self.lookup = self.stack.enter_context(patch.object(main.retrieval, "search_rich_multi", return_value=[]))
        self.model = self.stack.enter_context(patch.object(main.llm, "stream_chat", return_value=[{"content":"示例回复"}]))
        self.stack.enter_context(patch.object(main.llm, "chat", return_value=None))
        self.stack.enter_context(patch.object(main.llm, "chat_text", return_value=""))
        self.stack.enter_context(patch.object(EmbeddingProvider, "embed", side_effect=lambda texts:[[0.1,0.2] for _ in texts]))
        self.c = self.stack.enter_context(TestClient(main.app))
        token = self.c.post("/api/login", json={"username":user, "password":os.environ["DA_LOGIN_PASSWORD"]}).json()["token"]
        self.c.headers["Authorization"] = "Bearer "+token

    def send(self, text, stream=False, **kwargs):
        r = self.c.post("/api/chat"+("/stream" if stream else ""),
                        json=dict(message=text, conversation_id=self.cid, **kwargs))
        self.assertEqual(r.status_code, 200)
        if not stream:
            return r.json()
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: {")]
        self.assertTrue(events[-1].get("done"))
        self.events = events
        return events[-1]

    def history(self):
        return main.history.get(user, self.cid)

    def seed(self, *contents):
        for i,t in enumerate(contents):
            main.history.append(user, self.cid, "assistant" if i%2 else "user", t)

    def test_history_preserves_task_and_offer(self):
        first = "录入：门店选址研究".ljust(1041, "甲")
        ask = "请补充完整资料".ljust(601, "乙")
        body = "测试框架".ljust(6700, "丙")+"中部标记"+"丁"*6847
        offer = "可按你的研究对象制成表格。".ljust(224, "戊")
        self.seed(first, ask, body, offer)
        for text in ("可以", "需要"):
            self.send(text, stream=text=="可以", use_search=True)
            sent = self.model.call_args.args[0]
            self.assertEqual([m["content"] for m in sent[1:5]], [first, ask, body, offer])
            self.assertIn("承接", sent[0]["content"])
            self.assertEqual(sent[-1]["content"], text)
        self.search.assert_not_called()
        self.assertEqual(actions.list_pending(user), [])

    def test_bound_long_history(self):
        self.seed("第一个问题", "相关背景", "下一轮目标", "过渡回答",
                  "文档开头"+"文"*90000+"文档末尾", "段落"*9000+"需要生成清单吗？")
        main.history.append(user,self.cid,"user","需要")
        items=main.history.context(user,self.cid)
        self.assertEqual(items[0]["role"],"user")
        self.assertLess(sum(len(m["content"]) for m in items),24000)
        self.assertIn("文档开头",items[-3]["content"])
        self.assertIn("文档末尾",items[-3]["content"])
        self.assertIn("需要生成清单吗？",items[-2]["content"])
        self.assertEqual(items[-1]["content"],"需要")
        self.assertGreater(len(self.history()[-3]["content"]),90000)

    def test_intake_original_and_repeat(self):
        original="商圈分析模板\n一、消费人群\n为什么来这里？\n二、市场风险\n"+"访谈记录\n"*2000+"正文结束"
        for prefix in ("录入：","录入:", "帮我录入："):
            out=self.send(prefix+original,stream=True,use_search=True)
            self.assertTrue(out.get("saved"))
            self.assertEqual(main.kb.get(out["saved"]["id"])["content"],original)
        self.assertEqual(len([r for r in main.kb.all_entries() if r["title"]=="商圈分析模板"]),1)
        self.model.assert_not_called()
        self.search.assert_not_called()

    def test_paste_continuation(self):
        part="模拟产业案例\n"+"研究方向与问题\n"*24
        whole=part+"补充说明，食品行业为假设案例。"
        self.seed("录入：测试行业分析\n"+part,"没有保存成功，请补全。")
        answer=self.send(whole)
        self.assertFalse(answer.get("saved"))
        self.assertIn("完整版",answer["response"])
        self.assertFalse(self.send("保存好了吗？").get("saved"))
        receipt=self.send("写入知识库")
        self.assertTrue(receipt.get("saved"))
        self.assertEqual(main.kb.get(receipt["saved"]["id"])["content"],whole)
        self.assertEqual(receipt["saved"]["title"],"测试行业分析")
        self.model.assert_not_called()

    def test_no_assent_write(self):
        for msg in ("录入：转账500元给测试用户","录入：测试\n密码：sample-1234",
                    "录入：覆盖旧笔记","录入：删除原文","录入：执行代码\nprint(1)",
                    "录入：今天还款500元", "录入：银行卡 123456", "录入：将测试资料发给朋友",
                    "录入：帮我新增一笔负债","录入：是否应该投资？"):
            self.assertFalse(self.send(msg).get("saved"),msg[:6])
        self.assertFalse(self.send("录入：测试清单\n甲乙丙",use_knowledge=False).get("saved"))
        self.seed("想调整旧内容", "需要删除原文吗？")
        self.assertFalse(self.send("可以").get("saved"))
        self.assertFalse(actions.explicit_write_intent("可以","delete_knowledge"))
        self.assertFalse(knowledge_intake.parse("请分析一下是否应该录入：项目材料"))

    def test_only_original_offer_accepts_one_reply(self):
        part = "材料分析样例\n" + "访谈范围和计划\n"*22
        self.send("录入："+part.strip())
        full = part+"关键结论"
        offer = self.send(full, stream=True)
        self.assertIn("另存",offer["response"])
        result = self.send("可以")
        self.assertTrue(result["saved"])
        self.assertEqual(main.kb.get(result["saved"]["id"])["content"], full)
        self.assertFalse(self.send("需要").get("saved"))
        self.cid = main.history.ensure_conversation(user)
        self.seed("录入："+part, "收到。", full, offer["response"])
        self.assertFalse(self.send("可以").get("saved"))

    def test_concurrent_turn_and_delete(self):
        self.seed("问题", "回答")
        with main.history.turn(user,self.cid):
            self.assertEqual(self.c.post("/api/chat",json={"message":"重试","conversation_id":self.cid}).status_code,409)
            self.assertEqual(self.c.delete("/api/conversations/"+self.cid).status_code,409)
            self.assertEqual(self.c.delete("/api/history/"+self.cid).status_code,409)
            self.assertEqual(self.history()[-1]["content"],"回答")
        self.assertTrue(self.send("继续")["response"])

    def test_private_finance_only_when_relevant(self):
        with patch.object(main.finance, "summary_text",return_value="仅限财务摘要样例") as summary:
            self.send("帮我整理校园说明会的发言提纲。",use_search=False)
            self.assertNotIn("仅限财务摘要样例",self.model.call_args.args[0][0]["content"])
            self.send("说明银行业的收入构成和资产负债表结构。",use_search=False)
            self.assertNotIn("仅限财务摘要样例",self.model.call_args.args[0][0]["content"])
            summary.assert_not_called()
            self.send("我的存款有多少？",use_search=False)
            self.assertIn("仅限财务摘要样例",self.model.call_args.args[0][0]["content"])
            self.send("可以",use_search=False)
            self.assertIn("仅限财务摘要样例",self.model.call_args.args[0][0]["content"])

    def test_no_overwrite_corrupt_history(self):
        path=main.history._file(user,self.cid)
        path.write_bytes(b"[incomplete")
        with self.assertRaises(ValueError):
            main.history.append(user,self.cid,"user","不能覆盖原稿")
        self.assertEqual(path.read_bytes(),b"[incomplete")

    def test_regeneration_success(self):
        self.seed("测试问题","旧回答")
        r=self.c.post("/api/chat/regenerate/stream",json={"conversation_id":self.cid,"use_search":False})
        self.assertIn('"regenerated": true',r.text)
        self.assertEqual([m["content"] for m in self.history()],["测试问题","示例回复"])
        self.assertEqual(self.model.call_args.args[0][-1]["content"],"测试问题")

    def test_followup_no_recapture_after_change(self):
        first=self.send("录入：测试历史\n分析原稿")
        main.kb.update(first["saved"]["id"],content="修改后的正文")
        regen=self.c.post("/api/chat/regenerate",json={"conversation_id":self.cid})
        self.assertFalse(regen.json().get("saved"))
        r=self.send("写入知识库")
        self.assertFalse(r.get("saved"))
        self.assertIn("没有自动恢复",r["response"])

    def test_status_and_wrong_session(self):
        self.send("录入：本次测试案例\n为什么要保留正文？")
        self.assertTrue(self.send("录入成功了吗？").get("saved"))
        self.cid = main.history.ensure_conversation(user)
        self.assertFalse(self.send("写入知识库").get("saved"))
        self.assertFalse(self.send("可以").get("saved"))

    def test_repair_matches_history(self):
        self.lookup.return_value=[{"id":"sample","title":"测试清单","source_type":"book","source_name":"案例","content":"示例文档","category":"其他"}]
        calls=[]
        proposal="需要的话我可以帮你写计划。"
        def model(messages,*args,**kw):
            calls.append((copy.deepcopy(messages),kw))
            return [{"content":"数据为30%和15%。"+proposal if len(calls)==1 else "还缺数据。"+proposal}]
        self.model.side_effect=model
        done=self.send("请结合示例说明定价变化的原因，比较不同选择的优点和缺点。",stream=True,use_search=False)
        self.assertEqual(len(calls),2)
        self.assertIn(proposal,calls[1][0][-2]["content"])
        self.assertEqual(calls[1][0][-2]["role"],"assistant")
        self.assertFalse(calls[1][1].get("tools"))
        raw=""
        for e in self.events:
            if e.get("reset_content"):raw=""
            raw+=e.get("content","")
        self.assertEqual(raw,done["response"])
        self.assertEqual(raw,self.history()[-1]["content"])
        self.assertEqual(raw.count(proposal),1)

    def test_pending_isolation(self):
        other=main.history.ensure_conversation(user)
        ids=[]
        try:
            for cid in (self.cid,other):
                a=actions.gate("save_knowledge", {"title":"清单"+cid,"content":"模拟材料"+cid},user=user,cid=cid,message="请录入这份整理稿")
                ids.append(a["action"]["id"])
            items=self.c.get("/api/ai/actions",params={"scope":"chat","conversation_id":self.cid}).json()["items"]
            self.assertEqual([i["id"] for i in items],ids[:1])
        finally:
            for aid in ids:actions.cancel(aid,user)

    def test_regeneration_failure(self):
        self.seed("演示问题","原版回答保留")
        self.model.return_value=[{"error":"offline"}]
        r=self.c.post("/api/chat/regenerate",json={"conversation_id":self.cid,"use_search":False})
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.history()[-1]["content"],"原版回答保留")
        self.assertIn("保留",r.json()["response"])

    def test_older_conversation_explicit_save(self):
        prefix = "样例研究方法\n" + "甲"*1019
        full = (prefix + "中间要点").ljust(13551, "乙")
        self.seed("录入：补发资料的历史记录\n"+prefix, "尚未保存。", full,
                  "请补充依据。", "可以", "不知道你指什么。", "需要", "请再说明。")
        self.assertFalse(self.send("保存好了吗？").get("saved"))
        out = self.send("写入知识库", stream=True)
        self.assertTrue(out.get("created"))
        row = main.kb.get(out["saved"]["id"])
        self.assertEqual(row["title"], "补发资料的历史记录")
        self.assertEqual(row["content"], full)
        self.assertEqual(self.send("写入知识库")["saved"]["id"], row["id"])
        self.model.assert_not_called()

    def test_modified_extension_cannot_be_revived(self):
        part = "新旧稿件测试\n" + "原始草稿" * 50
        self.send("录入："+part)
        self.send(part+"补发部分")
        receipt = self.send("可以")
        main.kb.update(receipt["saved"]["id"], content="用户手工修订")
        self.send("好的")
        self.assertIn("没有自动恢复", self.send("写入知识库")["response"])

    def test_extension_respects_original_risk(self):
        part = "发送测试资料给朋友\n" + "模拟数据"*30
        self.send("录入："+part)
        self.assertFalse(self.send(part+"附录").get("extension_offer"))
        self.assertFalse(self.send("可以").get("saved"))
        self.assertFalse(self.send("写入知识库").get("saved"))

    def test_regenerate_role_and_raised_error(self):
        self.seed("模拟普通使用者提问", "上一条完整回答")
        roles = []
        def fail(*args, **kw):
            roles.append(main.engine._active_role)
            yield {"content":"输出一半"}
            raise OSError("synthetic")
        self.model.side_effect = fail
        with patch.object(main.sessions, "role", return_value="member"):
            r=self.c.post("/api/chat/regenerate/stream",json={"conversation_id":self.cid})
        self.assertIn('"regenerated": false', r.text)
        self.assertEqual(roles, ["member"])
        self.assertEqual(self.history()[-1]["content"], "上一条完整回答")

    def test_short_response_has_no_write_tools(self):
        self.seed("请给出计划", "需要一份清单吗？")
        self.model.side_effect = [[{"tool_calls": [{"index":0,"id":"t0","type":"function",
              "function":{"name":"save_knowledge","arguments":'{"content":"测试写入"}'}}]}],
              [{"content":"清单草案"}]]
        self.send("需要的", use_search=True)
        tools = self.model.call_args_list[0].kwargs.get("tools") or []
        self.assertTrue(all(actions.classify(t["function"]["name"]) == actions.READ for t in tools))
        self.assertFalse(actions.list_pending(user))
        self.assertFalse(any(main.kb.get(e["id"])["content"]=="测试写入" for e in main.kb.all_entries()))
        self.search.assert_not_called()

    def test_assent_repair_only_with_history(self):
        self.seed("把样例做成检查表", "要我附上记录负责人一列吗？")
        self.model.side_effect = [[{"content":"不知道你具体指什么，请补充上下文。"}],
                                  [{"content":"附上负责人一列的检查表。"}]]
        result = self.send("好的")
        self.assertEqual(result["response"],"附上负责人一列的检查表。")
        self.assertEqual(self.history()[-1]["content"],result["response"])
        self.assertFalse(self.model.call_args.kwargs["tools"])

    def test_provider_truncation(self):
        from app.model_router import ModelRouter
        from unittest.mock import MagicMock
        stream = MagicMock()
        provider = stream.__enter__.return_value
        first = 'data: {"choices":[{"delta":{"content":"第一段"}}]}'
        stop = 'data: {"choices":[{"finish_reason":"stop","delta":{}}]}'
        with patch("app.model_router.httpx.stream",return_value=stream), \
                patch.object(main.llm,"_endpoint",return_value=("http://localhost/",{})):
            for ending, failed in [([], True), (["data: [DONE]"], False),
                                   ([stop], False), ([stop.replace("stop","length")], True),
                                   (["data: {","data: [DONE]"], True)]:
                provider.iter_lines.return_value = [first, *ending]
                result = list(ModelRouter.stream_chat(main.llm,[{"role":"user","content":"模拟请求"}]))
                self.assertEqual(bool(result[-1].get("error")),failed)

    def test_failed_generation_has_no_fallback_write(self):
        self.model.return_value=[{"content":"未完成的建议"},{"error":"interrupted"}]
        with patch.object(main.engine,"_refine_knowledge") as refine:
            out=self.send("帮我把这个新的虚构项目案例整理好并录入个人知识库",stream=True)
            self.assertIn("未完成", out["response"])
            self.assertFalse(out.get("pending_actions"))
            self.assertFalse(out.get("saved"))
            refine.assert_not_called()

if __name__=="__main__":
    unittest.main(verbosity=2)
