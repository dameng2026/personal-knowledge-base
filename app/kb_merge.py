# -*- coding: utf-8 -*-
"""知识合并安全判定（第二轮第 3 节）。

背景：旧逻辑「向量相似度 ≥ 0.5 即合并」会把无关知识并进同一条目，造成原条目
被污染、新知识也检索不到。本模块把合并前的判断拆成明确的几类：

- duplicate  完全重复（归一化后相同 / 新内容被旧内容完整包含）→ 跳过，不写入；
- conflict   同一实体但关键数值/事实不同（价格、金额、日期等）→ 不合并，
             单独建条目，并提示用户需要确认哪个版本有效；
- merge      同知识域 + 相似度达标 + （有实体重合 或 相似度显著高于阈值）→ 追加合并，
             合并前的旧内容由 KnowledgeBase.update 自动留档为 .v<时间戳>.md；
- suggest    相似但证据不足（跨域、无实体重合、相似度只落在中间带）→ 不合并，
             新建条目并标记「合并建议」，交用户决定；
- separate   无关 → 新建条目。

阈值不靠拍脑袋：tests/kb_merge_eval.py 用真实知识库构造正负样本对，
对各候选阈值统计精确率/召回率，结论写在该脚本输出里（配置文件 MERGE_SIM）。
"""
from __future__ import annotations

import json
import re

import config

# 决策常量
DUPLICATE = "duplicate"
CONFLICT = "conflict"
MERGE = "merge"
SUGGEST = "suggest"
SEPARATE = "separate"

# 数值类字段：同字段不同值视为「事实冲突」，不得自动合并（避免把新旧价格混为一条）
_NUM_FIELDS = {
    "价格": r"(?:零售价|售价|原价|价格|单价)",
    "金额": r"(?:金额|总额|合计|花费|支出|收入|还款额)",
    "数量": r"(?:数量|库存|件数|规格数量)",
    "日期": r"(?:到期日|还款日|截止日|有效期至)",
    "利率": r"(?:利率|费率|年化)",
}

_ENTITY_SPLIT = re.compile(r"[，。；、,.;:：（）()\[\]【】\s\-—/|｜]+")


def _norm(text: str) -> str:
    """归一化：去 Markdown 符号、空白与标点，用于完全重复判定。"""
    t = (text or "").lower()
    t = re.sub(r"[#>*`\-]+", "", t)
    return re.sub(r"[\s，。；、！？：,.!?;:（）()\[\]【】\"'“”‘’]+", "", t)


def is_duplicate(new_content: str, old_content: str) -> bool:
    a, b = _norm(new_content), _norm(old_content)
    if not a:
        return True
    return a == b or a in b


def entity_terms(entry: dict) -> list[str]:
    """条目可用于实体比对的关键词：标题片段（长度 ≥ 2）。"""
    title = (entry.get("title") or "").strip()
    terms = [t.strip() for t in _ENTITY_SPLIT.split(title) if len(t.strip()) >= 2]
    return terms[:6]


def entity_overlap(new_content: str, entry: dict) -> bool:
    return any(t in (new_content or "") for t in entity_terms(entry))


