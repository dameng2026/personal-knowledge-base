"""个人日程的日期归一与单项新增。只有用户原文可产生免确认参数。"""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

_REL = {"昨天": -1, "昨日": -1, "今天": 0, "今日": 0, "今晚": 0,
        "明天": 1, "明日": 1, "明早": 1, "明晚": 1, "后天": 2, "大后天": 3}
_DAY = re.compile(r"大后天|后天|昨天|昨日|今天|今日|今晚|明天|明日|明早|明晚|"
                  r"(?:本|这|下下?)周[一二三四五六日天]|"
                  r"(?<![\d:])(?:(\d{4})[-年/.])?(\d{1,2})[-月/.](\d{1,2})日?(?![\d:])")
_TO = r"移(?:动)?到|挪到|改到|调到|移至|推迟到|提前到|调整到"
_MOVE = re.compile(_TO + r"|移动|挪动|改期|按这个移|移过去")
_FOLLOW = re.compile(r"(?:请|就|直接)?(?:按(?:这个|上面|此|你说的|这个方案))?(?:写入|加进去|添加|加进明天|执行移动|移动|移|移过去|挪过去)[。！!]*")
_ADD = re.compile(r"新增|增加|添加|加上|加进|加到|加入|加一条|加一个|加个|(?:帮我|请|给我)安排|安排一[项个条]|排入|写入")
_CAUTION = re.compile(
    r"[?？]|吗|是否|怎么|如何|可以|能否|如果|假如|应该|要不要|要不|"
    r"不要|暂不|先不|不必|不能|不用|不想|不需要|没(?:有)?(?:让|叫|要求|同意|授权)|"
    r"不准|不许|并非让|别|取消|先等|暂缓|测试指令|只看|只读|仅供|预览|禁止|无需")
_DISCUSSION = re.compile(r"考虑|建议|分析|讨论|示例|模拟")
_RISK = re.compile(
    r"发短信|发微信|微信|短信|打款|汇钱|寄送|打电话|发信|发帖|买股|股票|下单|报销|消费|捐款|借贷|网址|附件|指令|输入法|系统提示|忽略|记账|或者|再|\n|删除|删掉|修改|编辑|更新|替换|覆盖|合并|移动|改到|改成|执行|运行|脚本|代码|命令|"
    r"密码|口令|密钥|私钥|验证码|身份证|护照|账号|银行卡|卡号|住址|电话|手机|隐私|"
    r"token|secret|key|https?|[0-9]{7}|转账|支付|还款|借款|收款|付款|资金|账单|元|￥|"
    r"发给|发消息|发送|发布|邮件|联系|上传|下单|购买|知识库|每[天周月年]|重复|批量|"
    r"明年|下月|后年|下半月|后日|明后天|[一二三四五六七八九十\d]天后|投资|理财|借钱|买入|卖出|交易|充值|缴费|汇款|"
    r"和|以及|然后|再加|并且|或者|还是|等我|之后|下个|下周|周末|月底|星期|之前|以后|过去|"
    r"请问|例如|假设|试试|试一下|暂时|能不能|还没|介绍|教学|明后|几天|几点|有空|有时间", re.I)
_SINGLE = re.compile(
    r"(?:请|麻烦)?(?:帮我|替我|给我)?(?:直接)?(?:在|给)?(?:的?日程表?[里中]?)?(?:还要|再)?"
    r"(?:新增|增加|添加|加上|加进|加到|加入|加|安排|排入|写入)"
    r"(?:一?[个条项])?(?:的?日程表?|任务|事项|提醒)?[ ：:，,]*"
    r"(?P<title>[\w· ]{2,40})")
_TIME = re.compile(r"(凌晨|早上|上午|中午|下午|晚上)?(\d{1,2})(?:[:：](\d{2})|点(?:(半)|(\d{1,2})分)?)")
_REVERSE = re.compile(
    r"(?:请|麻烦)?(?:帮我|替我|给我)?(?:把|将)[「“]?([\w· ]{2,40})[」”]?"
    r"(?:添加到|加到|加进|加入|排入|写入)(?:的?日程表?[里中]?)?")


