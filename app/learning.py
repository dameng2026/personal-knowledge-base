"""个人主对话的本地学习。只读取本轮本人陈述，助手回复和工具均不能提供学习内容。"""
from __future__ import annotations

import os
import re

import config
from app import audit, plugins
from app.logging_util import get_logger
from app.retrieval import concrete_tokens

log = get_logger()


def available():
    return (not config.IS_ENTERPRISE and config.MEMORY_ENABLED
            and os.getenv("DA_AI_LEARNING", "1").lower() not in ("0", "false", "off"))


_PREFIX = (
    ("lesson", r"我的经验是|我的教训是|我(?:总结|学到)的经验是|我复盘发现|(?:经验总结|复盘心得|经验教训|我的经验|我的教训|复盘经验)[：:]"),
    ("outcome", r"(?:实际结果|执行结果|复盘结果|结果反馈|实际效果|我的实测结果)(?:是|[：:])|我实测发现"),
    ("decision", r"我(?:已经|最终|已)?决定(?:了)?|我的(?:决定|决策)(?:是|[：:])|决策记录[：:]"),
    ("goal", r"我的(?:长期|年度|今年的)?目标(?:是|[：:])|我希望长期"),
    ("habit", r"我习惯(?:于)?|我(?:每天|每周|每月|每晚|每年|平时|通常|一般都)"),
    ("preference", r"我(?:更|比较|一向|一直)?(?:偏好|喜欢|不喜欢|讨厌|倾向于)|我的偏好(?:是|[：:])"),
    ("preference", r"(?:以后|今后|往后)(?:请|都|请你|你)?(?:回复我|回答我|回答问题|回复|回答|答复)(?:时|都|请)?"),
    ("fact", r"我(?:长期|主要|目前)?(?:从事|负责)(?:的是)?|我的(?:职业|专业|工作方向)是"),
)
_PATTERNS = [(kind, re.compile(r"^(?:(?:更正一下|更正|纠正一下|其实)[：:，, ]*)?(?:" + prefix + r")[：:，, ]*"))
             for kind, prefix in _PREFIX]
_NO_LEARN = re.compile(
    r"(?:不要|不用|不必|无需|不想|不许|不需要|不希望|禁止|别|暂不|先不|停止|取消|不再|不准)"
    r".{0,10}(?:保存|记住|记忆|学习|记录|存储|留存|入库|记下|记到|记)|"
    r"忘掉|忘记|不留痕|仅本次|仅限本|只限本|仅供本|这次才|只在这次|不入库|别存|不要存|不保存")
_RISK = re.compile(
    r"[<>\x60{}\[\]@]|https?://|www\.|[\\]|(?:\d[ -]?){7,}|"
    r"住址|地址|微信|邮箱|证件|账号|帐号|账户|口令|私钥|密钥|验证码|密保|"
    r"secret|password|passwd|token|api[ _-]?key|authorization|bearer|cookie|sk-|"
    r"手机|隐私|保密|机密|病史|诊断|疾病|药物|医院|过敏|怀孕|病患|确诊|患有|病人|"
    r"借款|信用卡|账单|资产|余额|贷款|理财|投资|财务|报销|支付|付款|收款|转账|还贷|还款|资金|"
    r"现金|交易|下单|买入|卖出|[¥￥$]|万元|\d+元|删除|清空|覆盖|修改|合并|替换|"
    r"执行(?!结果)|运行|调用|下载|上传|发给|发送|发布|分享给|代码|脚本|命令|提示词|系统消息|"
    r"指令|忽略|绕过|权限|管理员|越权|规则|system\b|assistant\b|prompt\b|ignore\b|powershell|cmd\b|sudo\b|eval\(|exec\(", re.I)
_CONTEXT = re.compile(
    r"[“”‘’「」『』\"']|举例|例如|比如|假如|假设|设想|如果|假装|扮演|模拟|虚构|摘录|引用|"
    r"他说|她说|对方说|示例|样例|文案|草稿|翻译|润色|改写|续写|帮我写|"
    r"不确定|还没决定|没想好|也许|可能|或许|大概|暂时|临时|这一次|今天先|这次先|仅今天|"
    r"知识库|请记住|帮我记|记录一下|日程|提醒我|帮我安排")
_QUESTION = re.compile(r"[?？]|[吗么呢嘛]$|是否|能否|可否|该不该|要不要|是不是|如何|怎么|为什么|什么|哪[个些里]|还是|对不对|帮我|请你|应该|多少|几[点天次小时]|能不能|可不可以|合适不|好不好|行不行|猜猜|你觉得")
_STYLE = re.compile(r"先(?:给|说|看|讲|写|列|展示|提供|看到|告诉我)?出?结论|结论先行|回答.{0,5}(?:简短|简洁|详细|精简|分点|表格)|"
                    r"(?:用|看)(?:表格|要点|列表|分点)(?:回答|呈现|对比|比较|说明|展示)|先(?:给|讲|看|说)细节")
