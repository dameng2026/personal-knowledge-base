# -*- coding: utf-8 -*-
"""每日日程：以「天」为单位规划，事项按优先级象限（紧急/重要/普通/不重要）归类，
并附当日复盘笔记、实际耗时记录（独立计时）与月/周规划。

数据保存在 data/schedules.json：
{
  "version": 2,
  "days": {
    "YYYY-MM-DD": {
      "items": [{"id","title","quadrant","start","end","note","done","created"}],
      "notes": {"memo","capacity","optimize","review","updated_at"}
    }
  },
  "timelogs": {"YYYY-MM-DD": [{"id","title","start","end","seconds","status","note"}]},
  "plans": {"month": {"YYYY-MM": {"theme","goals":[...]}},
            "week":  {"YYYY-MM-DD(周一)": {"theme","goals":[...]}}}
}

不再有「默认作息模板」与跨日自动重置：历史日期长期保留，可回看、可提前规划未来。
"""
from __future__ import annotations

import json
import hashlib
from copy import deepcopy
import os
import re
import threading
import uuid
from datetime import date as _date, datetime, timedelta

import config
from app.logging_util import get_logger

log = get_logger()

# 四象限：key 固定，展示名与行动建议供前端与 AI 共用
# 语义为「优先级阶梯」：紧急 > 重要 > 普通 > 不重要
QUADRANTS = [
    {"key": "q1", "name": "紧急", "hint": "立即处理"},
    {"key": "q2", "name": "重要", "hint": "优先安排"},
    {"key": "q3", "name": "普通", "hint": "按序处理"},
    {"key": "q4", "name": "不重要", "hint": "可延后"},
]
QUADRANT_KEYS = [q["key"] for q in QUADRANTS]
QUADRANT_NAMES = {q["key"]: q["name"] for q in QUADRANTS}

# 复盘笔记四栏
NOTE_KEYS = [
    {"key": "memo", "label": "今日复盘", "placeholder": "今天做了什么？有哪些收获和反思？"},
    {"key": "capacity", "label": "今天日程是紧张还是充裕？", "placeholder": "例如：上午排太满，下午偏空；整体偏紧，缓冲不足…"},
    {"key": "optimize", "label": "可优化之处", "placeholder": "哪些安排可以合并、提前、授权或砍掉？怎样更利于时间管理…"},
    {"key": "review", "label": "今日是否完成？未完成原因", "placeholder": "未完成的事项及原因：是自驱力问题，还是日程排得过紧？"},
]
NOTE_KEY_LIST = [x["key"] for x in NOTE_KEYS]

# 时间记录的价值复盘：每条记录都可单独批注，判断这件事是否值得占用自己的时间
REVIEW_VERDICTS = [
    {"key": "keep", "name": "值得做", "hint": "确实创造价值，保留"},
    {"key": "delegate", "name": "可交办", "hint": "别人也能做，应交接出去"},
    {"key": "drop", "name": "可砍掉", "hint": "不做也没有后果，可以舍弃"},
]
REVIEW_VERDICT_KEYS = [x["key"] for x in REVIEW_VERDICTS]
REVIEW_VERDICT_NAMES = {x["key"]: x["name"] for x in REVIEW_VERDICTS}
REVIEW_FIELDS = ("value", "delegate", "risk")  # 价值 / 可否交办 / 不做的后果

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _norm_time(v) -> str:
    """规范化 HH:MM；非法值返回空串（时间在新模型里是可选项）。"""
    s = str(v or "").strip()
    m = _TIME_RE.match(s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return ""
    return f"{h:02d}:{mi:02d}"


def _norm_quadrant(v) -> str:
    q = str(v or "").strip().lower()
    return q if q in QUADRANT_KEYS else "q2"


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _parse_date(v) -> str:
    """接受 YYYY-MM-DD；空值回退今天，非法值抛 ValueError。"""
    s = str(v or "").strip()
    if not s:
        return _today()
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise ValueError(f"日期格式应为 YYYY-MM-DD：{s}")


def _empty_notes() -> dict:
    d = {k: "" for k in NOTE_KEY_LIST}
    d["updated_at"] = ""
    return d


# ---------- 时间工具（精确到秒） ----------
_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M",
)
_TIME_FORMATS = ("%H:%M:%S", "%H:%M")


def now_iso() -> str:
    """本地时间（含秒）ISO 字符串，作为所有时间记录的统一格式。"""
    return datetime.now().isoformat(timespec="seconds")


def parse_dt(v, default_day: str | None = None) -> datetime:
    """宽松解析时间：支持完整日期时间、仅时分秒（默认今天）与纯日期。

    非法值抛 ValueError，便于 API 与 AI 工具返回明确提示。
    """
    s = str(v or "").strip().replace("/", "-").replace("T", " ")
    if not s:
        return datetime.now()
    s = s.replace("  ", " ")
    for f in _DT_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    try:
        d = datetime.strptime(s, "%Y-%m-%d")
        return d
    except ValueError:
        pass
    base = datetime.strptime(default_day or _today(), "%Y-%m-%d")
    for f in _TIME_FORMATS:
        try:
            t = datetime.strptime(s, f)
            return base.replace(hour=t.hour, minute=t.minute, second=t.second)
        except ValueError:
            pass
    raise ValueError(f"时间格式无法识别：{v}")


def fmt_seconds(sec: int) -> str:
    """秒数 → 易读时长（精确到秒）。"""
    sec = max(0, int(sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} 小时")
    if m:
        parts.append(f"{m} 分")
    if s or not parts:
        parts.append(f"{s} 秒")
    return " ".join(parts)


def fmt_clock(iso: str) -> str:
    """ISO 时间 → HH:MM:SS；无法解析时原样返回。"""
    try:
        return datetime.fromisoformat(str(iso)).strftime("%H:%M:%S")
    except Exception:
        return str(iso or "")


def monday_of(d: str | None = None) -> str:
    """某日期所在周的周一（YYYY-MM-DD）。"""
    base = datetime.strptime(_parse_date(d), "%Y-%m-%d").date()
    return (base - timedelta(days=base.weekday())).strftime("%Y-%m-%d")


# 批注评级别名：容忍 AI / 用户用中文或近义词表达
_VERDICT_ALIAS = {
    "keep": "keep", "value": "keep", "值得": "keep", "值得做": "keep", "保留": "keep",
    "delegate": "delegate", "交办": "delegate", "可交办": "delegate",
    "转交": "delegate", "外包": "delegate",
    "drop": "drop", "砍掉": "drop", "可砍掉": "drop", "舍弃": "drop", "删除": "drop",
}


def norm_verdict(v) -> str:
    """评级归一：keep / delegate / drop，空串=未评级。"""
    s = str(v or "").strip().lower()
    if s in ("", "-", "none", "null", "unrated"):
        return ""
    return _VERDICT_ALIAS.get(s, s if s in REVIEW_VERDICT_KEYS else "")


def _review_of(x: dict) -> dict:
    rv = x.get("review")
    return rv if isinstance(rv, dict) else {}


def review_brief(x: dict) -> str:
    """单条记录批注的一句话摘要（供 AI / 文本输出）。"""
    rv = _review_of(x)
    v = norm_verdict(rv.get("verdict"))
    bits = []
    if v:
        bits.append(f"评级 {REVIEW_VERDICT_NAMES.get(v, v)}")
    for k, lab in (("value", "价值"), ("delegate", "可否交办"), ("risk", "不做的后果")):
        if rv.get(k):
            bits.append(f"{lab}：{rv[k]}")
    return "；".join(bits)


# ---------- AI 日程工具定义（OpenAI function 格式） ----------
LIST_SCHEDULE_TOOL = {
    "type": "function",
    "function": {
        "name": "list_schedule",
        "description": (
            "查看某一天的日程安排、四象限分布与复盘笔记。date 省略时查看今天；"
            "支持任意历史日期或未来日期（YYYY-MM-DD）。用户说「明天/后天/下周一」时先换算成具体日期。"
            "凡是要增删改日程、或回答某天安排相关问题，都应先调用此工具掌握现状。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期 YYYY-MM-DD，省略表示今天"},
            },
        },
    },
}