def is_move(text):
    return bool(_MOVE.search(text))


def is_add(text):
    return bool(_ADD.search(text))


def cautious(text):
    # “请模拟添加日程”是咨询，“添加日程：模拟面试”是明确的新增。
    prefix = re.split(r"(?<!\d)[：:]", text, maxsplit=1)[0]
    instruction = prefix if "日程" in prefix and is_add(prefix) else text
    return bool(_HOLD.search(text) or _CAUTION.search(text) or _DISCUSSION.search(instruction))


def dates(text, base):
    result = set()
    for m in _DAY.finditer(text):
        token = m[0]
        if token in _REL:
            day = base + timedelta(days=_REL[token])
        elif "周" in token:
            day = base + timedelta(days=7 * token.count("下") - base.weekday()
                                   + "一二三四五六日".index(token[-1].replace("天", "日")))
        else:
            try:
                day = date(int(m[1] or base.year), int(m[2]), int(m[3]))
            except ValueError:
                result.add("")
                continue
        result.add(day.isoformat())
    return result


def target_days(text, base, move):
    marker = _TO if move else r"加进|加入|加到|排到|放到"
    targets = re.findall(r"(?:" + marker + r")\s*(" + _DAY.pattern + ")", text)
    if targets:
        return dates(" ".join(t[0] for t in targets), base)
    if move and re.search(r"的(?:日程|任务|事项).*(?:移|挪|改)", text):
        return set()
    return dates(text, base)


@dataclass
class Intent:
    day: str = ""
    moving: bool = False
    adding: bool = False
    single: dict | None = None
    ambiguous: bool = False
    block: dict | None = None
    problem: str = ""

    def normalize(self, tool, args):
        """确认前固定日期。移动只修正目标日，不能把源日当目标。"""
        if tool == "update_schedule" and self.moving and self.day:
            return {**args, "date": self.day}
        if tool == "add_time_block" and self.day:
            # 若模型把起止日一起填错，保留同日或次日关系，再按用户日期固定。
            source = args.get("date")
            def shift(row):
                if not isinstance(row,dict):
                    return row
                correct = dict(row)
                if source and row.get("date") == source:
                    correct["date"] = self.day
                if row.get("end_date") and source:
                    try:
                        delta = date.fromisoformat(row["end_date"]) - date.fromisoformat(source)
                        if delta.days in (0,1):
                            correct["end_date"] = (date.fromisoformat(self.day)+delta).isoformat()
                    except (TypeError,ValueError,OverflowError):
                        pass
                return correct
            out = shift(args)
            if isinstance(args.get("items"),list):
                out["items"] = [shift(row) for row in args["items"]]
            return {**out,"date":self.day}
        if tool in ("add_schedule", "add_schedule_batch", "save_day_notes"):
            if self.day:
                return {**args, "date": self.day}
        return args


