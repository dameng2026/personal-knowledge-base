# -*- coding: utf-8 -*-
"""第八轮：复杂问题「证据简报 + 回答后自检」（纯规则驱动，不额外调用大模型）。

定位：检索完之后、生成之前给模型一份结构化证据视图（按来源分组、标出冲突与
关联补充、圈定回答要点）；生成之后再按可判定的硬规则检查回复是否有「数据无出处、
冲突未说明、多主题漏答、引用失实」等问题，作为既有统一修正轮的一条 hint 注入。

只使用本地已算好的检索结果与关联图，不增加模型调用，Token 成本固定。
"""
from __future__ import annotations

import re

from app.logging_util import get_logger

log = get_logger()

# 复杂度触发词：出现两个以上才进入深度简报（单个「如何」太常见，不算）
COMPLEX_MARKERS = (
    "对比", "比较", "区别", "差异", "为什么", "原因", "方案", "计划", "规划",
    "综合", "结合", "平衡", "权衡", "利弊", "优缺点", "长期", "趋势", "取舍",
    "同时", "并且", "以及", "还要", "除了", "分别", "各", "如何",
)
SPLIT_RE = re.compile(r"[，,；;。？?、\n]|(?:并且|同时|以及|另外|还要)")
NUM_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:克|g|G|毫升|ml|ML|千卡|大卡|kcal|毫克|mg|%|％|小时|分钟|"
    r"公斤|kg|元|万元|万|天|周|个月|岁)")
UNCERTAIN_WORDS = ("信息不足", "证据不足", "不确定", "无法确定", "没有相关记录",
                   "未提及", "未见", "待确认", "缺乏", "不清楚", "没有找到")
CONFLICT_WORDS = ("不同", "差异", "冲突", "矛盾", "口径", "版本", "取舍", "各有")
STOP = set("的了是在和与及或等也就都而及其这那你我他她它把被对从向于以为")


def _segments(message: str) -> list[str]:
    return [s.strip() for s in SPLIT_RE.split(message or "") if len(s.strip()) >= 3]


def needs_deep(message: str, knowledge_used: list[dict] | None = None) -> bool:
    """是否需要进入深度证据简报。

    判定：提问足够长（≥24 字）且命中 ≥2 个复杂度标记，或包含 ≥3 个并列子问题，
    或召回证据跨 ≥3 个来源且条目 ≥5（多来源综合本身就需要结构化简报）。
    """
    msg = (message or "").strip()
    hits = sum(1 for w in COMPLEX_MARKERS if w in msg)
    if len(msg) >= 24 and hits >= 2:
        return True
    if len(_segments(msg)) >= 3 and hits >= 1:
        return True
    srcs = {(k.get("source_name") or "") for k in (knowledge_used or [])}
    return len(knowledge_used or []) >= 5 and len(srcs) >= 3


def _conflict_pairs(items: list[dict]) -> list[dict]:
    """本次证据内部互相冲突的关系边（只保留双方都在证据里的）。"""
    ids = {k["id"] for k in items}
    try:
        from app import kb_graph
    except Exception:
        return []
    out, seen = [], set()
    for k in items:
        try:
            edges = kb_graph.conflicts_of(k["id"])
        except Exception:
            continue
        for e in edges:
            other = e["target_id"] if e["source_id"] == k["id"] else e["source_id"]
            if other not in ids:
                continue
            key = tuple(sorted((k["id"], other)))
            if key in seen:
                continue
            seen.add(key)
            out.append({"a": k, "b_other": other, **e})
    return out


