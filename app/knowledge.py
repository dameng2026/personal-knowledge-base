# -*- coding: utf-8 -*-
"""知识库引擎：Markdown 文件存储（人类可读可改）+ 全局索引 + 关键词分类。

分类体系是动态的：存于 categories.json（人类可编辑），首次启动以 config.
CATEGORY_KEYWORDS 播种。AI / 前端可增删改查分类。
"""
from __future__ import annotations
import functools
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

import config
from app.logging_util import get_logger

log = get_logger()

# 模块级锁：保护对 _index 与知识库文件的并发写（后台同步 worker 与 web 请求串行化）
# 用 RLock：rename/delete_category 内部会再次调用 update 等写方法，需要可重入。
_KB_LOCK = threading.RLock()


def _kb_write_lock(fn):
    """装饰器：在 _KB_LOCK 下执行写操作，串行化后台同步 worker 与 web 请求对知识库的写入。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _KB_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def _atomic_write(path, text: str, *, create_only: bool = False):
    """先写同目录临时文件，新增时独占发布，更新时原子替换。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    handle = open(tmp, "x", encoding="utf-8")
    try:
        with handle as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if create_only:
            # 只在目标不存在时发布完整文件，避免存在性检查与落盘之间覆盖同名文件。
            os.link(tmp, path)
        else:
            os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            log.warning("临时文件清理失败: %s", tmp.name)


FRONT_MATTER_KEYS = [
    "id", "title", "category", "source", "created_at", "updated_at", "tags", "domain",
    "type", "deprecated", "source_type", "source_name", "created_by", "images", "importance",
]

# 历史版本文件名：<主文件名>.v<YYYYMMDDTHHMMSS>.md（update() 留档时生成，不参与检索与索引）
VERSION_FILE_RE = re.compile(r"\.v[0-9T]+$")

# 来源对象类型（用于「来源树」聚合与模型大脑身份代入）
SOURCE_TYPES = ["book", "person", "company", "self", "enterprise"]
SOURCE_TYPE_LABELS = {
    "book": "书籍", "person": "人物", "company": "企业",
    "self": "个人档案", "enterprise": "企业数据",
}


def _infer_source_type(source: str = "", tags: list | None = None) -> str:
    """从 source 描述 / tags 推断来源对象类型；无法推断时返回 'other'。"""
    text = f"{source} {','.join(tags or [])}"
    if not source and not tags:
        return "other"
    if "《" in source and "》" in source:
        return "book"
    for kw in ("人物", "传记", "画像", "生平"):
        if kw in text:
            return "person"
    for kw in ("企业", "公司", "上市公司", "研报", "集团"):
        if kw in text:
            return "company"
    for kw in ("个人", "我的", "档案", "现状", "规划", "记录", "生活记录", "信息"):
        if kw in text:
            return "self"
    # 对话/系统来源：个人版归「个人档案」；企业版归「企业数据」
    # （企业版对话沉淀的是全员共享的企业知识，不应落入「个人档案」抽屉）
    if re.search(r"对话|系统|文件导入|导入|用户", source or ""):
        return "enterprise" if config.IS_ENTERPRISE else "self"
    for kw in ("企业管理", "经营数据", "组织", "财务数据"):
        if kw in text:
            return "enterprise"
    return "other"


def _infer_source_name(source: str = "", source_type: str = "other") -> str:
    """从 source 提取来源对象名；书籍取书名，个人档案统一为「个人档案」。"""
    if source_type == "self":
        return "个人档案"
    m = re.search(r"《(.+?)》", source)
    if m:
        return m.group(1)
    return source.strip() or "未整理"


def normalize_images(value) -> list:
    """规整图片列表：保留最多 9 个位置，空位为 None，末尾空位裁掉。

    每个有效图片为 {"url": "/api/knowledge/image/...", "label": "产品正面图"}。
    位置索引对应产品图的默认槽位（0-4 为五个默认图，5-8 为追加图）。
    """
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:9]:
        if isinstance(item, dict) and item.get("url"):
            out.append({"url": str(item["url"]), "label": str(item.get("label") or "")})
        else:
            out.append(None)
    while out and out[-1] is None:
        out.pop()
    return out


def is_product_entry(entry: dict, content: str = "") -> bool:
    """判断一条知识是否属于「产品」条目（用于决定是否显示产品图片上传区）。

    企业版产品报价条目通常以分类「产品报价·xxx」组织；也兼容正文含「品名」、
    标题带「产品详情」或正文同时出现多个产品字段（规格/口味/净含量等）的条目。
    规则/规范类标题不按产品处理，避免把回复格式规则误判成产品。
    """
    title = (entry.get("title") or "").strip()
    category = (entry.get("category") or "").strip()
    source_name = (entry.get("source_name") or "").strip()
    text = content or ""
    if "产品" in category or "产品详情" in title:
        return True
    if source_name and "产品" in source_name and "规则" not in title:
        return True
    if text and ("品名" in text or "产品名称" in text):
        return True
    if "产品" in title and not any(w in title for w in
                                  ("规则", "规范", "方法", "策略", "格式", "提示词", "知识库")):
        return True
    if text:
        fields = ("规格", "口味", "净含量", "保质期", "出厂价", "快递到岸价", "包装")
        if sum(1 for k in fields if k in text) >= 4:
            return True
    return False


