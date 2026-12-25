# -*- coding: utf-8 -*-
"""第八轮：知识质量审计（纯只读）。

设计原则：
- **只读**：只读取 index 与 Markdown 正文，不写知识文件、不改索引、不动向量；
- **规则可解释**：每一分都有明确规则与扣分理由，不依赖模型主观打分；
- **可复现**：同一份数据两次运行结果完全一致；
- 报告落盘 data/kb_audit_r8.json，供前端/治理工作台与人工抽查使用。

七个维度（满分 100，加权合成总评分）：
  title(0.18) / content(0.15) / summary(0.10) / source(0.12) /
  topic(0.10) / retrieval(0.20) / standalone(0.15)
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import config

REPORT_FILE = Path(config.DATA_DIR) / "kb_audit_r8.json"

# ---------------- 规则表 ----------------

GENERIC_TITLES = {"知识点", "笔记", "总结", "记录", "要点", "摘录", "读后感", "未命名", "untitled",
                  "知识条目", "新知识", "内容", "其他", "杂项"}
# 依赖上下文才成立的正文开头（笔记被切块后的典型残片）
CONTEXT_START = ("但", "而", "所以", "因此", "而且", "并且", "另外", "此外", "同时", "例如",
                 "比如", "其一", "其二", "其三", "第一", "第二", "第三", "综上", "总之",
                 "这", "该", "其", "上述", "以上", "下面", "如下", "同上")
# 明确的「需要上文」标记
CONTEXT_MARKERS = ("同上", "上一条", "上文", "前面提到", "如上所述", "该条目", "这一条",
                   "承接上文", "见上文", "前文", "前述")
# 章节式残片标记（笔记只记了半句话）
FRAGMENT_END = ("：", ":", "，", ",", "、", "（", "(")
# 来源可信度：明确出版方/书籍 > 对话沉淀 > 未知
RELIABLE_SOURCE = ("《", "指南", "研究", "报告", "研报", "年报", "论文", "标准")
GENERIC_WORDS = ("知识点", "笔记", "总结", "摘要", "要点", "其他", "杂项", "未分类")
# 与 r7 质量报告同一套来源→分类口径
SOURCE_CATEGORY = {
    "中国居民膳食指南": "营养健康",
    "中国居民膳食指南（2022）": "营养健康",
    "行业研究": "行业研究",
    "营销": "营销获客",
}
PUNCT = re.compile(r"[\s·｜|，,。.：:；;、（）()《》\-—_\"'“”‘’!！?？~～]+")
CJK = re.compile(r"[\u4e00-\u9fa5]")

DIM_WEIGHTS = {
    "title": 0.18, "content": 0.15, "summary": 0.10, "source": 0.12,
    "topic": 0.10, "retrieval": 0.20, "standalone": 0.15,
}

# 30 条代表性抽样：六个主题
SAMPLE_TOPICS = [
    ("膳食营养", ("营养", "膳食", "饮食", "健康", "食物")),
    ("行业研究", ("行业", "研究", "市场", "产业")),
    ("投资", ("投资", "股票", "估值", "基金", "财务")),
    ("个人档案", ("self", "档案")),
    ("生活习惯", ("生活", "习惯", "作息", "运动", "睡眠")),
    ("开发经验", ("开发", "代码", "技术", "工程", "编程")),
]


def _norm(text: str) -> str:
    return PUNCT.sub("", text or "").lower()


def _first_sentences(body: str, limit: int = 120) -> str:
    text = re.sub(r"^#+\s*", "", (body or "").strip(), flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    parts = re.split(r"(?<=[。！？])", text)
    out = ""
    for p in parts:
        if not p.strip():
            continue
        if len(out) + len(p) > limit and out:
            break
        out += p.strip()
        if len(out) >= limit * 0.6:
            break
    return out[:limit]


def _issue(code: str, label: str, dimension: str, deduction: int, reason: str,
           needs_human: bool = False) -> dict:
    return {"code": code, "label": label, "dimension": dimension,
            "deduction": deduction, "reason": reason, "needs_human": needs_human}


# ---------------- 单维度评分 ----------------

def _score_title(entry: dict, dup_count: int) -> tuple[int, list]:
    title = (entry.get("title") or "").strip()
    issues, score = [], 100
    nt = _norm(title)
    if not nt:
        issues.append(_issue("title_empty", "无标题", "title", 70, "标题为空，无法被检索与引用", True))
        return 30, issues
    if nt in GENERIC_TITLES:
        issues.append(_issue("title_generic", "标题过于笼统", "title", 35,
                             "标题只是占位词/分类词，不能表达知识内容", True))
        score -= 35
    elif len(nt) <= 3:
        issues.append(_issue("title_too_short", "标题过短", "title", 30,
                             f"标题仅 {len(nt)} 字，信息量不足以区分主题", False))
        score -= 30
    if len(title) > 40:
        issues.append(_issue("title_too_long", "标题过长", "title", 18,
                             f"标题 {len(title)} 字，检索与展示都会截断", False))
        score -= 18
    elif len(title) > 30:
        issues.append(_issue("title_long", "标题偏长", "title", 10,
                             f"标题 {len(title)} 字，建议压缩到 30 字内", False))
        score -= 10
    if any(w == nt for w in GENERIC_WORDS):
        issues.append(_issue("title_category_word", "标题只是分类词", "title", 20,
                             "标题等于分类名，无法定位具体知识", False))
        score -= 20
    if dup_count > 1:
        issues.append(_issue("title_dup", "同标题多条目", "title", 12,
                             f"库内有 {dup_count} 条归一化后同标题条目，易混淆", True))
        score -= 12
    return max(0, score), issues


def _score_content(body: str) -> tuple[int, list]:
    issues, score = [], 100
    text = (body or "").strip()
    if not text:
        issues.append(_issue("content_empty", "正文为空", "content", 90, "正文为空，条目无法使用", True))
        return 10, issues
    n = len(text)
    if n < 80:
        issues.append(_issue("content_short", "正文过短", "content", 40,
                             f"正文仅 {n} 字，信息量不足", True))
        score -= 40
    elif n < 200:
        issues.append(_issue("content_light", "正文偏短", "content", 18,
                             f"正文 {n} 字，可能只是片段", False))
        score -= 18
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines:
        dup_ratio = 1 - len(set(lines)) / len(lines)
        if len(lines) >= 4 and dup_ratio > 0.3:
            issues.append(_issue("content_repeat", "行级重复", "content", 15,
                                 f"重复行占比 {dup_ratio:.0%}", False))
            score -= 15
        if lines[-1].endswith(FRAGMENT_END):
            issues.append(_issue("content_cut", "正文疑似截断", "content", 12,
                                 "正文以分隔符/冒号结尾，像是被切块截断", False))
            score -= 12
    if len(set(CJK.findall(text))) <= 12 and n < 200:
        issues.append(_issue("content_low_info", "信息密度低", "content", 10,
                             "用字种类很少，内容信息量低", False))
        score -= 10
    return max(0, score), issues


def _score_summary(entry: dict, body: str) -> tuple[int, list]:
    issues = []
    if (entry.get("summary") or "").strip():
        return 100, issues
    if len((body or "").strip()) <= 120:
        return 85, issues
    issues.append(_issue("summary_missing", "缺少摘要", "summary", 60,
                         "无 summary 字段：只有标题与正文可召回，概览、别名匹配与上下文裁剪都缺一层", False))
    return 40, issues


def _score_source(entry: dict) -> tuple[int, list]:
    issues, score = [], 100
    source = (entry.get("source") or "").strip()
    sname = (entry.get("source_name") or "").strip()
    stype = (entry.get("source_type") or "").strip()
    if not source:
        issues.append(_issue("source_missing", "来源缺失", "source", 30, "无 source 字段", False))
        score -= 30
    elif not any(w in source for w in RELIABLE_SOURCE) and "对话" not in source:
        issues.append(_issue("source_weak", "来源不明确", "source", 10,
                             f"来源「{source[:20]}」无法判断出处", False))
        score -= 10
    if sname in ("", "未整理"):
        issues.append(_issue("source_name_missing", "来源对象未识别", "source", 15,
                             "source_name 为空或「未整理」，来源树无法聚合", False))
        score -= 15
    if stype in ("", "other"):
        issues.append(_issue("source_type_other", "来源类型未归类", "source", 10,
                             "source_type 为 other，重要性偏置只能取默认值", False))
        score -= 10
    if not (entry.get("created_at") or "").strip():
        issues.append(_issue("created_missing", "创建时间缺失", "source", 10,
                             "created_at 为空，时效判断只能回退文件时间", False))
        score -= 10
    return max(0, score), issues


def _score_topic(entry: dict) -> tuple[int, list]:
    issues, score = [], 100
    cat = (entry.get("category") or "").strip()
    if not cat:
        issues.append(_issue("topic_missing", "分类缺失", "topic", 40, "无分类", False))
        score -= 40
    elif cat == config.DEFAULT_CATEGORY:
        issues.append(_issue("topic_default", "分类为兜底「其他」", "topic", 22,
                             "分类停在兜底桶，主题不明确", False))
        score -= 22
    expect = SOURCE_CATEGORY.get((entry.get("source_name") or "").strip())
    if expect and cat != expect:
        issues.append(_issue("topic_mismatch", "分类与来源不一致", "topic", 18,
                             f"来源对应分类应为「{expect}」，当前「{cat}」", True))
        score -= 18
    if not (entry.get("type") or "").strip():
        issues.append(_issue("type_missing", "知识类型缺失", "topic", 10,
                             "type 为空（原则/方法/事实…），无法按类型过滤", False))
        score -= 10
    return max(0, score), issues


def _score_retrieval(entry: dict) -> tuple[int, list]:
    """检索友好度：标题实词、分类/标签可命中、正文前 600 字是否覆盖关键实体。"""
    issues, score = [], 100
    title = entry.get("title") or ""
    words = [w for w in PUNCT.split(title) if 2 <= len(w) <= 10]
    if len(set(words)) < 2:
        issues.append(_issue("retrieval_title_weak", "标题实词过少", "retrieval", 20,
                             "标题可用于 BM25 的实词不足 2 个", False))
        score -= 20
    if not (entry.get("tags") or []):
        issues.append(_issue("tags_missing", "缺少标签", "retrieval", 10,
                             "无标签，字段加权少了标签通道", False))
        score -= 10
    if not (entry.get("summary") or "").strip():
        issues.append(_issue("retrieval_summary_gap", "缺摘要影响召回", "retrieval", 15,
                             "无摘要文本可参与匹配，只靠标题+正文", False))
        score -= 15
    if entry.get("type") in ("", None) and entry.get("importance") in ("", None):
        issues.append(_issue("retrieval_meta_gap", "无排序元数据", "retrieval", 10,
                             "type/importance 均缺失，排序只能用来源偏置", False))
        score -= 10
    return max(0, score), issues


def _score_standalone(body: str, title: str) -> tuple[int, list]:
    """可独立理解程度：脱离上文是否还能读懂。"""
    issues, score = [], 100
    text = (body or "").strip()
    if not text:
        return 10, issues
    first = text.splitlines()[0].strip().lstrip("#>*- 　")
    head = first[:24]
    hit = next((h for h in CONTEXT_MARKERS if h in head), "")
    if hit:
        issues.append(_issue("standalone_context_marker", "依赖上文的指代", "standalone", 25,
                             f"开头出现「{hit}」等上下文指代", True))
        score -= 25
    if head.startswith(CONTEXT_START) and title and not head.startswith(title[:4]):
        issues.append(_issue("standalone_context_start", "开头是承接句式", "standalone", 18,
                             f"正文以「{head[:6]}」开头，像被切块后的残片", True))
        score -= 18
    n = len(text[:300])
    if n:
        pronoun = sum(text[:300].count(w) for w in ("它", "这", "那", "其", "该"))
        ratio = pronoun / max(1, n / 100)
        if ratio > 6:
            issues.append(_issue("standalone_pronoun", "指代过密", "standalone", 12,
                                 f"前 300 字出现 {pronoun} 个指代词，主语不清", False))
            score -= 12
    if not re.search(r"[。！？]$", text):
        issues.append(_issue("standalone_unfinished", "结尾未成句", "standalone", 10,
                             "正文末尾不是完整句子", False))
        score -= 10
    return max(0, score), issues


def _suggest(entry: dict, body: str) -> dict:
    """确定性增强建议（不生成原文没有的事实）。"""
    title = (entry.get("title") or "").strip()
    nt = _norm(title)
    new_title = ""
    if nt in GENERIC_TITLES or len(title) > 30:
        words = [w for w in PUNCT.split(title) if 2 <= len(w) <= 12]
        seg = _first_sentences(body, 30)
        cand = "·".join(dict.fromkeys(words[:3])) if words else seg
        if cand and cand != title:
            new_title = cand[:30]
    summary = ""
    if len((body or "").strip()) > 120 and not (entry.get("summary") or "").strip():
        summary = _first_sentences(body, 100)
    aliases = []
    sname = (entry.get("source_name") or "").strip()
    cat = (entry.get("category") or "").strip()
    base = new_title or title
    for prefix in (sname, cat):
        if prefix and prefix not in ("未整理", config.DEFAULT_CATEGORY) and prefix not in base:
            aliases.append(f"{prefix}·{base}"[:60])
    keywords = [w for w in dict.fromkeys(PUNCT.split(title)) if 2 <= len(w) <= 10][:4]
    if len(keywords) < 4:
        for w in dict.fromkeys(PUNCT.split(_first_sentences(body, 120))):
            if 2 <= len(w) <= 10 and w not in keywords:
                keywords.append(w)
            if len(keywords) >= 4:
                break
    return {"title": new_title, "summary": summary,
            "aliases": list(dict.fromkeys(aliases))[:2], "keywords": keywords[:4],
            "insufficient_info": len((body or "").strip()) < 120}


def audit(kb, sample_size: int = 30) -> dict:
    entries = kb.all_entries()
    title_map = defaultdict(list)
    for e in entries:
        nt = _norm(e.get("title") or "")
        if nt:
            title_map[nt].append(e["id"])

    items, issue_counter, dim_sums = [], Counter(), Counter()
    by_cat = defaultdict(list)
    for e in entries:
        kid = e["id"]
        item = kb.get(kid) or {}
        body = item.get("content") or ""
        dup = len(title_map.get(_norm(e.get("title") or ""), []))
        scores, issues = {}, []
        checks = (
            ("title", _score_title(e, dup)),
            ("content", _score_content(body)),
            ("summary", _score_summary(e, body)),
            ("source", _score_source(e)),
            ("topic", _score_topic(e)),
            ("retrieval", _score_retrieval(e)),
            ("standalone", _score_standalone(body, e.get("title") or "")),
        )
        for dim, (s, iss) in checks:
            scores[dim] = s
            issues.extend(iss)
        total = round(sum(scores[d] * w for d, w in DIM_WEIGHTS.items()))
        for iss in issues:
            issue_counter[iss["code"]] += 1
        for d, s in scores.items():
            dim_sums[d] += s
        by_cat[e.get("category") or "未设置"].append(total)
        items.append({
            "id": kid, "title": e.get("title") or "", "category": e.get("category") or "",
            "source": e.get("source") or "", "source_name": e.get("source_name") or "",
            "source_type": e.get("source_type") or "", "chars": len(body),
            "updated_at": e.get("updated_at") or "",
            "dimensions": scores, "score": total,
            "grade": "A" if total >= 92 else "B" if total >= 80 else "C" if total >= 65 else "D",
            "issues": issues,
            "needs_human": any(i["needs_human"] for i in issues),
            "suggest": _suggest(e, body),
            "confidence": round(min(0.95, 0.5 + 0.05 * len(issues)), 2),
        })

    total = len(items)
    grades = Counter(i["grade"] for i in items)
    issue_meta = {}
    for i in items:
        for iss in i["issues"]:
            issue_meta.setdefault(iss["code"], {"label": iss["label"], "dimension": iss["dimension"]})

    sample = _pick_sample(items, sample_size)
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "read_only",
        "total": total,
        "avg_score": round(sum(i["score"] for i in items) / total, 1) if total else 0,
        "grade_distribution": {g: grades.get(g, 0) for g in ("A", "B", "C", "D")},
        "dimension_avg": {d: round(dim_sums[d] / total, 1) if total else 0 for d in DIM_WEIGHTS},
        "issue_counts": [
            {"code": code, "label": issue_meta[code]["label"],
             "dimension": issue_meta[code]["dimension"], "count": cnt}
            for code, cnt in issue_counter.most_common()
        ],
        "by_category": [
            {"category": c, "count": len(v), "avg_score": round(sum(v) / len(v), 1)}
            for c, v in sorted(by_cat.items(), key=lambda x: -len(x[1]))
        ],
        "sample_ids": [i["id"] for i in sample],
        "items": items,
        "note": "纯只读报告：所有扣分均有规则与理由；建议字段仅为确定性文本截取，未引入原文之外的事实",
    }


def _pick_sample(items: list[dict], n: int = 30) -> list[dict]:
    """按六大主题各取若干条（优先问题多的），保证抽样覆盖不同来源与分类。"""
    picked: list[dict] = []
    used = set()
    per_topic = max(1, n // len(SAMPLE_TOPICS))
    for name, kws in SAMPLE_TOPICS:
        cands = []
        for i in items:
            if i["id"] in used:
                continue
            blob = f"{i['title']} {i['category']} {i['source_name']} {i['source_type']}"
            if name == "个人档案":
                if i["source_type"] == "self" or "档案" in blob:
                    cands.append(i)
            elif any(k in blob for k in kws):
                cands.append(i)
        cands.sort(key=lambda x: (-len(x["issues"]), x["score"]))
        for i in cands[:per_topic]:
            picked.append(i)
            used.add(i["id"])
    rest = sorted((i for i in items if i["id"] not in used), key=lambda x: x["score"])
    for i in rest:
        if len(picked) >= n:
            break
        picked.append(i)
        used.add(i["id"])
    return picked[:n]


def save(report: dict) -> None:
    try:
        from app.atomic_io import atomic_write_json
        atomic_write_json(REPORT_FILE, report)
    except Exception:
        pass


def load_cached() -> dict:
    try:
        if REPORT_FILE.exists():
            return json.loads(REPORT_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def main():
    from app.knowledge import KnowledgeBase
    kb = KnowledgeBase()
    rep = audit(kb)
    save(rep)
    print(json.dumps({k: rep[k] for k in ("total", "avg_score", "grade_distribution",
                                         "dimension_avg", "issue_counts")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    main()
