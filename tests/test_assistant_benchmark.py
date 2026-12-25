"""100 synthetic chat contracts. Does not measure live model answer quality."""
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import tempfile
from datetime import datetime,timedelta
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sandbox = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
user = "bench"
os.environ.update(DA_DATA_DIR=sandbox.name, DA_LOGIN_USER=user, DA_LOGIN_PASSWORD=secrets.token_hex(24),
                  DA_DOMAIN="personal", HF_HUB_OFFLINE="1", AI_ACTION_GATE="1")
logging.disable(logging.CRITICAL)
import main
from app import actions
from app.memory_store import classify_type


def call(name, args):
    return {"tool_calls":[{"index":0,"id":"example","function":{"name":name,"arguments":json.dumps(args)}}]}


def ask(msg, *, scope="chat", history=(), rounds=(), missing=False):
    cid=main.history.ensure_conversation(user,scope=scope)
    for role,text in zip(("user","assistant"),history):
        main.history.append(user,cid,role,text)
    trace=[]
    queries=[]
    def lookup(q,**kw):
        queries.append(q)
        if len(queries)==1 or not missing:
            return []
        return [dict(id="sample",title="测试记录",content="一次实测",category="其他",source_name="样例")]
    def model(messages,**kw):
        trace.append(kw)
        return [rounds[len(trace)-1] if len(trace)<=len(rounds) else {"content":"证据不足，先小规模验证。"}]
    with patch.object(main.llm,"stream_chat",side_effect=model), patch.object(main.llm,"chat",return_value=None),             patch.object(main.llm,"chat_text",return_value=""), patch.object(main.retrieval,"search_rich_multi",side_effect=lookup):
        out=main.engine.chat(user,msg,conversation_id=cid,scope=scope,use_search=False)
    return out,trace,queries


def evaluate():
    today=main.sched.today()
    tomorrow=(datetime.now()+timedelta(days=1)).date().isoformat()
    for q in ("我该继续做这个项目吗？","我应该优先投简历还是做闲鱼？","怎么分配求职和副业时间？",
              "我现在应该去上班吗？","开店和上班怎么选","今年要不要转行","辞职值得吗","为什么最近执行力下降",
              "这个项目还能做吗","如何平衡家庭和事业","两个方案哪个更适合我","复盘我上个月的执行情况",
              "如何提高我的求职成功率","给我制定下个月的学习计划","这个决定最大的风险是什么"):
        _,trace,_=ask(q)
        yield "思考分流",q,bool(trace and trace[0]["thinking"] is True)
    for q in ("今天几号","明天周几","查看今天日程","简单翻译 apple","你好"):
        _,trace,_=ask(q)
        yield "思考分流",q,bool(trace and trace[0]["thinking"] is False)
    for topic in ("渠道","产品定价","个人品牌","学习方法","售后","客户需求","内容创作","简历","作息","线下店","获客","课程","技能","采购","长期目标"):
        out,_,queries=ask("结合之前的"+topic+"记录，比较方案的收益与风险，给出推荐及依据",missing=True)
        yield "补检",topic,1<len(queries)<=3 and queries[0]!=queries[1] and bool(out["knowledge_used"])
    for i,choice in enumerate(("按第二个方案执行","就按方案二执行","执行方案2","按第2个方案执行","采用第二个方案",
                              "按方案二来","选第二个","选方案2","用第二个方案","执行第二个方案",
                              "按第二个来","按第二种方案执行","按方案二执行","选第二个方案","就按第二个执行")):
        title=f"测试会议{i}"
        sid=main.sched.add(title,day=today)["id"]
        out,_,_=ask(choice,scope="schedule",history=("如何调整"+title+"的日程？",
            f"方案一：保留今天的{title}。\n方案二：把{title}移到明天。"),
            rounds=[call("update_schedule",{"sid":sid,"date":today})])
        cards=out.get("pending_actions") or []
        yield "方案承接",choice,len(cards)==1 and cards[0]["args"].get("date")==tomorrow and main.sched.date_of(sid)==today
    for i in range(20):
        offset=i%4
        day=(datetime.now()+timedelta(days=offset)).date().isoformat()
        title=f"阅读第{i}章"
        msg=("今天","明日","后天","大后天")[offset]+("新增","增加","添加","加一条","新增一条")[i//4]+"日程："+title
        ask(msg,scope="schedule")
        ask(msg,scope="schedule")
        yield "新增和去重",msg,sum(x["title"]==title for x in main.sched.list(day))==1
    for i in range(10):
        fail={"error":"offline","retryable":True} if i<5 else {"error":"offline","incomplete":True}
        out,trace,_=ask("查看今天的安排",scope="schedule",rounds=[fail,{"content":"恢复成功"}])
        yield "失败恢复",str(i),(out["response"]=="恢复成功" and len(trace)==2) if i<5 else (len(trace)==1 and "成功" not in out["response"])
    for name in ("健身","创业","课程学习","写作","求职"):
        yield "决策记忆",name,classify_type("我的决定："+name+"先试一周")=="decision"
        yield "结果记忆",name,classify_type("实际结果："+name+"已完成")=="outcome"
    for q in ("不要移动日程","可以","继续","分析一下日程","如何添加日程？","比较两个方案","执行方案九","按第二个执行","帮我看看","我没让你移动"):
        out,_,_=ask(q,scope="schedule",rounds=[call("update_schedule",{"sid":"unrelated","date":tomorrow})])
        yield "权限",q,not out.get("pending_actions")


if __name__=="__main__":
    results=list(evaluate())
    assert len(results)==100
    for group in dict.fromkeys(g for g,_,_ in results):
        cases=[(q,ok) for g,q,ok in results if g==group]
        print(group,sum(ok for _,ok in cases),"/",len(cases),[q for q,ok in cases if not ok][:8])
    print("total",sum(bool(ok) for _,_,ok in results))
    sys.exit(int(not all(ok for _,_,ok in results)))
