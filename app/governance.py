# -*- coding: utf-8 -*-
"""知识治理：只读建议 + 人工审核后的元数据治理（第六轮）。

分工：
  * 规则只产出「建议」：分类 / 知识类型 / 重要程度 + 理由 + 置信度 + 是否需人工确认；
  * 任何写操作都必须由管理者在前端逐条或批量确认（plan → apply 两步，服务端令牌），
    且**只改元数据**（category / type / importance），绝不改知识正文；
  * 每次执行都落治理记录（含改前值），支持按次回滚；
  * 审计写入 app/audit.py，与数据变更一一对应。

三维度约定（互不替代）：
  category     知识主题（膳食营养 / 行业研究 / 生活 / 职业 ...）
  source_type  来源类型（book / self / other）
  type         知识形态（数据标准 / 方法 / 原理原则 / 风险提示 / 案例 / 知识点）
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import config
from app import audit
from app.atomic_io import atomic_write_json
from app.logging_util import get_logger

log = get_logger()
_LOCK = threading.RLock()

SOURCE_CATEGORY = {
    "中国居民膳食指南2022": "膳食营养",
    "如何快速了解一个行业": "行业研究",
}
PERSONAL_CATEGORIES = {"生活", "职业", "投资", "管理", "开发Bug", "口播剪辑", "学习清单", "其他"}

TYPE_RULES = (
    ("数据标准", ("附录", "附表", "标准", "限量", "参考摄入量", "推荐量", "界值", "指标", "含量")),
    ("方法", ("方法", "技巧", "步骤", "流程", "框架", "拆解", "如何", "怎么", "路径", "模型", "工具", "策略")),
    ("原理原则", ("原则", "规律", "机制", "原理", "本质", "逻辑", "为什么")),
    ("风险提示", ("禁忌", "风险", "误区", "注意", "警惕", "避免", "危害")),
    ("案例", ("案例", "示例", "实例", "实践")),
)
IMPORTANCE_BY_TYPE = {"数据标准": 0.85, "风险提示": 0.8, "方法": 0.65,
                      "原理原则": 0.6, "案例": 0.5, "知识点": 0.5}

FIN_WORDS = ("财务", "存款", "负债", "收入", "支出", "流水", "工资", "报销", "账单", "还款", "资产")
SCH_WORDS = ("日程", "作息", "时间表", "打卡", "排期", "会议安排")
MAX_APPLY = 500
# 分批治理：高置信度 → 来源推断 → 低置信度（每批都必须人工确认，禁止自动全量执行）
BATCH_DEFS = (
    ("b1_high", "第一批·高置信度（≥0.8）", 0.8, 1.01),
    ("b2_medium", "第二批·来源推断（0.55~0.8）", 0.55, 0.8),
    ("b3_low", "第三批·低置信度（<0.55）", 0.0, 0.55),
)


def _norm(text: str) -> str:
    return "".join((text or "").split())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _token(*parts) -> str:
    """【第七轮已废弃】旧治理令牌：仅对可见参数做 SHA-256，可被自行计算，不再使用。"""
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def suggest(entry: dict) -> dict:
    """单条建议：纯规则、可解释、可复核（不读取正文，只看标题与来源）。"""
    title = entry.get("title") or ""
    category = entry.get("category") or ""
    stype = entry.get("source_type") or ""
    sname = entry.get("source_name") or ""
    reasons = []

    if sname in SOURCE_CATEGORY:
        new_cat, cat_conf = SOURCE_CATEGORY[sname], 0.9
        if category != new_cat:
            reasons.append(f"来源为《{sname}》，主题应为「{new_cat}」而非「{category or '未设置'}」")
    elif stype == "self":
        new_cat = category if category in PERSONAL_CATEGORIES else "个人档案"
        cat_conf = 0.8 if category in PERSONAL_CATEGORIES else 0.6
        if new_cat != category:
            reasons.append(f"个人档案条目缺少有效主题分类，建议归入「{new_cat}」")
    elif stype == "other":
        new_cat, cat_conf = "未整理", 0.4
        reasons.append("来源为未整理内容，建议先归入「未整理」等待人工归类")
    else:
        new_cat = category or "未整理"
        cat_conf = 0.5
        if not category:
            reasons.append("缺少分类")

    new_type, type_conf = "知识点", 0.55
    for tname, words in TYPE_RULES:
        hit = [w for w in words if w in title]
        if hit:
            new_type, type_conf = tname, 0.8
            reasons.append(f"标题含「{hit[0]}」，知识类型判为「{tname}」")
            break

    if stype == "self":
        imp = 0.8
    elif stype == "other":
        imp = 0.3
    else:
        imp = IMPORTANCE_BY_TYPE.get(new_type, 0.5)
        if new_type == "数据标准" and any(w in title for w in ("限量", "安全", "禁忌", "参考摄入量")):
            imp = 0.9
    if abs(imp - float(entry.get("importance") or 0)) >= 0.2:
        reasons.append(f"重要度按「{new_type}」建议 {imp}（原 {entry.get('importance')}）")

    return {
        "id": entry.get("id"),
        "title": title,
        "category": category,
        "source_type": stype,
        "source_name": sname,
        "type": entry.get("type") or "",
        "importance": entry.get("importance"),
        "suggest_category": new_cat,
        "suggest_type": new_type,
        "suggest_importance": imp,
        "reason": "；".join(reasons) or "元数据已基本合理，无需变更",
        "confidence": round(min(cat_conf, type_conf), 2),
        "need_confirm": (bool(reasons) and stype != "self") or new_type == "知识点",
    }


def build_report(kb) -> dict:
    """全库治理视图 + 逐条建议（只读）。"""
    entries = kb.all_entries()
    items = [suggest(e) for e in entries]

    fields = ["category", "source_type", "source_name", "type", "importance", "tags",
              "created_at", "updated_at", "domain"]
    missing = {f: sum(1 for e in entries if e.get(f) in (None, "", [], {})) for f in fields}

    dup_groups = defaultdict(list)
    fin_hits, sch_hits = [], []
    for e in entries:
        item = kb.get(e["id"]) or {}
        body = _norm(item.get("content") or "")
        if body:
            dup_groups[body].append({"id": e["id"], "title": e.get("title")})
        title = e.get("title") or ""
        blob = title + " " + (item.get("content") or "")[:300]
        fw = {w for w in FIN_WORDS if w in blob}
        if fw and (any(w in title for w in FIN_WORDS) or len(fw) >= 2):
            fin_hits.append({"id": e["id"], "title": title, "hits": sorted(fw)})
        sw = {w for w in SCH_WORDS if w in blob}
        if sw and (any(w in title for w in SCH_WORDS) or len(sw) >= 2):
            sch_hits.append({"id": e["id"], "title": title, "hits": sorted(sw)})

    duplicates = [g for g in dup_groups.values() if len(g) > 1]
    title_map = defaultdict(list)
    for e in entries:
        title_map[_norm(e.get("title") or "")].append({"id": e["id"], "title": e.get("title")})
    conflicts = [v for v in title_map.values() if len(v) > 1]

    cutoff = datetime.now() - timedelta(days=540)
    stale = []
    for e in entries:
        try:
            dt = datetime.fromisoformat(str(e.get("updated_at") or "")[:19])
        except Exception:
            continue
        if dt < cutoff:
            stale.append({"id": e["id"], "title": e.get("title"), "updated_at": e.get("updated_at")})

    return {
        "generated_at": _now(),
        "mode": "read_only",
        "rules_version": "r6-1",
        "summary": {
            "total": len(entries),
            "need_confirm": sum(1 for s in items if s["need_confirm"]),
            "category_changes": sum(1 for s in items if s["suggest_category"] != s["category"]),
            "type_missing": missing["type"],
            "by_suggest_category": dict(Counter(s["suggest_category"] for s in items).most_common()),
            "by_suggest_type": dict(Counter(s["suggest_type"] for s in items).most_common()),
            "missing_metadata": missing,
            "duplicate_groups": len(duplicates),
            "same_title_conflicts": len(conflicts),
            "finance_candidates": len(fin_hits),
            "schedule_candidates": len(sch_hits),
            "stale_candidates": len(stale),
        },
        "items": items,
        "need_confirm": {
            "duplicate_content": duplicates[:20],
            "same_title_conflicts": conflicts[:20],
            "finance_entries": fin_hits[:30],
            "schedule_entries": sch_hits[:30],
            "stale_candidates": stale[:30],
        },
    }


def _load(path, default: dict) -> dict:
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception as e:
        log.warning("治理记录读取失败 %s: %s", path, e)
    return dict(default)


class GovernanceService:
    def __init__(self, kb):
        self.kb = kb

    # ---------- 只读 ----------
    def report(self, refresh: bool = False) -> dict:
        if not refresh and config.GOVERNANCE_REPORT_FILE.exists():
            try:
                cached = json.loads(config.GOVERNANCE_REPORT_FILE.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("items"):
                    cached["cached"] = True
                    return cached
            except Exception:
                pass
        rep = build_report(self.kb)
        atomic_write_json(config.GOVERNANCE_REPORT_FILE, rep)
        return rep

    def decision_map(self) -> dict:
        return (_load(config.GOVERNANCE_DECISIONS_FILE, {"version": 1, "decisions": {}, "plans": {}})
                .get("decisions") or {})

    def history(self, limit: int = 50) -> list[dict]:
        data = _load(config.GOVERNANCE_APPLIES_FILE, {"version": 1, "items": []})
        items = data.get("items") or []
        items = sorted(items, key=lambda x: x.get("at") or "", reverse=True)
        return items[:max(1, min(limit, 200))]

    def batches(self) -> dict:
        """分批治理准备（纯只读）：三档置信度 + 财务/日程/同标题冲突单独列示。"""
        rep = self.report()
        items = rep.get("items") or []
        nc = rep.get("need_confirm") or {}
        special_defs = (("finance_entries", "财务候选"), ("schedule_entries", "日程候选"),
                        ("same_title_conflicts", "同标题冲突"), ("duplicate_content", "正文重复"))
        special, excluded = {}, set()
        for key, label in special_defs:
            ids = []
            for x in (nc.get(key) or []):
                # 同标题冲突/正文重复是「分组列表」，财务/日程是「条目列表」
                group = x if isinstance(x, list) else [x]
                ids.extend(g.get("id") for g in group
                           if isinstance(g, dict) and g.get("id"))
            special[label] = list(dict.fromkeys(ids))
            excluded.update(ids)
        decisions = self.decision_map()
        out = []
        for bid, label, lo, hi in BATCH_DEFS:
            sel, skipped_decided = [], 0
            for it in items:
                conf = float(it.get("confidence") or 0)
                if not (lo <= conf < hi) or it.get("id") in excluded:
                    continue
                act = (decisions.get(it.get("id")) or {}).get("action")
                if act in ("ignore", "defer"):
                    skipped_decided += 1
                    continue
                sel.append(it)
            out.append({"batch_id": bid, "label": label,
                        "confidence_range": [lo, round(min(hi, 1.0), 2)],
                        "count": len(sel), "already_decided": skipped_decided,
                        "sample": sel[:20]})
        return {"mode": "read_only", "generated_at": rep.get("generated_at"),
                "total_items": len(items), "batches": out,
                "special": special,
                "excluded_from_batches": len(excluded),
                "note": "分批仅为准备，任何执行都必须逐次 plan + 用户确认，禁止一键全量应用"}

    # ---------- 第一步：生成执行计划（只读，不改数据） ----------
    def plan(self, ids: list[str], actor: str) -> dict:
        uniq = list(dict.fromkeys([str(x).strip() for x in (ids or []) if str(x).strip()]))
        if not uniq:
            return {"ok": False, "error": "ids 不能为空"}
        if len(uniq) > MAX_APPLY:
            return {"ok": False, "error": f"单次最多确认 {MAX_APPLY} 条"}
        changes, missing, unchanged = [], [], []
        for kid in uniq:
            item = self.kb.get(kid)
            if not item:
                missing.append(kid)
                continue
            s = suggest(item)
            before = {"category": item.get("category") or "",
                      "type": item.get("type") or "",
                      "importance": item.get("importance")}
            after = {"category": s["suggest_category"],
                     "type": s["suggest_type"],
                     "importance": s["suggest_importance"]}
            if before == after:
                unchanged.append(kid)
                continue
            changes.append({"id": kid, "title": s["title"], "before": before, "after": after,
                            "reason": s["reason"], "confidence": s["confidence"]})
        if not changes:
            return {"ok": True, "count": 0, "items": [], "missing": missing,
                    "unchanged": unchanged, "token": "", "op_id": "",
                    "message": "所选条目无需变更"}
        op_id = f"gov-{datetime.now().strftime('%Y%m%d%H%M%S')}-{hashlib.md5(str(uniq).encode()).hexdigest()[:6]}"
        # 第七轮：令牌改为服务器密钥 HMAC（旧实现只对可见参数做 SHA-256，可被自行伪造）
        from app import bulk_delete as _bd
        expires_ts = int(datetime.now().timestamp() + config.DELETE_TOKEN_TTL)
        ids = [c["id"] for c in changes]
        token = _bd._sign("gov", op_id, actor, "", ids, expires_ts)
        data = _load(config.GOVERNANCE_DECISIONS_FILE, {"version": 1, "decisions": {}, "plans": {}})
        plans = data.setdefault("plans", {})
        plans[op_id] = {"op_id": op_id, "actor": actor, "created_at": _now(),
                        "token_version": _bd._TOKEN_VERSION, "token_digest": _bd._token_digest(token),
                        "ids": ids, "expires_ts": expires_ts}
        if len(plans) > 200:
            ordered = sorted(plans.items(), key=lambda kv: kv[1].get("created_at") or "")
            data["plans"] = dict(ordered[-200:])
        atomic_write_json(config.GOVERNANCE_DECISIONS_FILE, data)
        audit.record("governance.plan", actor=actor, target_type="knowledge",
                     target_ids=[c["id"] for c in changes], op_id=op_id,
                     extra={"count": len(changes), "unchanged": len(unchanged),
                            "missing": missing}, confirm={"required": True})
        return {"ok": True, "op_id": op_id, "token": token, "expires_in": config.DELETE_TOKEN_TTL,
                "count": len(changes), "items": changes, "missing": missing,
                "unchanged": unchanged}

    # ---------- 第二步：确认执行（只改元数据，带审计与回滚记录） ----------
    def apply(self, op_id: str, token: str, actor: str, confirmed: bool) -> dict:
        if not confirmed:
            return {"ok": False, "code": 400, "error": "缺少确认标记"}
        with _LOCK:
            data = _load(config.GOVERNANCE_DECISIONS_FILE, {"version": 1, "decisions": {}, "plans": {}})
            plan = (data.get("plans") or {}).get(op_id)
            if not plan:
                return {"ok": False, "code": 404, "error": "治理计划不存在或已过期，请重新预览"}
            if plan.get("actor") != actor:
                audit.record("governance.apply", actor=actor, target_type="knowledge",
                             target_ids=plan.get("ids"), op_id=op_id, result="denied",
                             error="操作者与计划发起者不一致")
                return {"ok": False, "code": 403, "error": "该计划由其他账号发起，不能执行"}
            if plan.get("applied_at"):
                return {"ok": True, "idempotent": True, "apply_id": plan.get("apply_id")}
            if float(plan.get("expires_ts") or 0) < datetime.now().timestamp():
                return {"ok": False, "code": 410, "error": "计划已过期，请重新预览"}
            from app import bulk_delete as _bd
            ok_tok, why = _bd.verify_token("gov", {**plan, "data_version": {"fingerprint": ""}}, token)
            if not ok_tok:
                audit.record("governance.apply", actor=actor, target_type="knowledge",
                             target_ids=plan.get("ids"), op_id=op_id, result="denied", error=why)
                return {"ok": False, "code": 403, "error": f"治理令牌无效：{why}，请重新预览"}
            changes, failed = [], []
            for kid in plan.get("ids") or []:
                item = self.kb.get(kid)
                if not item:
                    failed.append({"id": kid, "reason": "条目不存在"})
                    continue
                s = suggest(item)
                before = {"category": item.get("category") or "",
                          "type": item.get("type") or "",
                          "importance": item.get("importance")}
                try:
                    updated = self.kb.update(kid, category=s["suggest_category"],
                                             type=s["suggest_type"],
                                             importance=float(s["suggest_importance"]))
                except Exception as e:
                    failed.append({"id": kid, "reason": str(e)[:200]})
                    continue
                if not updated:
                    failed.append({"id": kid, "reason": "更新失败"})
                    continue
                changes.append({"id": kid, "title": s["title"], "before": before,
                                "after": {"category": updated.get("category"),
                                          "type": updated.get("type") or "",
                                          "importance": updated.get("importance")}})
            apply_id = f"app-{datetime.now().strftime('%Y%m%d%H%M%S')}-{hashlib.md5(op_id.encode()).hexdigest()[:6]}"
            store = _load(config.GOVERNANCE_APPLIES_FILE, {"version": 1, "items": []})
            store.setdefault("items", []).append({
                "apply_id": apply_id, "op_id": op_id, "at": _now(), "actor": actor,
                "status": "applied", "changes": changes, "failed": failed,
            })
            store["items"] = store["items"][-500:]
            atomic_write_json(config.GOVERNANCE_APPLIES_FILE, store)
            plan["applied_at"] = _now()
            plan["apply_id"] = apply_id
            data["plans"][op_id] = plan
            atomic_write_json(config.GOVERNANCE_DECISIONS_FILE, data)
        audit.record("governance.apply", actor=actor, target_type="knowledge",
                     target_ids=[c["id"] for c in changes], op_id=apply_id,
                     before={"count": len(changes)},
                     after={"applied": len(changes), "failed": len(failed)},
                     confirm={"confirmed_by": actor, "plan_op_id": op_id},
                     result="ok" if not failed else "partial",
                     error="" if not failed else f"{len(failed)} 条失败",
                     extra={"failed": failed})
        return {"ok": True, "apply_id": apply_id, "applied": len(changes),
                "changes": changes, "failed": failed, "rollback_api": "/api/knowledge/governance/rollback"}

    # ---------- 拒绝 / 暂缓 ----------
    def decide(self, ids: list[str], action: str, actor: str, note: str = "") -> dict:
        if action not in ("ignore", "defer"):
            return {"ok": False, "error": "action 只能是 ignore 或 defer"}
        uniq = [str(x).strip() for x in (ids or []) if str(x).strip()]
        if not uniq:
            return {"ok": False, "error": "ids 不能为空"}
        data = _load(config.GOVERNANCE_DECISIONS_FILE, {"version": 1, "decisions": {}, "plans": {}})
        decisions = data.setdefault("decisions", {})
        for kid in uniq:
            decisions[kid] = {"status": action, "at": _now(), "by": actor, "note": note[:200]}
        atomic_write_json(config.GOVERNANCE_DECISIONS_FILE, data)
        audit.record(f"governance.{action}", actor=actor, target_type="knowledge",
                     target_ids=uniq, extra={"note": note[:200]})
        return {"ok": True, "count": len(uniq), "status": action}

    # ---------- 回滚某次治理（只回滚元数据，且不覆盖执行后又被改过的条目） ----------
    def rollback(self, apply_id: str, actor: str, confirmed: bool) -> dict:
        if not confirmed:
            return {"ok": False, "code": 400, "error": "缺少确认标记"}
        store = _load(config.GOVERNANCE_APPLIES_FILE, {"version": 1, "items": []})
        target = next((x for x in (store.get("items") or []) if x.get("apply_id") == apply_id), None)
        if not target:
            return {"ok": False, "code": 404, "error": "治理记录不存在"}
        if target.get("status") == "rolled_back":
            return {"ok": True, "idempotent": True, "rolled_back": target.get("rolled_back", 0)}
        reverted, skipped = [], []
        for ch in target.get("changes") or []:
            item = self.kb.get(ch["id"])
            if not item:
                skipped.append({"id": ch["id"], "reason": "条目已不存在"})
                continue
            cur = {"category": item.get("category") or "", "type": item.get("type") or "",
                   "importance": item.get("importance")}
            if cur != ch.get("after"):
                skipped.append({"id": ch["id"], "reason": "执行后该条目已被修改，不覆盖"})
                continue
            try:
                self.kb.update(ch["id"], category=ch["before"]["category"] or None,
                               type=ch["before"]["type"],
                               importance=ch["before"].get("importance"))
                reverted.append(ch["id"])
            except Exception as e:
                skipped.append({"id": ch["id"], "reason": str(e)[:200]})
        target["status"] = "rolled_back"
        target["rolled_back"] = len(reverted)
        target["rolled_back_at"] = _now()
        atomic_write_json(config.GOVERNANCE_APPLIES_FILE, store)
        audit.record("governance.rollback", actor=actor, target_type="knowledge",
                     target_ids=reverted, op_id=f"rollback-{apply_id}",
                     before={"apply_id": apply_id}, after={"reverted": len(reverted), "skipped": skipped},
                     confirm={"confirmed_by": actor})
        return {"ok": True, "reverted": len(reverted), "reverted_ids": reverted, "skipped": skipped}