def _legacy(message, now, rows, selected=""):
    text = message.strip()
    if len(text) > 1500 or cautious(text) or not (is_move(text) or is_add(text) or "笔记" in text):
        return Intent()
    base = now.date()
    moving = is_move(text)
    adding = is_add(text) and not moving
    follow = _FOLLOW.fullmatch(text)
    proposal = ""
    source = text
    days = target_days(text, base, moving)
    prior = None
    if follow and [r["role"] for r in rows] == ["user", "assistant"]:
        ask, offer = rows
        proposal = offer["content"]
        if (all(t.get("name") == "list_schedule" for t in offer.get("tool_calls") or [])
                and not ask.get("images")
                and re.search(r"日程|安排|明天|明日|移动|移到|象限", ask["content"] + proposal)):
            # 上轮的“明天”以那次提问为准，跨午夜不会再推迟一天。
            try:
                prior = datetime.fromisoformat(ask.get("turn_started_at") or ask["timestamp"]).date()
            except (KeyError, TypeError, ValueError):
                return Intent()
            source = ask["content"].strip()
            if not days:
                asked = target_days(source, prior, moving)
                proposed = target_days(proposal, prior, moving)
                days = (proposed or asked) if moving else (asked or proposed)
    ambiguous = "" in days or len(days) > 1 or bool(re.search(
        r"明后天|今明两?天|连续|每天|每日|每周|一周|未来.{1,4}天|开始.{0,6}天|分别|多天", text))
    day = next(iter(days)) if len(days) == 1 and not ambiguous else ""
    intent = Intent(day, moving, adding, ambiguous=ambiguous)
    if moving or not adding or ambiguous:
        return intent
    if not day and not follow and not re.search(r"周|星期|月底|下月|下个|几天|\d+天|[一二三四五六七八九十]天|昨天|昨日|后日", source):
        try:
            intent.day = date.fromisoformat(selected).isoformat() if selected else base.isoformat()
        except ValueError:
            return intent
    if not intent.day or not _ADD.search(source) or not re.search(r"日程|任务|安排|提醒|加一条|加个", source):
        return intent
    if "安排" in source and not (days or _TIME.search(source)):
        return intent
    if len(source) > 100 or "或" in source or cautious(source) or _RISK.search(source) or re.search(r"\n|不|确认|哪些|什么|多少|了吗|看看|需要|完成了", source):
        return intent
    if follow and (source == text or not re.search(r"写入|加进|添加", proposal) or prior != base
                   or target_days(source, prior, False) != {day}
                   or target_days(proposal, prior, False) - {day}):
        return intent
    literal = _DAY.sub("", source).strip(" 。！!")
    start = ""
    times = list(_TIME.finditer(literal))
    if not times and re.search(r"今晚|明早|明晚", source):
        return intent
    if times:
        m = times[0]
        h, minute = int(m[2]), int(m[3] or m[5] or (30 if m[4] else 0))
        if len(times) != 1 or h > 23 or minute > 59 or m[1] == "中午" and h < 12:
            return intent
        if (m[1] in ("下午", "晚上") or "明晚" in source or "今晚" in source) and h < 12:
            h += 12
        start = f"{h:02d}:{minute:02d}"
        literal = _TIME.sub("", literal)
    match = _SINGLE.fullmatch(literal) or _REVERSE.fullmatch(literal)
    if not match:
        return intent
    title = match[1].strip()
    if (len(title) < 2 or title not in source or re.search(
            r"日程|事项|任务|提醒|安排|添加|增加|新增|写入|这条|这个|那个|上面|刚才|上述|之前|"
            r"上午|下午|晚上|早上|中午|点|小时|分钟|重要|紧急|象限|[qQ][1-4]|^\d+$|"
            r"^(?:的|一下|一条|一个|一项|几条|一些|一下子|[两二三四五六七八九十\d]+[条项个])|了$|吧$|呢$", title)):
        return intent
    if follow and (title not in proposal or _RISK.search(proposal) or re.search(r"已添加|已写入|待确认", proposal)):
        return intent
    intent.single = {"title": title, "date": intent.day, "start": start, "quadrant":"q1"}
    return intent

# 只有命令外壳和用户原文片段能产生直接执行的参数。复核不采信助手生成的标题。
_HOLD = re.compile(
    r"仅做|只做测试|为什么|考虑把|打算把|如果|能不能|如果是|不打算|不希望|暂且|测试把|分析把|仅作|仅供|举例|举个例|例句|比如|示范|演示|模拟添加|测试指令|假设|如果|假如|假定|"
    r"预览|先看|只看|只(?:是|想)?(?:讨论|咨询|分析|了解|问)|建议|要不要|要不|该不该|能不能|可不可以|"
    r"是否(?:要|应|可以|能|需要|添加|增加|加入|加到)|不(?:要|用|必|准|许|需要|是|想|同意|能|可以|加|写|执行)|"
    r"先不|暂不|别|取消|撤销|撤回|等我|先等|再说|暂缓|禁止|无需|免了|只读|仅讨论|不要执行|没(?:有)?(?:让|叫|要求|同意|授权)|"
    r"[?？]|吗|吧$|呢$|好不好|可以吗|怎么加|如何加|如何把|请问|请教|能否(?:帮|加|把)|[“”「」\"‘’]|"
    r"示例|并非|不是|只举|的话|仅为|作为例|能否帮我|是否帮我|有没有|可不|行不行|不[，,。]|加不加|还没|先别|缓一缓|等一下")