def _numbers(text: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for field, pattern in _NUM_FIELDS.items():
        vals = set()
        for m in re.finditer(pattern + r"[^0-9\n]{0,6}([0-9]+(?:\.[0-9]+)?)", text or ""):
            vals.add(m.group(1))
        if vals:
            found[field] = vals
    return found


def numbers_conflict(new_content: str, old_content: str) -> list[str]:
    """同字段数值完全不同（无交集）→ 返回冲突字段名。"""
    a, b = _numbers(new_content), _numbers(old_content)
    out = []
    for field in a:
        if field in b and not (a[field] & b[field]):
            out.append(field)
    return out


def decide(new_content: str, entry: dict, old_content: str, sim: float,
           same_domain: bool, threshold: float | None = None) -> dict:
    """合并判定。返回 {decision, reason, need_confirm}。

    entry 为索引记录（含 title/category），old_content 为目标条目正文。
    threshold 仅供离线评估脚本扫描候选阈值，线上取 config.MERGE_SIM。
    """
    if is_duplicate(new_content, old_content):
        return {"decision": DUPLICATE, "reason": "与既有条目内容完全重复，已跳过", "need_confirm": False}

    conflict = numbers_conflict(new_content, old_content)
    if conflict and entity_overlap(new_content, entry):
        return {"decision": CONFLICT,
                "reason": f"与既有条目《{entry.get('title')}》的{'、'.join(conflict)}存在冲突，未合并",
                "need_confirm": True}

    threshold = float(threshold if threshold is not None else getattr(config, "MERGE_SIM", 0.62))
    strong = threshold + float(getattr(config, "MERGE_SIM_STRONG_MARGIN", 0.12))
    same_topic = same_domain or entity_overlap(new_content, entry)
    if same_topic and sim is not None and sim >= threshold:
        # 只有「完全重复」才允许自动处理；其余（含高相似度、实体重合）一律生成待确认建议，
        # 由用户确认后才会合并，阈值只决定「是否值得提议」。
        basis = "同域且实体重合" if entity_overlap(new_content, entry) else f"相似度 {sim:.2f} 显著高于阈值"
        return {"decision": SUGGEST,
                "reason": f"{basis}（相似度 {sim:.2f}），已生成待确认合并建议",
                "need_confirm": True}

    band = threshold - 0.12
    if sim is not None and sim >= band and same_topic:
        return {"decision": SUGGEST, "reason": f"相似度 {sim:.2f} 处于中间带，未自动合并", "need_confirm": True}
    return {"decision": SEPARATE, "reason": "不同知识域或相似度不足，独立成条目", "need_confirm": False}


# ---------------- 离线/在线评估（正负样本） ----------------

def _cosine(a, b) -> float:
    import numpy as np
    va, vb = np.array(a), np.array(b)
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if not na or not nb:
        return 0.0
    return float(va.dot(vb) / (na * nb))


def evaluate(kb, sample: int = 120) -> dict:
    """用真实知识库构造正负样本，扫描候选阈值，返回各阈值指标与推荐值。

    正样本 = 同一条目的「标题 + 前 1/3 正文」（模拟用户再次口述同一条知识的要点），期望合并；
    负样本 = 跨分类语义最相近的条目对（旧 0.5 阈值最容易误并的危险组合），期望不合并。
    在服务进程内调用可复用已加载的嵌入模型，不额外占内存。
    """
    from app import knowledge
    from app.retrieval import EmbeddingProvider

    entries = []
    for e in kb.all_entries():
        item = kb.get(e["id"])
        if item and len(item.get("content") or "") >= 300:
            entries.append(item)
    if not entries:
        return {"error": "知识库为空或条目过短，无法评估"}
    step = max(1, len(entries) // sample)
    picked = entries[::step][:sample]
    embs = EmbeddingProvider.embed([e["content"] for e in picked])

    positives, negatives = [], []
    for e, emb in zip(picked, embs):
        body = e["content"]
        head = body[:max(200, len(body) // 3)].strip()
        new = f"{(e.get('title') or '').strip()}：{head}" if e.get("title") else head
        if len(new) < 80:
            continue
        positives.append((new, e, body, _cosine(EmbeddingProvider.embed([new])[0], emb)))
    for i, (e, emb) in enumerate(zip(picked, embs)):
        best, best_sim = None, -1.0
        for j, (o, oemb) in enumerate(zip(picked, embs)):
            if i == j or o["category"] == e["category"]:
                continue
            s = _cosine(emb, oemb)
            if s > best_sim:
                best, best_sim = o, s
        if best is not None and best_sim >= 0.3:
            negatives.append((e["content"], best, best["content"], best_sim))

    rows = []
    for ti in range(45, 86):
        t = ti / 100
        tp = fp = sug = 0
        for new, e, old, sim in positives:
            same = knowledge.classify(new) in (config.DEFAULT_CATEGORY, e["category"])
            # 现在线上不再自动合并，能识别出「同主题并给出建议」即为召回
            if decide(new, e, old, sim, same, threshold=t)["decision"] in (MERGE, SUGGEST):
                tp += 1
        for new, e, old, sim in negatives:
            same = knowledge.classify(new) in (config.DEFAULT_CATEGORY, e["category"])
            d = decide(new, e, old, sim, same, threshold=t)["decision"]
            fp += d in (MERGE, SUGGEST)
            sug += d == SUGGEST
        rows.append({"threshold": t,
                     "recall": round(tp / len(positives), 3) if positives else 0,
                     "false_merge": round(fp / len(negatives), 3) if negatives else 0,
                     "false_merge_count": fp,
                     "suggest_rate": round(sug / len(negatives), 3) if negatives else 0})
    safe = [r for r in rows if r["false_merge_count"] == 0]
    pick = max(safe, key=lambda r: (r["recall"], r["threshold"])) if safe else None
    return {
        "entries": len(entries), "sampled": len(picked),
        "positives": len(positives), "negatives": len(negatives),
        "pos_sim_range": [round(min(p[3] for p in positives), 2),
                          round(max(p[3] for p in positives), 2)] if positives else None,
        "neg_sim_range": [round(min(n[3] for n in negatives), 2),
                          round(max(n[3] for n in negatives), 2)] if negatives else None,
        "rows": rows,
        "recommended": pick,
        "current": getattr(config, "MERGE_SIM", None),
        "embedder": getattr(EmbeddingProvider, "backend", ""),
    }