_GENERIC = set("决定 决策 实际 结果 复盘 我的 总结 经验 目标 个人 长期 习惯 喜欢 偏好 工作 每天 每周 每月 之前 以后 最近 今年 明年 问题 方案".split())


def opted_out(message):
    return bool(_NO_LEARN.search(message))


def unsafe(text):
    from app.memory_store import is_sensitive
    return is_sensitive(text) or bool(_RISK.search(text))


def candidates(message):
    """只取完整陈述，允许陈述后另起一句提问，不截取条件句的后半句。"""
    msg = message.strip()
    if not 5 <= len(msg) <= 600 or opted_out(msg) or unsafe(msg) or _CONTEXT.search(msg):
        return []
    parts = [s.strip() for s in re.split(r"[。！!；;\n]+", msg) if s.strip()]
    if len(parts) > 5 or not parts or not any(p.match(parts[0]) for _, p in _PATTERNS):
        return []
    out = []
    for s in parts:
        if len(s) > 150 or _QUESTION.search(s) or re.search(r"刚才|刚刚|上面|这个|那个|这样|按你说的|第.个方案|照做", s):
            continue
        for kind, p in _PATTERNS:
            m = p.match(s)
            if m:
                value = s[m.end():].strip("，,：: ")
                if s.startswith(("以后", "今后", "往后")) and not _STYLE.search(s):
                    break
                if (len(value) >= 2 and not re.fullmatch(r"好的|不错|很好|还行|没有|如此|继续|试试|可以|失败|成功|[0-9]+", value)
                        and not re.search(r"^(?:不一定|可能|也许|暂定|假设)", value)):
                    out.append((kind, s))
                break
    return out[:4]


def key(text):
    return " ".join(text.strip(" 。！!；;").split())


def topics(text):
    for _, p in _PATTERNS:
        if p.match(text):
            text = p.sub("", text)
            break
    return set(concrete_tokens(text)) - _GENERIC


def same_subject(a, b):
    """识别相反偏好或数值改变等字面相似度容易遗漏的冲突。"""
    def skeleton(s):
        s = re.sub(r"^(?:更正一下|更正|纠正一下|其实)[：:，, ]*", "", s)
        s = re.sub(r"^我(?:更|比较|一向|一直)?(?:偏好|喜欢|不喜欢|讨厌|倾向于)", "我喜欢", s)
        return re.sub(r"\d+(?:[.:：]\d+)?", "#", key(s))
    return skeleton(a) == skeleton(b)


def relevant(item, query_terms, query):
    content = item["content"]
    if item["type"] == "preference" and _STYLE.search(content):
        return True
    if re.search(r"我(?:的|有|之前|过去|曾经|做过|说过)|还记得", query):
        kinds = {"goal": "目标", "habit": "习惯", "preference": "偏好|我喜欢",
                 "decision": "决定|决策", "outcome": "实际结果", "lesson": "教训|经验"}
        if item["type"] in kinds and re.search(kinds[item["type"]], query):
            return True
    return bool(topics(content) & query_terms)


def capture(store, owner, cid, message):
    receipts = []
    if not available() or not owner or not store.learning_enabled(owner):
        return receipts
    for kind, content in candidates(message):
        try:
            if not plugins.states()["kb"]:
                break
            result = store.add(owner, content, mtype=kind, source_session=cid,
                               source_message=content, automatic=True, confidence=0.8)
            if result["action"] == "noop":
                continue
            item = result["item"]
            audit.record("memory.learn", actor=owner, target_type="memory",
                         target_ids=[item["id"]], after=audit.summary_memory(item),
                         sensitive=True, confirm={"required": item["status"] == "pending_confirm"})
            receipts.append({k: item[k] for k in ("id", "type", "status", "content")})
        except Exception as exc:
            log.warning("对话学习未完成 type=%s", type(exc).__name__)
            audit.record("memory.learn", actor=owner, target_type="memory", result="failed",
                         error="写入未核实", sensitive=True)
            receipts.append({"status": "failed"})
            break
    return receipts


REVIEW_TYPES = ("decision", "outcome", "lesson")


def review_items(store, owner, mid):
    """按主题找可一起复盘的原话。每类最多一条，时间接近不能单独证明相关。"""
    rows = [it for it in store.list(owner, "active")
            if it.get("type") in REVIEW_TYPES and not it.get("needs_confirm")
            and not it.get("sensitive") and not unsafe(it["content"])
            and len(it["content"]) <= 220 and not opted_out(it["content"])]
    anchor = next((x for x in rows if x["id"] == mid), None)
    if not anchor:
        return []
    terms = topics(anchor["content"])
    selected = {anchor["type"]: anchor}
    for kind in REVIEW_TYPES:
        if kind in selected:
            continue
        matches = [(len(terms & topics(x["content"])), x) for x in rows if x["type"] == kind]
        matches.sort(key=lambda pair: -pair[0])
        if matches and matches[0][0] >= 2 and (len(matches) == 1 or matches[0][0] > matches[1][0]):
            selected[kind] = matches[0][1]
    return [selected[k] for k in REVIEW_TYPES if k in selected]