ADD_SCHEDULE_TOOL = {
    "type": "function",
    "function": {
        "name": "add_schedule",
        "description": (
            "往某一天新增一条日程事项。date 省略为今天。保持原顺序，未指定象限一律 q1。可选象限："
            "q1=紧急（立即处理）、q2=重要（优先安排）、q3=普通（按序处理）、"
            "q4=不重要（可延后）。只有明确同时新增事项和安排时间才传 start/end（HH:MM），时间独立写入时间线。仅排时间用 add_time_block。"
            "用户没提具体时间就不要编造时间。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "事项标题，简洁明确"},
                "quadrant": {"type": "string", "enum": QUADRANT_KEYS,
                             "description": "优先级象限：q1 紧急 / q2 重要 / q3 普通 / q4 不重要"},
                "date": {"type": "string", "description": "日期 YYYY-MM-DD，省略表示今天"},
                "start": {"type": "string", "description": "开始时间 HH:MM（可选）"},
                "end": {"type": "string", "description": "结束时间 HH:MM（可选）"},
                "note": {"type": "string", "description": "备注（可选）"},
            },
            "required": ["title", "quadrant"],
        },
    },
}

ADD_SCHEDULE_BATCH_TOOL = {
    "type": "function",
    "function": {
        "name": "add_schedule_batch",
        "description": (
            "按用户清单顺序批量新增，未指定的逐项默认 q1，禁止自行重排。只安排时间时使用 add_time_block。事项如有明确开始时间，会另存到时间线。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期 YYYY-MM-DD，省略表示今天"},
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "quadrant": {"type": "string", "enum": QUADRANT_KEYS},
                            "start": {"type": "string", "description": "可选，HH:MM"},
                            "end": {"type": "string", "description": "可选，HH:MM"},
                            "note": {"type": "string"},
                        },
                        "required": ["title", "quadrant"],
                    },
                    "description": "事项列表",
                },
            },
            "required": ["items"],
        },
    },
}

UPDATE_SCHEDULE_TOOL = {
    "type": "function",
    "function": {
        "name": "update_schedule",
        "description": (
            "修改某条日程（按 list_schedule 返回的 id）。可改标题、象限、备注、完成状态，"
            "也可传 date 把事项移动到另一天。只传需要修改的字段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sid": {"type": "string", "description": "日程 id"},
                "title": {"type": "string"},
                "quadrant": {"type": "string", "enum": QUADRANT_KEYS},
                "date": {"type": "string", "description": "移动到该日期 YYYY-MM-DD（可选）"},
                "note": {"type": "string"},
                "done": {"type": "boolean"},
            },
            "required": ["sid"],
        },
    },
}

DELETE_SCHEDULE_TOOL = {
    "type": "function",
    "function": {
        "name": "delete_schedule",
        "description": "删除某条日程（按 id）。仅在用户明确要求取消/删除时调用，删除前说明事项内容。",
        "parameters": {
            "type": "object",
            "properties": {
                "sid": {"type": "string", "description": "日程 id"},
            },
            "required": ["sid"],
        },
    },
}

SET_SCHEDULE_DONE_TOOL = {
    "type": "function",
    "function": {
        "name": "set_schedule_done",
        "description": "标记某条日程为已完成/未完成（按 id）。",
        "parameters": {
            "type": "object",
            "properties": {
                "sid": {"type": "string", "description": "日程 id"},
                "done": {"type": "boolean", "description": "true=已完成，false=未完成"},
            },
            "required": ["sid", "done"],
        },
    },
}

SAVE_DAY_NOTES_TOOL = {
    "type": "function",
    "function": {
        "name": "save_day_notes",
        "description": (
            "写入/更新某天的复盘笔记。四栏：memo（今日复盘）、capacity（今天日程紧张还是充裕）、"
            "optimize（可优化之处）、review（是否完成及未完成原因）。"
            "仅在用户明确要求记录复盘、或用户口述复盘内容要求保存时调用；只传要写的字段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "日期 YYYY-MM-DD，省略表示今天"},
                "memo": {"type": "string"},
                "capacity": {"type": "string"},
                "optimize": {"type": "string"},
                "review": {"type": "string"},
            },
        },
    },
}

GET_SCHEDULE_HISTORY_TOOL = {
    "type": "function",
    "function": {
        "name": "get_schedule_history",
        "description": (
            "一次性读取最近 N 天的全部日程与复盘笔记（含象限分布、完成率），"
            "用于「近 7 日 / 近 30 日」综合分析与长期时间管理建议。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "回溯天数，1~90，默认 7"},
            },
        },
    },
}

TIME_START_TOOL = {
    "type": "function",
    "function": {
        "name": "time_start",
        "description": (
            "开始一段「实际耗时记录」（与日程象限/计划完全独立，用于统计真实时间花在哪）。"
            "当用户说「我现在在做 X / 开始做 X / 我要去做 X / 正在 X」时调用。"
            "记录会精确到秒；若已有进行中的记录，会先把上一条正常结束，再开始新的。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "正在做的事（简洁）"},
                "note": {"type": "string", "description": "补充说明（可选）"},
                "at": {"type": "string", "description": (
                    "开始时刻，YYYY-MM-DD HH:MM:SS / YYYY-MM-DDTHH:MM:SS / HH:MM:SS；"
                    "省略=现在")},
            },
            "required": ["title"],
        },
    },
}

TIME_STOP_TOOL = {
    "type": "function",
    "function": {
        "name": "time_stop",
        "description": (
            "结束当前进行中的耗时记录。用户说「做完了/完成了/结束了」→ aborted=false；"
            "说「不做了/中止/中断/先不做了」→ aborted=true。"
            "系统会按秒结算耗时并返回时长。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "aborted": {"type": "boolean", "description": "true=中止（未完成），false=正常完成"},
                "title": {"type": "string", "description": "可选；仅用于核对是哪条记录"},
                "at": {"type": "string", "description": "结束时刻，格式同 time_start；省略=现在"},
            },
        },
    },
}

TIME_ADD_TOOL = {
    "type": "function",
    "function": {
        "name": "time_add",
        "description": (
            "补录一段已发生的耗时（用户事后口述，如「我 9 点到 10 点半在写方案」）。"
            "start/end 支持 YYYY-MM-DD HH:MM:SS、YYYY-MM-DDTHH:MM:SS、"
            "YYYY-MM-DD HH:MM、HH:MM:SS、HH:MM；只给时分时日期默认今天。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "start": {"type": "string", "description": "开始时刻"},
                "end": {"type": "string", "description": "结束时刻"},
                "note": {"type": "string"},
            },
            "required": ["title", "start", "end"],
        },
    },
}

TIME_DELETE_TOOL = {
    "type": "function",
    "function": {
        "name": "time_delete",
        "description": "删除一条错误的时间记录（按 time_report 返回的 id）。仅在用户明确要求删除时调用。",
        "parameters": {
            "type": "object",
            "properties": {"tid": {"type": "string", "description": "时间记录 id"}},
            "required": ["tid"],
        },
    },
}

SCHEDULE_TIME_TOOL = {
    "type": "function",
    "function": {
        "name": "schedule_time_report",
        "description": "按日程事项查询实际累计用时和计时状态，含正在计时的部分，排除暂停。"
                       "按事项所属日期查询，默认今天；提供 sid 可跨日期定位。仅查询。",
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string", "description": "日程所属日期 YYYY-MM-DD"},
            "sid": {"type": "string", "description": "日程 ID，来自 list_schedule"},
            "title": {"type": "string", "description": "事项名称，重名将分别列出"},
        }},
    },
}

TIME_REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "time_report",
        "description": (
            "查看某天的时间记录明细与总耗时（含进行中的记录）。date 省略为今天；"
            "分析与复盘「今天都做了什么/时间花在哪」时先调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {"date": {"type": "string", "description": "YYYY-MM-DD，省略=今天"}},
        },
    },
}

