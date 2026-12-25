"""Read-only visual projection of the personal KB. Never writes to the retrieval graph."""
from collections import defaultdict

from app.kb_graph import MIN_EXPAND_CONF
from app.retrieval import RetrievalIndex


def _similar_notes(nodes, store):
    """Use existing BGE embeddings only. No model calls, persistence or retrieval changes."""
    if store is None or "bge" not in str(store.meta.get("embedding_backend", "")).lower():
        return
    np = store._numpy
    if np is None:
        return
    ids = sorted(k for k in nodes if store.data.get(k, {}).get("e"))
    # Bound CPU and memory on the single-worker personal instance.
    if not 2 <= len(ids) <= 3000:
        return
    try:
        matrix = np.asarray([store.data[k]["e"] for k in ids], dtype=np.float32)
    except (KeyError, TypeError, ValueError):
        return
    if matrix.ndim != 2:
        return
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)
    for start in range(0, len(ids), 128):
        sims = matrix[start:start+128] @ matrix.T
        for i, row in enumerate(sims, start):
            row[i] = -1
            k = min(len(ids)-1, 4)
            for j in np.argpartition(-row, k-1)[:k]:
                if row[j] >= .74:
                    yield float(row[j]), *sorted((ids[i], ids[j]))


def project(entries, graph, store=None):
    # Only expose metadata needed for discovery. Fetch original notes on demand.
    nodes = {}
    for row in entries:
        if str(row.get("deprecated")).lower() == "true":
            continue
        explicit = row.get("importance")
        try:
            explicit = float(explicit)
        except (TypeError, ValueError):
            pass
        base = RetrievalIndex._importance({**row, "importance": explicit}, row.get("source_type"))
        nodes[row["id"]] = dict(id=row["id"], title=row.get("title") or "无标题",
                                category=row.get("category") or "未分类",
                                source=row.get("source_name") or "", tags=row.get("tags") or [],
                                base=round(100 * base), manual=explicit not in (None, ""),
                                verified=0, clues=0)
    edges, conflicts = {}, []
    excluded = set()
    for item in graph.get("edges", []):
        a, b = item.get("source_id"), item.get("target_id")
        if a not in nodes or b not in nodes or a == b:
            continue
        key = tuple(sorted((a, b)))
        kind = item.get("relation_type")
        if item.get("status") in ("rejected", "deleted"):
            excluded.add(key)
            continue
        if kind == "conflict":
            excluded.add(key)
            conflicts.append(dict(a=a, b=b, reason=item.get("reason") or "需要核对"))
        elif item.get("status") == "accepted" and item.get("confidence", 0) >= MIN_EXPAND_CONF:
            edges[key] = dict(a=a, b=b, verified=True, reason=item.get("reason") or "高置信关联",
                              evidence=item.get("evidence", "")[:160], confidence=item["confidence"])
    for key in excluded:
        edges.pop(key, None)

    # Display-only suggestions are explicitly separate from accepted links.
    for sim, a, b in sorted(_similar_notes(nodes, store), reverse=True):
        if (a, b) in edges or (a, b) in excluded:
            continue
        if max(nodes[a]["clues"], nodes[b]["clues"]) >= 4 or min(nodes[a]["clues"], nodes[b]["clues"]) >= 2:
            continue
        edges[a, b] = dict(a=a, b=b, verified=False, reason="内容相近 · 向量相似度 %.2f" % sim)
        nodes[a]["clues"] += 1
        nodes[b]["clues"] += 1

    # Sparse browsing hints. Not evidence of causation and never used by retrieval.
    groups = defaultdict(list)
    for key in sorted(nodes):
        n = nodes[key]
        for tag in sorted(set(n["tags"])):
            if tag.strip():
                groups["共同标签", tag].append(key)
        if n["source"] not in ("", "手动导入", "文件导入", "未整理", "个人档案", "对话", "对话(精炼)"):
            groups["共同来源", n["source"]].append(key)
    for (label, value), members in sorted(groups.items()):
        # Very broad groups are poor hints. Bound edge count even for dense tags.
        if len(members) > 80:
            continue
        for i, a in enumerate(members):
            for b in members[i+1:i+4]:
                if (a, b) in edges or (a, b) in excluded:
                    continue
                if max(nodes[a]["clues"], nodes[b]["clues"]) >= 5:
                    continue
                edges[a, b] = dict(a=a, b=b, verified=False, reason=f"{label} · {value}")
                nodes[a]["clues"] += 1
                nodes[b]["clues"] += 1
    for edge in edges.values():
        if edge["verified"]:
            for k in ("a", "b"):
                nodes[edge[k]]["verified"] += 1
    for n in nodes.values():
        n["score"] = n["base"] if n["manual"] else round(n["base"] * .7 + min(3, n["verified"]) * 10)
    return dict(nodes=list(nodes.values()), edges=list(edges.values()), conflicts=conflicts)

