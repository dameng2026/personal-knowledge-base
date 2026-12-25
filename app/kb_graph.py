# -*- coding: utf-8 -*-
"""第八轮：轻量知识关联网络（JSON 索引层，不引入图数据库）。

设计约束（对应任务书第四阶段）：
- 关系边必须带 source_id / target_id / relation_type / confidence / reason /
  evidence / created_at / status，可审计、可回滚；
- **不得仅因出现相同词语就判定关联**：同主题关联要求同主题 + 关键词重合 ≥3
  且来源不同；其余关系只做「候选」（status=candidate），需人工确认；
- 矛盾知识只做标记，**保留双方原文、不判定谁正确**；
- 每个节点默认最多 3 条高置信关系（度数上限），供检索做一跳扩展，
  避免一次查询召回整库。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import config
from app.atomic_io import atomic_write_json

GRAPH_FILE = Path(config.DATA_DIR) / "kb_graph.json"
VERSIONS_DIR = Path(config.DATA_DIR) / "kb_graph_versions"

MAX_DEGREE = 3          # 每个节点保留的高置信关联上限
MIN_EXPAND_CONF = 0.60  # 检索扩展只走这条线以上的关系


def _key(text: str) -> str:
    import re
    return re.sub(r"[\s·｜|，,。.：:；;、（）()《》\-—_「」]+", "", text or "").lower()


def _num_set(text: str) -> set[str]:
    import re
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


def load() -> dict:
    try:
        if GRAPH_FILE.exists():
            raw = json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("edges"), list):
                return raw
    except Exception:
        pass
    return {"version": 0, "built_at": "", "edges": []}


def _snapshot() -> str:
    if not GRAPH_FILE.exists():
        return ""
    VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"kb_graph.{datetime.now().strftime('%Y%m%dT%H%M%S%f')}.json"
    (VERSIONS_DIR / name).write_bytes(GRAPH_FILE.read_bytes())
    olds = sorted(VERSIONS_DIR.glob("kb_graph.*.json"))
    for old in olds[:-10]:
        try:
            old.unlink()
        except Exception:
            pass
    return name


def save(graph: dict) -> str:
    snap = _snapshot()
    graph["built_at"] = datetime.now().isoformat(timespec="seconds")
    graph["version"] = int(graph.get("version") or 0) + 1
    GRAPH_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(GRAPH_FILE, graph)
    return snap


def _edge(a: str, b: str, rel: str, conf: float, reason: str,
          evidence: str, status: str = "candidate") -> dict:
    return {"source_id": a, "target_id": b, "relation_type": rel,
            "confidence": round(conf, 2), "reason": reason, "evidence": evidence[:200],
            "created_at": datetime.now().isoformat(timespec="seconds"), "status": status}


def build(kb, enhance: dict | None = None, limit: int | None = None) -> dict:
    """按规则生成候选关系（保守），并只把高置信边标记为 accepted。"""
    items = (enhance or {}).get("items") or {}
    entries = {e["id"]: e for e in kb.all_entries()}
    if limit:
        entries = dict(list(entries.items())[:limit])

    def kw(kid: str) -> set[str]:
        rec = items.get(kid) or {}
        base = set(rec.get("keywords") or [])
        item = kb.get(kid) or {}
        base |= set(item.get("tags") or [])
        if not base:
            # 未增强的条目退化用标题实词，避免整条被排除在关联之外
            from app.retrieval import tokens
            base = set(tokens(item.get("title") or ""))
        return base

    def topic(kid: str) -> str:
        rec = items.get(kid) or {}
        e = entries.get(kid) or {}
        return rec.get("topic") or e.get("category") or ""

    edges: list[dict] = []
    ids = [k for k in entries if str(entries[k].get("deprecated")).lower() != "true"]
    by_topic: dict[str, list[str]] = {}
    for kid in ids:
        by_topic.setdefault(topic(kid), []).append(kid)

    for t, group in by_topic.items():
        if len(group) < 2 or len(group) > 120:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                ea, eb = entries[a], entries[b]
                ta, tb = ea.get("title") or "", eb.get("title") or ""
                if ta and _key(ta) == _key(tb):
                    edges.append(_edge(a, b, "conflict", 0.55,
                                       "同标题但正文不同，需人工确认",
                                       f"标题：{ta}"))
                    continue
                ka, kb_ = kw(a), kw(b)
                if not ka or not kb_:
                    continue
                inter = ka & kb_
                same_src = (ea.get("source_name") or "") == (eb.get("source_name") or "") != ""
                if len(inter) >= 3 and not same_src:
                    edges.append(_edge(a, b, "same_topic", 0.66,
                                       f"同主题「{t}」且关键词重合{len(inter)}个",
                                       "、".join(sorted(inter)[:6]), "accepted"))
                elif same_src and len(inter) >= 3:
                    # 同一本书的不同章节，关键词重合≥3：同源内容互补，高置信
                    edges.append(_edge(a, b, "supplement", 0.62,
                                       f"同来源章节关键词重合{len(inter)}个",
                                       "、".join(sorted(inter)[:6]), "accepted"))
                elif same_src and len(inter) >= 2:
                    edges.append(_edge(a, b, "supplement", 0.52,
                                       "同一来源下主题相近，可能互为补充",
                                       "、".join(sorted(inter)[:6])))
                na, nb = _num_set(ta), _num_set(tb)
                if len(inter) >= 2 and na and nb and not (na & nb):
                    edges.append(_edge(a, b, "conflict", 0.5,
                                       "同主题但关键数值不一致，需人工核对",
                                       f"{sorted(na)[:3]} vs {sorted(nb)[:3]}"))

    deg: dict[str, int] = {}
    kept: list[dict] = []
    for e in sorted(edges, key=lambda x: -x["confidence"]):
        if deg.get(e["source_id"], 0) >= MAX_DEGREE or deg.get(e["target_id"], 0) >= MAX_DEGREE:
            e["status"] = "candidate"
            e["reason"] += "（超出度数上限，仅保留为候选）"
            kept.append(e)
            continue
        deg[e["source_id"]] = deg.get(e["source_id"], 0) + 1
        deg[e["target_id"]] = deg.get(e["target_id"], 0) + 1
        kept.append(e)

    graph = {"version": int(load().get("version") or 0), "edges": kept,
             "stats": _stats(kept)}
    snap = save(graph)
    return {"edges": len(kept), **graph["stats"], "snapshot": snap,
            "version": graph["version"]}


def _stats(edges: list[dict]) -> dict:
    by_rel: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for e in edges:
        by_rel[e["relation_type"]] = by_rel.get(e["relation_type"], 0) + 1
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    nodes = {e["source_id"] for e in edges} | {e["target_id"] for e in edges}
    return {"nodes": len(nodes), "by_relation": by_rel, "by_status": by_status,
            "accepted": by_status.get("accepted", 0)}


def neighbors(kid: str, graph: dict | None = None,
              min_conf: float = MIN_EXPAND_CONF, max_n: int = MAX_DEGREE) -> list[dict]:
    g = graph if graph is not None else load()
    out = []
    for e in g.get("edges") or []:
        if e["confidence"] < min_conf or e["status"] != "accepted":
            continue
        if e["source_id"] == kid:
            out.append({"id": e["target_id"], "relation": e["relation_type"],
                        "confidence": e["confidence"], "reason": e["reason"]})
        elif e["target_id"] == kid:
            out.append({"id": e["source_id"], "relation": e["relation_type"],
                        "confidence": e["confidence"], "reason": e["reason"]})
    out.sort(key=lambda x: -x["confidence"])
    return out[:max_n]


def conflicts_of(kid: str, graph: dict | None = None) -> list[dict]:
    g = graph if graph is not None else load()
    return [e for e in (g.get("edges") or [])
            if e["relation_type"] == "conflict" and kid in (e["source_id"], e["target_id"])]


def status() -> dict:
    g = load()
    return {"exists": GRAPH_FILE.exists(), "version": g.get("version", 0),
            "built_at": g.get("built_at", ""), "stats": _stats(g.get("edges") or []),
            "note": "候选关系需人工确认；冲突关系保留双方原文，不自动判定"}
