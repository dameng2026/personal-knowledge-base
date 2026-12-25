# -*- coding: utf-8 -*-
"""财务数据库（Finance DB）：SQLite 存储 + 确定性计算引擎 + AI 工具定义。

数据流：
- 数字（账户/负债/分期/资产/流水/快照）全部存于 data/finance.db，作为唯一真相源；
- 所有计算（分期展开、合计、还款扣减、还款预测、快照环比）在服务层完成，
  不消耗 LLM token；
- AI 通过 FINANCE_TOOLS 定义的 function calling 工具对财务数据增删改查。

设计文档：docs/superpowers/specs/2026-09-03-finance-db-design.md
"""
from __future__ import annotations

import calendar
import json
import sqlite3
import threading
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import config
from app.logging_util import get_logger

log = get_logger()

FINANCE_DB_FILE = config.DATA_DIR / "finance.db"

DEBT_STATUS_ACTIVE = "active"
DEBT_STATUS_PAID = "paid"

# 财务记录类型：full=全量盘点（整体替换当前状态），partial=单笔增量变动
SNAP_MODE_FULL = "full"
SNAP_MODE_PARTIAL = "partial"

ACCOUNT_KINDS = ("credit_card", "loan", "installment", "deposit", "cash")
DEBT_KINDS = ("revolving", "installment", "loan")
TXN_TYPES = ("income", "expense", "repay", "borrow")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _month_add(y: int, m: int, day: int, offset: int) -> str:
    """从 (y,m,day) 增加 offset 个月，月底自动折叠（1/31 → 2/28）。"""
    total = y * 12 + (m - 1) + offset
    ny, nm = divmod(total, 12)
    nm += 1
    nd = min(day, calendar.monthrange(ny, nm)[1])
    return f"{ny:04d}-{nm:02d}-{nd:02d}"


def _safe_round(v: float) -> float:
    return round(v, 2)


# ---------------- AI 工具定义（OpenAI function 格式） ----------------

FINANCE_REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_report",
        "description": (
            "获取财务综合报告：总资产、总负债、净资产、各负债明细、未来 N 个月还款预测。"
            "当用户询问「我欠多少」「净资产是多少」「财务状况如何」「下个月要还多少」"
            "「多久能还清」「未来现金流」等财务问题时调用；也可在用户刚更新财务数字后调用以核对结果。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "months": {"type": "integer",
                           "description": "还款预测月数（默认 6，最大 24）"},
            },
        },
    },
}

FINANCE_TREND_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_trend",
        "description": (
            "获取财务趋势：基于系统在每次财务数据更新时自动留存的历史快照，输出净资产/存款/负债"
            "变化曲线与相邻区间差值。当用户问「存款/负债/净资产最近涨了还是跌了」「近期赚了多少/"
            "还了多少」「收入趋势/负债趋势」等对比或趋势问题时调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "days": {"type": "integer",
                         "description": "考察最近 N 天内的快照（默认 30，最大 365）"},
            },
        },
    },
}

FINANCE_ADD_DEBT_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_add_debt",
        "description": (
            "记录（新增或更新）一笔负债并入库。当用户告知某平台最新负债/应还信息时调用，例如"
            "「花呗9月应还123」「拼多多待付104」「新增交通银行信用卡负债 6000 元分期 12 个月」"
            "「每月还 500」。"
            "重要：用户报告的每个数字都视为「最新当前值」——若该平台(account)已有待还负债，"
            "应传 cover=true 把旧记录覆盖掉（系统自动把旧记录归档为历史快照，供趋势查询），"
            "不要因为与库内旧记录不一致而反复向用户确认。"
            "各期金额不等的计划（如「9月123、10月479、11月起每月226」）用 schedule 传入，"
            "系统自动按计划展开；分期负债亦可由系统按总额按期数自动展开，计算全部由系统完成。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "账户/平台名称，如 花呗 / 拼多多 / 白条 / 招商信用卡"},
                "amount": {"type": "number", "description": "负债金额（元）。有 schedule 或给了每期金额时可省略（系统按计划合计）"},
                "kind": {"type": "string", "enum": ["revolving", "installment", "loan"],
                         "description": "负债类型：revolving=循环信用（信用卡待还）、installment=分期、loan=借款（默认 revolving）"},
                "installment_count": {"type": "integer", "description": "分期期数（如 12 表示 12 个月分期；不填或 0 表示非分期）"},
                "installment_amount": {"type": "number", "description": "每期应还金额（分期时可选；不填则按总额均摊）"},
                "due_day": {"type": "integer", "description": "每月还款日 1~31（可选，用户提到还款日时填）"},
                "schedule": {"type": "array", "description": "各期金额不等的自定义还款计划，每项 {'due_date'或'month': '2026-09', 'amount': 123}；提供时自动按计划展开分期，金额按各项合计"},
                "cover": {"type": "boolean", "description": "覆盖模式：该平台已有待还负债时传 true，旧记录自动归档为历史快照并写入新值（默认 false）"},
                "title": {"type": "string", "description": "负债描述（可选），如「分期买的手机」"},
                "note": {"type": "string", "description": "备注（可选）"},
            },
            "required": ["account"],
        },
    },
}

FINANCE_UPDATE_DEBT_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_update_debt",
        "description": (
            "修改一笔已有负债（先调 finance_list_debts 获取 debt_id）。"
            "当用户要求改金额、改分期期数、改还款日、改备注或更正记录时调用。只传需要修改的字段。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "debt_id": {"type": "string", "description": "负债 id（来自 finance_list_debts）"},
                "amount": {"type": "number", "description": "新的当前待还总额（可选）"},
                "installment_count": {"type": "integer", "description": "新的分期期数（可选；传此字段会重建未还分期计划）"},
                "installment_amount": {"type": "number", "description": "新的每期应还金额（可选）"},
                "due_day": {"type": "integer", "description": "新的每月还款日 1~31（可选）"},
                "title": {"type": "string", "description": "新描述（可选）"},
                "note": {"type": "string", "description": "新备注（可选）"},
                "status": {"type": "string", "enum": ["active", "paid"], "description": "状态：active=待还、paid=已结清（可选）"},
            },
            "required": ["debt_id"],
        },
    },
}

