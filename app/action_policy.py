"""个人版所有对话共用的写入判定。模型只能提议，授权范围只取本轮用户原话。"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from app import schedule_intent
from app.schedule import QUADRANT_NAMES


TOOLS = {"delete_schedules", "change_schedules"}
_PRIORITY = {v: k for k, v in QUADRANT_NAMES.items()}
_Q = r"不重要|紧急|重要|普通"
_DAY = r"今天|今日|明天|明日|后天|大后天|昨天|昨日|(?:本|这|下下?)周[一二三四五六日天]|\d{4}-\d{2}-\d{2}"
_FUTURE = r"为?未来|今后|以后|从明天(?:起|开始)|明天起"
_ALL = r"全部|所有|全都|统统|都|全"
_DEL = r"删除|删掉|删去|移除|清空|清除|取消|删"
_NOUN = r"日程表?|安排|任务|事项"
_RISK = re.compile(
    r"密码|密钥|验证码|私钥|银行卡|身份证|护照|电话|手机号|隐私|口令|token|secret|"
    r"转账|付款|收款|支付|还贷|还款|投资|资金|财务|发给|发送|发布|上传|下单|运行脚本|执行代码|"
    r"(?<!\d)\d{7,}(?!\d)", re.I)


@dataclass(frozen=True)
class Decision:
    tool: str
    args: dict
    review: str = ""
    stop: str = ""


def _instruction(text):
    """整句匹配。限定语、例外、引语或附加任务不得被截成一个更宽的指令。"""
    text = re.sub(r"^(?:请|麻烦)?(?:帮我|替我|给我)?(?:直接|立即|现在)?(?:把|将)?", "", text)
    deletion = re.fullmatch(rf"(?:({_ALL})?({_DEL})(.+?)|(.+?)({_ALL})?({_DEL}))", text)
    if deletion:
        return deletion[3] or deletion[4], {}, bool(deletion[1] or deletion[5] or "清空" in text)
    change = re.fullmatch(
        rf"(.+?)(?:({_ALL}))?(?:"
        rf"(?:移到|移动到|移至|挪到|改到|调整到|推迟到|顺延到|顺延至|留到)({_DAY})|"
        rf"(?:优先级)?(?:设为|改为|改成|调整为|调整到|移到|移至|调到)({_Q})(?:板块|象限)?|"
        r"(?:标记为?|设为)(已完成|完成|未完成)|(?:改名为|重命名为|改为|改成)[「“]?([\w· ]{1,60})[」”]?)", text)
    if change:
        target, all_items, day, priority, done, title = change.groups()
        if day:
            patch = {"date": day}
        elif priority:
            patch = {"quadrant": _PRIORITY[priority]}
        elif done:
            patch = {"done": done != "未完成"}
        else:
            patch = {"title": title.strip()}
        return target, patch, bool(all_items)


def _day(token, today):
    days = schedule_intent.dates(token, today)
    return next(iter(days)) if len(days) == 1 else ""


_LIST = re.compile(
    rf"(?:请|麻烦)?(?:帮我|替我|给我)?(?:直接)?(?:按(?:照)?(?:我给的|以下|如下|这个|原有|原)?顺序)?(?:在)?({_DAY})?(?:批量)?(?:添加|新增|增加|安排|加入)(?:到|进)?({_DAY})?的?"
    rf"(?:({_Q})(?:板块|区)?)?(?:日程|任务|事项)(?:安排|清单|里面|中|里)?[ \t]*[：:\n]\s*(.+)", re.S)
_MARK = re.compile(r"^(?:(\d{1,3})[、.．)）]|[-*•])\s*")
_DIRECT = re.compile(r"(?:可以|好的?|行|同意|确认)?[，, ]*(?:请|帮我)?(?:按这个|按原要求|就)?(?:直接|立即|现在)?执行(?:吧|即可)?")
_ORDER = re.compile(
    rf"(?:已经[在再](?:明日|明天|今天)?(?:规划|日程)中?了?[，, ]*)?(?:现在)?(?:我)?(?:需要|要求|请|麻烦)?"
    rf"(?:你)?(?:帮我)?(?:直接)?(?:把|将)?(?:{_DAY})?(?:的)?(?:这|那|刚才的)?(?:[一二三四五六七八九十\d]+[项条个])?"
    rf"(?:日程|事项|任务|安排)?(?:请|帮我)?(?:按(?:照)?|恢复(?:到)?)?(?:我)?(?:一开始|最初|原来|原始|刚才|之前|最开始|上面|最早|原)?"
    r"(?:给你|提供给你|提供|发给你|列出|输入|给出|给)?的?(?:清单|列表|编号)?(?:的)?(?:顺序|次序)?"
    r"(?:重新调整|重新排列|重新排序|重排|排序|排列|调整|排好|排一下)?(?:一下)?(?:顺序|次序)?")
_GROUP = re.compile(
    rf"(?:请|麻烦)?(?:帮我)?(?:把|将)?(?:{_DAY})?的?(?:这|那|刚才的)?(?:[一二三四五六七八九十\d]+[项条个])?"
    rf"(?:你)?(?:原本|之前|刚才)?(?:放在|放置在|放到|分到|排在)?(?:(?P<src>{_Q})(?:板块|象限|区)?[里中内]?的?)?(?:日程|事项|任务|安排)?(?:全部|全都|都|统一)?"
    rf"(?:调整到|调到|移到|移动到|改为|放到|放在|放入|转到|移至|调整为|设为|改到|改成|挪到)(?P<dest>{_Q})(?:板块|象限|区)?(?:里|中)?")
_ORDER_VERB = re.compile("重排|重新排|调整|排序|排好|排一下|恢复|排列|按")


def normalize_additions(tool, args, message):
    """模型兜底路径同样遵循原文顺序，不能把模型猜测的优先级当作用户指定。"""
    items = args.get("items") if tool=="add_schedule_batch" else [args]
    if not isinstance(items,list) or not items or not all(isinstance(x,dict) for x in items):
        return args
    rows = [dict(x) for x in items]
    labels = re.search(r"紧急|重要|普通|[qQ][1-4]",message)
    for row in rows:
        if not labels or not row.get("quadrant"):
            row["quadrant"] = "q1"
    positions = [message.find(str(x.get("title",""))) for x in rows]
    if min(positions)>=0 and len(set(positions))==len(rows):
        rows = [row for _,row in sorted(zip(positions,rows))]
    return {**args, "items":rows} if tool=="add_schedule_batch" else rows[0]


_LABEL = re.compile(rf"^(?:【({_Q})】|\[({_Q})\]|({_Q})[：: ])\s*")
# 只有明确的续句信号才能覆盖换行。不能按行长推断，单字也可能是独立事项。
_UNFINISHED = re.compile(r"(?:[，,（(《]|是否|能否|如何|怎么|以便|以及|并且|用于|关于)$")
_ORDINAL = re.compile(r"第[一二三四五六七八九十百\d]+[条个份篇段张]$")
_WORD_ENDINGS = frozenset("视频 音频 照片 图片 文稿 文案 报告 方案 计划 资料 会议 纪要 记录 笔记 "
                          "清单 表格 文档 页面 功能 设计 制作 整理 总结 练习 学习 技巧 知识".split())


def _continues(left, right):
    if _MARK.match(right) or _LABEL.match(right):
        return False
    if _UNFINISHED.search(left) or right.startswith(("，", ",", "）", ")", "》")):
        return True
    if any(left.count(a) > left.count(b) and b in right
           for a,b in (("《","》"),("（","）"),("(",")"))):
        return True
    # 如同一标题前面已经出现过完整词，断口两边的字可相互印证。
    pair = left[-1] + right[0]
    if pair in ("是否", "能否", "如何", "怎么") and len(left) > 1:
        return True
    if _ORDINAL.search(left) and len(right) >= 2 and right[:2] in left:
        return True
    if len(left) < 2 or not re.fullmatch(r"[\u3400-\u9fff]{2}", pair):
        return False
    if len(right) == 1 or right[1] in "，,）)》":
        return pair in left[:-1] or pair in _WORD_ENDINGS
    return left[-2:] + right[0] in left[:-1] or left[-1] + right[:2] in left[:-1]


def _titles(body, minimum=2):
    lines = []
    adjacent = False
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            adjacent = False
            continue
        if adjacent and _continues(lines[-1], line):
            lines[-1] += line
        else:
            lines.append(line)
        adjacent = True
    if len(lines)==1 and _MARK.match(lines[0]):
        lines = re.split(r"\s+(?=\d{1,3}[、.．)）])", lines[0])
    if len(lines) == 1 and "、" in lines[0] and not _MARK.match(lines[0]):
        lines = lines[0].split("、")
    if not minimum <= len(lines) <= 60:
        return
    result = []
    for i, line in enumerate(lines, 1):
        mark = _MARK.match(line)
        if mark:
            if mark[1] and int(mark[1]) != i:
                return
            line = line[mark.end():]
        result.append(line.strip())
    return result


# 只在已匹配新增命令的单条标题内识别间接问句。检查用副本，不改写落盘原文。
_INDIRECT = re.compile(
    r"(?:^|[，, ]+)(?:查(?:一下|看|询|证)?|检查|核实|核对|验证|确认|评估|判断|决定|"
    r"分析|调研|研究|了解|学习|思考|讨论|看看|测试|检测|复盘|梳理|比较|确定)"
    r"[^，,]{0,48}?(是否|能否|如何|怎么)(?=\w)")
_OPERATION = re.compile(r"日程|事项|任务|加进|加入|加到|添加|增加|新增|录入|写入|提交|保存|移除|清空|撤销|执行|操作|授权|确认卡")


def _title_check(title):
    if _OPERATION.search(title):
        return title
    # 书名和“决定是否撰写”等只描述待办内容，问号、否定、条件及风险仍单独拦截。
    text = re.sub(r"《[^《》]+》", lambda m: re.sub(r"是否|能否|如何|怎么", "内容", m[0]), title)
    return _INDIRECT.sub(lambda m: m[0][:-len(m[1])] + "内容", text)


def _additions(text, today, selected="", *, minimum=2):
    m = _LIST.fullmatch(text)
    if not m or m[1] and m[2]:
        return
    day = _day(m[1] or m[2], today) if m[1] or m[2] else selected or today.isoformat()
    lines = _titles(m[4], 1)
    if not lines or not day:
        return
    # 常规单项继续走原有的时间、备注解析。带间接问句的纯标题也可走原文校验。
    if len(lines) < minimum:
        wrapped = len(m[4].strip().splitlines()) > 1
        if (len(lines[0]) > 100 or not wrapped and _title_check(lines[0]) == lines[0]
                or re.search(r"包含|备注|涵盖|预计|要求|说明", lines[0])):
            return
    items = []
    for line in lines:
        priority = _LABEL.match(line)
        title = line[priority.end():] if priority else line
        key = next((q for q in priority.groups() if q),None) if priority else m[3]
        # 还原完整标题后再检查授权、风险与时间，不将时长当作时间点。
        if (not re.fullmatch(r"[\w·《》 ，,（）()—-]{1,100}",title) or _RISK.search(title)
                or schedule_intent.cautious("新增日程：" + _title_check(title))
                or re.search(r"先别|不加|不写|仅当|除非|等到|待确认|先问|仅供|只列|暂时|暂缓|不录入",title)
                or schedule_intent._RISK.search(title.replace("知识库功能","功能").replace("口播脚本","口播文案"))
                or re.search(r"不要|取消|先不|别加|除外|示例|忽略|模拟添加|排到|加到|然后|写入|改为|"
                             r"时间线|提醒|每天|明天|今天|后天|明日|[零一二两三四五六七八九十\d]点|上午|下午|晚上",title)):
            return
        items.append({"title":title,"quadrant":_PRIORITY.get(key,"q1")})
    if len({x["title"] for x in items}) != len(items):
        return Decision("add_schedule_batch", {}, stop="清单中有重复标题，本次没有添加。")
    return Decision("add_schedule_batch", dict(date=day, items=items))


def _reorder(store, day, names, dest="", source="", original_ids=None):
    """仅改清单占用的槽位。其他事项不挪位，源分区限定只作用于匹配项。"""
    matches = [x for d,x in store.action_rows() if d == day and x["title"] in names]
    if not names or len(set(names)) != len(names) or sorted(x["title"] for x in matches) != sorted(names):
        return Decision("change_schedules",{},stop=f"{day} 的清单存在缺项或同名项，未改动。请指出要排序的具体事项。")
    by_title = {x["title"]:x for x in matches}
    order = [by_title[t]["id"] for t in names]
    if original_ids and set(original_ids) != set(order):
        return Decision("change_schedules",{},stop="原清单中的记录已被替换，未改动同名事项。")
    groups = {x["id"]:dest for x in matches if dest and (not source or x["quadrant"]==source)}
    if source and not groups and not all(x["quadrant"]==dest for x in matches):
        return Decision("change_schedules",{},stop="原清单中没有符合该分区的事项，未改动。")
    if [x["id"] for x in matches]==order and all(x["quadrant"]==groups.get(x["id"],x["quadrant"]) for x in matches):
        return Decision("change_schedules",{},stop=f"已核对 {day} 的 {len(names)} 项，已符合要求，无需重复调整。")
    review = "涉及敏感事项" if any(_RISK.search(x["title"]+" "+(x.get("note") or "")) for x in matches) else ""
    return Decision("change_schedules",dict(scope=day,items=[store.action_target(day,x) for x in matches],
                    changes={"order":order,"groups":groups}),review)


def _order_request(text):
    return _GROUP.fullmatch(text) or (_ORDER_VERB.search(text) and re.search("顺序|次序|重排|排序|排列",text) and _ORDER.fullmatch(text))


def execution_reply(message):
    return bool(_DIRECT.fullmatch(message.strip().rstrip("。！! ")))


def revisit(ask,answer):
    """只有用户提出的原始排序，或未执行且明确带日期的原文清单，才进入复核。"""
    prior = ask["content"].strip().rstrip("。！! ")
    if _order_request(prior):
        return True
    task = answer.get("task") or {}
    command = _LIST.fullmatch(prior)
    return bool(command and (command[1] or command[2]) and not ask.get("images")
                and not task.get("actions") and task.get("status") not in ("pending","saved","cancelled")
                and not re.search(r"待确认|已写入|已添加|部分写入|仍在执行", answer["content"])
                and all(c.get("name")=="list_schedule" for c in answer.get("tool_calls") or [])
                and re.search(r"没写入|未写入|没有写入|未执行|没有执行|未添加|被拦截",answer["content"]))


def _recover_order(store, text, today, history):
    # 只追溯相邻的同会话用户指令，助手给出的删后重建方案不是授权。
    direct = _DIRECT.fullmatch(text)
    if not direct and not _order_request(text):
        return
    request = "" if direct else text
    request_day = today
    for i in range(len(history)-2, -1, -2):
        ask,answer = history[i:i+2]
        if ask["role"]!="user" or answer["role"]!="assistant" or ask.get("images"):
            break
        try:
            when = datetime.fromisoformat(ask.get("turn_started_at") or ask["timestamp"]).date()
        except (KeyError,ValueError,TypeError):
            break
        if not 0 <= (today-when).days <= 1:
            break
        prior = ask["content"].strip().rstrip("。！! ")
        if not request:
            if not revisit(ask,answer):
                break
            if not _order_request(prior):
                retry = _additions(prior,when)
                if retry and not retry.stop and retry.args["date"] >= today.isoformat():
                    return retry
                break
            request = prior
            request_day = when
            continue
        if _order_request(prior):
            continue
        # 只跨过紧跟排序请求的执行回复，不能跨过其他任务的确认。
        if (execution_reply(prior) and i >= 2 and history[i-2].get("role") == "user"
                and _order_request(history[i-2]["content"].strip().rstrip("。！! "))):
            continue
        batch = _additions(prior,when,(answer.get("task") or {}).get("order_date",""))
        if not batch or batch.stop:
            break
        day = batch.args["date"]
        names = [x["title"] for x in batch.args["items"]]
        dates = schedule_intent.dates(request,request_day)
        count = re.search(r"([一二三四五六七八九十\d]+)[项条个]",request)
        if count:
            raw = count[1]
            count = int(raw) if raw.isdigit() else "一二三四五六七八九十".find(raw)+1 if len(raw)==1 else -1
        if day < today.isoformat() or dates and dates != {day} or count is not None and count != len(names):
            return Decision("change_schedules",{},stop="日期或数量与原清单不一致，未改动。请指定目标清单。")
        group = _GROUP.fullmatch(request)
        return _reorder(store, day, names, _PRIORITY[group["dest"]] if group else "",
                        _PRIORITY.get(group["src"]) if group else "",
                        (answer.get("task") or {}).get("order_ids"))
    if request and not _GROUP.fullmatch(request):
        return Decision("change_schedules",{},stop="没有找到能唯一对应的原清单。请给出目标顺序，现有事项会保留。")


_CLEAR_DAY = re.compile(
    rf"(?:请|麻烦)?(?:帮我|给我)?(?:直接)?(?:先)?(?:把|将)?"
    rf"(?:删除掉?|删掉|清空|移除)?({_DAY})的?(?:所有|全部)?(?:日程表?|事项|任务)"
    rf"(?:(?:全部|都)?(?:删除|删掉|清空|移除))?")
_REBUILD = re.compile(
    rf"(?:然后|接着|并且|并)?(?:再|重新|再重新)?({_DAY})?(?:添加|增加|新增|加入)({_DAY})?的?"
    r"(?:日程|事项|任务)(?:安排|清单)?[：:\n]\s*(.*)", re.S)


def _reset_day(store, text, today):
    """删除和重建按同一日期、同一快照一起校验。清单内容永远不作为其他指令。"""
    parts = re.split(r"[。；;，,\n]+|(?=然后|接着|并(?:且)?(?:再|重新|添加|新增|增加)|再重新|重新添|重新增|再添|再增)", text, maxsplit=1)
    head = parts[0].strip()
    match = _CLEAR_DAY.fullmatch(head)
    if not match or not re.search("删除|删掉|清空|移除", head):
        return
    day = _day(match[1], today)
    if not day:
        return Decision("change_schedules", {}, stop="日期无效，日程未改动。")
    if len(parts) == 1:
        if day == today.isoformat():
            return _daily_clear(store, day)
        return
    tail = parts[1].strip()
    rebuild = _REBUILD.fullmatch(tail)
    if not rebuild and not re.search("添加|新增|增加|加入|重建", tail):
        return
    if (not rebuild or not rebuild[3].strip() or rebuild[1] and rebuild[2]
            or (rebuild[1] or rebuild[2]) and _day(rebuild[1] or rebuild[2],today) != day):
        return Decision("change_schedules", {}, stop="删除和新增的日期或清单不明确，原日程已保留。")
    batch = _additions(f"新增{day}日程：" + rebuild[3].strip(), today, minimum=1)
    if not batch or batch.stop:
        return Decision("change_schedules", {}, stop="新清单有重复、附加指令或无法核实的内容，已保留原日程。请核对新清单。")
    new = batch.args["items"]
    rows = [x for d,x in store.action_rows() if d == day]
    old = [store.action_target(day,x) for x in rows]
    if not old:
        return batch
    if [(x["title"], x["quadrant"]) for x in rows] == [(x["title"], x["quadrant"]) for x in new]:
        return Decision("change_schedules", {}, stop=f"{day} 已与新清单一致，无需重复替换。")
    review = "涉及其他日期" if day != today.isoformat() else ""
    if any(_RISK.search(x["title"]+" "+(x.get("note") or "")) for x in rows):
        review = "涉及敏感事项"
    return Decision("change_schedules", dict(scope=day, items=old, changes={"replace":new}), review)


def _daily_clear(store, day):
    items = [x for d,x in store.action_rows() if d == day]
    if not items:
        return Decision("delete_schedules", {}, stop=f"{day} 没有日程事项，无需删除。")
    review = "涉及敏感事项" if any(_RISK.search(x["title"]+" "+(x.get("note") or "")) for x in items) else ""
    return Decision("delete_schedules", dict(scope=day, items=[store.action_target(day,x) for x in items],
                                              changes={}), review)


def plan(store, message, today, history=(), selected=""):
    text = message.strip().rstrip("。！! ")
    if not text or len(text) > 5000:
        return
    check = re.sub(r"(?<=\w)(?:「([\w· ]+)」|“([\w· ]+)”)", r"\1\2", text)
    if _DIRECT.fullmatch(text):
        return _recover_order(store,text,today,history)
    # 先验证完整的新增命令及每一条原文。通用咨询判断继续覆盖其他操作。
    additions = _additions(re.sub(r"^重新(?=添加|新增|增加)", "", text), today, selected)
    if additions:
        return additions
    if schedule_intent.cautious(check.replace("取消", "移除")):
        return
    reset = _reset_day(store, text, today)
    if reset:
        return reset
    explicit = re.fullmatch(
        rf"(?:请|帮我)?(?:把|将)?({_DAY})?的?(?:日程|事项|任务)?(?:按以下顺序排列|调整顺序|重新排序|重排|排序)[：:\n]\s*(.+)",text,re.S)
    if explicit:
        day = _day(explicit[1],today) if explicit[1] else selected or today.isoformat()
        names = _titles(explicit[2])
        if day and day >= today.isoformat() and names:
            return _reorder(store, day, names)
        return Decision("change_schedules",{},stop="请提供同一天的完整排序清单。")
    if len(text)>250:
        return
    order = _recover_order(store,text,today,history)
    if order:
        return order
    group_move = _GROUP.fullmatch(text)
    if group_move and group_move["src"] and not re.search(r"[一二三四五六七八九十\d]+[项条个]|这|那|刚才",text):
        dates = schedule_intent.dates(text,today)
        day = next(iter(dates)) if len(dates)==1 else selected
        if day:
            text = f"{day}的{group_move['src']}板块日程全部改为{group_move['dest']}"
    command = _instruction(text)
    if not command:
        return
    target, patch, all_items = command
    if "date" in patch:
        patch["date"] = _day(patch["date"], today)
        if not patch["date"]:
            return
    tool = "change_schedules" if patch else "delete_schedules"
    # 日期、象限、完成状态是集合边界；裸标题须逐个精确且唯一匹配。
    group = re.fullmatch(
        rf"(?P<all>{_ALL})?的?(?P<when>{_FUTURE}|{_DAY})?的?(?:关于)?"
        rf"(?P<all2>{_ALL})?的?(?:[「“【]?(?P<priority>{_Q})[」”】]?(?:板块|版块|区|象限|优先级)?[里中内]?的?)?"
        rf"(?P<state>未完成|已完成|没做完|没完成)?的?(?P<all3>{_ALL})?的?(?P<noun>{_NOUN})?", target)
    names = []
    priority = state = ""
    if group and (group["noun"] or group["priority"] and re.search("板块|版块|象限", target)):
        when, priority, state = group["when"], group["priority"], group["state"]
        if not (all_items or group["all"] or group["all2"] or group["all3"] or
                patch and when and (state or priority)):
            return
        if "title" in patch:
            return
    else:
        named = re.fullmatch(rf"({_DAY})?的?({_NOUN})?[：:]?(.+)", target)
        if not named or not (named[1] or named[2]):
            return
        when = named[1]
        names = [s.strip(" 「」“”") for s in named[3].split("、")]
        if (not all(names) or len(set(names)) != len(names) or
                ("title" in patch and len(names) != 1)):
            return
    future = bool(when and re.fullmatch(_FUTURE, when))
    day = _day(when, today) if when and not future else ""
    if when and not future and not day:
        return
    boundary = today.isoformat()
    label = (f"{today + timedelta(days=1)} 起" if future else day or "所有日期")
    label += (" · " + priority if priority else "") + (" · " + state if state else "")
    rows = []
    review = ""
    for source, item in store.action_rows():
        if day and source != day or future and source <= boundary:
            continue
        if names and item["title"] not in names:
            continue
        if priority and item["quadrant"] != _PRIORITY[priority]:
            continue
        if state and bool(item.get("done")) != (state == "已完成"):
            continue
        if source < boundary or patch.get("date", boundary) < boundary:
            review = "涉及历史日程"
        if _RISK.search(item["title"] + " " + (item.get("note") or "") + patch.get("title", "")):
            review = "涉及敏感事项"
        rows.append(store.action_target(source, item))
    if names and sorted(r["title"] for r in rows) != sorted(names):
        if not rows:
            return
        return Decision(tool, {}, stop="有同名或未找到的事项，本次没有执行。请补充日期和完整标题。")
    if not rows:
        return Decision(tool, {}, stop=f"{label} 没有符合条件的日程，无需操作。")
    if not names and (not when or future and not priority and not state):
        review = "涉及跨日期的整批日程"
    if "title" in patch and (not patch["title"] or re.search(
            r"日程|今天|明天|后天|[点时]|再|然后|并且|下周|完成|删除|移除|取消|先不|下月|推迟|提前", patch["title"])
            or schedule_intent.dates(patch["title"], today)):
        return
    if "title" in patch and any(x["title"] == patch["title"] for x in store.list(rows[0]["source"])):
        return Decision(tool, {}, stop="这一天已有同名事项，没有改名。")
    if names:
        label = rows[0]["source"] if len(rows) == 1 else "指定事项"
    args = dict(items=rows, changes=patch, scope=label)
    return Decision(tool, args, review)


def summary(args):
    changes = args["changes"]
    if "replace" in changes:
        new = changes["replace"]
        return (f"{args['scope']} 删除 {len(args['items'])} 项日程，按顺序新增 {len(new)} 项日程"
                + "（" + "、".join(x["title"] for x in new) + "）")
    if "order" in changes:
        groups = changes["groups"]
        verb = "按清单原顺序排列"
        if groups:
            verb += "，" + str(len(groups)) + " 项移至" + QUADRANT_NAMES[next(iter(groups.values()))]
    elif "date" in changes:
        verb = "移至 " + changes["date"]
    elif "quadrant" in changes:
        verb = "调整为" + QUADRANT_NAMES[changes["quadrant"]]
    elif "done" in changes:
        verb = "标记为" + ("已完成" if changes["done"] else "未完成")
    elif "title" in changes:
        verb = "改名为「" + changes["title"] + "」"
    else:
        verb = "删除"
    items = args["items"]
    subject = f"「{items[0]['title']}」" if len(items) == 1 else f"{len(items)} 项日程"
    return f"{args['scope']} · {subject} · {verb}"


def deletion_preview(store, calls):
    """模型选择的目标永远只能形成受快照保护的预览，缺失或无效参数整组拒绝。"""
    import json

    ids = set()
    try:
        for call in calls:
            arg = json.loads(call["function"]["arguments"])
            if not isinstance(arg, dict) or set(arg) != {"sid"} or not isinstance(arg["sid"], str):
                return
            ids.add(arg["sid"])
    except (KeyError, TypeError, ValueError):
        return
    items = [store.action_target(day, x) for day, x in store.action_rows() if x["id"] in ids]
    if len(items) != len(ids) or {x["sid"] for x in items} != ids:
        return
    first, last = items[0]["source"], items[-1]["source"]
    return {"scope": first if first == last else f"{first} 至 {last}", "items": items, "changes": {}}


def commit(store, args):
    try:
        if not store.apply_actions(args):
            return False, "日程已变化，本组未执行。请重新核对范围。"
    except (ValueError, OSError, RuntimeError):
        return False, "未能核实写入结果，请查看日程后再试。"
    changes = args["changes"]
    if not changes:
        return True, f"已删除 {len(args['items'])} 项日程（{args['scope']}）。"
    return True, "已执行，" + summary(args) + "。"


def handle(engine, user, cid, message, today, role, selected=""):
    from app import actions, assistant_plan

    followup = _order_request(message.strip().rstrip("。！! ")) or execution_reply(message)
    history = engine.history.get(user,cid,17)[:-1] if followup else []
    decision = plan(engine.sched, message, today, history, selected)
    if not decision:
        return
    if decision.stop:
        return decision.stop, [], assistant_plan.task_state(message, [], [])
    tool, args = decision.tool, decision.args
    if not engine.tool_enabled(tool) or role != "admin":
        return "当前没有日程操作权限，未执行。", [], {}
    verdict = actions.gate(tool, args, user=user, cid=cid, message=message,
                           evidence=(engine.sched, today, role, history, selected))
    rec = verdict.get("action")
    # 新增校验不一致时，回读当前会话原文、日期和同名记录。只允许同一份清单重新过门控一次。
    if (tool == "add_schedule_batch" and verdict["decision"] == "deny" and not rec
            and verdict.get("reason") == "unverified_plan" and engine.tool_enabled(tool)):
        rows = engine.history.get(user, cid, 17)
        if (rows and rows[-1]["role"] == "user" and rows[-1]["content"] == message
                and not rows[-1].get("images")):
            prior = rows[:-1] if followup else []
            fresh = plan(engine.sched, rows[-1]["content"], today, prior, selected)
            names = {x["title"] for x in args["items"]}
            if fresh == decision and not any(x["title"] in names for x in engine.sched.list(args["date"])):
                verdict = actions.gate(tool, fresh.args, user=user, cid=cid, message=message,
                                       evidence=(engine.sched, today, role, prior, selected))
                rec = verdict.get("action")
    elif verdict["decision"] == "deny" and not rec and "order" in args.get("changes",{}):
        fresh = plan(engine.sched,message,today,history,selected)
        if fresh and fresh.stop:
            return fresh.stop, [], {}
        if (fresh and fresh.tool==tool and fresh.args.get("changes")==args["changes"]
                and fresh.args.get("scope")==args["scope"] and not fresh.review):
            args = fresh.args
            verdict = actions.gate(tool,args,user=user,cid=cid,message=message,
                                   evidence=(engine.sched,today,role,history,selected))
            rec = verdict.get("action")
    if verdict["decision"] == "pending":
        return "尚未执行，请核对下方范围后一次确认。", [rec], assistant_plan.task_state(message, [], [rec])
    if verdict["decision"] != "execute":
        if rec and rec.get("cid")==cid and rec["status"]=="executed" and tool=="add_schedule_batch":
            from app.agenda import check_receipt
            return check_receipt(engine.sched,rec), [], {}
        return "未重复提交，当前范围或执行状态无法核实。", [], {}
    if tool == "add_schedule_batch":
        try:
            added = engine.sched.add_many(args["items"], args["date"], unique=True)
            ok = len(added) == len(args["items"])
            where = "紧急分区" if all(x["quadrant"]=="q1" for x in added) else "指定分区"
            reply = f"已按原顺序添加 {len(added)} 项至 {args['date']} 的{where}。" if ok else "同日已有同名事项，整组未添加。"
        except (ValueError, OSError, RuntimeError):
            ok, reply = False, "未能核实写入结果，请查看日程后再试。"
        ids = [x["id"] for x in added] if ok else []
        details = [x["title"] for x in args["items"]]
        label = f"{args['date']} · 新增 {len(details)} 项日程"
    else:
        ok, reply = commit(engine.sched, args)
        ids = [x["sid"] for x in args["items"]] if ok else []
        if "replace" in args["changes"]:
            details = [x["title"] for x in args["changes"]["replace"]]
        elif "order" in args["changes"]:
            titles = {x["sid"]:x["title"] for x in args["items"]}
            details = [titles[sid] for sid in args["changes"]["order"]]
        else:
            details = [f"{x['source']} · {x['title']}" for x in args["items"]]
        label = summary(args)
    actions.finish(rec["id"], reply, verified=ok, record_ids=ids)
    task = assistant_plan.task_state(message, [tool] if ok else [], [], saved=ok, failed=not ok)
    task["actions"] = [rec["id"]]
    if tool == "add_schedule_batch":
        task["order_date"] = args["date"]
        task["order_ids"] = ids
    task["receipt"] = {"ok": ok, "summary": label, "count": len(details), "details": details}
    return reply, [], task