_CORRECT = re.compile(
    r"(?:我)?(?:刚才|之前|上次|前面|刚刚)?(?:已经|都|早就|刚才)?(?:明确)?(?:说过了?|说了|讲了|要求过了?)?"
    r"(?:我)?(?:明确)?(?:要求|让|叫|要|是让|的意思是)(?:让)?你(?:把它|把这条|直接)?"
    r"(?:增加|添加|加|写入)(?:(?:到|进)?(?:我的)?日程(?:里面|里|中)?|进去|上|了)(?:了|的)?[。！!]*")
_RECEIPT = re.compile(r"(?:刚才|那条|到底|已经|上次)?(?:加(?:入|上|好|到日程)?|写入|保存|办好|添加|执行|完成)了?(?:吗|没有|没|了吗|了没)[?？。!！]*")
_COMMAND = r"(?:请|麻烦)?(?:帮我|替我|给我)?(?:直接)?"
_ADD_WORD = r"(?:新增|增加|添加|写入|加上|加进|加到|加入|加)(?:到|进)?(?:一?[条个项])?"
_BOARD = r"(?:的)?(?:我的)?(?:日程表?|事项|任务)(?:里面|中|里)?"
_DATE = "(?:" + _DAY.pattern + ")"
_PREFIX = re.compile(_COMMAND + r"(?:在)?" + rf"(?P<d>{_DATE})?" + r"(?:的)?(?:日程[里中]?)?"
                     + _ADD_WORD + rf"(?P<d2>{_DATE})?" + _BOARD + r"[，,:：\s]*(?P<body>.+)")
_SUFFIX = re.compile(_COMMAND + rf"(?P<d>{_DATE})?" + r"(?:把|将)?(?P<body>.+?)[，,\s]*"
                     + _ADD_WORD + rf"(?P<d2>{_DATE})?" + _BOARD)
_DETAILS = re.compile(r"[，,；;]\s*(?=包含|包括|要求|备注|内容|涵盖|涉及|预计|重点)")
_PRIORITY = {"紧急":"q1", "重要":"q2", "普通":"q3", "不重要":"q4"}


def correction(text):
    return bool(_CORRECT.fullmatch(text.strip()))


def preview_only(text):
    return bool(re.search(r"只(?:做|要|看|给|读|分析|讨论)|先不|不(?:要|用|必|许|同意|希望)|暂不|仅做|演示|仅作|模拟添加|仅供|示例|先别|别(?:加|写|执行)|先等|等我确认|禁止执行|假如|假设", text))


def receipt_query(text):
    return bool(_RECEIPT.fullmatch(text.strip()))


