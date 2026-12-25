# -*- coding: utf-8 -*-
"""AI 写操作统一权限门控（确认制 + 幂等 + 审计）。

设计目标（对应第二轮开发第 2 节）：
- 模型提案默认待确认。个人版按原话核验新增，另由独立策略核验日程变更；
- 用户仅咨询、分析、求建议时，任何写操作都被拦截（不产生待确认记录）；
- 确认必须绑定具体动作与参数：确认接口按动作 id 执行，执行前再校验参数指纹，
  参数不一致直接拒绝，避免「确认内容」与「实际执行内容」不一致；
- 幂等：同一用户 + 同一工具 + 同一参数在窗口期内重复提交，只保留/执行一次；
- 审计：放行、拦截、待确认、确认执行、失败、取消全部写入 data/ai_actions.jsonl；
- 执行结果只有后端真实返回成功才算成功，失败/未确认时给模型明确的禁止声明提示。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta

import config
from app import action_policy, schedule_intent
from app.logging_util import get_logger

log = get_logger()

ACTIONS_FILE = config.DATA_DIR / "ai_actions.json"
AUDIT_FILE = config.DATA_DIR / "ai_actions.jsonl"
LOCK_FILE = config.DATA_DIR / "ai_actions.lock"

# 待确认动作的有效期与幂等窗口（秒）
PENDING_TTL = int(os.environ.get("AI_ACTION_TTL", "1800"))
IDEM_WINDOW = int(os.environ.get("AI_ACTION_IDEM_WINDOW", "600"))
MAX_RECORDS = 800

# 操作类型
READ = "read"
CREATE = "create"
UPDATE = "update"
DELETE = "delete"

# 工具 → (操作类型, 资源域)
TOOL_ACTIONS: dict[str, tuple[str, str]] = {
    # 只读
    "web_search": (READ, "web"),
    "search_knowledge": (READ, "knowledge"),
    "list_categories": (READ, "knowledge"),
    "list_schedule": (READ, "schedule"),
    "get_schedule_history": (READ, "schedule"),
    "time_report": (READ, "schedule"),
    "schedule_time_report": (READ, "schedule"),
    "time_review_report": (READ, "schedule"),
    "get_plan": (READ, "schedule"),
    "finance_report": (READ, "finance"),
    "finance_trend": (READ, "finance"),
    "finance_list_debts": (READ, "finance"),
    # 新增
    "save_knowledge": (CREATE, "knowledge"),
    "create_category": (CREATE, "knowledge"),
    "add_schedule": (CREATE, "schedule"),
    "add_time_block": (CREATE, "schedule"),
    "add_schedule_batch": (CREATE, "schedule"),
    "save_day_notes": (UPDATE, "schedule"),
    "save_plan": (UPDATE, "schedule"),
    "time_start": (CREATE, "schedule"),
    "time_add": (CREATE, "schedule"),
    "finance_add_debt": (CREATE, "finance"),
    "finance_add_asset": (CREATE, "finance"),
    "finance_add_transaction": (CREATE, "finance"),
    "finance_record_snapshot": (CREATE, "finance"),
    # 修改
    "update_knowledge": (UPDATE, "knowledge"),
    "rename_category": (UPDATE, "knowledge"),
    "update_schedule": (UPDATE, "schedule"),
    "move_schedules": (UPDATE, "schedule"),
    "change_schedules": (UPDATE, "schedule"),
    "delete_schedules": (DELETE, "schedule"),
    "set_schedule_done": (UPDATE, "schedule"),
    "time_stop": (UPDATE, "schedule"),
    "time_review": (UPDATE, "schedule"),
    "finance_update_debt": (UPDATE, "finance"),
    "finance_repay": (UPDATE, "finance"),
    # 删除
    "delete_knowledge": (DELETE, "knowledge"),
    "delete_category": (DELETE, "knowledge"),
    "delete_schedule": (DELETE, "schedule"),
    "time_delete": (DELETE, "schedule"),
    "finance_delete_debt": (DELETE, "finance"),
}

CLASS_LABELS = {CREATE: "新增", UPDATE: "修改", DELETE: "删除", READ: "查询"}
RESOURCE_LABELS = {"knowledge": "知识库", "schedule": "日程", "finance": "财务", "web": "联网"}

# 明确的写指令动词（不含「安排」这类既可用于咨询又可用于写入的弱动词）
_STRONG_WRITE = (
    "添加", "新增", "新建", "创建", "加一条", "加个", "加一下", "加到", "加进", "加入",
    "记一下", "记下来", "记录下来", "帮我记", "帮我记录", "记录一下", "写进", "放进",
    "记住", "记到", "请记录", "帮我记录",
    "录入", "存入", "保存到", "保存这个", "存起来", "写入",
    "删掉", "删除", "移除", "撤销", "取消",
    "改成", "改为", "修改", "更新为", "调整", "改到",
    "标记完成", "标记为完成", "勾掉", "打勾",
    "还款", "还了", "已还", "还清", "结清",
)
# 咨询/分析类信号：与强写动词同时出现时仍需有明确祈使语气才视为写指令
_CONSULT = ("分析", "建议", "看法", "评估", "合理吗", "合理性", "风险",
            "该不该", "要不要", "值不值", "为什么", "怎么办", "有没有必要")
_IMPERATIVE = ("帮我", "替我", "给我", "请", "麻烦", "直接", "现在就")

_FAIL_MARKERS = ("失败", "错误", "无权限", "未找到", "不存在", "不能为空", "参数错误",
                 "未提供", "无法", "拒绝")

_lock = threading.RLock()


# ---------------- 基础工具 ----------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _canonical(args: dict) -> str:
    try:
        return json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except Exception:
        return str(args)


def args_hash(args: dict) -> str:
    return hashlib.sha1(_canonical(args).encode("utf-8")).hexdigest()


def idem_key(user: str, tool: str, args: dict) -> str:
    return hashlib.sha1(f"{user}|{tool}|{_canonical(args)}".encode("utf-8")).hexdigest()


def classify(tool: str) -> str | None:
    item = TOOL_ACTIONS.get(tool)
    return item[0] if item else None


def resource_of(tool: str) -> str:
    item = TOOL_ACTIONS.get(tool)
    return item[1] if item else "other"


def is_write(tool: str) -> bool:
    return classify(tool) in (CREATE, UPDATE, DELETE)


def explicit_write_intent(message: str, tool: str = "") -> bool:
    """判断用户本轮是否明确要求写入（而不是咨询/分析）。

    规则：必须出现强写动词；若同时出现咨询信号，则还需有明确祈使语气，
    避免「帮我分析一下明天的安排，给点建议」被误判为写指令。
    """
    msg = (message or "").strip()
    if not msg:
        return False
    if tool == "delete_schedule":
        return bool(re.search(r"删除|删掉|删去|移除|清空|清除|取消|删", msg)
                    and not schedule_intent.cautious(msg.replace("取消", "移除"))
                    and not schedule_intent.preview_only(msg)
                    and not re.search(r"不删|不移除|不取消|不清空|举例|假设|先看|只列|待确认", msg))
    if tool == "add_time_block":
        # 模型提出的排期只能生成待确认操作。原话直写另有逐字段核验。
        return bool(not schedule_intent.cautious(msg) and not schedule_intent.preview_only(msg)
                    and re.search(r"安排|排入|预留|留给|留出|排到|加到|加入|写入|添加|新增|增加", msg)
                    and re.search(r"时间线|安排|时段|预留|留给|留出|排入|\d{1,2}(?:点|[:：]\d{2})", msg))
    if tool in ("add_schedule", "add_schedule_batch", "update_schedule", "move_schedules"):
        if schedule_intent.correction(msg):
            return False
        if schedule_intent.cautious(msg):
            return False
        if tool in ("update_schedule", "move_schedules") and schedule_intent.is_move(msg):
            return True
        if tool.startswith("add_") and schedule_intent.is_add(msg):
            return True
    # 只看明确的录入前缀，正文可能是有问题、评估和建议的方案。
    if tool in ("", "save_knowledge") and re.match(r"^(?:请|麻烦)?(?:帮我|替我|给我)?(?:直接|原样)?(?:录入|写入|存入|保存|添加|记录)(?:到|进)?(?:我的)?知识库[：:,，\s]", msg):
        return True
    if not any(w in msg for w in _STRONG_WRITE):
        return False
    if any(w in msg for w in _CONSULT):
        return any(p in msg for p in _IMPERATIVE)
    return True


# ---------------- 持久化 ----------------

def _load() -> dict:
    try:
        if ACTIONS_FILE.exists():
            raw = json.loads(ACTIONS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception as e:
        log.warning("待确认动作读取失败: %s", e)
    return {}


def _save(data: dict) -> None:
    ACTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = ACTIONS_FILE.with_name(f"{ACTIONS_FILE.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ACTIONS_FILE)
    try:
        os.chmod(ACTIONS_FILE, 0o600)
    except Exception:
        pass


def _prune(data: dict) -> dict:
    """只保留最近 MAX_RECORDS 条，避免文件无限增长。"""
    if len(data) <= MAX_RECORDS:
        return data
    ordered = sorted(data.values(), key=lambda r: r.get("created_at") or "")
    keep = {r["id"]: r for r in ordered[-MAX_RECORDS:]}
    return keep


def _expire_locked(data: dict) -> None:
    deadline = datetime.now() - timedelta(seconds=PENDING_TTL)
    changed = False
    for rec in data.values():
        if rec.get("status") != "pending":
            continue
        try:
            created = datetime.fromisoformat(rec.get("created_at") or "")
        except Exception:
            created = datetime.now()
        if created < deadline:
            rec["status"] = "expired"
            rec["decided_at"] = _now()
            changed = True
            audit(rec, "expired", "超过确认时限自动失效")
    if changed:
        _save(data)


def audit(record: dict, decision: str, note: str = "") -> None:
    """写入审计日志（append-only JSONL，便于追溯）。"""
    try:
        AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = {
            "ts": _now(),
            "action_id": record.get("id"),
            "user": record.get("user"),
            "cid": record.get("cid"),
            "tool": record.get("tool"),
            "class": record.get("class"),
            "resource": record.get("resource"),
            "decision": decision,
            "args": record.get("args"),
            "note": (note or "")[:300],
        }
        with open(AUDIT_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        try:
            os.chmod(AUDIT_FILE, 0o600)
        except Exception:
            pass
    except Exception as e:
        log.warning("AI 动作审计写入失败: %s", e)


# ---------------- 摘要（给用户看的具体操作内容） ----------------

def summarize(tool: str, args: dict) -> str:
    if tool in action_policy.TOOLS:
        return action_policy.summary(args)
    g = lambda k, d="": (args.get(k) if args.get(k) is not None else d)
    if tool == "add_time_block":
        if isinstance(args.get("items"), list):
            return "、".join(summarize(tool, {k:x.get(k) for k in ("title","start","end","end_date")} |
                                        {"date":g("date")}) for x in args["items"] if isinstance(x,dict))
        end = (" 至 " + str(g('end_date') or g('date')) + " " + str(g('end'))) if g('end') else ""
        return f"时间线 {g('date')} {g('start')}{end}「{g('title')}」"
    if tool == "add_schedule":
        bits = [f"新增日程「{g('title')}」"]
        if g("date"):
            bits.append(f"日期 {g('date')}")
        if g("start") or g("end"):
            bits.append("时间线 " + str(g('start') or '?') + ("–" + str(g('end')) if g('end') else ""))
        bits.append(f"象限 {g('quadrant', 'q1')}")
        return "，".join(bits)
    if tool == "add_schedule_batch":
        items = args.get("items") or []
        titles = "、".join(str(x.get("title", "")) + (
            f"（时间线 {x['start']}" + (f"–{x['end']}" if x.get("end") else "") + "）"
            if x.get("start") else "") for x in items[:6] if isinstance(x, dict))
        more = f" 等 {len(items)} 条" if len(items) > 6 else f"（共 {len(items)} 条）"
        day = f"（{g('date')}）" if g("date") else ""
        return f"批量新增日程{day}：{titles}{more}"
    if tool == "move_schedules":
        items = g("items")
        return f"移动 {len(items)} 项日程至 {g('date')}：" + "、".join(
            f"「{x['title']}」({x['source']} → {x['quadrant']})" for x in items)
    if tool == "update_schedule":
        changes = [f"移到 {g('date')}"] if g("date") else []
        changes.extend(k for k in args if k not in ("sid", "date"))
        return f"修改日程 id={g('sid')}：" + "、".join(changes)
    if tool == "delete_schedule":
        return f"删除日程 id={g('sid')}"
    if tool == "set_schedule_done":
        return f"将日程 id={g('sid')} 标记为{'已完成' if args.get('done', True) else '未完成'}"
    if tool == "save_day_notes":
        return f"保存 {g('date') or '今天'} 的复盘笔记"
    if tool == "save_plan":
        return f"保存{g('period') or ''}规划"
    if tool in ("time_start", "time_stop", "time_add", "time_delete", "time_review"):
        return f"{tool}：{g('title') or g('tid') or ''}".strip("：")
    if tool == "finance_add_debt":
        return f"记录负债：{g('account')} {g('amount')} 元"
    if tool == "finance_update_debt":
        return f"修改负债 id={g('debt_id') or g('did')}"
    if tool == "finance_delete_debt":
        return f"删除负债 id={g('debt_id') or g('did')}"
    if tool == "finance_repay":
        return f"负债 {g('debt_id') or g('did')} 还款 {g('amount')} 元"
    if tool == "finance_add_asset":
        return f"记录资产：{g('name')} {g('amount')} 元"
    if tool == "finance_add_transaction":
        return f"记录流水：{g('type') or g('txn_type')} {g('amount')} 元"
    if tool == "finance_record_snapshot":
        return f"保存 {g('date') or '今天'} 财务全量盘点"
    if tool == "save_knowledge":
        return f"写入知识库：{g('title') or '（无标题）'}（分类 {g('category') or '自动'}）"
    if tool == "update_knowledge":
        return f"修改知识条目 id={g('kid')}"
    if tool == "delete_knowledge":
        return f"删除知识条目 id={g('kid')}"
    if tool in ("create_category", "rename_category", "delete_category"):
        return f"{CLASS_LABELS.get(classify(tool), '')}分类：{g('name') or g('old_name') or ''}"
    return f"{tool} {json.dumps(args, ensure_ascii=False)[:120]}"


# ---------------- 核心门控 ----------------

def gate(tool: str, args: dict, *, user: str, cid: str = "", message: str = "",
         approved: dict | None = None, literal_add: bool = False,
         selected_move: bool = False, evidence=None, turn_id="", deletion_preview=False) -> dict:
    """对单个工具调用做权限判定。

    返回四种决策：
    - {"decision":"allow"}                       只读工具，直接执行
    - {"decision":"deny","tool_out":...}         写操作被拦截（咨询/建议场景或参数不符）
    - {"decision":"pending","action":{...},"tool_out":...}   已登记待确认，未执行
    - {"decision":"execute","action":{...}}      已获用户确认且参数一致，可执行
    """
    # 仅限内部从用户原文确定性提取的参数，模型工具无此入口。
    if literal_add:
        parsed = schedule_intent.resolve(message, *evidence) if evidence else None
        trusted = ({"add_schedule":parsed.single,"add_time_block":parsed.block}.get(tool)
                   if parsed and not config.IS_ENTERPRISE else None)
        if not trusted or trusted != args:
            return {"decision":"deny","tool_out":"原文与拟写入内容不符，没有执行。"}
    policy = None
    if (tool in action_policy.TOOLS or tool == "add_schedule_batch" and evidence) and not approved:
        if (deletion_preview and tool == "delete_schedules" and not config.IS_ENTERPRISE
                and explicit_write_intent(message, "delete_schedule")):
            policy = action_policy.Decision(tool, args, review="助手筛选")
        elif evidence and not config.IS_ENTERPRISE:
            store, today, role, *context = evidence
            if role == "admin":
                policy = action_policy.plan(store, message, today, *context)
        if not policy or policy.stop or policy.tool != tool or policy.args != args:
            return {"decision":"deny","reason":"unverified_plan",
                    "tool_out":"操作范围不明确或记录已变化，没有执行。"}
    if not getattr(config, "AI_ACTION_GATE", False) and (
            config.IS_ENTERPRISE or resource_of(tool) != "schedule"):
        return {"decision": "allow"}
    cls = classify(tool)
    if cls is None or cls == READ:
        return {"decision": "allow"}

    res = resource_of(tool)
    label = f"{RESOURCE_LABELS.get(res, res)}{CLASS_LABELS.get(cls, cls)}"

    if approved:
        if approved.get("tool") != tool or approved.get("args_hash") != args_hash(args):
            rec = dict(approved)
            rec["args"] = args
            audit(rec, "deny", "确认参数与实际执行参数不一致")
            return {"decision": "deny",
                    "tool_out": ("【权限拦截】本次执行参数与用户确认的参数不一致，已拒绝执行。"
                                 "请重新向用户展示拟执行内容并请求确认。")}
        return {"decision": "execute", "action": approved}

    preview_move = selected_move and tool in ("update_schedule", "move_schedules") and not config.IS_ENTERPRISE
    if not policy and not literal_add and not preview_move and not explicit_write_intent(message, tool):
        rec = {"id": "act_" + uuid.uuid4().hex[:12], "user": user, "cid": cid,
               "tool": tool, "class": cls, "resource": res,
               "args": args, "args_hash": args_hash(args),
               "status": "denied", "created_at": _now(),
               "source_message": (message or "")[:200]}
        audit(rec, "deny", "当前指令未能核实该操作的授权范围")
        return {"decision": "deny",
                "tool_out": (f"【权限拦截】未核实{label}的授权，未产生变更。"
                             "回查原始目标和回执，区分咨询、执行和纠正。不要把工具拒绝解释成用户只是在咨询，"
                             "不要让用户复述明确的要求。不得绕过确认或扩大原授权。")}

    with _lock:
        data = _load()
        _expire_locked(data)
        key = idem_key(user, tool, args)
        now = datetime.now()
        for rec in data.values():
            if rec.get("user") != user or rec.get("idem_key") != key:
                continue
            if rec.get("status") == "executing":
                return {"decision": "deny", "tool_out": "相同操作正在执行，本次未重复提交。"}
            if rec.get("status") == "pending":
                if rec.get("cid") != cid:
                    return {"decision": "deny", "tool_out": "另一会话已有相同的待确认操作，请在原会话核对。"}
                return {"decision": "pending", "action": rec, "duplicate": True,
                        "tool_out": (f"【待确认·重复】相同操作已在待确认列表（id={rec['id']}："
                                     f"{rec.get('summary')}），未重复登记、未执行。"
                                     f"请提示用户查看确认卡片。")}
            if rec.get("status") == "executed":
                # 同一会话再次要求恢复原顺序时，清单可能已被手动打乱。
                # plan 已复核当前顺序确实不同，提交时还会逐项校验快照。
                if (tool == "change_schedules" and policy and not policy.review
                        and "order" in args["changes"] and rec.get("cid") == cid):
                    continue
                try:
                    done_at = datetime.fromisoformat(rec.get("executed_at") or "")
                except Exception:
                    done_at = now
                if (now - done_at).total_seconds() <= IDEM_WINDOW:
                    return {"decision": "deny", "action": rec,
                            "tool_out": (f"【幂等】该操作已于 {rec.get('executed_at')} 执行成功"
                                         f"（id={rec['id']}），本次为重复提交，已跳过，"
                                         f"不会产生重复记录。请如实告知用户结果。")}

        rec = {
            "id": "act_" + uuid.uuid4().hex[:12],
            "user": user, "cid": cid,
            "tool": tool, "class": cls, "resource": res,
            "args": args, "args_hash": args_hash(args),
            "idem_key": key,
            "summary": summarize(tool, args),
            "status": "pending",
            "created_at": _now(), "decided_at": None, "executed_at": None,
            "result": "", "source_message": (message or "")[:200],
        }
        if turn_id:
            rec["turn_id"] = turn_id
        if policy and policy.review:
            rec["summary"] = f"{policy.review} · {rec['summary']}"
        if literal_add or policy and not policy.review:
            rec.update(status="executing", decided_at=_now())
        data[rec["id"]] = rec
        _save(_prune(data))
    if rec["status"] == "executing":
        audit(rec, "execute", "用户原话与日程范围、目标快照和变更内容一致" if policy else
              "用户明确要求新增单条事项或计划时段，参数取自用户原文")
        return {"decision": "execute", "action": rec}
    audit(rec, "pending", "写操作已登记，等待用户确认")
    return {"decision": "pending", "action": rec,
            "tool_out": (f"【待用户确认】已登记{label}操作（id={rec['id']}）：{rec['summary']}。"
                         f"系统尚未执行，数据库没有任何变更。"
                         f"请向用户说明将要执行的具体内容，请其点击确认卡片；"
                         f"确认前禁止声称已完成。")}


def knowledge_action(user: str, cid: str, source: str) -> dict | None:
    """追问旧版操作时只在当前账号和会话中匹配，绝不用摘要授权新写入。"""
    with _lock:
        data = _load()
        _expire_locked(data)
        return next((r for r in reversed(list(data.values()))
                     if r.get("user") == user and r.get("cid") == cid
                     and r.get("tool") in ("save_knowledge", "update_knowledge")
                     and r.get("source_message") == source[:200]), None)


def get(action_id: str) -> dict | None:
    with _lock:
        return _load().get(action_id)


def task_actions(user, cid, ids):
    with _lock:
        data = _load()
        _expire_locked(data)
        return [data[k] for k in ids if k in data and data[k].get("user") == user
                and data[k].get("cid") == cid]


def list_pending(user: str) -> list[dict]:
    with _lock:
        data = _load()
        _expire_locked(data)
        recs = [r for r in data.values()
                if r.get("user") == user and r.get("status") == "pending"]
    return sorted(recs, key=lambda r: r.get("created_at") or "", reverse=True)


def cancel(action_id: str, user: str) -> dict | None:
    with _lock:
        data = _load()
        rec = data.get(action_id)
        if not rec or rec.get("user") != user:
            return None
        if rec.get("status") != "pending":
            return rec
        rec["status"] = "cancelled"
        rec["decided_at"] = _now()
        _save(data)
    audit(rec, "cancelled", "用户取消确认")
    return rec


def finish(action_id: str, tool_out: str, *, verified: bool | None = None, record_ids=None) -> dict | None:
    """确认执行结束后回填状态：仅当工具真实返回成功才算 executed。"""
    ok = verified if verified is not None else bool(tool_out) and not any(m in tool_out for m in _FAIL_MARKERS)
    with _lock:
        data = _load()
        rec = data.get(action_id)
        if not rec:
            return None
        rec["status"] = "executed" if ok else "failed"
        rec["executed_at"] = _now()
        if record_ids:
            rec["record_ids"] = list(record_ids)
        rec["result"] = (tool_out or "")[:800]
        _save(data)
    audit(rec, rec["status"], (tool_out or "")[:200])
    return rec


def mark_running(action_id: str) -> bool:
    """把待确认动作置为 executing，防止并发重复确认。"""
    with _lock:
        data = _load()
        _expire_locked(data)
        rec = data.get(action_id)
        if not rec or rec.get("status") != "pending":
            return False
        rec["status"] = "executing"
        rec["decided_at"] = _now()
        _save(data)
    return True


def reopen(action_id: str) -> None:
    """执行异常时把动作放回待确认，避免卡在 executing。"""
    with _lock:
        data = _load()
        rec = data.get(action_id)
        if rec and rec.get("status") == "executing":
            rec["status"] = "pending"
            _save(data)


def pending_payload(records: list[dict]) -> list[dict]:
    """同一用户、会话、轮次、工具只展示一张卡。保留每项独立的确认凭证。"""
    groups = {}
    for r in records:
        turn = r.get("turn_id") or (r.get("created_at"), r.get("source_message"))
        key = (r.get("user"), r.get("cid"), turn, r.get("tool"))
        groups.setdefault(key, []).append({
            "id": r.get("id"),
            "tool": r.get("tool"),
            "class": r.get("class"),
            "class_label": CLASS_LABELS.get(r.get("class"), r.get("class")),
            "resource": r.get("resource"),
            "resource_label": RESOURCE_LABELS.get(r.get("resource"), r.get("resource")),
            "summary": r.get("summary"),
            "args": r.get("args"),
            "created_at": r.get("created_at"),
        })
    out = []
    for members in groups.values():
        first = members[0]
        if len(members) == 1:
            out.append(first)
        else:
            out.append({**first, "members": members,
                        "summary": f"批量{first['class_label']} · {first['resource_label']} {len(members)} 项",
                        "args": {"items": [m["args"] for m in members]}})
    return out
