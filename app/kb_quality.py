# -*- coding: utf-8 -*-
"""第七轮知识质量只读分析（标题 / 别名 / 摘要 / 关键词）。

原则：
- 纯只读，不修改任何知识条目、索引或向量；
- 只输出「建议 + 理由 + 置信度」，落地修改必须走治理工作台的人工确认流程；
- 先看标题与来源，必要时才读正文前若干字符，避免把整库正文读进内存。
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import config

REPORT_FILE = Path(config.DATA_DIR) / "kb_quality_report.json"

GENERIC_TITLES = {"知识点", "笔记", "总结", "记录", "要点", "摘录", "读后感", "未命名", "Untitled"}
GENERIC_WORDS = ("知识点", "笔记", "总结", "摘要", "要点", "其他", "杂项", "未分类")
# 与治理模块同一套来源→分类规则，避免两处口径不一致
SOURCE_CATEGORY = {
    "中国居民膳食指南": "营养健康",
    "中国居民膳食指南（2022）": "营养健康",
    "行业研究": "行业研究",
    "营销": "营销获客",
}
PUNCT = re.compile(r"[\s·｜|，,。.：:；;、（）()《》\-—_\"'“”‘’!！?？~～]+")


def _norm(text: str) -> str:
    return PUNCT.sub("", text or "").lower()


def _first_sentence(text: str, limit: int = 80) -> str:
    body = (text or "").strip()
    if not body:
        return ""
    cut = re.split(r"[。！？\n]", body, maxsplit=1)[0].strip()
    return cut[:limit]


def _keywords(title: str, body: str, top: int = 4) -> list[str]:
    """粗粒度关键词：标题实词优先，不足时从正文首段补。"""
    words = [w for w in PUNCT.split(title or "") if 2 <= len(w) <= 8]
    seen = list(dict.fromkeys(words))
    if len(seen) < top:
        for w in PUNCT.split((body or "")[:200]):
            if 2 <= len(w) <= 8 and w not in seen:
                seen.append(w)
            if len(seen) >= top:
                break
    return seen[:top]


def analyze(kb) -> dict:
    entries = kb.all_entries()
    items = []
    title_map = defaultdict(list)
    issue_counter: Counter = Counter()

    for e in entries:
        kid = e.get("id")
        title = (e.get("title") or "").strip()
        item = kb.get(kid) or {}
        body = item.get("content") or ""
        category = e.get("category") or ""
        source_type = e.get("source_type") or ""
        source_name = e.get("source_name") or ""
        tags = e.get("tags") or []
        issues, conf = [], 0.0

        if not title:
            issues.append("无标题")
            conf = max(conf, 0.95)
        else:
            nt = _norm(title)
            if nt in GENERIC_TITLES or len(nt) <= 3:
                issues.append("标题过于笼统")
                conf = max(conf, 0.8)
            elif any(w == nt for w in GENERIC_WORDS):
                issues.append("标题只是分类词")
                conf = max(conf, 0.7)
            if len(nt) > 30:
                issues.append("标题过长")
                conf = max(conf, 0.6)
        if not body:
            issues.append("正文为空")
            conf = max(conf, 0.9)
        expect_cat = SOURCE_CATEGORY.get(source_name)
        if expect_cat and category != expect_cat:
            issues.append(f"来源《{source_name}》与分类「{category or '未设置'}」不一致")
            conf = max(conf, 0.85)
        if source_type in ("book", "doc") and source_name and source_name not in (title + body[:120]):
            issues.append("标题与摘要未体现来源书名")
            conf = max(conf, 0.5)
        if not item.get("summary") and len(body) > 200:
            issues.append("缺少摘要")
            conf = max(conf, 0.45)
        if not tags:
            issues.append("缺少标签")
            conf = max(conf, 0.4)

        # 同义标题：归一化后互为子串且长度接近
        nt = _norm(title)
        if nt:
            title_map[nt].append(kid)
        for issue in issues:
            issue_counter[issue.split("「")[0]] += 1

        rec_title = title
        if "标题过于笼统" in issues or "无标题" in issues or "标题只是分类词" in issues:
            kw = _keywords(title, body)
            rec_title = "·".join(kw[:3]) if kw else title
        aliases = []
        if source_name and source_name not in title:
            aliases.append(f"{source_name}·{rec_title or title}"[:60])
        if category and category not in title:
            aliases.append(f"{category}·{rec_title or title}"[:60])
        items.append({
            "id": kid, "title": title, "category": category,
            "source_type": source_type, "source_name": source_name,
            "issues": issues, "confidence": round(conf, 2),
            "suggest_title": rec_title if rec_title != title else "",
            "suggest_aliases": list(dict.fromkeys(aliases))[:2],
            "suggest_summary": _first_sentence(body) if "缺少摘要" in issues else "",
            "suggest_keywords": _keywords(title, body),
            "reason": "；".join(issues) if issues else "标题与摘要基本可用",
        })

    # 同义标题组（归一化后一方的标题出现在另一方中）
    norms = sorted(title_map)
    synonym_groups = []
    for i, a in enumerate(norms):
        for b in norms[i + 1:]:
            if a != b and (a in b or b in a) and min(len(a), len(b)) >= 4:
                synonym_groups.append({"a": title_map[a][0], "b": title_map[b][0],
                                       "titles": [a, b]})

    needs_work = [x for x in items if x["issues"]]
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "read_only",
        "total": len(items),
        "with_issues": len(needs_work),
        "issue_counts": dict(issue_counter.most_common()),
        "synonym_title_groups": synonym_groups[:50],
        "synonym_group_count": len(synonym_groups),
        "items": needs_work,
        "note": "报告仅为建议，任何标题/别名/摘要修改都必须经治理工作台人工确认",
    }


def load_cached() -> dict:
    try:
        if REPORT_FILE.exists():
            return json.loads(REPORT_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save(report: dict) -> None:
    try:
        from app.atomic_io import atomic_write_json
        atomic_write_json(REPORT_FILE, report)
    except Exception:
        pass