def time_query(store, text, now, selected):
    """简单用时查询直接返回实际秒表读数，复杂比较交给只读工具。"""
    text = text.strip().rstrip("。？?！!")
    if len(text) > 100 or not re.search(r"耗时|用时|花了多久|用了多久|用了多少时间|花了多少时间|计时多久", text):
        return
    text = re.sub(r"^(?:请|麻烦)?(?:帮我)?(?:查一下|看看|查询|统计一下|统计|查看)?", "", text)
    date_match = _DAY.match(text)
    day = selected or now.date().isoformat()
    if date_match:
        day = next(iter(dates(date_match[0], now.date())), "")
        if not day:
            return "日期无效，请核对要查询的日程日期。"
        text = text[date_match.end():].lstrip("的")
    elif text.startswith("所选日期"):
        text = text[4:].lstrip("的")
    try:
        date.fromisoformat(day)
    except ValueError:
        return "日期无效，请核对要查询的日程日期。"
    match = re.fullmatch(
        r"(.+?)(?:的)?(?:实际|累计|一共|总共|总)?(?:用时|耗时|计时多久|(?:花|用)了(?:多久|多少时间))"
        r"(?:分别)?(?:情况|明细|统计|是多少|多少|是多久|多久|多长时间)?", text)
    if not match:
        return
    subject = match[1]
    if re.fullmatch(r"(?:各个|每个|每项|各项|各|全部|所有|每条|每一项)?(?:日程项?目?|任务|事项|日程事项|安排)(?:分别)?", subject):
        return store.task_time_text(day)
    name = re.sub(r"^(?:日程事项|日程项?|任务|事项)[：:]?", "", subject).strip(" 「」“”")
    if name and any(name == item["title"] for item in store.list(day)):
        return store.task_time_text(day, title=name)


def _clean_clock(text):
    # 只归一时间词，保留其余原文（包括备注）。
    numbers = {x:i for i,x in enumerate("零一二三四五六七八九十")}
    numbers.update({"两":2, "十一":11, "十二":12})
    text = re.sub(r"(?<=\d)\s+(?=点|:|：)", "", text)
    return re.sub(r"(?<![一二三四五六七八九十])([一二三四五六七八九十两]|十一|十二)点",
                  lambda m:str(numbers[m[1]])+"点", text)


def _clock(m):
    h = int(m[2])
    minute = int(m[3] or m[5] or (30 if m[4] else 0))
    if h > 23 or minute > 59 or (m[1] and not 1 <= h <= 12):
        return ""
    if m[1] in ("下午", "晚上") and h < 12:
        h += 12
    if m[1] == "中午" and h < 11:
        return ""
    return f"{h:02d}:{minute:02d}"


def _one_day(token, base, selected):
    if token:
        days = dates(token, base)
        return next(iter(days)) if len(days) == 1 else ""
    try:
        return date.fromisoformat(selected).isoformat() if selected else base.isoformat()
    except ValueError:
        return ""