TIME_REVIEW_TOOL = {
    "type": "function",
    "function": {
        "name": "time_review",
        "description": (
            "给某一条时间记录写「价值复盘批注」（与日程象限无关）。对着一天的时间记录逐条追问："
            "这件事做出来的价值是什么、能不能交给别人做、不做会有什么后果，最后给结论评级。"
            "tid 来自 time_report。三项文本按用户回答填写，用户没说的留空，不要编造。"
            "verdict：keep=值得做 / delegate=可交办 / drop=可砍掉 / 空串=暂不评级。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tid": {"type": "string", "description": "时间记录 id"},
                "value": {"type": "string", "description": "这件事做出来有什么价值（用户原话或精炼）"},
                "delegate": {"type": "string", "description": "能否交给别人做，交给谁"},
                "risk": {"type": "string", "description": "不做这件事会有什么后果"},
                "verdict": {"type": "string", "enum": ["keep", "delegate", "drop", ""],
                            "description": "keep 值得做 / delegate 可交办 / drop 可砍掉 / 空串 暂不评级"},
            },
            "required": ["tid"],
        },
    },
}

TIME_REVIEW_REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "time_review_report",
        "description": (
            "汇总最近 N 天（默认 7 天）的时间记录与价值批注：统计「值得做/可交办/可砍掉」各占多少时间、"
            "可撇出去的时间占比，并按事项汇总耗时最大的可撇出去项目。"
            "用户问「我的时间是不是大多浪费在没用的事上 / 哪些事可以撇出去 / 这周时间复盘」时先调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "统计最近多少天，默认 7，最大 90"},
                "end_date": {"type": "string", "description": "截止日期 YYYY-MM-DD，省略=今天"},
            },
        },
    },
}

GET_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "get_plan",
        "description": (
            "读取月度规划（kind=month，key=YYYY-MM）或周规划（kind=week，key=该周周一 YYYY-MM-DD）的目标清单。"
            "做未来一月规划、拆解本周计划前先读取现状。key 省略=当前月/本周。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["month", "week"]},
                "key": {"type": "string", "description": "月度 YYYY-MM；周用周一日期 YYYY-MM-DD"},
            },
            "required": ["kind"],
        },
    },
}

SAVE_PLAN_TOOL = {
    "type": "function",
    "function": {
        "name": "save_plan",
        "description": (
            "保存月度/周规划（目标清单整体覆盖）。kind=month 时 key 为 YYYY-MM；kind=week 时 key 为"
            "该周周一日期 YYYY-MM-DD。goals 为目标数组，可带 done 标记已完成。"
            "用户要求「规划下个月/未来一月」或「制定/拆解本周计划」时，先 get_plan 读取，再保存。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["month", "week"]},
                "key": {"type": "string"},
                "theme": {"type": "string", "description": "本月/本周主题（可选）"},
                "goals": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "done": {"type": "boolean"},
                        },
                        "required": ["title"],
                    },
                },
            },
            "required": ["kind", "key", "goals"],
        },
    },
}

ADD_TIME_BLOCK_TOOL = {
    "type": "function",
    "function": {
        "name": "add_time_block",
        "description": "只新增计划时间线。单项传 title 和 start，多项传 items，不创建四象限事项，不记录实际耗时。",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type":"string", "description":"安排名称"},
                "date": {"type":"string", "description":"开始日期 YYYY-MM-DD"},
                "start": {"type":"string", "description":"开始 HH:MM"},
                "end": {"type":"string", "description":"结束 HH:MM，时点留空"},
                "end_date": {"type":"string", "description":"仅跨午夜时填写次日 YYYY-MM-DD"},
                "items": {"type":"array", "description":"同日多项时仅传 date 和 items",
                          "items":{"type":"object","properties":{
                              k:{"type":"string"} for k in ("title","start","end","end_date")
                          },"required":["title","start"]}}
            },
            "required": ["date"]
        }
    }
}

SCHEDULE_TOOLS = [
    *([] if config.IS_ENTERPRISE else [ADD_TIME_BLOCK_TOOL, SCHEDULE_TIME_TOOL]),
    LIST_SCHEDULE_TOOL, ADD_SCHEDULE_TOOL, ADD_SCHEDULE_BATCH_TOOL,
    UPDATE_SCHEDULE_TOOL, DELETE_SCHEDULE_TOOL, SET_SCHEDULE_DONE_TOOL,
    SAVE_DAY_NOTES_TOOL, GET_SCHEDULE_HISTORY_TOOL,
    TIME_START_TOOL, TIME_STOP_TOOL, TIME_ADD_TOOL, TIME_DELETE_TOOL, TIME_REPORT_TOOL,
    TIME_REVIEW_TOOL, TIME_REVIEW_REPORT_TOOL,
    GET_PLAN_TOOL, SAVE_PLAN_TOOL,
]


# 单进程多线程（FastAPI 线程池）并发写同一 JSON 文件的保护：
# 1) 全局可重入锁让「读-改-写」整体互斥；2) 落盘用临时文件 + os.replace 原子替换，
#    即使进程在写一半时被杀，磁盘上旧的 schedules.json 仍完整可读。
_STORE_LOCK = threading.RLock()


