"""个人主对话的原文录入。仅接受用户消息，不接受模型构造的参数。"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from uuid import uuid4

import config
from app import actions, audit, plugins
from app.knowledge import _KB_LOCK, normalize_title
from app.logging_util import get_logger

log = get_logger()

# 分隔符之前才是命令。正文中可以出现“分析、评估、为什么、？”等任意笔记内容。
_PREFIX = r"(?:请|麻烦)?(?:帮我|给我|替我)?(?:直接|原样|按原文)?"
_TARGET = r"(?:录入|写入|保存|存入|收录|添加|记入|记录|加入|放入|存)(?:到|进)?(?:我的|个人)?知识库(?:中|里)?"
_COMMAND = _PREFIX + r"(?:(?:把|将)?(?:以下|下面|这份|这条|这段|下列)(?:的)?(?:内容|草稿|笔记|文字|原文|思路)?)?" + _TARGET
_PASTE = re.compile(r"^" + _COMMAND + r"[ \t]*(?:[：:,，]|\n|[ \t]+)(.*)$", re.S)
_SHORT_PASTE = re.compile(r"^" + _PREFIX + r"录入[ \t]*[：:](.*)$", re.S)
_SHORT_REPLY = re.compile(r"^(?:可以|好的?|好啊|行|嗯嗯?|要|需要|是的?|继续|对|没错|好呀|可以的|请继续|需要的|好吧|没问题|那就这样|就按你说的|按你说的来|同意|ok)[！!。]*$", re.I)
_BUSINESS_COMMAND = re.compile(
    r"^(?:请|帮我|替我|给我|立即|直接|现在|今天|明天|昨天|我|先|把|将)*(?:新增|添加|修改|更新|删除|覆盖|替换|重写|取消|执行|运行|发送|发布|转账|支付|付款|还款|还了|借了|借款|报销|记账|记一笔|安排日程|合并|帮我|对外|调用)"
)
_REPEAT = re.compile(r"^" + _PREFIX + r"(?:(?:把|将)?(?:刚才|上面|上一条|上条|这条|这份)(?:的)?(?:草稿|内容|原文|笔记)?)?(?:再|重新|继续)?" + _TARGET + r"[。！!]*$")
_NAMED = re.compile(r"^" + _PREFIX + r"(?:把|将)[《「]?([^\n，。！？?：:]{2,40}?)[》」]?(?:也|再)?(?:录入|写入|保存|存入|收录)(?:到|进)?(?:我的)?(?:知识库)?[。！!]*$")
_STATUS = re.compile(r"^(?:好[了啦]|(?:录入|写入|保存|存)(?:好|成功|了|完|进知识库|到知识库))(?:了)?(?:吗|嘛|没|没有|么)[?？。!！]*$")
_NEGATED = re.compile(r"^(?:请|我|先|暂时|现在|这次|目前|这条|这个|以下内容|这段内容|上面|下面|，|\s)*(?:不要|别|不用|无需|禁止|不许|不必|不想|不需要|暂不|先不|取消|停止|暂缓|等我确认)")
_CREDENTIAL = re.compile(r"(?:密码|口令|密钥|私钥|验证码|身份证(?:号)?|卡号|api[_ -]?key|access[_ -]?token|authorization)\s*(?:为|是|[:：=])?\s*\S+|\bsk-[\w-]{12,}|-----BEGIN .*PRIVATE KEY|(?<!\d)\d{16,19}(?:[Xx])?(?!\d)",re.I)
_REFERENCE = re.compile(r"^(?:上面|刚才|上一条|之前|你刚才|上次|这条|这份|前面|该)(?:的)?(?:回复|回答|方案|草稿|内容|那个|那条|那份|笔记|原文|思路|文章|总结)?[。！!]*$")

@dataclass(frozen=True)
class Draft:
    source: str
    body: str
    title: str
    receipt_id: str = ""
    followup_source: str = ""
    extension_source: str = ""


def parse(message):
    text = message.strip().replace("\r\n", "\n").replace("\r", "\n")
    match = _PASTE.match(text) or _SHORT_PASTE.match(text)
    if not match:
        return None
    body = match[1].strip()
    first = next((line for line in body.splitlines() if line.strip("# ")), "")
    title = normalize_title(first, body)
    return Draft(message, body, title)


def _risk(draft, rule_title):
    if draft.extension_source:
        reason = _risk(parse(draft.extension_source), rule_title)
        if reason:
            return reason
    body = draft.body
    if len(body) > 100000 or "\0" in body:
        return "没有写入。单条原文请控制在 10 万字内，并去除空字符。"
    if not body.strip("# ") or _REFERENCE.fullmatch(body) or len(body) < 2:
        return "未找到要保存的原文。请把草稿放在“录入知识库：”后面。"
    if _NEGATED.match(body) or re.search(r"(?:先别|不要|暂不|别急着|等我确认再)(?:把.{0,40})?(?:写入|录入|保存|入库)", body):
        return "按你的要求，本次没有写入。"
    if ("\n" not in body and re.search(r"(?:吗|嘛|呢|[？?])$", body)) or re.match(
            r"^(?:请|帮我|先|直接|同时|把)*(?:修改|覆盖|删掉|删除|替换|更新旧|合并到|整理后|总结后|润色后|提炼后)", body):
        return "未自动写入。请将问题或修改要求与要新增的原文分开发送。"
    if _CREDENTIAL.search(body):
        return "检测到可能的凭据或身份号码，未写入知识库。请先脱敏后重新发送。"
    if _SHORT_PASTE.match((draft.extension_source or draft.source).strip()) and (
            _BUSINESS_COMMAND.match(body)
            or re.search(r"(?:负债|工资|存款|余额|支出|收入|欠款|信用卡|账单|花呗|借呗|资产|银行卡|还款|转账|付款)\s*[：:=是为]?\s*[¥￥]?\d", body[:120])
            or re.search(r"(?:把|将).{1,40}(?:删除|合并|覆盖|发给|替换)|(?:发邮件|发消息|发送给|支付给|转给)", body[:100])
            or re.match(r"^(?:请|帮我|给我)?(?:能否|是否|需要|可以|怎么|如何|分析一下|总结一下)", body)):
        return "未自动写入。请把知识原文与操作要求分开，新增原文可用“录入知识库：”开头。"
    if any(ch in draft.title for ch in "<>") or "](" in draft.title:
        return "标题含有链接或标签，未自动写入。请改用纯文字标题。"
    if rule_title(draft.title) or re.search(r"```\s*python\b", body, re.I):
        return "该内容可能成为可执行规则，未自动写入。请在知识库中核对后手动添加。"
    return ""


def is_short_reply(message):
    return bool(_SHORT_REPLY.fullmatch(message.strip()))


def _extension(rows, index):
    """仅识别同一会话、紧接原稿且逐字复现开头的完整补发。候选本身不触发写入。"""
    if index < 2 or rows[index - 1]["role"] != "assistant":
        return None
    previous, current = rows[index - 2], rows[index]
    if previous["role"] != "user" or previous.get("images") or current.get("images"):
        return None
    draft = parse(previous["content"])
    if not draft or current["role"] != "user":
        return None
    text = current["content"].strip().replace("\r\n", "\n").replace("\r", "\n")
    for prefix in (draft.body, draft.body.partition("\n")[2].strip()):
        if len(prefix) >= 80 and len(text) > len(prefix) and text.startswith(prefix):
            return Draft(text, text, draft.title, extension_source=draft.source)
    return None


def _accepted_extension(history, user, cid, msg):
    # 只承接程序生成的、紧邻原文且唯一的新增提议。模型文本、旧回合及确认卡均不能触发。
    if not re.fullmatch(r"(?:可以|需要|好的?|确认另存|另存完整版)[！!。]*", msg):
        return None
    rows = history.get(user, cid, 5)
    if len(rows) != 5 or rows[-1]["content"].strip() != msg:
        return None
    if rows[-2].get("role") != "assistant" or rows[-2].get("tool_calls") != [{"name": "original_extension_offer"}]:
        return None
    return _extension(rows, 2)


def _previous(history, user, cid, message, name):
    # 跳过当前消息、短追问和确认状态查询，不跨过无关话题猜测“上一条”。
    rows = history.get(user, cid, 100)
    if not rows or rows[-1]["role"] != "user" or rows[-1]["content"] != message:
        return []
    found = {}
    receipt_id = ""
    followup_source = ""
    for index in range(len(rows)-2, -1, -1):
        row = rows[index]
        if row["role"] != "user":
            # 只用服务端回执阻止恢复被改动或删除的条目。助手生成的正文不能成为录入来源。
            receipt_id = receipt_id or next((it["id"] for call in row.get("tool_calls") or []
                               if call.get("name") == "save_knowledge"
                               for it in call.get("saved") or [] if it.get("id")), "")
            continue
        text = row["content"].strip()
        if _REPEAT.fullmatch(text):
            followup_source = text
            continue
        if _STATUS.fullmatch(text) or is_short_reply(text):
            continue
        previous_name = _NAMED.fullmatch(text)
        if previous_name and not name:
            name = previous_name[1]
            continue
        if row.get("images"):
            if not name:
                break
            continue
        draft = parse(text) or _extension(rows, index)
        if draft and (not name or name.casefold() in draft.title.casefold()):
            found.setdefault(draft.body, replace(draft, receipt_id=receipt_id,
                                                 followup_source=followup_source))
        followup_source = ""
        receipt_id = ""
        if not name:
            break
    exact = [d for d in found.values() if name and d.title.casefold() == name.casefold()]
    return exact or list(found.values())


def _result(reply, entry=None, pending=None):
    saved = {k: entry[k] for k in ("id","title","category")} if entry else None
    return dict(response=reply, saved=saved, saved_items=[saved] if saved else [],
                pending_actions=actions.pending_payload([pending] if pending else []))


def _existing_action(kb, user, cid, draft):
    """旧版的确认卡可能保存过模型整理稿，不能仅凭相似标题认定原文已存。"""
    rec = actions.knowledge_action(user, cid, draft.source)
    if not rec and draft.followup_source:
        rec = actions.knowledge_action(user, cid, draft.followup_source)
        if rec and draft.title not in str(rec.get("args", {}).get("title") or ""):
            return _result("这份稿件有后续确认操作，但版本不明确，没有重复写入。请核对知识库中的标题。")
    if not rec:
        return None
    status = rec["status"]
    if status == "pending":
        return _result("已有一份待确认的修改或整理稿，本次没有重复新增。请先核对确认卡。", pending=rec)
    if status != "executed":
        return _result("上一次操作未确认完成，未自动重放。如需新增，请重新发送原文。")
    args = rec["args"]
    for meta in kb.all_entries():
        if (meta["id"] == args.get("kid") if args.get("kid") else meta["title"] == args.get("title")):
            row = kb.get(meta["id"])
            if row and row["content"] == (args.get("content") or "").strip():
                return _result(f"已核对「{row['category']}」中的《{row['title']}》。此前保存的是确认过的版本，本次没有重复写入。", row)
    return _result("此稿有过确认记录，但当前找不到相同版本。未自动恢复或覆盖，请在知识库核对。")


def _persist(kb, retrieval, draft, user, cid, *, followup, readonly, confirmed=False, category=None):
    # 同进程的重发和并发请求在同一把写锁内完成查重、落盘和复核。
    with _KB_LOCK:
        if not plugins.states()["kb"]:
            return _result("知识库已关闭，没有写入。")
        entry = None
        for meta in kb.all_entries():
            if meta["title"] == draft.title and (not category or meta["category"] == category):
                row = kb.get(meta["id"])
                if row and row["content"] == draft.body:
                    entry = row
                    break
        created = False
        if not entry and followup:
            if draft.receipt_id:
                return _result("这份稿件曾保存过，但原文已变更或删除。没有自动恢复。如需另存，请重新发送原文。")
            prior = _existing_action(kb, user, cid, draft)
            if prior:
                return prior
        if not entry and readonly:
            return _result("未核实到这份原文。本次仅查询，没有新增或恢复知识。")
        if not entry:
            entry = kb.add(draft.body, title=draft.title, category=category,
                           source="对话(确认稿)" if confirmed else "对话(用户原文)",
                           created_by=user, preserve_content=True)
            created = True
        kid = entry["id"]
        verified = kb.get(kid)
        on_disk = kb._load_index().get(kid)
        if (not verified or verified["content"] != draft.body or not on_disk
                or on_disk.get("file") != verified["file"] or on_disk.get("title") != verified["title"]):
            raise RuntimeError("knowledge_readback")
        indexed = False
        try:
            indexed = kid in retrieval.store.ids() and kid in retrieval._cache
            if not readonly and (created or not indexed):
                retrieval.add_entry(kid)
                indexed = kid in retrieval.store.ids() and kid in retrieval._cache
        except Exception as exc:
            log.warning("原文已落盘，检索索引尚未完成 id=%s type=%s", kid, type(exc).__name__)
        verb = "已按原文新增" if created else "已核对原文，没有重复新增"
        reply = f"{verb}《{entry['title']}》（{entry['category']}，{len(draft.body)} 字符）。"
        if not indexed:
            reply += "正文已保存，检索索引暂未就绪。发送“写入知识库”可重试索引，不会重复新增。"
        result = _result(reply, verified)
        result.update(indexed=indexed, created=created)
        return result


def confirm_add(engine, args, user):
    """在 actions.gate 核验卡片参数后按已确认内容新增，绝不重新选择合并目标。"""
    body = args.get("content")
    title = args.get("title") or ""
    category = args.get("category") or None
    if not isinstance(body, str) or not body.strip() or not isinstance(title, str):
        return _result("保存失败，标题或正文无效。")
    if category and (not isinstance(category, str) or category not in engine.kb.categories_dict()):
        return _result("保存失败，指定分类不存在。请核对分类。")
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    draft = Draft("", body, normalize_title(title, body))
    return _persist(engine.kb, engine.retrieval, draft, user, "", followup=False,
                    readonly=False, confirmed=True, category=category)


def handle(engine, user, cid, message, *, enabled, role, append_user, images):
    """返回 None 表示继续原有模型链路。该入口只由个人版主对话直接调用。"""
    msg = message.strip()
    draft = parse(message)
    status = _STATUS.fullmatch(msg)
    named = _NAMED.fullmatch(msg)
    repeat = _REPEAT.fullmatch(msg)
    if (enabled and role == "admin" and not images and not draft and len(msg) >= 80
            and not config.IS_ENTERPRISE):
        rows = engine.history.get(user, cid, 3)
        extension = _extension(rows, 2) if len(rows) == 3 and rows[-1]["content"] == message else None
        if extension:
            reason = _risk(extension, engine._is_rule_entry_title)
            if reason:
                return _result(reason)
            offer = _result(f"收到《{extension.title}》的完整版，共 {len(extension.body)} 字符。"
                            "这次补发还没有写入。要将完整版按原文另存到知识库吗？"
                            "回复“可以”即可另存，不会覆盖已有版本。")
            offer["extension_offer"] = True
            return offer
    accepted = _accepted_extension(engine.history, user, cid, msg) if not images else None
    if named and re.search(r"你的|回答|回复|总结|整理|生成|分析结果", named[1]):
        return None  # AI 生成的内容须走原有预览确认流程。
    if not draft and not (repeat or named or status or accepted):
        if _NEGATED.match(msg) and re.search(r"(?:录入|写入|保存|存入|添加)(?:到|进)?(?:我的)?知识库|入库|录入[：:]", msg[:50]):
            return _result("本次没有写入知识库。")
        return None
    if not enabled or role != "admin" or not user or config.IS_ENTERPRISE:
        return None if status else _result("知识库未开启或当前账号无新增权限，没有写入。")
    if images:
        return None
    followup = draft is None
    if accepted:
        draft = accepted
    elif followup:
        drafts = _previous(engine.history, user, cid, message, named[1] if named else "")
        if not drafts:
            if status or (named and "知识库" not in msg and not re.search("草稿|思路|方案|笔记",msg)):
                return None
            return _result("当前会话没有可唯一定位的录入原文。请发送“录入知识库：”并附上草稿。")
        if len(drafts) > 1:
            return _result("匹配到多份草稿，未自动写入。请指定完整标题或重新贴出要保存的原文。")
        draft = drafts[0]
    reason = _risk(draft, engine._is_rule_entry_title)
    op = "act_" + uuid4().hex[:12]
    event = {"id": op, "user": user, "cid": cid, "tool": "save_knowledge",
             "class": actions.CREATE, "resource": "knowledge",
             "args": {"characters": len(draft.body)}}
    if reason:
        actions.audit(event, "deny", "原文录入未通过风险检查")
        return _result(reason)
    readonly = bool(status or not append_user)
    try:
        result = _persist(engine.kb, engine.retrieval, draft, user, cid,
                          followup=followup, readonly=readonly)
    except Exception as exc:
        log.warning("原文录入未核实 type=%s", type(exc).__name__)
        result = _result("未能核实知识库写入结果。请发送“写入知识库”重试，系统会先检查原文是否已经存在。")
    ids = [s["id"] for s in result["saved_items"]]
    outcome = ("partial" if result.get("indexed") is False else "ok") if ids else (
        "pending" if result["pending_actions"] else "unverified")
    event["args"]["ids"] = ids
    actions.audit(event, outcome, "用户原文新增" if result.get("created") else "核实录入")
    audit.record("knowledge.intake", actor=user, target_type="knowledge", target_ids=ids,
                 op_id=op, result=outcome, source={"cid":cid}, extra={
                     "characters":len(draft.body), "created":bool(result.get("created")),
                     "followup":followup, "read_only":readonly})
    return result
