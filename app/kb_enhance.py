# -*- coding: utf-8 -*-
"""第八轮：知识增强元数据层（独立于正文，可版本化、可回滚）。

设计约束（对应任务书第三阶段）：
- **不修改 Markdown 正文、不动历史版本机制**：增强信息单独存
  data/kb_enhance.json，按知识 id 挂载，原始标题/正文/来源全部保留；
- **不引入原文没有的事实**：摘要与详细摘要都是**抽取式**（原句截取），
  不做生成式改写；原文信息不足时标 insufficient_info；
- **可恢复**：每次写入前把旧层快照到 data/kb_enhance_versions/，支持回滚；
- **先小批量**：默认只给抽样 30 条建层（status=suggested），人工抽查合格后
  才允许扩大批次，未经授权不覆盖生产知识。
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import config

LAYER_FILE = Path(config.DATA_DIR) / "kb_enhance.json"
VERSIONS_DIR = Path(config.DATA_DIR) / "kb_enhance_versions"
PUNCT = re.compile(r"[\s·｜|，,。.：:；;、（）()《》\-—_\"'“”‘’!！?？~～]+")
STOP = set("的了是在和与及这那个我们你们自己可以应该需要一些还有如果但是所以而且或者"
           "以及进行通过对于关于如何什么怎么哪些方法".split())
MAX_SUMMARY = 120
MAX_DETAIL = 320

_TYPE_RULES = (
    ("原则", ("原则", "准则", "底线", "信条", "价值观")),
    ("规则", ("规则", "规范", "必须", "禁止", "不得", "标准")),
    ("方法", ("步骤", "流程", "方法", "做法", "建议", "操作", "技巧", "策略")),
    ("案例", ("案例", "例如", "举例", "实例", "示例")),
    ("清单", ("清单", "列表", "checklist", "待办")),
)


FRONT_MATTER_LINE = re.compile(
    r"^\s*(\*{2,}|-{4,}|(?:id|title|category|source|source_type|source_name|type|tags|"
    r"domain|created_at|updated_at|deprecated|importance|images|created_by)\s*[:：])", re.I)


def has_meta_noise(body: str) -> bool:
    """正文里是否混入 front matter 残片（只读检测，不回写正文）。"""
    for ln in (body or "").replace("\\_", "_").splitlines()[:8]:
        if FRONT_MATTER_LINE.match(ln):
            return True
    return False


def _clean_lines(body: str) -> str:
    kept = []
    for ln in (body or "").replace("\\_", "_").splitlines():
        if FRONT_MATTER_LINE.match(ln):
            continue
        ln = re.sub(r"^\s*#+\s*", "", ln)
        kept.append(re.sub(r"^\s*[-*·•]\s+", "", ln))
    return " ".join(kept)


def _sentences(body: str) -> list[str]:
    text = re.sub(r"^#+\s*", "", _clean_lines(body).strip(), flags=re.M)
    text = re.sub(r"^\s*\d+[.、)]\s*", "", text, flags=re.M)       # 去序号
    text = re.sub(r"\s+", " ", text).strip()
    return [s.strip() for s in re.split(r"(?<=[。！？；])", text) if s.strip()]


def _extract(body: str, limit: int) -> str:
    """抽取式摘要：按原句顺序拼接，不新增、不改写；截断处加省略号。"""
    out = ""
    truncated = False
    for s in _sentences(body):
        if out and len(out) + len(s) > limit:
            truncated = True
            break
        out += s
        if len(out) >= limit * 0.55:
            truncated = len(out) < len("".join(_sentences(body)))
            break
    out = out[:limit]
    if truncated and not out.endswith(("。", "！", "？", "；", "…")):
        out = out.rstrip("，,、") + "…"
    return out


def summarize(body: str) -> tuple[str, bool]:
    """返回 (一句话摘要, 信息是否不足)。不做任何补全或推断。"""
    body = (body or "").strip()
    if not body:
        return "", True
    s = _extract(body, MAX_SUMMARY)
    return s, len(body) < 80


def detail_summary(body: str) -> str:
    return _extract(body, MAX_DETAIL)


BOOK_PREFIX = re.compile(r"^《([^》]+)》\s*[｜|:：·\-—]?\s*(.*)$")
# 以动词/虚词开头的短语不算关键词
BAD_KW_START = ("增加", "促进", "如何", "判断", "先", "应", "要", "可以", "建议", "通过",
                "对于", "关于", "以及", "如果", "但是", "所以", "没有", "不是", "这些",
                "其中", "由于", "因此", "然后", "同时", "一个", "一种")


DATE_PREFIX = re.compile(r"^\d{4}[-_./]?\d{1,2}[-_./]?\d{1,2}[_\s｜|·-]*")


def optimize_title(title: str, body: str) -> str:
    """优化标题：仅在过长时压缩，只做「去日期前缀 / 去书名前缀 / 取主句 / 标点截断」，
    不改变含义；返回空串表示无需优化。"""
    t = (title or "").strip()
    if not t or len(t) <= 30:
        return ""
    m = DATE_PREFIX.match(t)
    if m and len(t) - m.end() >= 6:
        t = t[m.end():].strip()
        if len(t) <= 30:
            return t
    m = BOOK_PREFIX.match(t)
    if m and m.group(2) and len(m.group(2)) >= 6:
        tail = m.group(2).strip()
        if len(tail) <= 30:
            return tail
        t = tail
    for sep in ("｜", "|"):
        head = t.split(sep)[0].strip()
        if 4 <= len(head) <= 30:
            return head
    for sep in ("：", ":", "——", "，", ","):
        head = t.split(sep)[0].strip()
        if 8 <= len(head) <= 30:
            return head
    cut = t[:30]
    for sep in ("、", "·", " "):
        if sep in cut:
            cut = cut.rsplit(sep, 1)[0]
    return cut.strip() or t[:30]


KW_SPLIT = ("，,。.：:；;、（）()《》「」『』“”‘’\"'!！?？~～/|=+×*…—_-｜|·＆&"
            "0123456789０１２３４５６７８９")
KW_STOP_WORDS = set("生成 内容 非常 简单 显示 表示 认为 进行 使用 具有 成为 需要 可能 "
                    "方面 情况 问题 时候 时间 地方 东西 部分 基础 相关 主要 一般 通常 "
                    "这些 那些 其中 因为 所以 如果 但是 而且 或者 以及 通过 对于 关于 "
                    "可以 应该 需要 能够 不是 没有 已经 一个 一种 一直 这样 那样 "
                    "均为 此前 未记录 知识库 第一 第二 第三 第四 左右 以上 以下".split())
BAD_KW_START = ("从小", "先要", "一是", "二是", "三是", "增加", "促进", "如何", "判断", "先",
                "应", "要", "可以", "建议", "通过", "对于", "关于", "以及", "如果", "但是",
                "所以", "没有", "不是", "这些", "其中", "由于", "因此", "然后", "同时",
                "一个", "一种", "综合考虑", "一般", "通常", "目前", "我国", "我国以",
                "如", "例如", "比如", "即", "的", "了", "还有", "并且")
BAD_KW_END = ("的", "了", "是", "在", "和", "与", "以", "为", "等", "及", "或", "跟", "对")


def _kw_ok(w: str) -> bool:
    if not (2 <= len(w) <= 8):
        return False
    if w in STOP or w in KW_STOP_WORDS or w.isdigit():
        return False
    if "…" in w or "/" in w or "*" in w:
        return False
    return True


def _segments(text: str) -> list[str]:
    """按标点断开并剥离空泛前缀，得到 2~8 字的实义片段（顺序保留）。"""
    out: list[str] = []
    for seg in re.split(f"[{re.escape(KW_SPLIT)}]", text or ""):
        seg = seg.strip().strip("*")
        parts = [seg]
        if len(seg) > 8:      # 长片段按结构词再切，避免整句被当成关键词
            parts = [p for p in re.split(r"[的和与把将为是对其]", seg) if p]
        for part in parts:
            part = part.strip()
            changed = True
            while changed:
                changed = False
                for p in BAD_KW_START:
                    if part.startswith(p) and len(part) - len(p) >= 2:
                        part = part[len(p):].strip()
                        changed = True
                        break
                for p in BAD_KW_END:
                    if part.endswith(p) and len(part) - len(p) >= 2:
                        part = part[:-len(p)].strip()
                        changed = True
                        break
            if _kw_ok(part):
                out.append(part)
    return out


def keywords_of(title: str, body: str, summary: str, top: int = 6,
                skip: tuple = ()) -> list[str]:
    """关键词=标题/摘要中的实义片段（2~8 字），不做同义扩展、不做 n-gram 切碎。"""
    skipset = {s for s in skip if s}
    out: list[str] = []
    for text in (title, summary):
        for seg in _segments(text):
            if seg in out or any(seg in s for s in skipset):
                continue
            if any(seg in o or o in seg for o in out):
                continue
            out.append(seg)
            if len(out) >= top:
                return out
    return out


def aliases_of(entry: dict, title: str, kws: list[str]) -> list[str]:
    """别名覆盖真实用户的说法：来源名 + 具体主题、关键词组合。不做分类别名
    （分类可能本身有误，避免把错误分类扩散到召回通道）。"""
    base = title or entry.get("title") or ""
    orig = entry.get("title") or ""
    out = []
    sname = (entry.get("source_name") or "").strip()
    m = BOOK_PREFIX.match(orig)
    specific = (m.group(2).strip() if m and m.group(2) else "") or base
    if sname and sname not in ("未整理",) and sname not in base:
        out.append(f"{sname}·{specific}"[:60])
    elif sname and m:
        # 原标题已含书名：用「书名·具体主题」保留可检索的具体部分
        out.append(f"{sname}·{specific}"[:60])
    if len(kws) >= 2:
        out.append("·".join(kws[:3])[:60])
    return [a for a in dict.fromkeys(out) if a and a != orig][:3]


def type_of(title: str, body: str) -> str:
    text = f"{title}\n{body[:400]}"
    for name, words in _TYPE_RULES:
        if any(w in text for w in words):
            return name
    return "事实"


def topic_of(entry: dict, body: str) -> tuple[str, bool]:
    """返回 (主题, 是否与现有分类冲突)。分类为「其他」时按关键词推断；
    分类非空但与正文关键词明显不符时只打冲突标记，不擅自改分类。"""
    cat = (entry.get("category") or "").strip()
    scores = {c: sum(1 for kw in kws if kw in body[:800])
              for c, kws in config.CATEGORY_KEYWORDS.items()}
    best = max(scores, key=lambda c: scores[c]) if scores else ""
    best_score = scores.get(best, 0)
    if cat and cat != config.DEFAULT_CATEGORY:
        conflict = best_score >= 3 and best != cat and scores.get(cat, 0) + 2 < best_score
        return cat, conflict
    if best and best_score > 0:
        return best, False
    return cat or config.DEFAULT_CATEGORY, False


def build_record(entry: dict, body: str) -> dict:
    summary, insufficient = summarize(body)
    orig = entry.get("title") or ""
    title = optimize_title(orig, body)
    m = BOOK_PREFIX.match(orig)
    specific = (m.group(2).strip() if m and m.group(2) else "") or title or orig
    sname = (entry.get("source_name") or "").strip()
    kws = keywords_of(specific, body, summary,
                      skip=(sname, entry.get("category") or ""))
    topic, topic_conflict = topic_of(entry, body)
    return {
        "id": entry["id"],
        "orig_title": orig,
        "title": title,
        "aliases": aliases_of(entry, title or orig, kws),
        "summary": summary,
        "detail_summary": detail_summary(body),
        "keywords": kws,
        "topic": topic,
        "topic_conflict": topic_conflict,
        "type": type_of(entry.get("title") or "", body),
        "source": entry.get("source") or "",
        "source_id": entry.get("source_name") or "",
        "generated_by": "rule:v1(抽取式)",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "confidence": 0.55,
        "status": "suggested",
        "insufficient_info": insufficient,
        "meta_noise": has_meta_noise(body),
        "note": "抽取式摘要，仅截取原文句子，未新增事实",
    }


# ---------------- 存储与版本 ----------------

def load() -> dict:
    try:
        if LAYER_FILE.exists():
            raw = json.loads(LAYER_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
                return raw
    except Exception:
        pass
    return {"version": 0, "built_at": "", "items": {}}


def _snapshot() -> str:
    if not LAYER_FILE.exists():
        return ""
    VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"kb_enhance.{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.json"
    shutil.copy2(LAYER_FILE, VERSIONS_DIR / name)
    versions = sorted(VERSIONS_DIR.glob("kb_enhance.*.json"))
    for old in versions[:-20]:
        try:
            old.unlink()
        except Exception:
            pass
    return name


def save(layer: dict) -> str:
    from app.atomic_io import atomic_write_json
    snap = _snapshot()
    layer["built_at"] = datetime.now().isoformat(timespec="seconds")
    layer["version"] = int(layer.get("version") or 0) + 1
    LAYER_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(LAYER_FILE, layer)
    return snap


def build(kb, ids: list[str] | None = None) -> dict:
    """为指定 id（或全库，需调用方显式允许）构建增强记录。"""
    layer = load()
    items = dict(layer.get("items") or {})
    built, skipped = 0, 0
    for e in kb.all_entries():
        if ids is not None and e["id"] not in ids:
            continue
        item = kb.get(e["id"])
        if not item:
            skipped += 1
            continue
        items[e["id"]] = build_record(e, item.get("content") or "")
        built += 1
    layer["items"] = items
    snap = save(layer)
    return {"built": built, "skipped": skipped, "total": len(items), "snapshot": snap,
            "version": layer["version"]}


def set_status(ids: list[str], status: str) -> dict:
    layer = load()
    items = layer.get("items") or {}
    n = 0
    for kid in ids:
        if kid in items:
            items[kid]["status"] = status
            n += 1
    save(layer)
    return {"updated": n, "status": status}


def rollback(version_name: str) -> bool:
    path = VERSIONS_DIR / version_name
    if not path.exists():
        return False
    _snapshot()
    shutil.copy2(path, LAYER_FILE)
    return True


def versions() -> list[dict]:
    if not VERSIONS_DIR.exists():
        return []
    return sorted(({"name": p.name, "bytes": p.stat().st_size,
                    "at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
                   for p in VERSIONS_DIR.glob("kb_enhance.*.json")),
                  key=lambda x: x["at"], reverse=True)


def status() -> dict:
    layer = load()
    items = layer.get("items") or {}
    by_status: dict[str, int] = {}
    for v in items.values():
        by_status[v.get("status") or ""] = by_status.get(v.get("status") or "", 0) + 1
    return {"exists": LAYER_FILE.exists(), "version": layer.get("version", 0),
            "built_at": layer.get("built_at", ""), "total": len(items),
            "by_status": by_status, "versions": versions()[:5],
            "note": "增强层独立于 Markdown 正文；未修改任何知识条目"}