def _write_locked(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with _STORE_LOCK:
            return fn(self, *args, **kwargs)
    return wrapper


def _verified_change(fn):
    """锁内提交并按完整快照核实。写完回读异常时禁止再用旧内存覆盖文件。"""
    import functools

    @functools.wraps(fn)
    @_write_locked
    def wrapper(self, *args, **kwargs):
        before = deepcopy(self._data)
        try:
            result = fn(self, *args, **kwargs)
            if before != self._data:
                saved = json.loads(self._file.read_text(encoding="utf-8"))
                if saved != self._data:
                    raise OSError("日程持久化校验失败")
            return result
        except Exception:
            self._data = before
            if self._file.exists():
                try:
                    saved = json.loads(self._file.read_text(encoding="utf-8"))
                    if not isinstance(saved.get("days"), dict):
                        raise ValueError()
                    self._data = _split_legacy_times(saved)
                except Exception:
                    self._unverified = True
            raise
    return wrapper


def _split_legacy_times(data):
    """只在内存拆分，下一次正常保存与日程一并原子落盘。重载使用稳定 ID。"""
    blocks = data.get("time_blocks", [])
    def key(b):
        return (b["date"], b["title"], b["start"], b["end"], b["end_date"])
    known = {key(b) for b in blocks}
    for day, daily in data["days"].items():
        for item in daily.get("items") or []:
            start = _norm_time(item.get("start"))
            end = _norm_time(item.get("end"))
            if not start:
                continue
            if end == start:
                end = ""
            last = (_date.fromisoformat(day) + timedelta(days=1)).isoformat() if end and end < start else day
            block = dict(date=day, title=item["title"], start=start, end=end, end_date=last)
            if key(block) not in known:
                token = hashlib.sha256(json.dumps([item["id"], key(block)]).encode()).hexdigest()
                block.update(id=token[:12], version=token[12:24])
                data.setdefault("time_blocks", []).append(block)
                known.add(key(block))
            item["start"] = item["end"] = ""
    return data


class ScheduleStore:
    """多日日程存储：按天保存事项（四象限）、复盘笔记、实际耗时记录与月/周规划。"""

    def __init__(self, path=None):
        self._file = path or config.DATA_DIR / "schedules.json"
        self._data = _split_legacy_times(self._load())
        if not isinstance(self._data.get("timelogs"), dict):
            self._data["timelogs"] = {}
        plans = self._data.get("plans")
        if not isinstance(plans, dict):
            plans = {}
            self._data["plans"] = plans
        plans.setdefault("month", {})
        plans.setdefault("week", {})

    # ---------- 持久化 ----------
    def _load(self) -> dict:
        if self._file.exists():
            try:
                raw = json.loads(self._file.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("days"), dict):
                    return raw
            except Exception as e:
                log.warning("schedules.json 损坏，已重置: %s", e)
            try:
                self._file.replace(self._file.with_suffix(".json.corrupt.bak"))
            except Exception:
                pass
        data = {"version": 2, "days": {}}
        migrated = self._migrate_legacy()
        if migrated:
            data["days"] = migrated
            self._data = data
            self._save()
            log.info("已将旧版今日日程迁移到 schedules.json（%d 条）",
                     sum(len(v["items"]) for v in migrated.values()))
        return data

    def _migrate_legacy(self) -> dict:
        """旧版单日 schedule.json → 新版按天结构（仅首次迁移，象限默认「重要不紧急」）。"""
        legacy = config.DATA_DIR / "schedule.json"
        if not legacy.exists():
            return {}
        try:
            raw = json.loads(legacy.read_text(encoding="utf-8"))
            items = raw.get("items") if isinstance(raw, dict) else None
            day = (raw.get("date") if isinstance(raw, dict) else "") or _today()
            if not isinstance(items, list) or not items:
                return {}
            out = []
            for x in items:
                if not isinstance(x, dict) or not (x.get("title") or "").strip():
                    continue
                out.append({
                    "id": x.get("id") or uuid.uuid4().hex[:10],
                    "title": str(x.get("title") or "").strip(),
                    "quadrant": "q2",
                    "start": _norm_time(x.get("start")),
                    "end": _norm_time(x.get("end")),
                    "note": str(x.get("note") or "").strip(),
                    "done": bool(x.get("done")),
                    "created": datetime.now().isoformat(timespec="seconds"),
                })
            return {day: {"items": out, "notes": _empty_notes()}} if out else {}
        except Exception as e:
            log.warning("旧版日程迁移失败: %s", e)
            return {}

    def _save(self, *, strict=True):
        if getattr(self, '_unverified', False):
            raise OSError('日程文件待核实，暂停写入')
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._data, ensure_ascii=False, indent=2)
            tmp = self._file.with_suffix(self._file.suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._file)
        except Exception as e:
            log.error("日程保存失败: %s", e)
            if strict:
                raise

    def _day(self, day: str, create: bool = False) -> dict | None:
        days = self._data.setdefault("days", {})
        d = days.get(day)
        if d is None:
            if not create:
                return None
            d = {"items": [], "notes": _empty_notes()}
            days[day] = d
        if not isinstance(d.get("items"), list):
            d["items"] = []
        notes = d.get("notes")
        if not isinstance(notes, dict):
            notes = _empty_notes()
        for k in NOTE_KEY_LIST:
            notes.setdefault(k, "")
        notes.setdefault("updated_at", "")
        d["notes"] = notes
        return d

    # ---------- 读取 ----------
    @staticmethod
    def today() -> str:
        return _today()

    def list(self, day: str | None = None) -> list[dict]:
        d = self._day(_parse_date(day)) or {"items": []}
        return d["items"]

    @_write_locked
    def day(self, day: str | None = None) -> dict:
        date_s = _parse_date(day)
        d = self._day(date_s) or {"items": [], "notes": _empty_notes()}
        timers = self.task_timers(date_s)
        return {"date": date_s, "items": [dict(x, timer=timers[x["id"]]) for x in d["items"]], "notes": d["notes"],
                "blocks": self.blocks(date_s)}

    def month(self, year: int, month: int) -> dict:
        """某月每天的事项数与完成数，用于日历打点。"""
        prefix = f"{int(year):04d}-{int(month):02d}-"
        out = {}
        for day, d in (self._data.get("days") or {}).items():
            if not str(day).startswith(prefix):
                continue
            items = d.get("items") or []
            if not items:
                continue
            out[day] = {"total": len(items), "done": sum(1 for x in items if x.get("done"))}
        return out

    def date_of(self, sid: str) -> str | None:
        for day, d in (self._data.get("days") or {}).items():
            if any(x.get("id") == sid for x in (d.get("items") or [])):
                return day
        return None

    def get(self, sid: str) -> dict | None:
        for d in (self._data.get("days") or {}).values():
            for x in (d.get("items") or []):
                if x.get("id") == sid:
                    return x
        return None

    # ---------- 写入 ----------
    @_write_locked
    def action_rows(self):
        return [(day, deepcopy(item)) for day, data in sorted(self._data["days"].items())
                for item in data.get("items", [])]

    @staticmethod
    def action_target(day, item):
        return dict(sid=item["id"], title=item["title"], source=day,
                    fingerprint=hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest())

    @_verified_change
    def apply_actions(self, plan):
        """先核实整组快照，再一次提交。失败时由 _verified_change 回读恢复。"""
        items, changes = plan["items"], plan["changes"]
        expected = {x["sid"]: x for x in items}
        if "replace" in changes:
            day = _parse_date(plan["scope"])
            new = changes["replace"]
            if (not items or set(changes) != {"replace"} or not 1 <= len(new) <= 60
                    or len({x["title"] for x in new}) != len(new)
                    or any(set(x) != {"title", "quadrant"} or not x["title"].strip()
                           or x["quadrant"] not in QUADRANT_KEYS for x in new)
                    or [self.action_target(day,x) for x in self.list(day)] != items):
                return False
            # 新清单完整构造后，仅落盘一次，避免中途出现空日程。
            rows = [self._new_item(x) for x in new]
            self._end_task_timers(expected)
            self._day(day)["items"] = rows
            self._save()
            return True
        if "order" in changes:
            order, groups = changes["order"], changes["groups"]
            if (not items or len(expected)!=len(items) or len(order)!=len(items)
                    or set(order)!=set(expected) or not groups.keys() <= expected.keys()
                    or any(q not in QUADRANT_KEYS for q in groups.values())
                    or any(x["source"] != plan["scope"] for x in items)):
                return False
            day = plan["scope"]
            rows = self.list(day)
            slots = [i for i,x in enumerate(rows) if x["id"] in expected]
            if [self.action_target(day,rows[i]) for i in slots] != items:
                return False
            by_id = {rows[i]["id"]:rows[i] for i in slots}
            for slot,sid in zip(slots,order):
                rows[slot] = by_id[sid]
                if sid in groups:
                    rows[slot]["quadrant"] = groups[sid]
            self._save()
            return True
        if not expected or len(expected) != len(items) or len(changes) > 1:
            return False
        if changes.keys() - {"date", "title", "quadrant", "done"}:
            return False
        current = [self.action_target(day, x) for day, x in self.action_rows() if x["id"] in expected]
        if current != items:
            return False
        target = _parse_date(changes["date"]) if "date" in changes else None
        if "title" in changes and (len(items) != 1 or any(
                x["title"] == changes["title"] for x in self.list(items[0]["source"]))):
            return False
        moved = []
        for day in dict.fromkeys(x["source"] for x in items):
            rows = self._day(day)["items"]
            for row in rows:
                if row["id"] in expected:
                    if target and target != day:
                        moved.append(row)
                    elif not target:
                        row.update(changes)
            if not changes or target and target != day:
                rows[:] = [x for x in rows if x["id"] not in expected]
        if moved:
            self._day(target, create=True)["items"].extend(moved)
        if not changes or changes.get("done"):
            self._end_task_timers(expected)
        self._save()
        return True

    @_write_locked
    def plan_moves(self, changes, target):
        """只合并同一目标日、仅调整日期及象限的移动。"""
        if not target or not 1 <= len(changes) <= 30:
            return None
        planned = {}
        for change in changes:
            if not isinstance(change, dict) or change.keys() - {"sid", "date", "quadrant"}:
                return None
            sid = change.get("sid")
            if not isinstance(sid, str) or sid in planned or not change.get("date"):
                return None
            item = self.get(sid)
            source = self.date_of(sid)
            if not item or source == target:
                return None
            quadrant = change.get("quadrant") or item["quadrant"]
            if not isinstance(quadrant, str) or quadrant not in QUADRANT_KEYS:
                return None
            fingerprint = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
            planned[sid] = dict(sid=sid, title=item["title"], source=source, fingerprint=fingerprint,
                                original=item["quadrant"], quadrant=quadrant)
        return {"date": target, "items": [planned[s] for s in sorted(planned)]}

    @_verified_change
    def move_confirmed(self, plan):
        """全组先验，单次原子落盘。旧确认卡不能覆盖期间的修改。"""
        from copy import deepcopy
        target = _parse_date(plan["date"])
        changes = [dict(sid=x["sid"], date=target, quadrant=x["quadrant"]) for x in plan["items"]]
        if self.plan_moves(changes, target) != plan:
            return False
        before = deepcopy(self._data)
        try:
            dest = self._day(target, create=True)["items"]
            for x in plan["items"]:
                item = self.get(x["sid"])
                self._day(x["source"])["items"].remove(item)
                item["quadrant"] = x["quadrant"]
                dest.append(item)
            self._save(strict=True)
        except Exception:
            self._data = before
            raise
        return True

    @_write_locked
    def verify_action(self, record):
        ids = record.get("record_ids") or []
        saved = json.loads(self._file.read_text(encoding="utf-8"))
        args = record["args"]
        if record["tool"] == "add_time_block":
            rows = saved.get("time_blocks", [])
            fields = ("title","date","start","end","end_date")
        else:
            rows = saved["days"].get(args["date"], {}).get("items", [])
            fields = ("title","note","quadrant")
        targets = args.get("items") or [args]
        if len(ids) != len(targets):
            return False
        for sid, arg in zip(ids, targets):
            row = next((x for x in rows if x["id"] == sid), None)
            if not row or (record["tool"] == "add_time_block" and row["date"] != args["date"]):
                return False
            if any(k in arg and row.get(k) != arg[k] for k in fields):
                return False
            if record["tool"] != "add_time_block" and arg.get("start"):
                start, end = _norm_time(arg["start"]), _norm_time(arg.get("end"))
                if not any((b["date"], b["title"], b["start"], b["end"], b["end_date"]) ==
                           (args["date"], arg["title"], start, "" if end == start else end, args["date"])
                           for b in saved.get("time_blocks", [])):
                    return False
        return True

    @_write_locked
    def blocks(self, day):
        day = _parse_date(day)
        return sorted((b.copy() for b in self._data.get("time_blocks", [])
                       if b["date"] <= day <= b["end_date"]
                       and (day == b["date"] or b["end"] != "00:00")),
                      key=lambda b: (b["date"], b["start"]))

    @_verified_change
    def change_block(self, *, day, title, start, end="", end_date="", bid="", version=""):
        block = self._put_block(day=day, title=title, start=start, end=end,
                                end_date=end_date, bid=bid, version=version)
        if block:
            self._save()
        return block

    @_verified_change
    def add_blocks(self, day, items):
        if not isinstance(items, list) or not 1 <= len(items) <= 48:
            raise ValueError("请提供 1 至 48 个时间安排")
        added = []
        for x in items:
            if not isinstance(x, dict) or not all(isinstance(x.get(k,""), str)
                    for k in ("title","start","end","end_date")) or x.get("date",day) != day:
                raise ValueError("请核对时间格式，不同日期需分开安排")
            end = x.get("end","")
            block = self._put_block(day=day, title=x.get("title",""), start=x.get("start",""),
                                    end=end, end_date=x.get("end_date",""))
            if not block:
                raise ValueError("时间线已有相同安排，本次未重复写入")
            added.append(block)
        self._save()
        return added

    def _put_block(self, *, day, title, start, end="", end_date="", bid="", version=""):
        # 带时间的事项和批量新增共用校验，外层一次保存，避免只落盘一半。
        if not day or not title.strip() or len(title) > 200:
            raise ValueError("请填写日期和安排名称（最多 200 字）")
        day, last = _parse_date(day), _parse_date(end_date or day)
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start) or (
                end and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", end)):
            raise ValueError("请填写有效的开始和结束时间")
        if last != day and (not end or (_date.fromisoformat(last) - _date.fromisoformat(day)).days != 1):
            raise ValueError("跨日安排需明确次日结束时间")
        if end and (last, end) <= (day, start):
            raise ValueError("结束时间需要晚于开始时间")
        blocks = self._data.setdefault("time_blocks", [])
        old = next((x for x in blocks if x["id"] == bid), None)
        if bid and (not old or old["version"] != version):
            raise ValueError("安排已变化，请刷新后再试")
        block = dict(id=bid or uuid.uuid4().hex[:12], title=title.strip(), date=day,
                     start=start, end=end, end_date=last, version=uuid.uuid4().hex[:12])

        def interval(b):
            left = datetime.fromisoformat(b["date"] + "T" + b["start"])
            right = (datetime.fromisoformat(b["end_date"] + "T" + b["end"])
                     if b["end"] else left + timedelta(minutes=1))
            return left, right

        left, right = interval(block)
        for x in blocks:
            if x is old:
                continue
            a, b = interval(x)
            if left < b and a < right:
                if not bid and all(x[k] == block[k] for k in ("title","date","start","end","end_date")):
                    return None
                raise ValueError(f"与「{x['title']}」时间重叠，请另选时段")
        if old:
            blocks.remove(old)
        blocks.append(block)
        return block

    @_verified_change
    def remove_block(self, bid, version):
        blocks = self._data.get("time_blocks", [])
        for x in blocks:
            if x["id"] == bid and x["version"] == version:
                blocks.remove(x)
                self._save()
                return True
        return False

    @_write_locked
    def add_verified(self, title, day, start="", note="", quadrant="q2", end=""):
        if any(x["title"] == title for x in self.list(day)):
            return None
        return self.add(title, quadrant, day, start, end, note)

    def _schedule_time(self, day, title, start, end):
        if not start and not end:
            return
        left, right = _norm_time(start), _norm_time(end)
        if not left or end and not right:
            raise ValueError("请提供有效的时间线开始时间和可选的结束时间")
        self._put_block(day=day, title=title, start=left, end="" if left == right else right)

    @_verified_change
    def add(self, title: str, quadrant: str = "q2", day: str | None = None,
            start: str = "", end: str = "", note: str = "") -> dict:
        date_s = _parse_date(day)
        title = str(title or "").strip()
        if not title:
            raise ValueError("title 不能为空")
        d = self._day(date_s, create=True)
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": title,
            "quadrant": _norm_quadrant(quadrant),
            "start": "", "end": "",
            "note": str(note or "").strip(),
            "done": False,
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        self._schedule_time(date_s, title, start, end)
        d["items"].append(item)
        self._save()
        return item

    @staticmethod
    def _new_item(x):
        return dict(id=uuid.uuid4().hex[:10], title=str(x["title"]).strip(),
                    quadrant=_norm_quadrant(x.get("quadrant")), start="", end="",
                    note=str(x.get("note") or "").strip(), done=bool(x.get("done")),
                    created=datetime.now().isoformat(timespec="seconds"))

    @_verified_change
    def add_many(self, items: list[dict], day: str | None = None, *, unique=False) -> list[dict]:
        date_s = _parse_date(day)
        if unique:
            titles = {x["title"] for x in items}
            if len(titles) != len(items) or any(x["title"] in titles for x in self.list(date_s)):
                return []
        d = self._day(date_s, create=True)
        added = []
        for x in items or []:
            title = str((x or {}).get("title") or "").strip()
            if not title:
                continue
            item = self._new_item(x)
            self._schedule_time(date_s, title, x.get("start"), x.get("end"))
            d["items"].append(item)
            added.append(item)
        if added:
            self._save()
        return added

    @_verified_change
    def update(self, sid: str, title=None, quadrant=None, day=None,
               start=None, end=None, note=None, done=None) -> dict | None:
        src_day = self.date_of(sid)
        if not src_day:
            return None
        item = self.get(sid)
        if title is not None and str(title).strip():
            item["title"] = str(title).strip()
        if quadrant is not None:
            item["quadrant"] = _norm_quadrant(quadrant)
        self._schedule_time(day or src_day, item["title"], start, end)
        if note is not None:
            item["note"] = str(note).strip()
        if done is not None:
            item["done"] = bool(done)
            if item["done"]:
                self._end_task_timers({sid})
        # 移动到另一天
        if day:
            target = _parse_date(day)
            if target != src_day:
                self._day(src_day)["items"] = [
                    x for x in self._day(src_day)["items"] if x.get("id") != sid]
                self._day(target, create=True)["items"].append(item)
        self._save()
        return item

    @_verified_change
    def delete(self, sid: str) -> bool:
        for d in (self._data.get("days") or {}).values():
            items = d.get("items") or []
            keep = [x for x in items if x.get("id") != sid]
            if len(keep) != len(items):
                d["items"] = keep
                self._end_task_timers({sid})
                self._save()
                return True
        return False

    @_verified_change
    def batch_delete(self, ids: list[str]) -> int:
        rem = set(ids or [])
        removed = 0
        for d in (self._data.get("days") or {}).values():
            items = d.get("items") or []
            keep = [x for x in items if x.get("id") not in rem]
            removed += len(items) - len(keep)
            d["items"] = keep
        if removed:
            self._end_task_timers(rem)
            self._save()
        return removed

    @_write_locked
    def reorder(self, items: list[dict], day: str | None = None) -> dict:
        """按给定顺序重排某天事项，并可同时修改所属象限。

        items: [{"id": "...", "quadrant": "q1"}, ...]；数组顺序即优先级（从上到下）。
        未列出的条目保持原有相对顺序，排在末尾。
        """
        date_s = _parse_date(day)
        d = self._day(date_s)
        if not d:
            return self.day(date_s)
        by_id = {x.get("id"): x for x in d.get("items") or []}
        ordered, seen = [], set()
        for raw in items or []:
            sid = str((raw or {}).get("id") or "")
            x = by_id.get(sid)
            if not x or sid in seen:
                continue
            q = (raw or {}).get("quadrant")
            if q:
                x["quadrant"] = _norm_quadrant(q)
            ordered.append(x)
            seen.add(sid)
        if not ordered:
            return self.day(date_s)
        d["items"] = ordered + [x for x in d.get("items") or [] if x.get("id") not in seen]
        self._save()
        return self.day(date_s)

    @_write_locked
    def save_notes(self, notes: dict, day: str | None = None) -> dict:
        date_s = _parse_date(day)
        d = self._day(date_s, create=True)
        for k in NOTE_KEY_LIST:
            if k in (notes or {}) and notes.get(k) is not None:
                d["notes"][k] = str(notes.get(k) or "").strip()
        d["notes"]["updated_at"] = datetime.now().isoformat(timespec="seconds")
        if not d["items"] and not any(d["notes"].get(k) for k in NOTE_KEY_LIST):
            # 空笔记不占存储
            (self._data.get("days") or {}).pop(date_s, None)
            self._save()
            return _empty_notes()
        self._save()
        return d["notes"]

    # 每次继续都追加一段实际用时。以事项 ID 关联，旧的独立记录不按名称猜配。
    @staticmethod
    def _elapsed_ms(log, now):
        if log["status"] == "running":
            return max(0, int((now - datetime.fromisoformat(log["start"])).total_seconds() * 1000))
        return log.get("duration_ms", int(log.get("seconds") or 0) * 1000)

    @_write_locked
    def task_timers(self, day):
        timers = {x["id"]: {"state": "idle", "elapsed_ms": 0, "version": ""}
                  for x in self.list(day)}
        now = datetime.now()
        for logs in self._tl().values():
            for log in logs:
                timer = timers.get(log.get("sid"))
                if timer is None:
                    continue
                timer["elapsed_ms"] += self._elapsed_ms(log, now)
                if log["status"] == "running" or log.get("paused"):
                    timer["state"] = "running" if log["status"] == "running" else "paused"
                    timer["version"] = log["id"] + ":" + timer["state"]
                elif timer["state"] in ("idle", "stopped"):
                    timer.update(state="stopped", version=log["id"] + ":stopped")
        return timers

    def _end_task_timers(self, ids):
        now = datetime.now()
        for logs in self._tl().values():
            for log in logs:
                if log.get("sid") in ids:
                    if log["status"] == "running":
                        self._close_log(log, now)
                    log.pop("paused", None)

    @_verified_change
    def task_timer(self, sid, action, version):
        item = self.get(sid)
        if not item:
            raise KeyError(sid)
        day = self.date_of(sid)
        timer = self.task_timers(day)[sid]
        allowed = {"start": ("idle", "stopped"), "resume": ("paused",),
                   "pause": ("running",), "stop": ("paused", "running")}
        if timer["version"] != version or timer["state"] not in allowed.get(action, ()):
            raise ValueError("计时状态已变化，请核对最新用时。")
        paused = None
        if action in ("start", "resume"):
            self._end_task_timers({sid})
            _, running = self._find_running()
            if running:
                paused = running.get("sid")
            self._start_log(item["title"], "", datetime.now(), sid)
        elif action == "pause":
            _, running = self._find_running()
            if not running or running.get("sid") != sid:
                raise ValueError("当前计时事项已变化。")
            self._close_log(running, datetime.now())
            running["paused"] = True
        else:
            self._end_task_timers({sid})
        self._save()
        return {"date": day, "timers": self.task_timers(day), "paused": paused}

    @_write_locked
    def task_time_text(self, day=None, sid="", title=""):
        if sid:
            day = self.date_of(sid)
            if not day:
                return "没有找到该日程事项。"
        ds = _parse_date(day)
        rows = [x for x in self.day(ds)["items"] if not sid or x["id"] == sid]
        if title and not sid:
            rows = ([x for x in rows if x["title"] == title] or
                    [x for x in rows if title in x["title"]])
        if not rows:
            return f"{ds} 没有找到符合条件的日程事项。"
        states = {"idle":"未计时", "running":"计时中", "paused":"已暂停", "stopped":"已终止"}
        total = sum(x["timer"]["elapsed_ms"] for x in rows)
        lines = [f"{ds} 的 {len(rows)} 项日程累计用时 {fmt_seconds(total // 1000)}。"]
        for n, x in enumerate(rows, 1):
            timer = x["timer"]
            duration = "" if timer["state"] == "idle" else f" · {fmt_seconds(timer['elapsed_ms'] // 1000)}"
            lines.append(f"{n}. {x['title']}（{QUADRANT_NAMES[x['quadrant']]}）"
                         f"{duration} · {states[timer['state']]}")
        return "\n".join(lines)

    # ---------- 实际耗时记录 ----------
    def _tl(self) -> dict:
        tl = self._data.get("timelogs")
        if not isinstance(tl, dict):
            tl = {}
            self._data["timelogs"] = tl
        return tl

    def _tl_day(self, day: str, create: bool = False) -> list:
        arr = self._tl().get(day)
        if arr is None:
            if not create:
                return []
            arr = []
            self._tl()[day] = arr
        return arr

    def _find_running(self) -> tuple[str | None, dict | None]:
        for day, arr in self._tl().items():
            for x in arr or []:
                if x.get("status") == "running":
                    return day, x
        return None, None

    def time_active(self) -> dict | None:
        """当前进行中的记录（含所属日期与已耗时秒数）。"""
        day, running = self._find_running()
        if not running:
            return None
        out = dict(running)
        out["date"] = day
        try:
            out["elapsed"] = max(0, int((datetime.now() - datetime.fromisoformat(
                str(out.get("start")))).total_seconds()))
        except Exception:
            out["elapsed"] = 0
        return out

    @staticmethod
    def _close_log(x: dict, end_dt: datetime, aborted: bool = False):
        try:
            st = datetime.fromisoformat(str(x.get("start")))
        except Exception:
            st = end_dt
        if end_dt < st:
            end_dt = st
        x["end"] = end_dt.isoformat(timespec="milliseconds" if x.get("sid") else "seconds")
        if x.get("sid"):
            x["duration_ms"] = max(0, int((end_dt - st).total_seconds() * 1000))
        x["seconds"] = max(0, int((end_dt - st).total_seconds()))
        x["status"] = "aborted" if aborted else "done"

    @_verified_change
    def time_start(self, title: str, note: str = "", at=None) -> dict:
        """开始一段耗时记录；已有进行中的记录时先正常结束它。"""
        title = str(title or "").strip()
        if not title:
            raise ValueError("title 不能为空")
        start = parse_dt(at) if at else datetime.now()
        entry = self._start_log(title, note, start)
        self._save()
        return entry

    def _start_log(self, title, note, start, sid=None):
        _, running = self._find_running()
        if running:
            self._close_log(running, start if start >= datetime.fromisoformat(
                str(running.get("start"))) else datetime.now())
            if running.get("sid"):
                running["paused"] = True
        entry = {
            "id": "tl" + uuid.uuid4().hex[:8],
            "title": title,
            "start": start.isoformat(timespec="milliseconds" if sid else "seconds"),
            "end": "",
            "seconds": 0,
            "status": "running",
            "note": str(note or "").strip(),
        }
        if sid:
            entry["sid"] = sid
        self._tl_day(start.strftime("%Y-%m-%d"), create=True).append(entry)
        return entry

    @_verified_change
    def time_stop(self, title: str = "", at=None, aborted: bool = False) -> dict | None:
        """结束当前进行中的记录；返回已结算的记录（含 date），无进行中记录返回 None。"""
        day, running = self._find_running()
        if not running:
            return None
        end_dt = parse_dt(at) if at else datetime.now()
        self._close_log(running, end_dt, aborted=aborted)
        self._save()
        out = dict(running)
        out["date"] = day
        return out

    @_write_locked
    def time_add(self, title: str, start, end, note: str = "") -> dict:
        """补录一段已发生的耗时。"""
        title = str(title or "").strip()
        if not title:
            raise ValueError("title 不能为空")
        st = parse_dt(start)
        en = parse_dt(end, default_day=st.strftime("%Y-%m-%d"))
        if en < st:
            raise ValueError("结束时间不能早于开始时间")
        entry = {
            "id": "tl" + uuid.uuid4().hex[:8],
            "title": title,
            "start": st.isoformat(timespec="seconds"),
            "end": en.isoformat(timespec="seconds"),
            "seconds": int((en - st).total_seconds()),
            "status": "done",
            "note": str(note or "").strip(),
        }
        arr = self._tl_day(st.strftime("%Y-%m-%d"), create=True)
        arr.append(entry)
        arr.sort(key=lambda x: str(x.get("start") or ""))
        self._save()
        return entry

    def time_get(self, tid: str) -> dict | None:
        for day, arr in self._tl().items():
            for x in arr or []:
                if x.get("id") == tid:
                    out = dict(x)
                    out["date"] = day
                    return out
        return None

    @_write_locked
    def time_delete(self, tid: str) -> bool:
        for day, arr in self._tl().items():
            keep = [x for x in (arr or []) if x.get("id") != tid]
            if len(keep) != len(arr or []):
                self._tl()[day] = keep
                self._save()
                return True
        return False

    @_write_locked
    def timelog_day(self, day: str | None = None) -> dict:
        ds = _parse_date(day)
        arr = sorted(self._tl_day(ds), key=lambda x: str(x.get("start") or ""))
        now = datetime.now()
        arr = [dict(x, seconds=self._elapsed_ms(x, now) // 1000) if x.get("status") == "running"
               else x for x in arr]
        total = sum(int(x.get("seconds") or 0) for x in arr)
        by = {k: 0 for k in REVIEW_VERDICT_KEYS}
        reviewed = 0
        for x in arr:
            rv = _review_of(x)
            v = norm_verdict(rv.get("verdict"))
            if v or any(rv.get(k) for k in REVIEW_FIELDS):
                reviewed += 1
            if v:
                by[v] += int(x.get("seconds") or 0)
        waste = by["delegate"] + by["drop"]
        return {
            "date": ds, "items": arr, "total_seconds": total,
            "review_summary": {
                "verdicts": by,
                "reviewed": reviewed,
                "unreviewed": max(0, len(arr) - reviewed),
                "waste_seconds": waste,
                "waste_ratio": (round(waste / total * 100) if total else 0),
            },
        }

    @_write_locked
    def time_review(self, tid: str, value=None, delegate=None, risk=None,
                    verdict=None) -> dict | None:
        """为一条时间记录写价值批注；只覆盖传入的字段。返回更新后的记录。"""
        tid = str(tid or "").strip()
        for day, arr in self._tl().items():
            for x in (arr or []):
                if x.get("id") != tid:
                    continue
                rv = _review_of(x).copy()
                for k in REVIEW_FIELDS:
                    rv.setdefault(k, "")
                rv.setdefault("verdict", "")
                for k, v in (("value", value), ("delegate", delegate), ("risk", risk)):
                    if v is not None:
                        rv[k] = str(v).strip()[:500]
                if verdict is not None:
                    rv["verdict"] = norm_verdict(verdict)
                rv["updated_at"] = now_iso()
                x["review"] = rv
                self._save()
                out = dict(x)
                out["date"] = day
                return out
        return None

    def time_review_report(self, days: int = 7, end_date=None) -> dict:
        """最近 N 天的价值复盘汇总：按评级统计耗时，并按事项聚合可撇出去的时间。"""
        try:
            n = max(1, min(int(days or 7), 90))
        except (TypeError, ValueError):
            n = 7
        end = datetime.strptime(_parse_date(end_date), "%Y-%m-%d").date()
        start = end - timedelta(days=n - 1)
        tot = {"seconds": 0, "keep": 0, "delegate": 0, "drop": 0, "unrated": 0}
        by_title: dict[str, dict] = {}
        unreviewed: list[dict] = []
        day_rows = []
        for i in range(n):
            ds = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            d = self.timelog_day(ds)
            if not d["items"]:
                continue
            day_rows.append({"date": ds, "seconds": d["total_seconds"],
                             "items": len(d["items"])})
            for x in d["items"]:
                sec = int(x.get("seconds") or 0)
                tot["seconds"] += sec
                rv = _review_of(x)
                v = norm_verdict(rv.get("verdict"))
                tot[v or "unrated"] += sec
                title = str(x.get("title") or "").strip() or "未命名"
                g = by_title.setdefault(title, {"title": title, "seconds": 0, "count": 0,
                                                "verdicts": {}})
                g["seconds"] += sec
                g["count"] += 1
                g["verdicts"][v or "unrated"] = g["verdicts"].get(v or "unrated", 0) + 1
                if not v and not any(rv.get(k) for k in REVIEW_FIELDS):
                    unreviewed.append({"tid": x.get("id"), "date": ds,
                                       "title": title, "seconds": sec})
        waste = tot["delegate"] + tot["drop"]
        movable = sorted(
            [g for g in by_title.values() if "delegate" in g["verdicts"] or "drop" in g["verdicts"]],
            key=lambda g: -g["seconds"])
        return {
            "start": start.strftime("%Y-%m-%d"),
            "end": end.strftime("%Y-%m-%d"),
            "days": n,
            "totals": {**tot,
                       "waste_seconds": waste,
                       "waste_ratio": (round(waste / tot["seconds"] * 100)
                                       if tot["seconds"] else 0)},
            "movable": movable,
            "titles": sorted(by_title.values(), key=lambda g: -g["seconds"]),
            "unreviewed": unreviewed,
            "day_rows": day_rows,
        }

    def review_report_text(self, days: int = 7, end_date=None) -> str:
        """复盘汇总的文本版（供 AI 直接阅读）。"""
        r = self.time_review_report(days, end_date)
        t = r["totals"]
        lines = [f"{r['start']} ~ {r['end']}（{r['days']} 天）时间价值复盘",
                 f"共记录 {fmt_seconds(t['seconds'])}；"
                 f"值得做 {fmt_seconds(t['keep'])}、可交办 {fmt_seconds(t['delegate'])}、"
                 f"可砍掉 {fmt_seconds(t['drop'])}、未评级 {fmt_seconds(t['unrated'])}",
                 f"可撇出去合计 {fmt_seconds(t['waste_seconds'])}，"
                 f"占总记录时长 {t['waste_ratio']}%"]
        if r["movable"]:
            lines.append("可撇出去的事项（按耗时排序）：")
            for g in r["movable"][:15]:
                vs = "、".join(REVIEW_VERDICT_NAMES.get(k, k) + f"×{v}"
                              for k, v in g["verdicts"].items()
                              if k in ("delegate", "drop"))
                lines.append(f"- {g['title']}：{fmt_seconds(g['seconds'])}（{g['count']} 段，{vs}）")
        else:
            lines.append("暂无可撇出去的事项（还没有标为「可交办/可砍掉」的记录）")
        if r["unreviewed"]:
            lines.append("未批注的时段（建议逐条复盘）：")
            for x in r["unreviewed"][:15]:
                lines.append(f"- [{x['tid']}] {x['date']} {x['title']}：{fmt_seconds(x['seconds'])}")
        return "\n".join(lines)

    def time_text(self, day: str | None = None) -> str:
        """当天时间记录的文本摘要（供 AI 与接口共用）。"""
        d = self.timelog_day(day)
        items = d["items"]
        lines = [f"{d['date']} 时间记录（{len(items)} 段，合计 {fmt_seconds(d['total_seconds'])}）"]
        if not items:
            lines.append("（当天还没有时间记录）")
        for x in items:
            status = {"running": "进行中", "done": "已完成", "aborted": "已中止"}.get(
                x.get("status"), "")
            if x.get("sid") and x.get("status") == "done":
                status = "已暂停" if x.get("paused") else "本段已结束"
            end_s = fmt_clock(x.get("end")) if x.get("end") else "进行中"
            if x.get("status") == "running":
                try:
                    elapsed = int((datetime.now() - datetime.fromisoformat(
                        str(x.get("start")))).total_seconds())
                except Exception:
                    elapsed = 0
                dur = f"已 {fmt_seconds(elapsed)}"
            else:
                dur = fmt_seconds(x.get("seconds") or 0)
            note = f"（备注：{x['note']}）" if x.get("note") else ""
            brief = review_brief(x)
            lines.append(f"- [{x.get('id')}] {x.get('title')}  "
                         f"{fmt_clock(x.get('start'))}–{end_s}（{dur}，{status}）{note}"
                         + (f"\n    复盘：{brief}" if brief else "\n    复盘：未批注"))
        rs = d["review_summary"]
        if items:
            lines.append(f"当日复盘进度：已批注 {rs['reviewed']} 段、未批注 {rs['unreviewed']} 段；"
                         f"可撇出去 {fmt_seconds(rs['waste_seconds'])}，占比 {rs['waste_ratio']}%")
        return "\n".join(lines)

    # ---------- 月度 / 周规划 ----------
    def _plans(self) -> dict:
        p = self._data.get("plans")
        if not isinstance(p, dict):
            p = {}
            self._data["plans"] = p
        p.setdefault("month", {})
        p.setdefault("week", {})
        return p

    @staticmethod
    def _norm_plan_kind(kind) -> str:
        return "week" if str(kind or "").strip() == "week" else "month"

    def _plan_key(self, kind: str, key=None) -> str:
        if kind == "week":
            return monday_of(str(key or "").strip() or None)
        s = str(key or "").strip()
        if not s:
            return datetime.now().strftime("%Y-%m")
        try:
            return datetime.strptime(s.replace("/", "-"), "%Y-%m").strftime("%Y-%m")
        except ValueError:
            raise ValueError(f"月度 key 应为 YYYY-MM：{s}")

    def plan(self, kind, key=None) -> dict:
        kind = self._norm_plan_kind(kind)
        k = self._plan_key(kind, key)
        cur = (self._plans()[kind].get(k) or {})
        goals = [g for g in (cur.get("goals") or []) if isinstance(g, dict) and g.get("title")]
        return {"kind": kind, "key": k, "theme": cur.get("theme") or "", "goals": goals}

    @_write_locked
    def save_plan(self, kind, key=None, theme=None, goals=None) -> dict:
        """保存月度/周规划；goals 整体覆盖（含 id / title / done）。"""
        kind = self._norm_plan_kind(kind)
        k = self._plan_key(kind, key)
        bucket = self._plans()[kind]
        cur = dict(bucket.get(k) or {"theme": "", "goals": []})
        if theme is not None:
            cur["theme"] = str(theme).strip()
        if goals is not None:
            out = []
            for g in goals or []:
                if isinstance(g, str):
                    g = {"title": g}
                title = str((g or {}).get("title") or "").strip()
                if not title:
                    continue
                out.append({
                    "id": str((g or {}).get("id") or "") or ("g" + uuid.uuid4().hex[:8]),
                    "title": title,
                    "done": bool((g or {}).get("done")),
                })
            cur["goals"] = out
        cur["updated_at"] = now_iso()
        if cur.get("goals") or cur.get("theme"):
            bucket[k] = cur
        else:
            bucket.pop(k, None)
        self._save()
        return self.plan(kind, k)

    def plan_text(self, kind, key=None) -> str:
        p = self.plan(kind, key)
        label = "月度规划" if p["kind"] == "month" else "周规划"
        when = p["key"] if p["kind"] == "month" else f"{p['key']} 起这一周"
        lines = [f"{label}（{when}）" + (f" 主题：{p['theme']}" if p.get("theme") else "")]
        if not p["goals"]:
            lines.append("（暂无目标）")
        for g in p["goals"]:
            lines.append(f"- [{g.get('id')}] {g.get('title')}"
                         f"{'（已完成）' if g.get('done') else ''}")
        return "\n".join(lines)

    # ---------- 汇总文本（供 AI 上下文/工具返回） ----------
    @staticmethod
    def _fmt_item(x: dict) -> str:
        time_part = ""
        if x.get("start"):
            time_part = (f"{x['start']} " if x.get("start") == x.get("end")
                         else f"{x['start']}-{x.get('end') or ''} ")
        timer = x.get("timer")
        duration = (f"（累计用时 {fmt_seconds(timer['elapsed_ms'] // 1000)}）"
                    if timer and timer["state"] != "idle" else "")
        return (f"- [{x['id']}] {time_part}{x.get('title') or ''}{duration}"
                f"（{QUADRANT_NAMES.get(x.get('quadrant'), '重要')}）"
                f"{'（已完成）' if x.get('done') else ''}"
                f"{'（备注：' + x['note'] + '）' if x.get('note') else ''}")

    def day_text(self, day: str | None = None) -> str:
        d = self.day(day)
        date_s = d["date"]
        items = d["items"]
        notes = d["notes"]
        head = f"{date_s} 日程（共 {len(items)} 项，已完成 {sum(1 for x in items if x.get('done'))}）"
        lines = [head]
        if items:
            for q in QUADRANTS:
                sub = [x for x in items if x.get("quadrant") == q["key"]]
                if sub:
                    lines.append(f"【{q['name']}】")
                    lines += [self._fmt_item(x) for x in sub]
        else:
            lines.append("（当日暂无四象限事项）")
        lines.append("【计划时间线 · 独立于事项和实际计时】")
        for block in d["blocks"]:
            end = ("次日" if block["date"] != block["end_date"] else "") + block["end"]
            lines.append(f"{block['date']} {block['start']}" + (f"–{end}" if end else "") + " " + block["title"])
        if not d["blocks"]:
            lines.append("暂无计划时段")
        tl = self.timelog_day(date_s)
        if tl["items"]:
            lines.append("【时间记录】")
            lines += self.time_text(date_s).splitlines()[1:]
        note_lines = [f"{x['label']}：{notes.get(x['key'])}"
                      for x in NOTE_KEYS if (notes.get(x["key"]) or "").strip()]
        if note_lines:
            lines.append("【复盘笔记】")
            lines += note_lines
        return "\n".join(lines)

    def summary(self, day: str | None = None) -> str:
        return self.day_text(day)

    def history_text(self, days: int = 7, end: str | None = None) -> str:
        days = max(1, min(int(days or 7), 90))
        end_d = datetime.strptime(_parse_date(end), "%Y-%m-%d").date()
        out = []
        total = done = 0
        qstat = {q["key"]: 0 for q in QUADRANTS}
        note_days = 0
        tl_days = 0
        tl_sec = 0
        for i in range(days - 1, -1, -1):
            d = end_d - timedelta(days=i)
            day = self.day(d.strftime("%Y-%m-%d"))
            items = day["items"]
            total += len(items)
            done += sum(1 for x in items if x.get("done"))
            for x in items:
                k = x.get("quadrant")
                if k in qstat:
                    qstat[k] += 1
            has_notes = any((day["notes"].get(k) or "").strip() for k in NOTE_KEY_LIST)
            if has_notes:
                note_days += 1
            tl = self.timelog_day(day["date"])
            tl_sec += tl["total_seconds"]
            if tl["items"]:
                tl_days += 1
            if not items and not has_notes and not tl["items"]:
                continue
            out.append(self.day_text(day["date"]))
        head = (f"近 {days} 日汇总：共有安排 {total} 项，完成 {done} 项"
                f"（完成率 {round(done / total * 100) if total else 0}%）；"
                f"优先级分布 " + "、".join(
                    f"{q['name']} {qstat[q['key']]}" for q in QUADRANTS)
                + f"；有复盘笔记 {note_days} 天；"
                f"实际耗时记录 {tl_days} 天，合计 {fmt_seconds(tl_sec)}")
        if not out:
            return head + "\n（该区间没有任何日程与笔记）"
        return head + "\n\n" + "\n\n".join(reversed(out))
