# -*- coding: utf-8 -*-
"""异常操作告警（第七轮）。

只做**记录与提示**：不封号、不阻断业务、不自动回滚。告警依据全部来自真实审计记录
与真实数据状态（哈希链校验、批量删除操作状态、知识条数变化），不凭空推测。

8 条规则（对应第七轮需求）：
  1. bulk_delete_large     同一账号 5 分钟内批量删除合计 > 100 条
  2. knowledge_delete_burst 10 分钟内知识删除/批量删除操作 ≥ 30 次
  3. finance_mutation_burst 10 分钟内财务写操作 ≥ 20 次
  4. memory_revoke_burst    10 分钟内记忆撤销/删除 ≥ 10 次
  5. audit_chain_broken     审计哈希链断裂（缺失/篡改/乱序）
  6. audit_write_failed     审计写入失败
  7. bulk_operation_stuck   批量删除操作长时间停留在 running（异常中断）
  8. data_volume_drop       知识条数较上次维护记录异常减少
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import config
from app import audit


def _parse_at(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19])
    except Exception:
        return None


def _window(records: list[dict], minutes: int) -> list[list[dict]]:
    """按操作者分组后切分为滑动时间窗（同操作者窗口内连续记录）。"""
    out = []
    by_actor: dict[str, list[dict]] = {}
    for r in records:
        dt = _parse_at(r.get("at") or "")
        if not dt:
            continue
        by_actor.setdefault(r.get("actor") or "anonymous", []).append((dt, r))
    for actor, items in by_actor.items():
        items.sort(key=lambda x: x[0])
        i = 0
        for j in range(len(items)):
            while items[j][0] - items[i][0] > timedelta(minutes=minutes):
                i += 1
            out.append([x[1] for x in items[i:j + 1]])
    return out


def _alert(kind: str, level: str, title: str, actor: str, count: int,
           op_ids: list[str], detail: str = "") -> dict:
    return {"kind": kind, "level": level, "title": title, "actor": actor,
            "count": count, "op_ids": [x for x in op_ids if x][:20],
            "detail": detail, "at": audit.now()}


def _load_records(days: int = 1) -> list[dict]:
    recs = []
    for i in range(max(1, days)):
        day = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        recs.extend((audit.query(date=day, limit=5000) or {}).get("items") or [])
    return [r for r in recs if "__broken__" not in r]


def _last_index_count() -> int | None:
    """上一次维护报告里的知识索引条目数（用于数据量骤降检测）。"""
    p = config.MAINTENANCE_DIR / "latest.json"
    try:
        if p.exists():
            rep = json.loads(p.read_text(encoding="utf-8"))
            for c in rep.get("checks") or []:
                if c.get("name") == "knowledge_index":
                    return int(c.get("index_entries") or 0)
    except Exception:
        pass
    return None


def detect(days: int = 1, kb_count: int | None = None) -> dict:
    """执行全部规则，返回告警列表（按等级排序）。只读。"""
    records = _load_records(days)
    alerts: list[dict] = []

    # 1. 大批量删除（5 分钟 > 100 条）
    big = [r for r in records if r.get("action") == "knowledge.bulk_delete"
           and r.get("result") in ("ok", "partial")]
    for win in _window(big, 5):
        total = sum(int(r.get("target_count") or 0) for r in win)
        if total > 100:
            alerts.append(_alert("bulk_delete_large", "high", "5 分钟内批量删除超过 100 条知识",
                                 win[-1].get("actor") or "", total,
                                 [r.get("op_id") for r in win],
                                 f"{len(win)} 次操作合计 {total} 条"))

    # 2. 知识删除过于频繁（10 分钟 ≥ 30 次）
    dels = [r for r in records if r.get("action") in ("knowledge.delete", "knowledge.bulk_delete")
            and r.get("result") in ("ok", "partial")]
    for win in _window(dels, 10):
        if len(win) >= 30:
            alerts.append(_alert("knowledge_delete_burst", "high", "10 分钟内知识删除操作 ≥ 30 次",
                                 win[-1].get("actor") or "", len(win),
                                 [r.get("op_id") for r in win]))

    # 3. 财务数据被反复修改（10 分钟 ≥ 20 次）
    fin = [r for r in records if str(r.get("action") or "").startswith("finance.")]
    for win in _window(fin, 10):
        if len(win) >= 20:
            alerts.append(_alert("finance_mutation_burst", "medium", "10 分钟内财务写操作 ≥ 20 次",
                                 win[-1].get("actor") or "", len(win),
                                 [r.get("op_id") for r in win]))

    # 4. 记忆被大量撤销（10 分钟 ≥ 10 次）
    mem = [r for r in records if r.get("action") in ("memory.delete", "memory.revoke", "memory.purge")]
    for win in _window(mem, 10):
        if len(win) >= 10:
            alerts.append(_alert("memory_revoke_burst", "medium", "10 分钟内撤销/删除记忆 ≥ 10 条",
                                 win[-1].get("actor") or "", len(win),
                                 [r.get("op_id") for r in win]))

    # 5. 审计哈希链断裂
    for i in range(max(1, days)):
        day = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        v = audit.verify(day)
        if not v.get("ok"):
            alerts.append(_alert("audit_chain_broken", "critical", f"审计哈希链断裂（{day}）",
                                 "system", len(v.get("broken") or []), ["audit"],
                                 json.dumps(v.get("broken") or [], ensure_ascii=False)[:300]))

    # 6. 审计写入失败
    fails = audit.recent_write_failures(hours=24)
    if fails:
        alerts.append(_alert("audit_write_failed", "critical", "审计日志写入失败",
                             "system", len(fails), [f.get("action") for f in fails],
                             json.dumps(fails[-3:], ensure_ascii=False)[:300]))

    # 7. 批量删除操作异常中断（running 超过 10 分钟）
    try:
        from app import bulk_delete
        ops = (bulk_delete._load_ops().get("items") or {})
        for op in ops.values():
            if op.get("status") != "running":
                continue
            started = _parse_at(op.get("confirmed_at") or op.get("created_at") or "")
            if started and datetime.now() - started > timedelta(minutes=10):
                alerts.append(_alert("bulk_operation_stuck", "high", "批量删除操作长时间未完成",
                                     op.get("actor") or "", len(op.get("ids") or []),
                                     [op.get("op_id")], f"开始于 {started.isoformat()}，仍为 running"))
    except Exception:
        pass

    # 8. 知识条数异常下降
    prev = _last_index_count()
    if kb_count is not None and prev and prev - kb_count >= 10 and kb_count < prev * 0.95:
        alerts.append(_alert("data_volume_drop", "high", "知识条目数较上次维护明显减少",
                             "system", prev - kb_count, ["knowledge"],
                             f"上次 {prev} 条 → 现在 {kb_count} 条"))

    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    alerts.sort(key=lambda x: order.get(x["level"], 9))
    return {"generated_at": audit.now(), "records_scanned": len(records),
            "counts": {lv: sum(1 for a in alerts if a["level"] == lv)
                       for lv in ("critical", "high", "medium")},
            "alerts": alerts}