def evidence_brief(knowledge_used: list[dict]) -> dict:
    """把检索结果整理成结构化证据视图（文本直接进系统提示词）。"""
    items = knowledge_used or []
    if not items:
        return {"text": "", "groups": 0, "conflicts": 0, "related": 0, "tokens_hint": 0}

    groups: dict[str, list[dict]] = {}
    for k in items:
        groups.setdefault(k.get("source_name") or k.get("category") or "其他", []).append(k)

    lines = []
    for name, ks in groups.items():
        lines.append(f"【来源：{name}｜{len(ks)} 条】")
        for k in ks[:4]:
            tag = "（关联补充，间接参考）" if k.get("related") else ""
            rel = k.get("relevance", k.get("similarity"))
            lines.append(f"- {k['title']}{tag}｜相关度{rel}")
    conflicts = _conflict_pairs(items)
    conflict_lines = [
        f"- 「{c['a']['title']}」与库内另一条同主题记录不一致"
        f"（{c.get('reason') or '内容不同'}），需说明差异，不要强行合并。" for c in conflicts[:3]]
    head = (f"【证据概况】共 {len(items)} 条、{len(groups)} 个来源；"
            f"直接证据 {sum(1 for k in items if not k.get('related'))} 条、"
            f"关联补充 {sum(1 for k in items if k.get('related'))} 条。")
    guide = (
        "分析要求（按问题复杂度执行，不要机械套模板）：\n"
        "1) 先判断这些证据能支持哪些结论，再组织回答；证据之间的相同点与不同点都要说明。\n"
        "2) 直接证据可以下结论；关联补充只能作为背景或延伸，不得当作直接依据。\n"
        "3) 证据互相矛盾时，把双方口径都摆出来，说明差异来源，不替用户判定谁对。\n"
        "4) 证据不足以回答的部分，明确写出缺少什么，不用常识补成事实。\n"
        "5) 引用具体数字时，数字必须来自证据或用户本轮输入。")
    if conflict_lines:
        guide += "\n6) 本次证据中存在以下冲突，必须在回答中点明：\n" + "\n".join(conflict_lines)
    text = head + "\n" + "\n".join(lines) + "\n\n" + guide
    return {"text": text, "groups": len(groups), "conflicts": len(conflict_lines),
            "related": sum(1 for k in items if k.get("related")),
            "tokens_hint": int(len(text) / 1.5)}


def _nums(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0)) for m in NUM_RE.finditer(text or "")}


def self_check(answer: str, knowledge_used: list[dict], message: str = "",
               deep: bool = False, evidence: str = "") -> list[str]:
    """回答后自检：返回需要统一修正轮处理的 hint 列表（只做可判定的硬检查）。"""
    hints: list[str] = []
    ans = answer or ""
    ev_text = "\n".join((k.get("content") or "") for k in (knowledge_used or []))
    ev_nums = _nums(ev_text) | _nums(message) | _nums(evidence)
    bad = [n for n in _nums(ans) if n not in ev_nums]
    if bad:
        hints.append(
            f"【数据无出处】回复中的 {'、'.join(bad[:3])} 未出现在知识或用户输入中，"
            "请删除或改为区间/定性表述；确实需要的，说明这是通用参考值并提示核实。")
    if deep and knowledge_used:
        if _conflict_pairs(knowledge_used) and not any(w in ans for w in CONFLICT_WORDS):
            hints.append(
                "【冲突未说明】本次证据中存在同主题不一致的记录，但回复没有提到差异。"
                "请补充说明两者口径不同、各自适用条件，不判定谁对。")
        segs = _segments(message)
        if len(segs) >= 3:
            titles = [k.get("title") or "" for k in knowledge_used[:6]]
            words = [set(t) - STOP for t in titles]
            covered = sum(1 for w in words if w and any(ch in ans for ch in list(w)[:12]))
            if covered < max(1, len(words) // 3):
                hints.append(
                    "【多主题】用户的问题包含多个并列诉求，回复只覆盖了其中一部分。"
                    "请逐项回答每个诉求，某项没有依据时说明缺什么。")
    if not knowledge_used and deep and not any(w in ans for w in UNCERTAIN_WORDS):
        if re.search(r"根据(知识库|资料|笔记|记录)", ans):
            hints.append(
                "【引用失实】本次没有检索到可引用的知识条目，回复却声称依据知识库/资料，"
                "请改为如实说明「知识库中没有相关记录」。")
    return hints[:3]