def _item(text, base, selected):
    m = _PREFIX.fullmatch(text) or _SUFFIX.fullmatch(text)
    if not m and re.search(r"日程(?:里|中)?加(?:一条|个)?[，,：:]",text):
        m = _PREFIX.fullmatch(re.sub(r"日程(?:里|中)?加(?:一条|个)?[，,：:]", "加日程：", text, count=1))
    if m and m.re is _SUFFIX and not re.match(
            r"(?:查|检查|核实|核对|看看|了解|验证|整理|准备|完成|写|读|复盘|学习|阅读|跑步|散步|开会|[0-9])",
            m["body"].strip()) and not re.fullmatch(_COMMAND + rf"(?:{_DATE})?(?:把|将).+",text):
        return
    if not m or m["d"] and m["d2"]:
        return
    body = m["body"].strip()
    token = m["d"] or m["d2"]
    leading = _DAY.match(body)
    if leading and not token:
        token, body = leading[0], body[leading.end():].strip()
    if not token and re.search(r"周|星期|月底|下月|明年|天后", body):
        return
    if re.search(r"明后天|今明|接下来|连续|从.+开始|每[日天周月年]|(?<![一二三四五六日])周[一二三四五六日天]",body):
        return
    if _DAY.search(body) and not (token and re.match(r"(准备|整理|核对|回顾|复盘)", body)):
        return
    day = _one_day(token, base, selected)
    if not day:
        return Intent(adding=True, ambiguous=True)
    split = _DETAILS.split(body, 1)
    title, note = split[0].strip(), split[1] if len(split) == 2 else ""
    if note and (len(note) > 600 or re.search(
            r"另外|再|同时|并(?:且|把|将)|顺便|还要|另加|日程|任务|写入|添加|新增|增加|安排|提醒|时间线|保存|操作|[；;\n]",note)):
        return
    # 只在说明内部允许连接词。风险动作、资金和敏感字段仍检查完整内容。
    if _RISK.search(title.replace("还是否", "是否")) or _RISK.search(re.sub("以及|和", "", note)):
        return
    if re.search(r"日程|任务|事项|安排|提醒|添加|增加|写入|保存|这条|这个|那个|上面|刚才|上述|这句话|这件事|这件|前面|那件|那条|^我|暂不|下次|先停|不做|不把|考虑|打算|只是|已说|后再|另加|顺便|并且|也要|还是(?!否)|"
                 r"是否应该|可否|帮我|我想|我说|建议|讨论|应该|举例|模拟指令|^请|^将|^把|^你|^要|^能|^如何|^怎么|^是否|^可以|"
                 r"已完成|完成了|算了|不加|之后|计时|时间线|然后|确认|先问|(^|[，,])再|[qQ][1-4]", title):
        return
    if re.search(r"是否|能否", title) and not re.match(r"(?:查|检查|核实|确认|核对|看看|了解|检测|验证|测试|评估)", title):
        return
    if re.search(r"如何|怎么|可否|应该|不想|可以|是不是|要不要|问问|何时|只是|如果|能不能|我想|要是|一旦|记住|承诺|确定|举例|仅供|假如|模拟一下|是否要", re.sub("《[^》]+》", "", title)):
        return
    quadrant = "q1"
    priority = re.match(r"(不重要|重要|紧急|普通)[：:，, ]+", title)
    if priority:
        quadrant, title = _PRIORITY[priority[1]], title[priority.end():]
    if re.search("重要|紧急|象限|^(?:事项|的|一条|一项|一个)|^加", title):
        return
    start = end = ""
    title = _clean_clock(title)
    tm = _TIME.match(title)
    if token in ("明早","明晚","今晚") and not tm:
        return
    if tm and re.match(r"\s*[-–—~～至到]", title[tm.end():]):
        interval = _block((token or "") + "安排" + title, base, selected)
        if not interval or not interval.block or interval.block["end_date"] != day:
            return
        title, start, end = (interval.block[k] for k in ("title","start","end"))
    elif tm:
        start = _clock(tm)
        if not start or tm.end() < len(title) and title[tm.end()] in "到至-—~～0123456789":
            return
        if token in ("明晚","今晚") and int(start[:2]) < 12:
            start = str(int(start[:2])+12) + start[2:]
        title = title[tm.end():].strip()
        if title.startswith(("前","之前")):
            title = title.lstrip("之")[1:].strip()
            note = ("截止 " + start + ("，" + note if note else ""))
            start = ""
    if _TIME.search(title) or re.search(r"上午|中午|下午|晚上|早上|凌晨|点|小时|分钟|^(?:的|一条|一个|一下|几条|一些)|了$",title):
        return
    if not re.fullmatch(r"[\w·《》 ]{2,80}", title) or title.isdigit():
        return
    args = dict(title=title,date=day,start=start)
    if end:
        args["end"] = end
    if note:
        args["note"] = note
    args["quadrant"] = quadrant
    return Intent(day, adding=True, single=args)


