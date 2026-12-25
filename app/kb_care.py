"""个人知识库体检。扫描只读，清洗和整理每次仅处理一篇已预览的笔记。"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import config
from app import kb_enhance, kb_merge, learning
from app.knowledge import (_atomic_write, _sanitize_filename, build_front_matter,
                           classify, parse_front_matter)
from app.logging_util import get_logger

log = get_logger()

_REQUEST = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我|替我)?(?:先|自动|全面)?(?:把|对)?"
    r"(?:(?:整理|清洗|检查|扫描|清理|体检|查重|去重)(?:一下|下)?(?:我的|个人)?知识库"
    r"|(?:我的|个人)?知识库(?:做个|做一次|进行|里有哪些|有哪些|里有)?(?:整理|检查|清洗|体检|查重|去重|重复(?:的)?(?:内容|条目|知识)?))"
    r"(?:一下|下|吗)?[。！!？?]*")
_FIELDS = ("category", "type", "tags")
_PROTECTED = re.compile(r"(^|\n)(?:[ \t]*(?:\x60{3}|~~~|<[^>\n]+>|\||---[ \t]*\n)| {4}|\t)|\|.*\||  \n")
_STRUCTURE = re.compile(r"^\s*(?:[-*+#>•]|\d+[)、.．]|[一二三四五六七八九十]+、)")
_LABELS = {"same": "正文重复", "conflict": "同名异文", "near": "内容相近",
           "clean": "正文清洗", "organize": "归类与标签", "undo": "可撤回"}


def is_request(text):
    return bool(len(text) <= 48 and _REQUEST.fullmatch(text.strip()))


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _snapshot(kb, text):
    # 仅当当前文件与处理后的完整文件一致时才提供撤回，版本不进入主索引。
    return kb.root / ".care" / ("care-" + _hash(text) + ".v1.md")


def _clean(body):
    """仅压缩多余空行和紧邻的完全相同行或段落。列表、表格和代码不套用散文规则。"""
    if _PROTECTED.search(body):
        return body, []
    reasons = []
    paragraphs = []
    if re.search(r"\n(?:[ \t]*\n){2,}", body):
        reasons.append("多余空行")
    for block in re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", body):
        lines = []
        structured = any(_STRUCTURE.match(s) for s in block.splitlines())
        for line in block.split("\n"):
            if not structured and lines and line == lines[-1] and len(line.strip()) >= 4:
                reasons.append("相邻重复行")
                continue
            lines.append(line)
        text = "\n".join(lines)
        if not structured and paragraphs and paragraphs[-1] == text and len(text.strip()) >= 8:
            reasons.append("相邻重复段落")
            continue
        paragraphs.append(text)
    return "\n\n".join(paragraphs) if reasons else body, list(dict.fromkeys(reasons))


def _organize(entry):
    title, body = entry["title"], entry["content"]
    changes = {}
    if entry["category"] in ("", config.DEFAULT_CATEGORY, "未整理"):
        suggested = classify(title + "\n" + body[:1200])
        if suggested and suggested not in (config.DEFAULT_CATEGORY, entry["category"]):
            changes["category"] = suggested
    if not entry.get("type"):
        kind = kb_enhance.type_of(title, body)
        if kind not in ("事实", "规则"):
            changes["type"] = kind
    if not entry.get("tags") and len(body) >= 16:
        summary = kb_enhance.summarize(body[:1500])[0]
        words = kb_enhance.keywords_of(title, body, summary, top=4,
                                       skip=(entry.get("source_name"), entry.get("category")))
        tags = [w for w in words if w in title + body and not re.search(r"[,，\n]", w)][:3]
        if tags:
            changes["tags"] = tags
    return changes


def _protected(e):
    return (not e["content"] or len(e["content"]) > 100_000 or e.get("has_code")
            or re.search(r"规则|回复要求|回复格式|回复规范", e["title"] + (e.get("type") or ""))
            or learning.unsafe(e["title"] + "\n" + e["content"]))


def _version(kb, entry):
    path = Path(entry["path"])
    if path.is_symlink() or not path.resolve().is_relative_to(kb.root.resolve()):
        raise ValueError("条目路径异常")
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_front_matter(raw)
    if (meta.get("id") != entry["id"] or body.strip() != entry["content"]
            or any(meta.get(k, default) != entry.get(k, default)
                   for k, default in (("title", ""), ("category", ""), ("type", ""), ("tags", [])))):
        raise ValueError("条目与索引不一致，请先检查原文件")
    return raw


def report(kb):
    """逐条读取。精确重复用全文指纹，近似候选用稀有片段倒排，限制高频模板的比较次数。"""
    counts = dict.fromkeys(_LABELS, 0)
    groups = {key: [] for key in _LABELS}
    bodies, titles = defaultdict(list), defaultdict(list)
    rows, seen, postings = {}, {}, defaultdict(list)
    skipped = protected = 0
    entries = kb.all_entries()
    for meta in entries:
        kid = meta["id"]
        try:
            e = kb.get(kid)
            if not e:
                skipped += 1
                continue
            body, title = e["content"], e["title"]
            info = {"id": kid, "title": title, "category": e["category"],
                    "chars": len(body), "updated_at": (e.get("updated_at") or "")[:10]}
            rows[kid] = info
            if body:
                digest = _hash(body)
                bodies[digest].append(kid)
                titles[" ".join(title.split()).casefold()].append((digest, kid))
                if len(bodies[digest]) == 1 and 20 <= len(body) <= 16000:
                    text = re.sub(r"\s+", " ", body)
                    grams = set(sorted({text[i:i+4] for i in range(len(text)-3)})[:384])
                    choices = sorted(grams)[:128]
                    votes = Counter(other for g in choices for other in postings.get(g, ()))
                    for other, _ in votes.most_common(8):
                        old, ref, _ = seen[other]
                        overlap = len(grams & ref) / max(1, len(grams | ref))
                        if overlap >= 0.68 and rows[other]["title"] != title:
                            fields = kb_merge.numbers_conflict(body, old)
                            groups["near"].append({"items": [rows[other], info],
                                                   "reason": _difference(fields, f"片段重合 {overlap:.0%}")})
                            break
                    # 只为最近一批候选保留全文片段；精确重复和同名检查始终覆盖全库。
                    if len(seen) >= 400:
                        gone = next(iter(seen))
                        for g in seen.pop(gone)[2]:
                            if gone in postings[g]:
                                postings[g].remove(gone)
                            if not postings[g]:
                                del postings[g]
                    seen[kid] = (body, grams, choices)
                    for g in choices:
                        postings[g] = postings[g][-7:] + [kid]
            if _protected(e):
                protected += 1
                continue
            raw = _version(kb, e)
            cleaned, reasons = _clean(body)
            if cleaned != body:
                groups["clean"].append({"items": [info], "reason": "、".join(reasons)})
            changes = _organize(e)
            if changes:
                hints = [str(changes[k]) for k in ("category", "type") if k in changes]
                hints.extend("#" + t for t in changes.get("tags", []))
                groups["organize"].append({"items": [info], "reason": " · ".join(hints)})
            if _snapshot(kb, raw).is_file():
                groups["undo"].append({"items": [info], "reason": "可还原上一次整理或清洗"})
        except (OSError, ValueError, KeyError, TypeError):
            skipped += 1
    for ids in bodies.values():
        if len(ids) > 1:
            groups["same"].append({"items": [rows[x] for x in ids], "reason": "正文逐字相同，核对来源后再处理"})
    for name, matches in titles.items():
        by_digest = dict(matches)
        if not name or len(by_digest) < 2:
            continue
        ids = list(by_digest.values())
        first = kb.get(ids[0]) or {}
        fields = set()
        for kid in ids[1:]:
            other = kb.get(kid) or {}
            fields.update(kb_merge.numbers_conflict(first.get("content", ""), other.get("content", "")))
        groups["conflict"].append({"items": [rows[x] for x in ids],
                                   "reason": _difference(sorted(fields), "标题相同，正文不同")})
    counts.update({key: len(group) for key, group in groups.items()})
    return {"counts": {**counts, "total": len(entries), "skipped": skipped, "protected": protected},
            "labels": _LABELS, "groups": groups}


def _difference(fields, note):
    return note + ("，请核对" + "、".join(fields) + "差异" if fields else "")


def chat_report(kb):
    try:
        r = report(kb)
        c = r["counts"]
        lines = [f"已只读检查 {c['total']} 条知识，未改动原文或分类。",
                 f"正文重复 {c['same']} 组，同名异文 {c['conflict']} 组，疑似相近 {c['near']} 对。",
                 f"{c['clean']} 条可清洗，{c['organize']} 条有归类或标签建议。"]
        if c["protected"] or c["skipped"]:
            lines.append(f"受保护或不适合自动处理 {c['protected']} 条，未完整检查 {c['skipped']} 条。")
        lines.append("在「知识库 → 整理与清洗」逐条比对、预览和确认，也可以撤回最近一次处理。")
        return "\n\n".join(lines), c
    except Exception as exc:
        log.warning("知识体检未完成 type=%s", type(exc).__name__)
        return "知识库检查未完成，没有修改任何条目。请稍后重试。", None


def preview(kb, kid, mode):
    e = kb.get(kid)
    if not e or _protected(e):
        raise ValueError("条目已变化或需要人工处理，请重新检查")
    raw = _version(kb, e)
    if mode == "clean":
        after = {"content": _clean(e["content"])[0]}
    elif mode == "organize":
        after = _organize(e)
    elif mode == "undo":
        archive = _snapshot(kb, raw)
        if not archive.is_file() or archive.is_symlink():
            raise ValueError("当前版本没有可撤回的处理")
        meta, body = parse_front_matter(archive.read_text(encoding="utf-8"))
        if meta.get("id") != kid or meta.get("title") != e["title"]:
            raise ValueError("历史版本与条目不匹配")
        after = {k: meta.get(k, [] if k == "tags" else "") for k in _FIELDS}
        after["content"] = body.strip()
    else:
        raise ValueError("未知处理方式")
    after = {k: v for k, v in after.items() if v != e.get(k)}
    if not after:
        raise ValueError("该条目已无需处理，请刷新列表")
    return {"id": kid, "mode": mode, "title": e["title"], "revision": _hash(raw),
            "before": {k: e.get(k) for k in after}, "after": after}


def revise(kb, plan):
    """调用者在知识写锁内重新计算并验证预览。先存完整版本，再发布正文及索引。"""
    kid, changes = plan["id"], plan["after"]
    current = kb.get(kid)
    raw = _version(kb, current)
    if _hash(raw) != plan["revision"] or kb._load_index().get(kid) != kb._index[kid]:
        raise ValueError("条目已变更，请重新预览")
    path = Path(current["path"])
    header, body = parse_front_matter(raw)
    header.update({k: v for k, v in changes.items() if k in _FIELDS})
    header["updated_at"] = datetime.now().isoformat(timespec="microseconds")
    body = changes.get("content", body.strip())
    target = path
    if "category" in changes:
        folder = kb.domain_dir / _sanitize_filename(header["category"], 40)
        if (not folder.resolve().is_relative_to(kb.domain_dir.resolve())
                or header["category"] not in kb.categories_dict() and header["category"] != "未整理"):
            raise ValueError("分类已变化，请重新预览")
        target = folder / path.name
        if target != path and target.exists():
            raise ValueError("目标分类存在同名文件，没有覆盖")
    text = build_front_matter(header) + "\n\n" + body + "\n"
    # 保留源文件里的全部字段。遇到无法无损往返的旧格式时保守退出。
    parsed, checked_body = parse_front_matter(text)
    if parsed != header or checked_body.strip() != body:
        raise ValueError("文件格式需要人工核对")
    archive = _snapshot(kb, text)
    if plan["mode"] == "undo":
        archive = archive.with_name(archive.name.replace(".v1.md", ".v2.md"))
    _atomic_write(archive, raw, create_only=True)
    previous = kb._index[kid]
    published = index_saved = False
    try:
        _atomic_write(target, text, create_only=target != path)
        published = True
        kb._index[kid] = {**previous, **kb._entry_from_file(kid, target, parsed, body)}
        kb._save_index()
        index_saved = True
        actual = kb.get(kid)
        if (_version(kb, actual) != text or kb._load_index().get(kid) != kb._index[kid]
                or any(actual.get(k) != v for k, v in changes.items())):
            raise RuntimeError("写后回读不一致")
        if target != path:
            path.unlink()
        return actual
    except Exception:
        kb._index[kid] = previous
        if published:
            if target == path:
                _atomic_write(path, raw)
            else:
                target.unlink()
        if index_saved:
            kb._save_index()
        if path.read_text(encoding="utf-8") == raw and kb._load_index().get(kid) == previous:
            archive.unlink(missing_ok=True)
        raise


def reindex(retrieval, item):
    kid = item["id"]
    try:
        retrieval.add_entry(kid)
        cached = retrieval._cache.get(kid, {})
        return (kid in retrieval.store.ids() and cached.get("content") == item["content"]
                and cached.get("updated_at") == item["updated_at"])
    except Exception as exc:
        retrieval._cache.pop(kid, None)
        log.warning("检索更新未核实 type=%s", type(exc).__name__)
        return False
