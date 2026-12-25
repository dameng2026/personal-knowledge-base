"""个人版对话中的事项和计划时间。只读复核不能扩大原请求授权。"""
from datetime import datetime, timedelta
import re

from app import actions, assistant_plan, schedule_intent as parse


def check_receipt(store, record):
    label = record["summary"]
    if record["status"] != "executed":
        status = {"cancelled":"已取消", "expired":"已过期", "executing":"正在执行，暂未核实",
                  "pending":"待确认", "failed":"未核实成功"}.get(record["status"], "待核实")
        return f"{status} · {label}，没有重复提交。"
    try:
        if store.verify_action(record):
            return f"已执行，已核实 · {label}，没有重复添加。"
    except (OSError, ValueError, KeyError):
        pass
    return "原操作已执行，当前记录已变化或暂时无法核实。没有重复添加。"


def _execute(store, user, cid, message, tool, args, evidence):
    verdict = actions.gate(tool, args, user=user, cid=cid, message=message, literal_add=True, evidence=evidence)
    rec = verdict.get("action")
    if not rec or rec["cid"] != cid:
        return verdict["tool_out"], None
    if verdict["decision"] != "execute":
        return check_receipt(store, rec), rec
    day, title = args["date"], args["title"]
    item = None
    try:
        if tool == "add_schedule":
            item = store.add_verified(title, day, args["start"], args.get("note",""), args.get("quadrant","q1"), args.get("end",""))
            if item:
                reply = f"已加入 {day} 日程「{title}」。"
                if args["start"]:
                    period = args["start"] + ("–" + args["end"] if args.get("end") else "")
                    reply += f"已在时间线安排 {period}。"
                if args.get("note"):
                    reply += "要求已保存在备注中。"
            else:
                reply = f"{day} 已有同名事项「{title}」，没有重复添加。"
        else:
            item = store.change_block(day=day, title=title, start=args["start"],
                                      end=args["end"], end_date=args["end_date"])
            period = args["start"]
            if args["end"]:
                period += "–" + ("次日" if day != args["end_date"] else "") + args["end"]
            reply = (f"已在 {day} 时间线安排 {period}「{title}」。" if item
                     else f"{day} 已有此安排，没有重复添加。")
    except ValueError as exc:
        reply = f"未添加「{title}」。{exc}"
    except (OSError, RuntimeError):
        reply = f"未能核实 {day} 的「{title}」是否写入，没有重复提交。"
    rec = actions.finish(rec["id"], reply, verified=bool(item),
                         record_ids=[item["id"]] if item else [])
    return reply, rec


def handle(engine, user, cid, message, now, rows, selected, intent):
    """返回 (文本, 卡片, 任务)，无确定结果时交回常规流程。"""
    if intent.problem:
        return intent.problem, [], assistant_plan.task_state(message, [], [], failed=True)
    source = message
    evidence = (now, rows, selected)
    correction = parse.correction(message)
    query = parse.receipt_query(message)
    if correction or query:
        if [x["role"] for x in rows] != ["user","assistant"]:
            if query:
                return
            return "没有找到可唯一定位的原请求。你要补加哪件事？", [], {}
        ask, answer = rows
        task = answer.get("task") or {}
        ids = task.get("actions", [])
        records = actions.task_actions(user, cid, ids) if ids else []
        if records and all(r["tool"] in ("add_schedule","add_time_block","add_schedule_batch") for r in records):
            pending = [r for r in records if r["status"] == "pending"]
            return "\n".join(check_receipt(engine.sched, r) for r in records), pending, task
        if query:
            return
        source = ask["content"]
        try:
            prior = datetime.fromisoformat(ask.get("turn_started_at") or ask["timestamp"])
            if not prior.tzinfo:
                prior = prior.astimezone()
        except (ValueError, KeyError, TypeError):
            prior = None
        if (ids or ask.get("images") or not prior or not timedelta() <= now-prior <= timedelta(days=1)
                or any(x.get("name") != "list_schedule" for x in answer.get("tool_calls") or [])
                or not parse.dates(source, prior.date()) or task.get("status") in ("saved","cancelled","pending")):
            return "无法核实原事项或执行状态，没有新增。你指的是哪条日程？", [], {}
        # 仅复核上一轮用户原话。使用原始发话时间，不用当前选中日或助手回复。
        evidence = (prior, [], "")
        intent = parse.resolve(source, *evidence)
        if not intent.single or intent.block or intent.day < now.date().isoformat():
            return "没有找到唯一、仍有效的待新增事项。你指的是哪条日程？", [], {}
    if not intent.single and not intent.block:
        if intent.ambiguous and intent.adding and not re.search("每天|连续|多天|分别|一周",message):
            return "目标日期无效或有多个可能，尚未添加。要放在哪一天？", [], assistant_plan.task_state(message,[],[],failed=True)
        return
    lines, records = [], []
    for tool, args in (("add_schedule",intent.single),("add_time_block",intent.block)):
        if args:
            reply, rec = _execute(engine.sched,user,cid,source,tool,args,evidence)
            lines.append(reply)
            if rec:
                records.append(rec)
    pending = [r for r in records if r["status"]=="pending"]
    done = [r["tool"] for r in records if r["status"]=="executed"]
    task = assistant_plan.task_state(source, done, pending, saved=bool(done), failed=len(done)!=len(lines))
    task["actions"] = [r["id"] for r in records]
    return "\n".join(lines), pending, task