FINANCE_DELETE_DEBT_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_delete_debt",
        "description": (
            "删除一笔负债及其分期记录（按 debt_id）。仅当负债已彻底了结且从记录中移除，"
            "或用户明确要求删除时调用；删除前应向用户说明该负债的平台与金额。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "debt_id": {"type": "string", "description": "待删除的负债 id"},
            },
            "required": ["debt_id"],
        },
    },
}

FINANCE_LIST_DEBTS_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_list_debts",
        "description": (
            "列出负债明细（按账户分组，含分期未还期数与下期到期信息）。"
            "当用户问「我有哪些负债」「花呗还欠多少」「哪些还没还完」或需要 debt_id 时调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["active", "paid"],
                           "description": "按状态过滤：active=待还（默认）、paid=已结清、不传=全部"},
            },
        },
    },
}

FINANCE_REPAY_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_repay",
        "description": (
            "记录一笔还款。当用户说「这个月还了 X 元」「某某这期还了」「花呗还清了一期」"
            "「还了交通银行 500」时调用。"
            "分期负债：period 指定第几期（默认最近未还期）；金额小于该期应还则按部分还款记录。"
            "循环信用/借款：按 amount 扣减；amount 省略或 ≥ 剩余额则整笔结清。"
            "系统会自动把该笔还款记入流水并更新剩余待还。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "debt_id": {"type": "string", "description": "负债 id（来自 finance_list_debts）"},
                "period": {"type": "integer", "description": "分期期数（分期负债可选，默认最近未还期）"},
                "amount": {"type": "number", "description": "还款金额（元）。分期整期还时可不填；循环信用必填或省略表示整笔结清"},
                "date": {"type": "string", "description": "还款日期 YYYY-MM-DD（默认今天）"},
            },
            "required": ["debt_id"],
        },
    },
}

FINANCE_ADD_ASSET_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_add_asset",
        "description": (
            "更新资产/存款余额。当用户告知存款、现金等余额变化（如「存款现在是 1000 元」"
            "「发了工资到账」「提现了」「手上现金 200」）时调用。同名资产直接覆盖金额。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "资产名称，如 存款 / 现金（默认 存款）"},
                "amount": {"type": "number", "description": "最新余额（元）"},
            },
            "required": ["amount"],
        },
    },
}

FINANCE_ADD_TRANSACTION_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_add_transaction",
        "description": (
            "记一笔收支流水（不强制；主要用于用户主动记账，如「今天花了 35」「买了 X 花了 200」"
            "「这个月给家里 1000」）。还款类使用 finance_repay，不要用本工具记还款。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "txn_type": {"type": "string", "enum": ["income", "expense"],
                             "description": "income=收入 / expense=支出"},
                "amount": {"type": "number", "description": "金额（元）"},
                "category": {"type": "string", "description": "分类，如 话费 / 电费 / 日常 / 给家 / 餐饮（可选）"},
                "date": {"type": "string", "description": "日期 YYYY-MM-DD（默认今天）"},
                "note": {"type": "string", "description": "备注（可选）"},
            },
            "required": ["txn_type", "amount", "category"],
        },
    },
}

FINANCE_RECORD_TOOL = {
    "type": "function",
    "function": {
        "name": "finance_record_snapshot",
        "description": (
            "全量财务盘点：当用户一次性给出完整财务状况（资产余额 + 各平台全部负债明细）时调用。"
            "系统按记录日留档，并把当前展示的资产与负债整体替换为本次内容，旧数据自动归档为历史记录"
            "（可用 finance_trend 或「记录对比」查看，区间净资产差即为该区间净结余）。"
            "若用户只说单笔变化（又贷了一笔、存款变成多少），不要用本工具，"
            "改用 finance_add_debt（已有平台传 cover=true）或 finance_add_asset。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "记录日期 YYYY-MM-DD（默认今天）"},
                "note": {"type": "string", "description": "本次盘点备注（可选）"},
                "assets": {"type": "array", "description": "资产列表，每项 {'name':'存款','amount':1200}"},
                "debts": {"type": "array", "description": (
                    "负债列表，每项 {'account':'花呗','amount':1391.64,'kind':'installment',"
                    "'installment_count':12,'installment_amount':115.97,'due_day':1}；"
                    "期数/每期/还款日可省略")},
            },
            "required": ["assets"],
        },
    },
}

FINANCE_TOOLS = [
    FINANCE_REPORT_TOOL, FINANCE_TREND_TOOL, FINANCE_ADD_DEBT_TOOL,
    FINANCE_UPDATE_DEBT_TOOL, FINANCE_DELETE_DEBT_TOOL, FINANCE_LIST_DEBTS_TOOL,
    FINANCE_REPAY_TOOL, FINANCE_ADD_ASSET_TOOL, FINANCE_ADD_TRANSACTION_TOOL,
    FINANCE_RECORD_TOOL,
]

# 系统提示词中的财务工具规则（写入后由模型严格遵守）
FINANCE_TOOL_RULES = """【财务工具使用规则】
你的财务数据不再保存在知识库长文中，而是存于财务数据库（唯一真相源），你可通过以下工具增删改查：finance_report / finance_trend / finance_add_debt / finance_update_debt / finance_delete_debt / finance_list_debts / finance_repay / finance_add_asset / finance_add_transaction / finance_record_snapshot。

必须遵守：
1) 用户报告任何最新的负债、还款、存款、收支数字时（如「花呗9月应还123」「拼多多待付104」「存款279」「这个月还了花呗 500」），一律立即调用对应财务工具入库。用户报告的财务数字一律视为「最新当前值」：同一平台/账户已有旧记录时，调 finance_add_debt 并传 cover=true 覆盖旧记录（系统自动把旧记录归档为历史快照，供趋势/对账用），禁止因「与库内旧记录不一致」而向用户反复确认或要求用户拍板；
2) 参数不全时（缺金额/期数/平台），优先从用户发言上下文与合理默认补齐（如「花呗9月应还123」→ account=花呗、amount=123、cover=true），尽量一次入库；仅在信息确实无法推断、且不补会残留错误时，才向用户询问一次，同一数据最多追问一次，不要连续追问；
3) 涉及「净资产/总负债/多久还清/下月账单/还款压力/趋势/涨跌」等计算或对比类问题，先调 finance_report(months=...) 或 finance_trend(days=...) 获取精确结果再回答；
4) 修改或删除负债前，先调 finance_list_debts 确认 debt_id（这是内部核对步骤，只需你自己核对，无需向用户复述请求确认）；
5) 所有合计、分期、环比、预测结果以工具返回为准，你负责解释、核对与建议，不要自行重算；
6) 用户报告财务数字后，在最终回复中给出记录结果与更新后的总负债/净资产概况，并说明旧数据已自动归档为历史快照（若本就有旧记录）；
7) 区分「全量」与「单笔」：用户一次性给出完整财务状况（总资产 + 各平台全部负债明细，如「我现在存款1200、花呗1391分12期、招商803」）时，调 finance_record_snapshot 整体替换并按日留档；只说单笔变化（「又贷了2000」「存款变成500」「还了花呗一期」）时，用 finance_add_debt（已有平台传 cover=true）/ finance_add_asset / finance_repay 增量写入，不要用全量工具；
8) 用户问「这段时间赚了多少/花了多少/净结余多少」时，先调 finance_trend 取历史记录：相邻记录净资产差即为该区间净结余（收入−支出），负债增减单列说明，不要用当前余额反推。"""