# ---------------- 动态分类存储 ----------------
def _seed_categories() -> dict:
    """从 config.CATEGORY_KEYWORDS 播种默认分类（含兜底分类）。"""
    now = datetime.now().isoformat(timespec="seconds")
    cats = {name: {"keywords": list(kws), "created_at": now, "updated_at": now}
            for name, kws in config.CATEGORY_KEYWORDS.items()}
    cats.setdefault(config.DEFAULT_CATEGORY, {"keywords": [], "created_at": now, "updated_at": now})
    return cats


def _load_category_store() -> dict:
    """加载 categories.json；不存在或损坏时用默认分类播种。"""
    if config.CATEGORY_STORE_FILE.exists():
        try:
            store = json.loads(config.CATEGORY_STORE_FILE.read_text(encoding="utf-8"))
            if isinstance(store, dict):
                store.setdefault(config.DEFAULT_CATEGORY,
                                 {"keywords": [], "created_at": datetime.now().isoformat(timespec="seconds"),
                                  "updated_at": datetime.now().isoformat(timespec="seconds")})
                return store
        except Exception:
            log.warning("categories.json 损坏，已重建默认分类")
    return _seed_categories()


def _save_category_store():
    _atomic_write(config.CATEGORY_STORE_FILE,
                  json.dumps(_CATEGORY_STORE, ensure_ascii=False, indent=2))


# 全局分类表：name -> {keywords, created_at, updated_at}（进程内唯一实例共享）
_CATEGORY_STORE = _load_category_store()


def reset_category_store():
    """重置分类为 config 默认（清空自定义分类并重建 categories.json）。"""
    global _CATEGORY_STORE
    _CATEGORY_STORE = _seed_categories()
    _save_category_store()
    log.info("分类已重置为默认")


def parse_front_matter(text: str) -> tuple[dict, str]:
    """解析 YAML 风格 front matter（简单 key: value 行，避免额外依赖）。"""
    meta = {}
    body = text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key == "tags":
                    val = [t.strip() for t in val.split(",") if t.strip()]
                elif key == "images":
                    try:
                        val = normalize_images(json.loads(val))
                    except Exception:
                        val = []
                meta[key] = val
        body = m.group(2)
    return meta, body


def build_front_matter(meta: dict) -> str:
    lines = ["---"]
    for k, v in meta.items():
        if k == "tags" and isinstance(v, list):
            v = ", ".join(v)
        elif k == "images":
            # 单行 JSON，避免破坏简易 front matter 的「key: value」结构
            v = json.dumps(normalize_images(v), ensure_ascii=False)
        lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines)


def category_names() -> list[str]:
    """当前全部分类名（含兜底分类）。"""
    return list(_CATEGORY_STORE)


def classify(text: str) -> str:
    """关键词匹配分类（基于动态分类表），返回命中次数最多的分类，默认'其他'。"""
    scores = {cat: sum(1 for kw in cfg.get("keywords", []) if kw in text)
              for cat, cfg in _CATEGORY_STORE.items()}
    best = max(scores, key=lambda c: scores[c]) if scores else config.DEFAULT_CATEGORY
    return best if scores.get(best, 0) > 0 else config.DEFAULT_CATEGORY


# AI 口头语/占位标题黑名单：入库时命中即回退为内容首行摘要，避免污染知识库
TITLE_PLACEHOLDERS = {
    "已录入知识库", "已保存", "已记录", "已录入", "新条目", "无标题", "待定",
    "新知识", "知识条目", "未命名", "已添加", "保存成功", "已更新", "已删除",
}


def normalize_title(title: str | None, content: str = "") -> str:
    """标题规范化：拒绝占位词标题，回退为内容首行摘要；剥离 Markdown 前缀与路径残迹。"""
    t = (title or "").strip()
    # 剥离末尾句读（如「已录入知识库。」→「已录入知识库」），确保命中占位词黑名单
    t_norm = t.strip("。.!！?？")
    if not t_norm or t_norm in TITLE_PLACEHOLDERS or t_norm.lower() == "untitled":
        first = next((ln.strip() for ln in content.strip().splitlines() if ln.strip()), "")
        # 回退到正文首行时同样要剥离 Markdown 标记，否则标题与文件名会出现「# 」
        first = first.lstrip("#>*- ").strip()
        return first[:30] if first else "未命名"
    t = (t_norm.lstrip("#").strip().splitlines() or [""])[0].strip()
    return t[:60] or "未命名"