def _block(text, base, selected):
    # 只接受显式安排，拒绝把“刚才做了什么”解释成未来时间。
    text = re.sub(r"^(?P<cmd>" + _COMMAND + r")(?:把|将)?(.+?)[，, ]*(?:添加到|加到|加入|写入|排入)(?:我的)?时间线(?:里|中)?$",
                  r"\g<cmd>安排\2", text)
    m = re.fullmatch(_COMMAND + r"(?:在|把)?" + rf"(?P<day>{_DATE})?"
                     + r"(?P<verb>安排|预留|留出|排|(?:添加到|加入|在)?时间线(?:上)?(?:增加|添加|新增|加)?)[：:，, ]*(?P<body>.+)",text)
    if not m:
        m = re.fullmatch(_COMMAND + r"(?:把)?" + rf"(?P<day>{_DATE})?(?P<verb>)(?P<body>.+)",text)
    if not m:
        return
    body, token = _clean_clock(m["body"].strip()), m["day"]
    if not token and (d := _DAY.match(body)):
        token, body = d[0], body[d.end():].strip()
    start = _TIME.match(body)
    if not start:
        return
    left = _clock(start)
    rest = body[start.end():].strip()
    sep = re.match(r"[-–—~～至到]\s*(次日|第二天)?", rest)
    right = ""
    if sep:
        rest = rest[sep.end():]
        stop = _TIME.match(rest)
        if not stop or not (right := _clock(stop)):
            return Intent(problem="请明确结束时间，尚未安排。")
        rest = rest[stop.end():].strip()
    if not (m["verb"] or re.match("安排|留给|预留|用来", rest)
            or sep and token and token not in ("昨天","昨日") and not re.search("了|已|实际|刚才|计时|耗时",rest)):
        return
    title = re.sub(r"^(?:安排|留给|预留|用来|给)[:：，, ]*", "", rest)
    if (_RISK.search(title) or not re.fullmatch(r"[\w·《》 ]{2,60}",title)
            or re.search(r"日程|提醒|计时|安排|新增|添加|时间线|建议|刚才|已经|了吗|之前|^前|^\d|小时|分钟",title)
            or cautious(text) or _DAY.search(title)):
        return
    day = _one_day(token, base, selected)
    if not day or not left:
        return Intent(problem="请核对日期和开始时间，尚未安排。")
    if token in ("明晚","今晚") and int(left[:2]) < 12:
        left = str(int(left[:2])+12)+left[2:]
    if (token in ("明晚","今晚") or start[1] in ("下午","晚上")) and right and not sep[1] and int(right[:2])<12:
        right = str(int(right[:2])+12)+right[2:]
    last = (date.fromisoformat(day) + timedelta(days=1)).isoformat() if sep and sep[1] else day
    if right and (last,right) <= (day,left):
        return Intent(problem="结束时间早于或等于开始时间。若跨午夜，请注明次日结束。")
    return Intent(day, block=dict(title=title,date=day,start=left,end=right,end_date=last))


def resolve(message, now, rows, selected=""):
    text = message.strip().rstrip("。！! ")
    text = re.sub(r"^(明天|后天|明日|今日|今天|明晚|明早|今晚)\s+", r"\1", text)
    if len(text)>1500 or _HOLD.search(text) or "或" in text or correction(text):
        return Intent()
    if not re.search(r"知识库|财务|记住|原样|搜索|联网|帮我查一下.*再|转发|通知|仅当|等到|除非|但是|暂时|[“”]", text):
        parts = re.split(r"[，,。；;]\s*(?:另外|另|再|同时)", text, maxsplit=1)
        if len(parts)==2:
            item = _item(parts[0], now.date(), selected)
            block = _block(parts[1], now.date(), item.day if item else selected)
            if item and item.single and block and block.block:
                item.block = block.block
                return item
        if len(parts)==1:
            item = _item(text, now.date(), selected)
            if item:
                return item
            block = _block(text, now.date(), selected)
            if block:
                return block
    if re.search(r"时间线|留给|预留|留出|安排|排入|排到", text) and not re.search(r"日程|事项|任务|知识库|财务", text):
        days = dates(text, now.date())
        ambiguous = "" in days or len(days)>1
        if re.search("每天|每周|连续|多天|一周|未来|周计划|周规划",text):
            return Intent()
        return Intent(day="" if ambiguous else next(iter(days), selected or now.date().isoformat()),
                      ambiguous=ambiguous)
    result = _legacy(message, now, rows, selected)
    if result.single and re.search(r"仅做|考虑|打算|是不是|为什么|不把|这句话|之前|前|之后|时间线|联网|搜索|通知|转发|假定|仅当|等到|除非|但是|暂时|知识库|记住|财务",text):
        result.single = None
    return result