class FinanceService:
    """财务数据库服务：SQLite 存储 + 确定性计算。"""

    def __init__(self, path=None):
        self._conn = sqlite3.connect(str(path or FINANCE_DB_FILE), check_same_thread=False,
                                     isolation_level=None)   # 自动提交 + 显式事务（见 _txn）
        self._conn.row_factory = sqlite3.Row
        # 单连接被 FastAPI 线程池并发使用：用可重入锁串行化读写，
        # 复合操作（还款=改分期+改负债+记流水+快照）用 _txn 包成一个事务，崩溃可整体回滚。
        self._lock = threading.RLock()
        self._in_txn = False
        # 全量盘点期间挂起自动快照，避免产生一串中间状态记录
        self._suspend_snap = False
        self._create_tables()

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass

    # ---------- 建表 ----------
    def _create_tables(self):
        c = self._conn
        c.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL DEFAULT 'credit_card',
            created_at TEXT, updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS debts(
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            title TEXT DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'revolving',
            amount REAL NOT NULL DEFAULT 0,
            total_amount REAL NOT NULL DEFAULT 0,
            installment_count INTEGER NOT NULL DEFAULT 0,
            installment_amount REAL NOT NULL DEFAULT 0,
            due_day INTEGER,
            start_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            note TEXT DEFAULT '',
            created_at TEXT, updated_at TEXT,
            FOREIGN KEY(account_id) REFERENCES accounts(id)
        );
        CREATE TABLE IF NOT EXISTS debt_payments(
            id TEXT PRIMARY KEY,
            debt_id TEXT NOT NULL,
            period INTEGER NOT NULL DEFAULT 1,
            due_date TEXT,
            amount REAL NOT NULL DEFAULT 0,
            paid INTEGER NOT NULL DEFAULT 0,
            paid_at TEXT,
            note TEXT DEFAULT '',
            FOREIGN KEY(debt_id) REFERENCES debts(id)
        );
        CREATE TABLE IF NOT EXISTS assets(
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            amount REAL NOT NULL DEFAULT 0,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS transactions(
            id TEXT PRIMARY KEY,
            txn_type TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0,
            category TEXT DEFAULT '',
            date TEXT,
            note TEXT DEFAULT '',
            related_debt_id TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS snapshots(
            id TEXT PRIMARY KEY,
            date TEXT,
            deposit REAL NOT NULL DEFAULT 0,
            total_debt REAL NOT NULL DEFAULT 0,
            net_asset REAL NOT NULL DEFAULT 0,
            detail TEXT DEFAULT '{}',
            created_at TEXT
        );
        """)
        self._conn.commit()
        # 旧库升级：快照增加「记录类型 / 备注」两列（full=全量盘点，partial=单笔变动）
        cols = {r["name"] for r in self._fetch("PRAGMA table_info(snapshots)")}
        if "mode" not in cols:
            self._exec("ALTER TABLE snapshots ADD COLUMN mode TEXT DEFAULT 'partial'")
        if "note" not in cols:
            self._exec("ALTER TABLE snapshots ADD COLUMN note TEXT DEFAULT ''")

    # ---------- 基础 ----------
    @contextmanager
    def _txn(self):
        """显式事务：复合写操作要么全成功要么全回滚；嵌套时复用外层事务。"""
        with self._lock:
            if self._in_txn:
                yield self._conn
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._in_txn = True
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                self._in_txn = False

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            if not self._in_txn:
                self._conn.commit()
            return cur

    def _fetch(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def _fetch_one(self, sql: str, params: tuple = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    # ---------- 账户 ----------
    def add_account(self, name: str, kind: str = "credit_card") -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("账户名称不能为空")
        if kind not in ACCOUNT_KINDS:
            kind = "credit_card"
        exist = self.get_account_by_name(name)
        if exist:
            return exist
        acc = {"id": _new_id(), "name": name, "kind": kind,
               "created_at": _now(), "updated_at": _now()}
        self._exec("INSERT INTO accounts(id,name,kind,created_at,updated_at) VALUES(?,?,?,?,?)",
                   (acc["id"], acc["name"], acc["kind"], acc["created_at"], acc["updated_at"]))
        return acc

    def get_account(self, account_id: str) -> dict | None:
        return self._fetch_one("SELECT * FROM accounts WHERE id=?", (account_id,))

    def get_account_by_name(self, name: str) -> dict | None:
        return self._fetch_one("SELECT * FROM accounts WHERE name=?", (name.strip(),))

    def list_accounts(self) -> list[dict]:
        return self._fetch("SELECT * FROM accounts ORDER BY name")

    def update_account(self, account_id: str, name: str | None = None,
                       kind: str | None = None) -> dict | None:
        acc = self.get_account(account_id)
        if not acc:
            return None
        if name is not None and name.strip() and name.strip() != acc["name"]:
            if self.get_account_by_name(name.strip()):
                raise ValueError(f"账户「{name}」已存在")
            acc["name"] = name.strip()
        if kind is not None:
            acc["kind"] = kind if kind in ACCOUNT_KINDS else acc["kind"]
        acc["updated_at"] = _now()
        self._exec("UPDATE accounts SET name=?, kind=?, updated_at=? WHERE id=?",
                   (acc["name"], acc["kind"], acc["updated_at"], account_id))
        return acc

    def delete_account(self, account_id: str) -> bool:
        debts = self._fetch("SELECT id FROM debts WHERE account_id=?", (account_id,))
        for d in debts:
            self.delete_debt(d["id"])
        if self._exec("DELETE FROM accounts WHERE id=?", (account_id,)).rowcount > 0:
            return True
        return False

    # ---------- 分期展开 ----------
    @staticmethod
    def _expand_payments(total: float, count: int, per_amount: float | None = None,
                         start_date: str | None = None) -> list[dict]:
        """生成分期支付计划 [{period, due_date, amount}]。除不尽时尾期补差，保证 Σ=total。"""
        count = max(1, int(count))
        if per_amount and per_amount > 0:
            amounts = [_safe_round(per_amount)] * count
        else:
            base = _safe_round(total / count)
            amounts = [base] * count
            amounts[-1] = _safe_round(total - base * (count - 1))
        dates: list[str | None] = [None] * count
        if start_date:
            y, m = int(start_date[:4]), int(start_date[5:7])
            day = int(start_date[8:10]) if len(start_date) >= 10 else 1
            dates = [_month_add(y, m, day, i) for i in range(count)]
        return [
            {"period": i + 1, "due_date": dates[i], "amount": amounts[i]}
            for i in range(count)
        ]

    def _resolve_start_date(self, start_date: str | None, due_day: int | None) -> str | None:
        """无明确首期日时推算：给还款日则用本月/次月该日，否则下月 1 日。"""
        if start_date:
            return start_date
        t = date.today()
        if due_day:
            d = max(1, min(int(due_day), calendar.monthrange(t.year, t.month)[1]))
            sd = date(t.year, t.month, d)
            if sd <= t:
                total = t.year * 12 + t.month
                ny, nm = divmod(total, 12)
                nm += 1
                d2 = min(d, calendar.monthrange(ny, nm)[1])
                sd = date(ny, nm, d2)
            return sd.isoformat()
        total = t.year * 12 + t.month
        ny, nm = divmod(total, 12)
        nm += 1
        return date(ny, nm, 1).isoformat()

    # ---------- 负债 ----------
    def _archive_account_debts(self, account_id: str, note: str) -> int:
        """把某账户下现有待还负债整体归档为历史（标记已结清，保留记录与流水）。"""
        olds = self._fetch("SELECT id FROM debts WHERE account_id=? AND status=?",
                           (account_id, DEBT_STATUS_ACTIVE))
        for o in olds:
            self._exec("UPDATE debt_payments SET paid=1, paid_at=? WHERE debt_id=? AND paid=0",
                       (_today(), o["id"]))
            self._exec("UPDATE debts SET status=?, note=?, updated_at=? WHERE id=?",
                       (DEBT_STATUS_PAID, note, _now(), o["id"]))
        return len(olds)

    def _autosnap(self, note: str = "") -> dict | None:
        """每次余额/负债变动后自动留档历史记录（同日同值去重，同日不同值则更新当天记录）。

        用户报告新财务数据后，旧数据正是依靠这些记录降级为「历史记录」。
        """
        if self._suspend_snap:
            return None
        try:
            s = self.summary()
            today = _today()
            dup = self._fetch_one(
                "SELECT id FROM snapshots WHERE date=? AND deposit=? AND total_debt=? AND net_asset=?",
                (today, s["total_assets"], s["total_debt"], s["net_asset"]))
            if dup:
                return None
            return self.snapshot(today, mode=SNAP_MODE_PARTIAL, note=note)
        except Exception as e:
            log.warning("自动快照失败: %s", e)
            return None

    def add_debt(self, account: str, amount: float = 0, kind: str = "revolving",
                 title: str = "", installment_count: int = 0,
                 installment_amount: float | None = None, due_day: int | None = None,
                 start_date: str | None = None, note: str = "",
                 schedule: list | None = None, cover: bool = False) -> dict:
        account = (account or "").strip()
        if not account:
            raise ValueError("缺少账户/平台名称")
        if kind not in DEBT_KINDS:
            kind = "revolving"
        count = max(0, int(installment_count or 0))
        acc = self.add_account(account,
                               "installment" if (count > 0 or schedule) else "credit_card")
        if cover:
            # 覆盖口径：用户报告的最新值替换旧记录，旧记录归档为历史
            self._archive_account_debts(acc["id"], f"于 {_today()} 被新数据覆盖（历史归档）")
        now = _now()
        debt_id = _new_id()

        # 自定义逐月还款计划：各期金额可不相等（如「9月123、10月479、11月起每月226」）
        if schedule:
            plans = []
            total = 0.0
            for i, s_item in enumerate(schedule, 1):
                amt = _safe_round(float((s_item or {}).get("amount") or 0))
                if amt <= 0:
                    continue
                due = (s_item or {}).get("due_date") or (s_item or {}).get("month")
                if due and len(str(due)) == 7:
                    due = f"{due}-01"
                total += amt
                plans.append({"period": i, "due_date": due, "amount": amt})
            if not plans:
                raise ValueError("分期计划为空或金额无效")
            total = _safe_round(total)
            sd = start_date or self._resolve_start_date(None, due_day)
            per_show = _safe_round(total / len(plans))
            self._exec(
                "INSERT INTO debts(id,account_id,title,kind,amount,total_amount,"
                "installment_count,installment_amount,due_day,start_date,status,note,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (debt_id, acc["id"], (title or "").strip(), kind, total, total,
                 len(plans), per_show, due_day, sd, DEBT_STATUS_ACTIVE, (note or "").strip(), now, now))
            for p in plans:
                self._exec("INSERT INTO debt_payments(id,debt_id,period,due_date,amount,paid)"
                           " VALUES(?,?,?,?,?,0)",
                           (_new_id(), debt_id, p["period"], p["due_date"], p["amount"]))
            self._autosnap(f"新增负债：{account}")
            return self.get_debt(debt_id)

        amount = _safe_round(float(amount or 0))
        if amount <= 0:
            raise ValueError("负债金额必须大于 0")

        if count > 0:
            per = _safe_round(float(installment_amount or 0))
            sd = self._resolve_start_date(start_date, due_day)
            plans = self._expand_payments(amount, count, per if per > 0 else None, sd)
            total = _safe_round(sum(p["amount"] for p in plans))
            per_show = _safe_round((per if per > 0 else total / count))
            self._exec(
                "INSERT INTO debts(id,account_id,title,kind,amount,total_amount,"
                "installment_count,installment_amount,due_day,start_date,status,note,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (debt_id, acc["id"], (title or "").strip(), kind, total, total,
                 count, per_show, due_day, sd, DEBT_STATUS_ACTIVE, (note or "").strip(), now, now))
            for p in plans:
                self._exec("INSERT INTO debt_payments(id,debt_id,period,due_date,amount,paid)"
                           " VALUES(?,?,?,?,?,0)",
                           (_new_id(), debt_id, p["period"], p["due_date"], p["amount"]))
            self._autosnap(f"新增负债：{account}")
            return self.get_debt(debt_id)
        # 非分期（循环信用 / 借款）
        self._exec(
            "INSERT INTO debts(id,account_id,title,kind,amount,total_amount,"
            "installment_count,installment_amount,due_day,start_date,status,note,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,0,0,?,?,?,?,?,?)",
            (debt_id, acc["id"], (title or "").strip(), kind, amount, amount,
             due_day, start_date, DEBT_STATUS_ACTIVE, (note or "").strip(), now, now))
        self._exec("INSERT INTO debt_payments(id,debt_id,period,due_date,amount,paid)"
                   " VALUES(?,?,1,?,?,0)",
                   (_new_id(), debt_id, start_date, amount))
        self._autosnap(f"新增负债：{account}")
        return self.get_debt(debt_id)

    def apply_record(self, assets: list | None, debts: list | None,
                     record_date: str | None = None, note: str = "") -> dict:
        """全量盘点：按记录日整体替换当前资产与负债，旧状态归档为历史记录。

        适用场景：用户一次性给出完整财务状况（资产余额 + 全部负债明细）。
        当前待还负债全部标记结清归档（保留期次与流水），资产与负债按本次内容重建，
        最后写入一条 mode=full 的记录；历史记录不受影响，相邻记录净资产差即区间净结余。
        """
        archived = 0
        for d in self._fetch("SELECT id FROM debts WHERE status=?", (DEBT_STATUS_ACTIVE,)):
            self._exec("UPDATE debt_payments SET paid=1, paid_at=? WHERE debt_id=? AND paid=0",
                       (_today(), d["id"]))
            self._exec("UPDATE debts SET status=?, note=?, updated_at=? WHERE id=?",
                       (DEBT_STATUS_PAID, f"于 {_today()} 被全量盘点覆盖（历史归档）",
                        _now(), d["id"]))
            archived += 1

        # 资产按本次全景整体替换（未列出的视为已不存在）
        self._exec("DELETE FROM assets")
        seen: set[str] = set()
        for a in assets or []:
            name = str((a or {}).get("name") or "").strip() or "存款"
            if name in seen:
                continue
            seen.add(name)
            amt = _safe_round(float((a or {}).get("amount") or 0))
            if amt < 0:
                raise ValueError(f"资产「{name}」金额不能为负")
            self._exec("INSERT INTO assets(id,name,amount,updated_at) VALUES(?,?,?,?)",
                       (_new_id(), name, amt, _now()))

        added = 0
        self._suspend_snap = True
        try:
            for d in debts or []:
                acc = str((d or {}).get("account") or "").strip()
                amt = _safe_round(float((d or {}).get("amount") or 0))
                if not acc or amt <= 0:
                    continue
                self.add_debt(
                    account=acc, amount=amt,
                    kind=(d.get("kind") or "revolving"),
                    title=(d.get("title") or "").strip(),
                    installment_count=int(d.get("installment_count") or 0),
                    installment_amount=(float(d["installment_amount"])
                                        if d.get("installment_amount") else None),
                    due_day=int(d["due_day"]) if d.get("due_day") else None,
                    note=(d.get("note") or "").strip(),
                    schedule=d.get("schedule"),
                )
                added += 1
        finally:
            self._suspend_snap = False

        snap = self.snapshot(record_date, mode=SNAP_MODE_FULL,
                             note=note or f"全量盘点：{added} 笔负债")
        return {"record": snap, "archived": archived, "debts": added,
                "summary": self.summary()}

    def get_debt(self, debt_id: str) -> dict | None:
        d = self._fetch_one(
            "SELECT d.*, a.name AS account_name FROM debts d"
            " LEFT JOIN accounts a ON a.id=d.account_id WHERE d.id=?", (debt_id,))
        if not d:
            return None
        d["payments"] = self._fetch(
            "SELECT id,period,due_date,amount,paid,paid_at,note FROM debt_payments"
            " WHERE debt_id=? ORDER BY period,rowid", (debt_id,))
        return d

    def list_debts(self, status: str | None = None, account: str | None = None) -> list[dict]:
        sql = ("SELECT d.*, a.name AS account_name FROM debts d"
               " LEFT JOIN accounts a ON a.id=d.account_id WHERE 1=1")
        params: list = []
        if status:
            sql += " AND d.status=?"
            params.append(status)
        if account:
            sql += " AND a.name=?"
            params.append(account)
        sql += " ORDER BY d.status, a.name, d.created_at"
        rows = self._fetch(sql, tuple(params))
        out = []
        for d in rows:
            pays = self._fetch(
                "SELECT period,due_date,amount,paid FROM debt_payments"
                " WHERE debt_id=? ORDER BY period,rowid", (d["id"],))
            unpaid = [p for p in pays if not p["paid"]]
            d["unpaid_periods"] = len(unpaid)
            d["next_due"] = next((p["due_date"] for p in unpaid if p.get("due_date")), None)
            d["month_due"] = _safe_round(
                sum(p["amount"] for p in unpaid if (p.get("due_date") or "")[:7] == _today()[:7]))
            out.append(d)
        return out

    def update_debt(self, debt_id: str, amount: float | None = None,
                    installment_count: int | None = None,
                    installment_amount: float | None = None,
                    due_day: int | None = None, title: str | None = None,
                    note: str | None = None, status: str | None = None) -> dict | None:
        d = self.get_debt(debt_id)
        if not d:
            return None
        paid_rows = [p for p in d["payments"] if p["paid"]]
        if amount is not None:
            val = _safe_round(float(amount))
            if val < 0:
                raise ValueError("金额不能为负")
            d["amount"] = val
            if d["installment_count"] == 0:
                d["total_amount"] = val
        if title is not None:
            d["title"] = (title or "").strip()
        if note is not None:
            d["note"] = (note or "").strip()
        if due_day is not None:
            d["due_day"] = int(due_day)
        if status is not None:
            d["status"] = status if status in (DEBT_STATUS_ACTIVE, DEBT_STATUS_PAID) else d["status"]

        rebuild = (installment_count is not None and int(installment_count) > 0) or \
                  (installment_amount is not None and d["installment_count"] > 0)
        if rebuild:
            paid_n = len(paid_rows)
            unpaid = [p for p in d["payments"] if not p["paid"]]
            new_count = max(int(installment_count or d["installment_count"]), 1)
            remain_n = max(new_count - paid_n, 1)
            remain_total = _safe_round(float(amount)) if amount is not None \
                else _safe_round(sum(p["amount"] for p in unpaid))
            per = _safe_round(float(installment_amount or 0)) if installment_amount else 0
            sd = d.get("start_date") or self._resolve_start_date(None, d.get("due_day"))
            plans = self._expand_payments(remain_total, remain_n, per if per > 0 else None, sd)
            self._exec("DELETE FROM debt_payments WHERE debt_id=? AND paid=0", (debt_id,))
            for p in plans:
                self._exec("INSERT INTO debt_payments(id,debt_id,period,due_date,amount,paid)"
                           " VALUES(?,?,?,?,?,0)",
                           (_new_id(), debt_id, paid_n + p["period"], p["due_date"], p["amount"]))
            d["installment_count"] = new_count
            d["installment_amount"] = _safe_round(
                per if per > 0 else (remain_total / remain_n))
            d["amount"] = _safe_round(sum(x["amount"] for x in self._fetch(
                "SELECT amount FROM debt_payments WHERE debt_id=? AND paid=0", (debt_id,))))
            d["total_amount"] = _safe_round(sum(x["amount"] for x in self._fetch(
                "SELECT amount FROM debt_payments WHERE debt_id=?", (debt_id,))))

        d["updated_at"] = _now()
        self._exec(
            "UPDATE debts SET amount=?,total_amount=?,installment_count=?,installment_amount=?,"
            "due_day=?,title=?,note=?,status=?,updated_at=? WHERE id=?",
            (d["amount"], d["total_amount"], d["installment_count"], d["installment_amount"],
             d["due_day"], d["title"], d["note"], d["status"], d["updated_at"], debt_id))
        self._autosnap("修改负债")
        return self.get_debt(debt_id)

    def delete_debt(self, debt_id: str) -> bool:
        with self._txn():
            self._exec("DELETE FROM debt_payments WHERE debt_id=?", (debt_id,))
            ok = self._exec("DELETE FROM debts WHERE id=?", (debt_id,)).rowcount > 0
            if ok:
                self._autosnap("删除负债")
            return ok

    def repay(self, debt_id: str, period: int | None = None, amount: float | None = None,
              repay_date: str | None = None) -> dict:
        with self._txn():
            return self._repay(debt_id, period, amount, repay_date)

    def _repay(self, debt_id: str, period: int | None = None, amount: float | None = None,
               repay_date: str | None = None) -> dict:
        """记录还款：返回 {"ok", "paid_amount", "debt", ...}"""
        d = self.get_debt(debt_id)
        if not d:
            return {"ok": False, "error": "未找到该负债，请先调用 finance_list_debts 确认 debt_id"}
        if d["status"] != DEBT_STATUS_ACTIVE:
            return {"ok": False, "error": "该负债已结清"}
        rdate = repay_date or _today()
        unpaid = [p for p in d["payments"] if not p["paid"]]
        paid_amount = _safe_round(float(amount)) if amount is not None else None

        if d["installment_count"] > 0 and unpaid:
            target = None
            if period is not None:
                target = next((p for p in unpaid if p["period"] == int(period)), None)
                if target is None:
                    return {"ok": False,
                            "error": f"第 {period} 期不存在或已还清（当前未还期：{[p['period'] for p in unpaid]}）"}
            else:
                target = unpaid[0]
            if paid_amount is None or paid_amount + 0.005 >= target["amount"]:
                pay = target["amount"]
                self._exec("UPDATE debt_payments SET paid=1, paid_at=? WHERE id=?",
                           (rdate, target["id"]))
            else:
                pay = paid_amount
                remain = _safe_round(target["amount"] - pay)
                self._exec("UPDATE debt_payments SET amount=?, note=? WHERE id=?",
                           (remain, f"部分还款 {pay} 元，剩余 {remain} 元", target["id"]))
        else:
            if paid_amount is None:
                pay = d["amount"]
            elif paid_amount + 0.005 >= d["amount"]:
                pay = d["amount"]
            else:
                pay = paid_amount
            pay_row = next((p for p in d["payments"] if not p["paid"]), None)
            if pay_row:
                if pay + 0.005 >= pay_row["amount"]:
                    self._exec("UPDATE debt_payments SET paid=1, paid_at=? WHERE id=?",
                               (rdate, pay_row["id"]))
                else:
                    self._exec("UPDATE debt_payments SET amount=? WHERE id=?",
                               (_safe_round(pay_row["amount"] - pay), pay_row["id"]))

        new_amount = _safe_round(max(d["amount"] - pay, 0))
        status = DEBT_STATUS_PAID if new_amount <= 0 else DEBT_STATUS_ACTIVE
        self._exec("UPDATE debts SET amount=?, status=?, updated_at=? WHERE id=?",
                   (new_amount, status, _now(), debt_id))
        acc_row = self._fetch_one(
            "SELECT a.name AS account_name FROM debts d LEFT JOIN accounts a ON a.id=d.account_id"
            " WHERE d.id=?", (debt_id,))
        acc_name = (acc_row or {}).get("account_name", "")
        self.add_transaction("repay", pay, "还款", rdate, note=acc_name,
                             related_debt_id=debt_id)
        debt = self.get_debt(debt_id)
        self._autosnap(f"还款：{acc_name} {pay:.2f}")
        result = {"ok": True, "paid_amount": pay, "debt": debt}
        if status == DEBT_STATUS_PAID:
            result["closed"] = True
        return result

    def close_debt(self, debt_id: str) -> dict:
        """整笔结清（如提前还清 / 协商减免）。"""
        with self._txn():
            return self._close_debt(debt_id)

    def _close_debt(self, debt_id: str) -> dict:
        d = self.get_debt(debt_id)
        if not d:
            return {"ok": False, "error": "未找到该负债"}
        remain = d["amount"]
        self._exec("UPDATE debt_payments SET paid=1, paid_at=? WHERE debt_id=? AND paid=0",
                   (_today(), debt_id))
        self._exec("UPDATE debts SET amount=0, status=?, updated_at=? WHERE id=?",
                   (DEBT_STATUS_PAID, _now(), debt_id))
        if remain > 0:
            self.add_transaction("repay", _safe_round(remain), "结清", _today(),
                                 note="提前结清", related_debt_id=debt_id)
        self._autosnap("结清负债")
        return {"ok": True, "closed_amount": _safe_round(remain), "debt": self.get_debt(debt_id)}

    # ---------- 资产 ----------
    def add_asset(self, name: str, amount: float) -> dict:
        name = (name or "存款").strip()
        amount = _safe_round(float(amount or 0))
        if amount < 0:
            raise ValueError("金额不能为负")
        exist = self._fetch_one("SELECT * FROM assets WHERE name=?", (name,))
        if exist:
            self._exec("UPDATE assets SET amount=?, updated_at=? WHERE id=?",
                       (amount, _now(), exist["id"]))
            self._autosnap(f"更新资产：{name} → {amount}")
            return self.get_asset(exist["id"])
        asset = {"id": _new_id(), "name": name, "amount": amount, "updated_at": _now()}
        self._exec("INSERT INTO assets(id,name,amount,updated_at) VALUES(?,?,?,?)",
                   (asset["id"], asset["name"], asset["amount"], asset["updated_at"]))
        self._autosnap(f"更新资产：{name} → {amount}")
        return asset

    def get_asset(self, asset_id: str) -> dict | None:
        return self._fetch_one("SELECT * FROM assets WHERE id=?", (asset_id,))

    def list_assets(self) -> list[dict]:
        return self._fetch("SELECT * FROM assets ORDER BY name")

    def update_asset(self, asset_id: str, amount: float | None = None,
                     name: str | None = None) -> dict | None:
        a = self.get_asset(asset_id)
        if not a:
            return None
        if amount is not None:
            a["amount"] = _safe_round(float(amount))
        if name is not None and name.strip():
            a["name"] = name.strip()
        a["updated_at"] = _now()
        self._exec("UPDATE assets SET name=?, amount=?, updated_at=? WHERE id=?",
                   (a["name"], a["amount"], a["updated_at"], asset_id))
        return a

    def delete_asset(self, asset_id: str) -> bool:
        return self._exec("DELETE FROM assets WHERE id=?", (asset_id,)).rowcount > 0

    # ---------- 流水 ----------
    def add_transaction(self, txn_type: str, amount: float, category: str = "",
                        txn_date: str | None = None, note: str | None = None,
                        related_debt_id: str | None = None) -> dict:
        if txn_type not in TXN_TYPES:
            raise ValueError(f"流水类型必须为 {'/'.join(TXN_TYPES)}")
        txn = {"id": _new_id(), "txn_type": txn_type,
               "amount": _safe_round(float(amount or 0)),
               "category": (category or "").strip(),
               "date": txn_date or _today(),
               "note": (note or "").strip(),
               "related_debt_id": related_debt_id,
               "created_at": _now()}
        self._exec("INSERT INTO transactions(id,txn_type,amount,category,date,note,related_debt_id,created_at)"
                   " VALUES(?,?,?,?,?,?,?,?)",
                   (txn["id"], txn["txn_type"], txn["amount"], txn["category"],
                    txn["date"], txn["note"], txn["related_debt_id"], txn["created_at"]))
        return txn

    def list_transactions(self, limit: int = 50) -> list[dict]:
        return self._fetch("SELECT * FROM transactions ORDER BY date DESC, rowid DESC LIMIT ?",
                           (max(1, int(limit)),))

    # ---------- 汇总 / 计算 ----------
    def summary(self) -> dict:
        assets = self.list_assets()
        total_assets = _safe_round(sum(a["amount"] for a in assets))
        debts = self.list_debts(status=DEBT_STATUS_ACTIVE)
        total_debt = _safe_round(sum(d["amount"] for d in debts))
        net_asset = _safe_round(total_assets - total_debt)
        month_due = _safe_round(sum(d.get("month_due") or 0 for d in debts))
        by_account: dict[str, list] = defaultdict(list)
        for d in debts:
            by_account[d["account_name"] or "未分类"].append({
                "id": d["id"], "title": d["title"], "kind": d["kind"],
                "amount": d["amount"], "total_amount": d["total_amount"],
                "installment_count": d["installment_count"],
                "installment_amount": d["installment_amount"],
                "due_day": d["due_day"], "status": d["status"],
                "unpaid_periods": d["unpaid_periods"], "next_due": d["next_due"],
                "month_due": d["month_due"],
            })
        return {
            "assets": assets,
            "total_assets": total_assets,
            "debts": debts,
            "total_debt": total_debt,
            "net_asset": net_asset,
            "month_due": month_due,
            "by_account": dict(by_account),
        }

    def summary_text(self) -> str:
        """财务现状的紧凑文本（供系统提示词注入，作为模型回答财务问题的最新基准）。"""
        s = self.summary()
        lines = [
            f"总资产 {s['total_assets']} 元；总负债 {s['total_debt']} 元；"
            f"净资产 {s['net_asset']} 元；当月到期未还 {s['month_due']} 元。"
        ]
        if s["assets"]:
            lines.append("资产：" + "、".join(
                f"{a['name']} {a['amount']}元" for a in s["assets"]))
        if s["debts"]:
            lines.append("待还负债明细：")
            for d in s["debts"]:
                extra = ""
                if d.get("installment_count"):
                    extra = (f"（分期{d['installment_count']}期×{d['installment_amount']}元/期，"
                             f"未还{d.get('unpaid_periods')}期）")
                lines.append(f" - {d['account_name']}: {d['amount']}元{extra}")
        else:
            lines.append("当前无待还负债。")
        return "\n".join(lines)

    def trend(self, days: int = 30) -> dict:
        """历史记录趋势：净资产/资产/负债曲线 + 相邻记录差值（同日多条只取最新）。

        每次用户更新财务数据时系统自动按日留档，旧数据即由此构成「历史记录」。
        """
        days = max(1, min(int(days or 30), 365))
        since = (datetime.now() - timedelta(days=max(days - 1, 0))).strftime("%Y-%m-%d")
        snaps = self._fetch("SELECT * FROM snapshots WHERE date>=? ORDER BY date, rowid", (since,))
        seq: list[dict] = []
        for s in snaps:
            if seq and seq[-1]["date"] == s["date"]:
                seq[-1] = s
            else:
                seq.append(s)
        points = []
        for s in seq:
            points.append({
                "date": s["date"], "deposit": s["deposit"],
                "total_debt": s["total_debt"], "net_asset": s["net_asset"],
            })
        deltas = []
        for i in range(1, len(points)):
            p, q = points[i - 1], points[i]
            deltas.append({
                "from": p["date"], "to": q["date"],
                "delta_net_asset": _safe_round(q["net_asset"] - p["net_asset"]),
                "delta_deposit": _safe_round(q["deposit"] - p["deposit"]),
                "delta_debt": _safe_round(q["total_debt"] - p["total_debt"]),
            })
        return {"days": days, "points": points, "deltas": deltas}

    def projection(self, months: int = 6) -> list[dict]:
        """未来 N 个月逐月还款预测：聚合各未还分期的 due_date。"""
        months = max(1, min(int(months or 6), 24))
        agg: dict[str, float] = defaultdict(float)
        t = date.today()
        for d in self.list_debts(status=DEBT_STATUS_ACTIVE):
            pays = self._fetch(
                "SELECT due_date,amount FROM debt_payments"
                " WHERE debt_id=? AND paid=0 AND due_date IS NOT NULL", (d["id"],))
            for p in pays:
                key = p["due_date"][:7]
                agg[key] += p["amount"]
        out = []
        for i in range(months):
            key = _month_add(t.year, t.month, 1, i)[:7]
            out.append({"month": key, "amount": _safe_round(agg.get(key, 0.0))})
        return out

    def snapshot(self, snapshot_date: str | None = None, mode: str = SNAP_MODE_PARTIAL,
                 note: str = "") -> dict:
        """写入一条财务记录：同一日期只保留一条（再次记录则更新当天那条）。"""
        s = self.summary()
        sdate = snapshot_date or _today()
        detail = {
            "debts": [{"account": d["account_name"], "title": d["title"],
                       "amount": d["amount"], "kind": d["kind"],
                       "installment_count": d["installment_count"],
                       "installment_amount": d["installment_amount"]} for d in s["debts"]],
            "assets": [{"name": a["name"], "amount": a["amount"]} for a in s["assets"]],
        }
        detail_txt = json.dumps(detail, ensure_ascii=False)
        exist = self._fetch_one(
            "SELECT id FROM snapshots WHERE date=? ORDER BY rowid DESC LIMIT 1", (sdate,))
        if exist:
            snap_id = exist["id"]
            self._exec(
                "UPDATE snapshots SET deposit=?,total_debt=?,net_asset=?,detail=?,mode=?,"
                "note=?,created_at=? WHERE id=?",
                (s["total_assets"], s["total_debt"], s["net_asset"], detail_txt,
                 mode, note, _now(), snap_id))
        else:
            snap_id = _new_id()
            self._exec(
                "INSERT INTO snapshots(id,date,deposit,total_debt,net_asset,detail,mode,note,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (snap_id, sdate, s["total_assets"], s["total_debt"], s["net_asset"],
                 detail_txt, mode, note, _now()))
        snap = {"id": snap_id, "date": sdate, "deposit": s["total_assets"],
                "total_debt": s["total_debt"], "net_asset": s["net_asset"],
                "detail": detail_txt, "mode": mode, "note": note, "created_at": _now()}
        prev = self._fetch_one(
            "SELECT * FROM snapshots WHERE date<? ORDER BY date DESC, rowid DESC LIMIT 1",
            (sdate,))
        if prev:
            snap["prev"] = {
                "date": prev["date"], "net_asset": prev["net_asset"],
                "delta_net_asset": _safe_round(snap["net_asset"] - prev["net_asset"]),
                "delta_deposit": _safe_round(snap["deposit"] - prev["deposit"]),
                "delta_debt": _safe_round(snap["total_debt"] - prev["total_debt"]),
            }
        return snap

    def records(self, limit: int = 30) -> dict:
        """财务记录列表（新→旧）：每条含当天汇总与相对上一条的差值。

        delta.net_asset 即该区间净结余（收入 − 支出，借贷会同时抬高资产与负债，不影响净资产）；
        delta.assets / delta.debt 分别给出资产与负债的变化，便于解释「钱从哪来、去哪了」。
        """
        limit = max(1, min(int(limit or 30), 200))
        rows = self._fetch("SELECT * FROM snapshots ORDER BY date, rowid")
        seq: list[dict] = []
        for r in rows:
            if seq and seq[-1]["date"] == r["date"]:
                seq[-1] = r
            else:
                seq.append(r)
        items = []
        for i, r in enumerate(seq):
            try:
                detail = json.loads(r["detail"] or "{}")
            except Exception:
                detail = {}
            item = {
                "id": r["id"], "date": r["date"],
                "mode": r.get("mode") or SNAP_MODE_PARTIAL,
                "note": r.get("note") or "",
                "total_assets": r["deposit"], "total_debt": r["total_debt"],
                "net_asset": r["net_asset"], "detail": detail,
            }
            if i:
                p = seq[i - 1]
                item["delta"] = {
                    "since": p["date"],
                    "net_asset": _safe_round(r["net_asset"] - p["net_asset"]),
                    "assets": _safe_round(r["deposit"] - p["deposit"]),
                    "debt": _safe_round(r["total_debt"] - p["total_debt"]),
                }
            items.append(item)
        items.reverse()
        return {"items": items[:limit], "total": len(items)}

    def list_snapshots(self, limit: int = 30) -> list[dict]:
        return self._fetch("SELECT * FROM snapshots ORDER BY date DESC, rowid DESC LIMIT ?",
                           (max(1, int(limit)),))