def clean_content(text: str) -> str:
    """入库前内容清洗：统一换行、折叠连续空行、去除完全重复的连续行。

    只做确定性、无损的清洗（不删减语义；语义提炼由上游 LLM/模型完成），
    避免知识库堆积空白与重复段落污染检索与注入。
    """
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out, prev = [], None
    for ln in text.split("\n"):
        s = ln.rstrip()
        if not s.strip():
            if out and out[-1] == "":
                continue
            out.append("")
            prev = None
        else:
            if s == prev:
                continue
            out.append(s)
            prev = s
    while out and out[0] == "":
        out.pop(0)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def extract_code_blocks(text: str) -> list[str]:
    return re.findall(r"```python\s*\n(.*?)```", text, re.S)


def _sanitize_filename(name: str, max_len: int = 60) -> str:
    """清洗文件名：去除 Windows/Unix 非法字符，压缩空白并截断过长标题。"""
    name = re.sub(r'[\\/:*?"<>|]', '_', name.strip())
    name = re.sub(r'\s+', ' ', name)
    name = name.strip(' ._')
    return name[:max_len].rstrip(' ._') or 'untitled'


class KnowledgeBase:
    """知识库：以文件系统为主存储，index.json 为全局索引。"""

    def __init__(self):
        self.root = config.KNOWLEDGE_BASE_DIR
        self.domain_dir = self.root / config.DOMAIN
        self.domain_dir.mkdir(parents=True, exist_ok=True)
        for cat in _CATEGORY_STORE:
            (self.domain_dir / cat).mkdir(exist_ok=True)
        self._index: dict[str, dict] = self._load_index()

    # ---------- 分类管理 ----------
    def categories(self) -> list[dict]:
        """全部分类（含关键词与条目数），按条目数降序。"""
        counts = {}
        for e in self._index.values():
            counts[e["category"]] = counts.get(e["category"], 0) + 1
        names = set(_CATEGORY_STORE) | set(counts)
        out = []
        for name in names:
            cfg = _CATEGORY_STORE.get(name, {})
            out.append({
                "name": name,
                "keywords": cfg.get("keywords", []),
                "removable": name in _CATEGORY_STORE and name != config.DEFAULT_CATEGORY,
                "count": counts.get(name, 0),
                "created_at": cfg.get("created_at"),
                "updated_at": cfg.get("updated_at"),
            })
        return sorted(out, key=lambda c: (-c["count"], c["name"]))

    # ---------- 来源对象 / 概览统计 ----------
    def source_overview(self) -> dict:
        """来源树概览：按来源对象类型 -> 对象名 聚合，返回统计面板数据。"""
        tree = {}      # type -> {name: {count, entries}}
        type_counts = {}  # type -> count
        total = len(self._index)
        for e in self._index.values():
            st = e.get("source_type") or _infer_source_type(e.get("source", ""), e.get("tags", []))
            if st == "other":
                # 「其他」来源无明确对象，按知识库分类聚类，便于浏览（职业/投资/金融…）
                nm = e.get("category") or "未整理"
            else:
                nm = e.get("source_name") or _infer_source_name(e.get("source", ""), st)
            node = tree.setdefault(st, {})
            obj = node.setdefault(nm, {"count": 0, "entries": []})
            obj["count"] += 1
            obj["entries"].append(e["id"])
            type_counts[st] = type_counts.get(st, 0) + 1
        # 按对象条目数降序返回，附类型标签
        result = {}
        for st, objs in tree.items():
            result[st] = {
                "label": SOURCE_TYPE_LABELS.get(st, st),
                "count": type_counts.get(st, 0),
                "objects": [
                    {"name": nm, "count": v["count"], "entries": v["entries"]}
                    for nm, v in sorted(objs.items(), key=lambda x: -x[1]["count"])
                ],
            }
        return {"total": total, "types": result, "order": [*SOURCE_TYPES, "other"]}

    def type_stats(self) -> list[dict]:
        """条目类型分布统计（思维/方法/技巧/原则/档案...）。"""
        counts: dict[str, int] = {}
        for e in self._index.values():
            t = e.get("type") or "未分类"
            counts[t] = counts.get(t, 0) + 1
        return sorted([{"type": t, "count": c} for t, c in counts.items()],
                      key=lambda x: -x["count"])

    def create_category(self, name: str, keywords: list | None = None) -> dict:
        """新建分类（同时创建目录）。重名/空名/非法字符抛 ValueError。"""
        name = (name or "").strip()
        if not name:
            raise ValueError("分类名不能为空")
        if name in _CATEGORY_STORE:
            raise ValueError(f"分类「{name}」已存在")
        if any(ch in name for ch in '\\/:*?"<>|'):
            raise ValueError("分类名包含非法字符，请勿使用 \\ / : * ? \" < > |")
        now = datetime.now().isoformat(timespec="seconds")
        # 先建目录成功再改状态，避免失败残留脏分类
        (self.domain_dir / name).mkdir(parents=True, exist_ok=True)
        _CATEGORY_STORE[name] = {"keywords": keywords or [],
                                 "created_at": now, "updated_at": now}
        _save_category_store()
        log.info("新建分类: %s", name)
        return self.categories_dict()[name]

    @_kb_write_lock
    def rename_category(self, old: str, new: str) -> bool:
        """重命名分类：迁移目录与全部条目。兜底分类「其他」不可重命名。"""
        old = (old or "").strip()
        new = (new or "").strip()
        if old not in _CATEGORY_STORE or old == config.DEFAULT_CATEGORY:
            raise ValueError(f"分类「{old}」不存在或不可重命名")
        if not new or new == old:
            raise ValueError("新分类名无效")
        if new in _CATEGORY_STORE:
            raise ValueError(f"分类「{new}」已存在")
        if any(ch in new for ch in '\\/:*?"<>|'):
            raise ValueError("新分类名包含非法字符，请勿使用 \\ / : * ? \" < > |")
        cfg = _CATEGORY_STORE.pop(old)
        cfg["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _CATEGORY_STORE[new] = cfg
        (self.domain_dir / new).mkdir(parents=True, exist_ok=True)
        moved = 0
        for e in list(self._index.values()):
            if e["category"] == old:
                self.update(e["id"], category=new)
                moved += 1
        old_dir = self.domain_dir / old
        if old_dir.exists():
            try:
                old_dir.rmdir()
            except OSError:
                pass
        _save_category_store()
        log.info("重命名分类: %s -> %s（迁移 %s 条）", old, new, moved)
        return True

    @_kb_write_lock
    def delete_category(self, name: str, move_to: str | None = None) -> bool:
        """删除分类：其条目迁移到 move_to（默认兜底分类）。兜底分类不可删除。"""
        name = (name or "").strip()
        if name not in _CATEGORY_STORE or name == config.DEFAULT_CATEGORY:
            raise ValueError(f"分类「{name}」不存在或不可删除")
        target = move_to or config.DEFAULT_CATEGORY
        if target not in _CATEGORY_STORE:
            target = config.DEFAULT_CATEGORY
        moved = 0
        for e in list(self._index.values()):
            if e["category"] == name:
                self.update(e["id"], category=target)
                moved += 1
        del _CATEGORY_STORE[name]
        d = self.domain_dir / name
        if d.exists():
            try:
                d.rmdir()
            except OSError:
                pass
        _save_category_store()
        log.info("删除分类: %s（迁移 %s 条 -> %s）", name, moved, target)
        return True

    def categories_dict(self) -> dict[str, dict]:
        """分类名 -> 配置（含关键词）。"""
        return _CATEGORY_STORE

    # ---------- 索引 ----------
    def _load_index(self) -> dict:
        if config.INDEX_FILE.exists():
            try:
                return json.loads(config.INDEX_FILE.read_text(encoding="utf-8"))
            except Exception:
                log.warning("index.json 损坏，已重建")
        return {}

    def _save_index(self):
        _atomic_write(config.INDEX_FILE,
                      json.dumps(self._index, ensure_ascii=False, indent=2))

    def audit_consistency(self, limit: int = 50) -> dict:
        """索引 ↔ Markdown 一致性检查（只读，不改数据）：用于巡检与备份前校验。"""
        missing_files, orphan_files, bad_front = [], [], []
        for kid, e in list(self._index.items()):
            fp = self.root / (e.get("file") or "")
            if not (e.get("file") and fp.exists()):
                missing_files.append({"id": kid, "file": e.get("file")})
                continue
            try:
                meta, _ = parse_front_matter(fp.read_text(encoding="utf-8"))
            except Exception as ex:
                bad_front.append({"id": kid, "error": str(ex)[:120]})
                continue
            if (meta.get("id") or fp.stem) != kid:
                bad_front.append({"id": kid, "front_id": meta.get("id")})
        for f in self.root.rglob("*.md"):
            if f.name.startswith(".") or re.search(r"\.v[0-9T]+\.md$", f.name):
                continue
            try:
                meta, _ = parse_front_matter(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("deprecated"):
                continue
            kid = meta.get("id") or f.stem
            if kid not in self._index:
                orphan_files.append(str(f.relative_to(self.root)).replace("\\", "/"))
        ok = not (missing_files or bad_front)
        return {"ok": ok, "index_entries": len(self._index),
                "missing_files": missing_files[:limit], "bad_front_matter": bad_front[:limit],
                "orphan_files": orphan_files[:limit],
                "counts": {"missing_files": len(missing_files), "bad_front_matter": len(bad_front),
                           "orphan_files": len(orphan_files)}}

    # ---------- 扫描同步 ----------
    @_kb_write_lock
    def scan(self) -> dict:
        """只读扫描：新增文件入索引、删除文件出索引。

        第七轮修正（对应「扫描不得产生数据副作用」）：
          * 只读文件，绝不改写 md（不改正文/元数据/分类/标签/时间戳，不产生历史版本）；
          * 显式跳过 `.v<时间戳>.md` 历史版本与 deprecated 条目，历史版本永不进检索；
          * 同一 id 出现多个主文件时按 (updated_at, 文件 mtime) 取最新，冲突只报告不修改；
          * front matter 缺 updated_at/created_at 时回退用**文件 mtime**（稳定值），
            不再用 now()，避免每次扫描都刷新索引时间戳造成「数据版本漂移」；
          * 索引无实质变化时不落盘，连续扫描结果完全一致。
        """
        added, updated, removed, conflicts = 0, 0, 0, []
        by_id: dict[str, list] = {}
        for f in self.root.rglob("*.md"):
            if f.name.startswith(".") or VERSION_FILE_RE.search(f.stem):
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except Exception:
                continue
            meta, body = parse_front_matter(text)
            if meta.get("deprecated"):
                continue
            kid = meta.get("id") or f.stem
            by_id.setdefault(kid, []).append((f, meta, body))
        seen = set()
        for kid, group in by_id.items():
            group.sort(key=lambda x: (str(x[1].get("updated_at") or ""),
                                      x[0].stat().st_mtime), reverse=True)
            f, meta, body = group[0]
            if len(group) > 1:
                conflicts.append({
                    "id": kid, "chosen": str(f.relative_to(self.root)).replace("\\", "/"),
                    "others": [str(g[0].relative_to(self.root)).replace("\\", "/")
                               for g in group[1:]],
                    "reason": "同一 id 出现在多个主文件中（已按 newest 取用，需人工合并）",
                })
            seen.add(kid)
            desired = self._entry_from_file(kid, f, meta, body)
            cur = self._index.get(kid)
            if cur is None:
                self._index[kid] = desired
                added += 1
            elif any(cur.get(k) != v for k, v in desired.items()):
                self._index[kid] = {**cur, **desired}
                updated += 1
        for kid in list(self._index):
            if kid not in seen:
                del self._index[kid]
                removed += 1
        changed = bool(added or updated or removed)
        if changed:
            self._save_index()
        stats = {"added": added, "updated": updated, "removed": removed,
                 "total": len(self._index), "conflicts": len(conflicts),
                 "index_written": changed, "conflict_detail": conflicts[:20]}
        log.info("知识库扫描完成: %s", {k: v for k, v in stats.items() if k != "conflict_detail"})
        return stats

    def _entry_from_file(self, kid: str, f, meta: dict, body: str) -> dict:
        """由文件内容推导索引条目（纯函数，除 stat 外无副作用）。"""
        mtime = datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")
        importance = meta.get("importance")
        if importance not in (None, ""):
            try:
                importance = float(importance)
            except (ValueError, TypeError):
                pass  # Keep legacy named levels such as “高”.
        cat = meta.get("category") or classify(body[:500])
        title = meta.get("title") or f.stem
        source_type = meta.get("source_type") or _infer_source_type(meta.get("source", ""), meta.get("tags"))
        source_name = meta.get("source_name") or _infer_source_name(meta.get("source", ""), source_type)
        images = normalize_images(meta.get("images"))
        is_product = is_product_entry(
            {"title": title, "category": cat, "source_name": source_name}, body)
        return {
            "id": kid,
            "title": title,
            "category": cat,
            "source": meta.get("source", "文件导入"),
            "source_type": source_type,
            "source_name": source_name,
            "type": meta.get("type", ""),
            **({"importance": importance} if importance not in (None, "") else {}),
            "created_at": meta.get("created_at") or mtime,
            "updated_at": meta.get("updated_at") or mtime,
            "tags": meta.get("tags", []),
            "created_by": meta.get("created_by", ""),
            "domain": meta.get("domain", config.DOMAIN),
            "file": str(f.relative_to(self.root)).replace("\\", "/"),
            "has_code": bool(extract_code_blocks(body)),
            "images": images,
            "is_product": is_product,
        }

    def manifest(self) -> dict:
        """只读数据清单：主知识 / 历史版本 / 归档 / 索引 / 孤儿 / 丢失 / 同 id 冲突。

        统计口径（第七轮确立）：
          * main_files      —— 参与检索的主知识文件（不含 .v 历史版本、不含 deprecated）
          * version_files   —— 历史版本文件（合法存在，不参与检索）
          * index_entries   —— 索引条目数（应等于 main_files 去重后的 id 数）
          * Markdown 总数 ≠ 索引条目数是**正常**的，差额由历史版本解释，不是错误。
        """
        import hashlib
        mains, versions, deprecated_files = [], [], []
        id_map: dict[str, list[str]] = {}
        for f in self.root.rglob("*.md"):
            if f.name.startswith("."):
                continue
            rel = str(f.relative_to(self.root)).replace("\\", "/")
            try:
                text = f.read_text(encoding="utf-8")
            except Exception:
                continue
            meta, body = parse_front_matter(text)
            if VERSION_FILE_RE.search(f.stem):
                versions.append(rel)
                continue
            if meta.get("deprecated"):
                deprecated_files.append(rel)
                continue
            kid = meta.get("id") or f.stem
            id_map.setdefault(kid, []).append(rel)
            mains.append({"id": kid, "file": rel,
                          "has_front_id": bool(meta.get("id")),
                          "content_md5": hashlib.md5(body.strip().encode("utf-8")).hexdigest(),
                          "meta_md5": hashlib.md5(
                              json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8")
                          ).hexdigest(),
                          "updated_at": meta.get("updated_at") or "",
                          "in_index": kid in self._index})
        idx = self._index
        idx_files = {(e.get("file") or "").replace("\\", "/") for e in idx.values()}
        idx_ids = set(idx)
        main_files = {m["file"] for m in mains}
        duplicates = [{"id": k, "files": v} for k, v in id_map.items() if len(v) > 1]
        # 孤儿 = 主文件存在但它的 id 不在索引（同 id 多文件里被选中的那个不算孤儿）
        orphan = sorted(m["file"] for m in mains if m["id"] not in idx_ids)
        return {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "index_entries": len(idx),
            "main_files": len(main_files),
            "unique_ids": len(id_map),
            "main_file_records": len(mains),
            "version_files": len(versions),
            "deprecated_files": len(deprecated_files),
            "markdown_total": len(main_files) + len(versions) + len(deprecated_files),
            "duplicate_ids": duplicates,
            "orphan_files": orphan,
            "missing_files": sorted(idx_files - main_files),
            "files_missing_id": sum(1 for m in mains if not m["has_front_id"]),
            "no_updated_at": [m["file"] for m in mains if not m["updated_at"]],
            "consistent": not duplicates and not orphan and not (idx_files - main_files)
                          and len(idx) == len(id_map),
        }

    # ---------- 增删改查 ----------
    @_kb_write_lock
    def add(self, content: str, category: str | None = None, source: str = "对话",
            title: str | None = None, tags: list | None = None,
            source_type: str | None = None, source_name: str | None = None,
            type: str | None = None, importance: float | None = None,
            created_by: str = "", *, preserve_content: bool = False) -> dict:
        if preserve_content:
            content = (content or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        else:
            content = clean_content(content or "")
        cat = category or classify(content)
        kid = uuid.uuid4().hex[:12]
        if kid in self._index:
            raise FileExistsError("知识条目 ID 已存在，请重试")
        title = normalize_title(title, content)
        now = datetime.now()
        stype = source_type or _infer_source_type(source, tags)
        meta = {
            "id": kid, "title": title, "category": cat, "source": source,
            "source_type": stype,
            "source_name": source_name or _infer_source_name(source, stype),
            "type": type or "",
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
            "tags": tags or [], "domain": config.DOMAIN,
            "created_by": (created_by or "").strip(),
            "images": [],
        }
        # 重要程度只在调用方显式给出时写入（不擅自给存量知识批量补默认值）
        if importance is not None:
            meta["importance"] = round(float(importance), 3)
        cat_dir = self.domain_dir / _sanitize_filename(cat, 40)
        cat_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{now:%Y-%m-%d}_{_sanitize_filename(title)}"
        fpath = cat_dir / f"{stem}.md"
        # 主文件名不得被 scan 当成历史版本，也不能复用其他索引条目的路径。
        if (VERSION_FILE_RE.search(stem) or fpath.exists()
                or any(self._entry_path(e) == fpath for e in self._index.values())):
            # 为 ID 后缀保留空间，兼容含四字节字符的标题。
            fpath = cat_dir / f"{now:%Y-%m-%d}_{_sanitize_filename(title, 56)}_{kid}.md"
        entry = {
            **meta, "file": str(fpath.relative_to(self.root)).replace("\\", "/"), "has_code": bool(extract_code_blocks(content)),
            "is_product": is_product_entry(meta, content),
        }
        _atomic_write(fpath, build_front_matter(meta) + "\n\n" + content.strip() + "\n",
                      create_only=True)
        self._index[kid] = entry
        try:
            self._save_index()
        except Exception:
            # 不让失败的新增在下次扫描时重新出现。
            self._index.pop(kid, None)
            fpath.unlink(missing_ok=True)
            raise
        log.info("知识入库: id=%s 分类=%s 文件=%s", kid, cat, fpath.name)
        return {**entry, "content": content.strip()}

    def _entry_path(self, entry: dict) -> Path:
        """条目文件绝对路径：兼容 Windows 生成的反斜杠相对路径（跨平台部署）。"""
        rel = (entry.get("file") or "").replace("\\", "/")
        return self.root / rel

    def get(self, kid: str) -> dict | None:
        entry = self._index.get(kid)
        if not entry:
            return None
        fpath = self._entry_path(entry)
        if not fpath.exists():
            return None
        text = fpath.read_text(encoding="utf-8")
        _, body = parse_front_matter(text)
        return {**entry, "content": body.strip(), "path": str(fpath)}

    @_kb_write_lock
    def update(self, kid: str, content: str | None = None, category: str | None = None,
               title: str | None = None, tags: list | None = None,
               source_type: str | None = None, source_name: str | None = None,
               type: str | None = None, images: list | None = None,
               importance: float | None = None, *, preserve_content: bool = False) -> dict | None:
        entry = self._index.get(kid)
        if not entry:
            return None
        if content is not None and not preserve_content:
            content = clean_content(content)
        fpath = self._entry_path(entry)
        meta, body = parse_front_matter(fpath.read_text(encoding="utf-8"))
        # 追加式版本管理：旧版本标记废弃并保留
        if content is not None:
            dep = dict(meta)
            dep["deprecated"] = True
            stamp = re.sub(r"[^0-9T]", "", str(meta.get("updated_at") or ""))
            old = fpath.with_name(f"{fpath.stem}.v{stamp}.md")
            if not stamp or old.exists():
                old = fpath.with_name(f"{fpath.stem}.v{datetime.now():%Y%m%dT%H%M%S%f}.md")
            _atomic_write(old, build_front_matter(dep) + "\n\n" + body.strip() + "\n", create_only=True)
        if content is not None:
            body = content.strip()
        stype = source_type or meta.get("source_type") or _infer_source_type(
            meta.get("source", ""), tags if tags is not None else meta.get("tags", []))
        old_title = meta.get("title") or entry.get("title", "") or ""
        new_title = normalize_title(title, body) if title else old_title
        new_meta = {
            "id": kid,
            "title": new_title,
            "category": category or meta.get("category", entry["category"]),
            "source": meta.get("source", entry["source"]),
            "source_type": stype,
            "source_name": source_name or meta.get("source_name") or _infer_source_name(
                meta.get("source", ""), stype),
            "type": type if type is not None else meta.get("type", entry.get("type", "")),
            "created_at": meta.get("created_at", entry["created_at"]),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "tags": tags if tags is not None else meta.get("tags", entry.get("tags", [])),
            "domain": meta.get("domain", config.DOMAIN),
            "created_by": meta.get("created_by", entry.get("created_by", "")),
            "images": normalize_images(images) if images is not None
            else normalize_images(meta.get("images", entry.get("images", []))),
        }
        imp = importance if importance is not None else entry.get("importance", meta.get("importance"))
        if imp not in (None, ""):
            try:
                new_meta["importance"] = round(float(imp), 3)
            except (TypeError, ValueError):
                new_meta["importance"] = imp  # 保留已有的文字等级
        target = fpath
        if category and category != entry["category"]:
            new_dir = self.domain_dir / _sanitize_filename(category, 40)
            new_dir.mkdir(parents=True, exist_ok=True)
            target = new_dir / fpath.name
            if target != fpath and target.exists():
                target = new_dir / f"{_sanitize_filename(fpath.stem, 55)}_{kid}.md"
                if target.exists():
                    raise FileExistsError("目标分类存在同名文件，未覆盖")
            if target != fpath:
                fpath.rename(target)
        # 标题变化时同步重命名磁盘文件，保持文件名与标题一致（碰撞时跳过，避免覆盖）
        if new_title and new_title != old_title:
            date_prefix = fpath.stem.split("_")[0] or fpath.stem
            new_target = target.parent / f"{date_prefix}_{_sanitize_filename(new_title)}.md"
            if new_target != target and not new_target.exists():
                target.rename(new_target)
                target = new_target
        _atomic_write(target, build_front_matter(new_meta) + "\n\n" + body + "\n")
        self._index[kid] = {
            **new_meta, "file": str(target.relative_to(self.root)).replace("\\", "/"),
            "has_code": bool(extract_code_blocks(body)),
            "is_product": is_product_entry(new_meta, body),
        }
        self._save_index()
        return self.get(kid)

    @_kb_write_lock
    def delete(self, kid: str) -> bool:
        entry = self._index.pop(kid, None)
        if not entry:
            return False
        fpath = self._entry_path(entry)
        if fpath.exists():
            fpath.unlink()
        # 同步清理该条目的产品图片目录，避免孤儿文件占用磁盘
        img_dir = config.KNOWLEDGE_IMAGE_DIR / kid
        if img_dir.exists():
            shutil.rmtree(img_dir, ignore_errors=True)
        self._save_index()
        return True

    # ---------- 产品图片元数据 ----------
    @_kb_write_lock
    def restore_entry(self, meta: dict, content: str, versions: list | None = None) -> dict | None:
        """按快照重建一条已被删除的知识（保留原 ID / 时间 / 分类 / 历史版本）。

        仅供「删除快照恢复」使用：目标 ID 已存在时直接返回 None（绝不覆盖现有条目）。
        """
        kid = str((meta or {}).get("id") or "").strip()
        if not kid or kid in self._index:
            return None
        cat = meta.get("category") or config.DEFAULT_CATEGORY
        title = normalize_title(meta.get("title"), content or "")
        created = str(meta.get("created_at") or datetime.now().isoformat(timespec="seconds"))
        out_meta = {
            "id": kid, "title": title, "category": cat,
            "source": meta.get("source") or "删除恢复",
            "source_type": meta.get("source_type") or "other",
            "source_name": meta.get("source_name") or _infer_source_name(meta.get("source") or "", meta.get("source_type") or "other"),
            "type": meta.get("type") or "",
            "created_at": created,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "tags": meta.get("tags") or [], "domain": meta.get("domain") or config.DOMAIN,
            "created_by": meta.get("created_by") or "",
            "images": normalize_images(meta.get("images")),
        }
        if meta.get("importance") not in (None, ""):
            out_meta["importance"] = meta["importance"]
        cat_dir = self.domain_dir / _sanitize_filename(cat, 40)
        cat_dir.mkdir(parents=True, exist_ok=True)
        date_prefix = (created[:10] or datetime.now().strftime("%Y-%m-%d"))
        fname = f"{date_prefix}_{_sanitize_filename(title)}.md"
        fpath = cat_dir / fname
        if fpath.exists():                      # 同名文件不覆盖，改用 ID 后缀
            fpath = cat_dir / f"{date_prefix}_{_sanitize_filename(title)}_{kid}.md"
        _atomic_write(fpath, build_front_matter(out_meta) + "\n\n" + (content or "").strip() + "\n", create_only=True)
        # 历史版本一并还原（只写不存在的版本文件，避免覆盖删除后新产生的版本）
        for v in versions or []:
            vname = _sanitize_filename(str(v.get("name") or ""), 120)
            if not vname.endswith(".md") or not v.get("text"):
                continue
            vpath = fpath.parent / vname
            if not vpath.exists():
                _atomic_write(vpath, str(v["text"]), create_only=True)
        self._index[kid] = {
            **out_meta, "file": str(fpath.relative_to(self.root)).replace("\\", "/"),
            "has_code": bool(extract_code_blocks(content or "")),
            "is_product": is_product_entry(out_meta, content or ""),
        }
        self._save_index()
        log.info("知识从快照恢复: id=%s 分类=%s 文件=%s", kid, cat, fname)
        return self.get(kid)

    def images_dir(self, kid: str) -> Path:
        d = config.KNOWLEDGE_IMAGE_DIR / kid
        d.mkdir(parents=True, exist_ok=True)
        return d

    @_kb_write_lock
    def set_image(self, kid: str, slot: int, url: str, label: str = "") -> dict | None:
        """写入指定槽位的图片（slot 0-8），自动补空位并截断到 9 张。"""
        item = self.get(kid)
        if not item:
            return None
        images = normalize_images(item.get("images"))
        while len(images) < slot:
            images.append(None)
        images = (images + [None] * (slot + 1 - len(images)))
        images[slot] = {"url": url, "label": label}
        return self.update(kid, images=images)

    @_kb_write_lock
    def remove_image(self, kid: str, slot: int) -> dict | None:
        """移除指定槽位图片并返回更新后的条目。"""
        item = self.get(kid)
        if not item:
            return None
        images = normalize_images(item.get("images"))
        if 0 <= slot < len(images):
            images[slot] = None
        return self.update(kid, images=normalize_images(images))

    def versions(self, kid: str) -> list[dict]:
        """列出条目的历史版本（每次内容更新都会留档一份 .v<时间戳>.md）。"""
        out = []
        for f in self.root.rglob("*.md"):
            if not re.search(r"\.v[0-9T]+$", f.stem):
                continue
            try:
                meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("id") != kid:
                continue
            out.append({"version": f.name,
                        "updated_at": meta.get("updated_at") or "",
                        "title": meta.get("title") or "",
                        "chars": len(body.strip()),
                        "preview": body.strip()[:200]})
        out.sort(key=lambda v: v["updated_at"], reverse=True)
        return out

    @_kb_write_lock
    def restore_version(self, kid: str, version_name: str) -> dict | None:
        """把历史版本内容还原为当前内容；当前内容会先被留档，还原同样可回退。"""
        entry = self._index.get(kid)
        if not entry or not version_name:
            return None
        if not any(v["version"] == version_name for v in self.versions(kid)):
            return None
        for f in self.root.rglob("*.md"):
            if f.name != version_name:
                continue
            if f.suffix != ".md":
                continue
            try:
                meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("id") != kid:
                continue
            log.info("知识版本还原: id=%s <- %s", kid, f.name)
            return self.update(kid, content=body, preserve_content=True)
        return None

    def list(self, category: str | None = None, q: str | None = None) -> list[dict]:
        items = []
        for entry in self._index.values():
            if category and entry["category"] != category:
                continue
            if q:
                item = self.get(entry["id"])
                text = (entry.get("title", "") + " " + (item["content"] if item else ""))
                if q.lower() not in text.lower():
                    continue
            e = {k: v for k, v in entry.items() if k != "content"}
            # 旧条目可能未落 source_type/source_name：与来源树(overview)同口径推断，保证筛分一致
            if not e.get("source_type"):
                e["source_type"] = _infer_source_type(e.get("source", ""), e.get("tags", []) or [])
            if not e.get("source_name"):
                e["source_name"] = _infer_source_name(e.get("source", ""), e.get("source_type", "other"))
            items.append(e)
        items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return items

    def all_entries(self) -> list[dict]:
        return list(self._index.values())


