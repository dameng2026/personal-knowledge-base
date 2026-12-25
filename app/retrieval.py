# -*- coding: utf-8 -*-
"""检索层：嵌入模型（固定）+ 内置向量索引（本地 JSON 持久化，无外部数据库依赖）。

第四轮升级（在原有语义单路之上叠加，不引入任何重型依赖）：
  * 混合检索：语义向量 + 关键词 BM25 双路召回融合；
  * 字段加权：标题 / 来源名 / 标签 / 分类命中关键词额外加分；
  * 时间衰减：旧条目得分按半衰期轻微衰减（不淘汰，只降权）；
  * 领域隔离：财务快照 / 日程类条目默认不进入普通知识召回；
  * 泛化查询约束：「原则/规则/建议/方法」类空泛提问收紧语域，避免无关书籍笔记混入；
  * 去重：评分后按 token 集合 Jaccard 去除近重复条目；
  * 证据判定：最高相关度不足时返回空并把结论写进 last_evidence，供上层如实回答；
  * 相关度说明：每条结果带 match_reason / age_days / conflicts，便于引用时区分时效与冲突。
"""
import hashlib
import json
import math
import os
import re
import threading
from datetime import datetime

import config
from app.logging_util import get_logger

log = get_logger()

# ---------------- 文本切分（关键词通道用） ----------------

_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fa5]+")

# 停用词：不构成检索证据的虚词
_STOP_TERMS = {
    "的", "是", "我", "你", "他", "她", "它", "有", "吗", "呢", "了", "在", "和", "与", "及",
    "这", "那", "个", "我们", "你们", "自己", "现在", "可以", "应该", "需要", "一些", "还有",
    "请问", "帮我", "告诉", "一下", "关于", "对于", "如果", "但是", "所以", "而且", "或者",
    "the", "a", "an", "is", "are", "to", "of", "and", "or", "in", "on", "for", "how", "what",
}


def tokens(text: str) -> list[str]:
    """中英文混合切分：英文/数字按词，中文按 2-gram（无第三方分词依赖）。

    切分前做一次同义词归一：「准则」「原则」在膳食指南类语料里指同一件事，
    归一后提问说「原则」也能命中标题写「准则」的条目（实测「膳食指南 原则」原本
    把《八条平衡膳食准则》挤到 5 名之外）。归一同时作用于索引与查询，不改变字段。
    """
    text = (text or "").lower().replace("准则", "原则")
    out: list[str] = []
    for w in _WORD_RE.findall(text):
        if w not in _STOP_TERMS:
            out.append(w)
    for seg in _CJK_RE.findall(text):
        if len(seg) == 1:
            if seg not in _STOP_TERMS:
                out.append(seg)
            continue
        for i in range(len(seg) - 1):
            gram = seg[i:i + 2]
            if gram not in _STOP_TERMS:
                out.append(gram)
    return out


def _is_generic_token(t: str) -> bool:
    return t in config.KB_GENERIC_TERMS or t in _STOP_TERMS


# 弱信息字：含这些字的中文 2-gram（如「给我」「我一」「些建」）不构成检索实体
_WEAK_CHARS = set("我的你他她它是有吗呢了在和与及这那个些一给把被就都也还又很太更最不要会能可请帮告诉")


def concrete_tokens(text: str) -> list[str]:
    """去掉泛化词/停用词/弱信息片段后的「实体词」，用于判断提问是否空泛。"""
    out = []
    for t in tokens(text):
        if _is_generic_token(t):
            continue
        if len(t) == 2 and any(ch in _WEAK_CHARS for ch in t):
            continue
        out.append(t)
    return out


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a | b) or 1)


# 特定人群限定词：提问未提人群时，带这些词的条目排序下压（只调排序，不剔除）
POP_TOKENS = ("孕妇", "孕期", "哺乳", "乳母", "婴幼儿", "婴儿", "学龄前", "学龄儿童",
              "儿童", "青少年", "老年", "幼儿", "宝宝", "孩子")


def _parse_dt(value) -> datetime | None:
    s = str(value or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:len(fmt) + 2].strip(), fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


# ---------------- 嵌入模型 ----------------

class _HashEmbedder:
    """降级方案：字符3-gram 哈希嵌入（无 sentence-transformers/torch 时使用）。"""
    dim = 512

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        text = text.lower()
        grams = [text[i:i + 3] for i in range(max(1, len(text) - 2))]
        for g in grams:
            # 用 md5 代替内置 hash：内置 hash 每次进程随机加盐，会导致
            # 同一段文本在不同进程得到不同向量、检索分数不稳定。
            h = int(hashlib.md5(g.encode("utf-8")).hexdigest()[:8], 16) % self.dim
            vec[h] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class EmbeddingProvider:
    """单例。优先本地缓存的 sentence-transformers + BAAI/bge-small-zh-v1.5。

    优先以 local_files_only 从本机缓存加载，避免 HuggingFace 不可达时
    长时间网络重试卡住主流程；本地无缓存则立即降级为哈希嵌入。
    如需语义嵌入，请手动将模型放入 sentence-transformers 本地缓存。
    """
    _lock = threading.Lock()
    _instance = None
    backend = "未初始化"

    @classmethod
    def get(cls):
        with cls._lock:
            if cls._instance is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except Exception as e:
                    log.warning("sentence-transformers 不可用，降级为哈希嵌入: %s", e)
                    cls._instance = _HashEmbedder()
                    cls.backend = "hash-embedder(降级)"
                    return cls._instance
                try:
                    model = SentenceTransformer(config.EMBEDDING_MODEL_NAME,
                                                local_files_only=True)
                    cls._instance = model
                    cls.backend = f"sentence-transformers/{config.EMBEDDING_MODEL_NAME}(本地缓存)"
                    log.info("嵌入模型从本地缓存加载成功: %s", cls.backend)
                except Exception as e:
                    log.warning("嵌入模型无本地缓存（%s），降级为哈希嵌入", e)
                    cls._instance = _HashEmbedder()
                    cls.backend = "hash-embedder(降级)"
            return cls._instance

    @classmethod
    def embed(cls, texts: list[str]) -> list[list[float]]:
        model = cls.get()
        out = model.encode(texts)
        return [list(map(float, v)) for v in out]

    @classmethod
    def degraded(cls) -> bool:
        """当前是否为降级嵌入（哈希）。不主动加载模型：仅在已加载时判断。"""
        return isinstance(cls._instance, _HashEmbedder)

    @classmethod
    def status(cls) -> dict:
        inst = cls._instance
        dim = getattr(inst, "dim", 0) or 0
        if not dim and inst is not None:
            try:
                dim = int(inst.get_sentence_embedding_dimension())
            except Exception:
                dim = 0
        return {"backend": cls.backend,
                "degraded": isinstance(inst, _HashEmbedder),
                "loaded": inst is not None, "dim": dim}


# ---------------- 内置向量索引 ----------------

class VectorStore:
    """内置向量索引：本地 JSON 持久化 + 余弦检索，无外部依赖、可增量同步。

    历史问题：ChromaDB/HNSW 在本机每次进程异常退出都会损坏持久化索引
    （集合目录只剩 index_metadata.pickle，缺索引数据文件），触发"每次启动
    必全量重建"。本实现改为：
      * 原子写 JSON（先写 .tmp 再 os.replace）——进程随时被杀都不会产生
        半写文件，结构上不存在"索引损坏"状态；
      * 按"标题+正文指纹"增量同步——未变化的条目启动时直接跳过，
        免去每次启动全量重嵌入；
      * 知识库文件系统是唯一事实来源，本索引只是可随时重建的派生缓存；
        即使文件丢失/损坏，启动时也会按指纹自动全量补齐。
    """
    backend = "内置向量索引(JSON)"
    _FILE_NAME = "vector_index.json"
    _META_NAME = "vector_index.meta.json"

    def __init__(self):
        self.path = config.VECTOR_DB_DIR / self._FILE_NAME
        self.meta_path = config.VECTOR_DB_DIR / self._META_NAME
        self.data: dict = {}
        self._save_lock = threading.Lock()
        self._numpy = None
        try:
            import numpy as np
            self._numpy = np
        except Exception:
            pass
        self._load()
        self.meta = self._load_meta()

    def _load_meta(self) -> dict:
        try:
            if self.meta_path.exists():
                raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
        except Exception:
            pass
        return {}

    def build_backend(self) -> str:
        """生成当前索引向量的嵌入后端标识；后端变化必须重建索引（哈希与 BGE 同为 512 维，
        维度校验查不出混用，只能靠后端指纹）。

        注意：必须先确保嵌入器真正解析出后端再取标识——进程刚启动时标识还是
        「未初始化」，若直接写进指纹，等模型加载后就会与真实后端不一致，
        触发一次毫无必要的全量重建。
        """
        if EmbeddingProvider.backend == "未初始化":
            EmbeddingProvider.get()
        return EmbeddingProvider.backend

    def backend_mismatch(self) -> bool:
        """索引里的向量是否由「当前嵌入后端」生成。未记录指纹的旧索引不做判定（由 sync 补记）。"""
        cur = self.build_backend()
        old = (self.meta or {}).get("embedding_backend")
        if not self.data:
            return False
        return bool(old) and old != cur

    def stamp_backend(self):
        backend = self.build_backend()      # 先确保嵌入器已解析，dim 才有值
        st = EmbeddingProvider.status()
        self.meta = {"embedding_backend": backend,
                     "dim": int(st.get("dim") or 0) or None,
                     "updated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
        try:
            if not self.meta_path.parent.exists():
                self.meta_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_name(f"{self.meta_path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self.meta, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.meta_path)
        except Exception as e:
            log.warning("向量索引元信息写入失败: %s", e)

    def _load(self):
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = raw
        except Exception as e:
            log.warning("向量索引读取失败(%s)，将按知识库全量重建", e)
            self.data = {}

    def _save(self):
        if not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # 并发写保护：多请求同时入库时共用一个 .tmp 会互相覆盖，
        # 先写者 os.replace 成功后后者再 replace 就抛 FileNotFoundError（线上曾 500）。
        # 每次写用独立临时文件，并在锁内完成 replace，保证原子且互不干扰。
        with self._save_lock:
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    @staticmethod
    def _fp(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def ids(self) -> set:
        return set(self.data)

    def fp_of(self, kid: str):
        rec = self.data.get(kid)
        return rec.get("fp") if rec else None

    def upsert(self, ids: list[str], texts: list[str], metadatas: list[dict]):
        embs = EmbeddingProvider.embed(texts)
        for i, t, e, m in zip(ids, texts, embs, metadatas):
            self.data[i] = {"e": e, "m": m, "fp": self._fp(t)}
        self._save()

    def delete(self, ids: list[str]):
        for i in ids:
            self.data.pop(i, None)
        self._save()

    def query(self, text: str, k: int) -> list[dict]:
        # 嵌入后端变更（如升级前用哈希、升级后 BGE 可用）时，索引里的向量与查询向量
        # 不在同一语义空间，直接比对会产出"看似有分数、实际无意义"的结果。
        # 这里中止语义通道并置重建标记，由上层触发一次全量重建。
        if self.backend_mismatch():
            log.error("向量索引后端不一致（索引=%s，当前=%s），语义通道暂停并等待重建",
                      (self.meta or {}).get("embedding_backend"), EmbeddingProvider.backend)
            self.need_rebuild = True
            return []
        emb = EmbeddingProvider.embed([text])[0]
        return self._query_vec(emb, k)

    def _query_vec(self, emb: list[float], k: int) -> list[dict]:
        if not self.data:
            return []
        if self._numpy is None:
            return self._query_vec_py(emb, k)
        np = self._numpy
        ids = list(self.data)
        mat = np.array([self.data[i]["e"] for i in ids], dtype=np.float32)
        q = np.asarray(emb, dtype=np.float32)
        qn = np.linalg.norm(q)
        if qn:
            q = q / qn
        mat = mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)
        sims = mat @ q
        if k >= len(ids):
            idxs = np.argsort(-sims)
        else:
            idxs = np.argpartition(-sims, k)[:k]
            idxs = idxs[np.argsort(-sims[idxs])]
        return [{"id": ids[int(i)], "metadata": self.data[ids[int(i)]]["m"],
                 "sim": float(sims[int(i)])} for i in idxs]

    def _query_vec_py(self, emb: list[float], k: int) -> list[dict]:
        scored = []
        for i, rec in self.data.items():
            e = rec["e"]
            dot = sum(a * b for a, b in zip(emb, e))
            na = math.sqrt(sum(a * a for a in emb))
            nb = math.sqrt(sum(b * b for b in e))
            sim = dot / (na * nb) if na and nb else 0.0
            scored.append((sim, i, rec["m"]))
        scored.sort(reverse=True)
        return [{"id": i, "metadata": m, "sim": s} for s, i, m in scored[:k]]

    def count(self) -> int:
        return len(self.data)


# ---------------- 关键词通道（BM25，内存索引，随知识库同步重建） ----------------

class _LexIndex:
    """轻量 BM25：标题/来源名/标签/分类加权重复，正文取前 600 字。

    1338 条规模下构建约几十毫秒、查询亚毫秒，无需外部依赖；
    与语义通道互补：专名（Bug6、产品名、人名）靠关键词精确命中，
    口语化提问靠语义命中。
    """
    K1 = 1.2
    B = 0.75

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.len: dict[str, int] = {}
        self.df: dict[str, int] = {}
        self.avg = 1.0

    def build(self, items: list[dict]):
        docs, lens, df = {}, {}, {}
        for it in items:
            tf: dict[str, int] = {}
            def _add(text: str, times: int):
                for t in tokens(text):
                    tf[t] = tf.get(t, 0) + times
            _add(it.get("title", ""), 3)
            _add(it.get("source_name", ""), 2)
            _add(" ".join(it.get("tags") or []), 2)
            _add(it.get("category", ""), 2)
            # 第八轮：增强层字段默认不进 BM25（摘要/别名/关键词是抽取式二级信号，
            # 服务器 117 题实测写进 BM25 会让精确问题 top5 掉 1 个点）；
            # 增强层只用于展示、关联扩展与别名兜底召回。
            _add((it.get("content") or "")[:600], 1)
            docs[it["id"]] = tf
            lens[it["id"]] = sum(tf.values()) or 1
            for t in tf:
                df[t] = df.get(t, 0) + 1
        self.docs, self.len, self.df = docs, lens, df
        self.avg = (sum(lens.values()) / len(lens)) if lens else 1.0

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        q = tokens(query)
        if not q or not self.docs:
            return []
        n = len(self.docs)
        scores: dict[str, float] = {}
        for t in set(q):
            df = self.df.get(t, 0)
            if not df:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for kid, tf in self.docs.items():
                f = tf.get(t, 0)
                if not f:
                    continue
                denom = f + self.K1 * (1 - self.B + self.B * self.len[kid] / self.avg)
                scores[kid] = scores.get(kid, 0.0) + idf * f * (self.K1 + 1) / denom
        if not scores:
            return []
        top = sorted(scores.items(), key=lambda x: -x[1])[:k]
        return top

    def term_coverage(self, query: str, kid: str, content_only: bool = False) -> float:
        """问题词在文档中的 idf 覆盖度：命中词越"常见"，覆盖度权重越低。

        用于区分「真的讲同一件事」和「只共享了几个高频词」：
        无答案问题通常只命中「时间/方法」这类高频词，覆盖度很低。
        关键：全库都不存在的提问词（如问「马拉松」而库里没有）按"未登录词"计入分母
        （idf 取最大值），否则「库里根本没有的实体」会被分母忽略、覆盖度虚高，
        导致无答案问题在单主题语料上大量误召回。

        content_only=True 时只按「实体词」计分母：自然语言长问题里的「有没有 / 帮我 /
        说明了」等功能片段会把覆盖度稀释到阈值以下，导致整段长问题零召回。
        """
        q = set(concrete_tokens(query) if content_only else tokens(query))
        doc = self.docs.get(kid) or {}
        if not q or not doc:
            return 0.0
        n = len(self.docs)
        unseen_idf = math.log(1 + (n + 0.5) / 0.5)
        total = hit = 0.0
        for t in q:
            df = self.df.get(t, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5)) if df else unseen_idf
            total += idf
            if doc.get(t, 0):
                hit += idf
        return (hit / total) if total else 0.0

    def term_coverage_hits(self, query: str, kid: str) -> tuple[float, int]:
        """返回 (idf 覆盖度, 命中词数)：长自然语言问题仅看覆盖度会因功能词稀释而误杀，
        结合「命中词数」可区分「命中 2~3 个实词的真相关内容」与「零命中的跑偏内容」。"""
        q = set(tokens(query))
        doc = self.docs.get(kid) or {}
        if not q or not doc:
            return 0.0, 0
        n = len(self.docs)
        unseen_idf = math.log(1 + (n + 0.5) / 0.5)
        total = hit = 0.0
        cnt = 0
        for t in q:
            df = self.df.get(t, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5)) if df else unseen_idf
            total += idf
            if doc.get(t, 0):
                hit += idf
                cnt += 1
        return ((hit / total) if total else 0.0), cnt


# ---------------- 知识索引同步（文件库 <-> 向量索引） ----------------

# 领域词表：用于把「财务快照 / 日程」类条目从普通知识召回中隔离
_FIN_WORDS = ("负债", "还款", "净负债", "存款", "信用卡", "花呗", "借呗", "贷款",
              "账单", "现金流", "资产负债表", "财务快照", "还款计划", "财务", "收入", "支出")
# 条目侧（严格）：只有标题/分类/来源/标签里出现这些词，才判定为「日程作息类」条目
_SCH_DOC_WORDS = ("日程", "作息", "时间表", "待办清单", "日程批量", "计划表")
# 提问侧（宽松）：这些词说明用户在问日程/作息，用于领域判定
_SCH_WORDS = _SCH_DOC_WORDS + ("几点", "起床", "睡觉", "上班", "下班", "打卡", "排期",
                               "睡眠", "通勤", "早上", "晚上几点", "起床时间")


# ---------------- 第八轮：增强层与关联网络（JSON 索引层，缺失则自动跳过） ----------------

_ENH_CACHE = {"mtime": None, "items": {}}
_GRAPH_CACHE = {"mtime": None, "edges": []}


def _load_json_cached(path: str, cache: dict, key: str, default):
    """按 mtime 缓存读取 JSON 元数据，避免每次检索都读盘。"""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return default
    if cache["mtime"] == mtime:
        return cache[key]
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return default
    cache["mtime"] = mtime
    cache[key] = raw
    return raw


def enhance_items() -> dict:
    """知识增强元数据（kb_enhance.json）；未启用或缺失时返回空 dict。"""
    if not getattr(config, "KB_ENHANCE_ENABLED", False):
        return {}
    raw = _load_json_cached(os.path.join(str(config.DATA_DIR), "kb_enhance.json"),
                            _ENH_CACHE, "items", {})
    items = raw.get("items") if isinstance(raw, dict) else None
    return items if isinstance(items, dict) else {}


def graph_edges() -> list:
    if not getattr(config, "KB_GRAPH_ENABLED", False):
        return []
    raw = _load_json_cached(os.path.join(str(config.DATA_DIR), "kb_graph.json"),
                            _GRAPH_CACHE, "edges", {})
    edges = raw.get("edges") if isinstance(raw, dict) else None
    return edges if isinstance(edges, list) else []


class RetrievalIndex:
    """维护向量索引与知识库索引一致，提供「语义 + 关键词」混合检索。"""

    def __init__(self, kb):
        self.kb = kb
        self.store = VectorStore()
        self._lex = _LexIndex()
        self._cache: dict[str, dict] = {}
        # 最近一次检索的证据结论（供上层如实回答/标注证据不足）
        self.last_evidence: dict = {}
        # 最近一次 _recall 的语义分（供多路召回锚点校验复用，避免重复嵌入）
        self._last_sem: dict[str, float] = {}
        # 最近一次 _recall 是否为「空泛提问」（供上层决定是否先追问）
        self._last_generic = False

    # ---------- 同步 ----------
    def sync(self, force: bool = False):
        """增量同步向量索引，并重建关键词索引与条目缓存。

        向量按「标题+正文指纹」逐条比对，未变化直接跳过；关键词索引与缓存
        在内存中按 updated_at 校验，只有变化的条目才重新读文件。
        force=True 时无视指纹全量重嵌入（用于嵌入后端变更后的重建）。
        """
        entries = self.kb.all_entries()
        entry_ids = {e["id"] for e in entries}
        kids, texts, metas = [], [], []
        new_cache: dict[str, dict] = {}
        for e in entries:
            kid = e["id"]
            cached = self._cache.get(kid)
            # force 必须绕过缓存：嵌入后端变更后要真的把每一条重新嵌入，
            # 否则「触发全量重建」会因缓存命中而空转，索引仍是旧后端向量。
            if (not force and cached and cached.get("updated_at") == (e.get("updated_at") or "")
                    and cached.get("importance") == e.get("importance")):
                new_cache[kid] = cached
                continue
            item = self.kb.get(kid)
            if not item:
                continue
            body = item.get("content") or ""
            new_cache[kid] = {
                "updated_at": e.get("updated_at") or "",
                "title": item.get("title") or "",
                "category": item.get("category") or "",
                "source": item.get("source") or "",
                "source_type": item.get("source_type") or "",
                "source_name": item.get("source_name") or "",
                "importance": item.get("importance"),
                "tags": item.get("tags") or [],
                "type": item.get("type") or "",
                "deprecated": str(item.get("deprecated") or "").lower() in ("true", "1", "yes"),
                "content": body,
            }
            text = f"{item['title']}\n{body[:1000]}"
            if force or self.store.fp_of(kid) != VectorStore._fp(text):
                kids.append(kid)
                texts.append(text)
                metas.append({
                    "id": kid, "title": item["title"], "category": item["category"],
                    "source_type": item.get("source_type", ""), "source_name": item.get("source_name", ""),
                    "type": item.get("type", ""), "tags": ",".join(item.get("tags", []) or []),
                })
        self._cache = new_cache
        orphan = [i for i in self.store.ids() if i not in entry_ids]
        if kids:
            self.store.upsert(kids, texts, metas)
        if orphan:
            self.store.delete(orphan)
        # 嵌入后端指纹：首次升级时旧索引没有指纹，按当前后端补记（此后后端变化会触发重建）。
        # 注意必须覆盖「索引已就绪、本次无增量」的常态启动：否则生产上老索引永远没有指纹，
        # 一旦 BGE 加载失败退回哈希，就会拿哈希查询向量去比 BGE 索引向量（同 512 维，
        # 不报错但结果无意义）。
        if force:
            self.store.stamp_backend()
        elif not (self.store.meta or {}).get("embedding_backend"):
            if kids or self.store.count():
                self.store.stamp_backend()
        self._rebuild_lex()
        log.info("向量库同步完成: 更新%s条, 删除%s条, 共%s条；关键词索引 %s 条；嵌入=%s",
                 len(kids), len(orphan), self.store.count(), len(self._lex.docs),
                 EmbeddingProvider.backend)

    def _rebuild_lex(self):
        enh = enhance_items()
        items = []
        for k, v in self._cache.items():
            e = enh.get(k) or {}
            items.append({"id": k, **v,
                          "aliases": e.get("aliases") or [],
                          "summary": e.get("summary") or "",
                          "keywords": e.get("keywords") or []})
        self._lex.build(items)

    @staticmethod
    def _attach_enh(rec: dict, kid: str) -> dict:
        """把增强层字段挂到条目缓存上（别名/摘要/关键词），供 BM25 与字段加权使用。"""
        if not kid or rec.get("_enh_done"):
            return rec
        e = enhance_items().get(kid) or {}
        if e:
            rec.setdefault("aliases", e.get("aliases") or [])
            rec.setdefault("keywords", e.get("keywords") or [])
            rec.setdefault("summary", e.get("summary") or "")
        rec["_enh_done"] = True
        return rec

    def _entry(self, kid: str) -> dict | None:
        """优先读内存缓存；条目已更新（updated_at 变化）时回读文件并刷新。"""
        cached = self._cache.get(kid)
        index = getattr(self.kb, "_index", {}) or {}
        meta = index.get(kid)
        if cached and (meta is None or (
                cached.get("updated_at") == (meta.get("updated_at") or "")
                and cached.get("importance") == meta.get("importance"))):
            return self._attach_enh(cached, kid)
        item = self.kb.get(kid)
        if not item:
            self._cache.pop(kid, None)
            return None
        body = item.get("content") or ""
        rec = {
            "updated_at": item.get("updated_at") or "",
            "title": item.get("title") or "", "category": item.get("category") or "",
            "source": item.get("source") or "",
            "source_type": item.get("source_type") or "",
            "source_name": item.get("source_name") or "",
            "importance": item.get("importance"),
            "tags": item.get("tags") or [], "type": item.get("type") or "",
            "deprecated": str(item.get("deprecated") or "").lower() in ("true", "1", "yes"),
            "content": body,
        }
        self._cache[kid] = rec
        return self._attach_enh(rec, kid)

    def add_entry(self, kid: str):
        item = self.kb.get(kid)
        if item:
            self.store.upsert([kid], [f"{item['title']}\n{item['content'][:1000]}"],
                              [{"id": kid, "title": item["title"], "category": item["category"],
                                "source_type": item.get("source_type", ""), "source_name": item.get("source_name", ""),
                                "type": item.get("type", ""), "tags": ",".join(item.get("tags", []) or [])}])
            self._cache.pop(kid, None)
            self._entry(kid)
            self._rebuild_lex()

    def remove_entry(self, kid: str):
        self.store.delete([kid])
        self._cache.pop(kid, None)
        self._rebuild_lex()

    # ---------- 领域 / 时效 ----------
    @staticmethod
    def _domain_of(rec: dict) -> str:
        """条目所属领域：finance（财务快照/规则）、schedule（日程作息）、knowledge（普通知识）。"""
        text = f"{rec.get('title','')} {rec.get('category','')} {rec.get('source','')} " \
               f"{' '.join(rec.get('tags') or [])}"
        st = rec.get("source_type") or ""
        # 书籍/人物笔记即便提到财务，也属于通用方法论，不做隔离
        if st in ("book", "person", "company"):
            return "knowledge"
        if any(w in text for w in _FIN_WORDS):
            return "finance"
        if any(w in text for w in _SCH_DOC_WORDS):
            return "schedule"
        return "knowledge"

    @staticmethod
    def _query_domain(query: str) -> str:
        q = query or ""
        if any(w in q for w in _FIN_WORDS):
            return "finance"
        if any(w in q for w in _SCH_WORDS):
            return "schedule"
        return "knowledge"

    @staticmethod
    def _query_domains(query: str) -> set:
        """提问涉及的领域集合。

        单一领域提问仍然硬隔离（问存款不注入书籍笔记）；但跨领域组合问题
        （「我的职业规划和收入情况」「减重目标和膳食指南的能量控制」）如果按
        单领域硬隔离，会把真正需要的另一半数据整块丢掉，因此：
          * 命中财务/日程词时，把剩余内容里仍有实体词的部分视为 knowledge 一并放行；
          * 财务词与日程词同时出现时两者都放行。
        """
        q = query or ""
        doms = set()
        if any(w in q for w in _FIN_WORDS):
            doms.add("finance")
        if any(w in q for w in _SCH_WORDS):
            doms.add("schedule")
        if not doms:
            return {"knowledge"}
        rest = q
        for w in _FIN_WORDS + _SCH_WORDS:
            rest = rest.replace(w, " ")
        if concrete_tokens(rest):
            doms.add("knowledge")
        return doms

    @staticmethod
    def _time_factor(rec: dict) -> float:
        if not config.KB_TIME_DECAY:
            return 1.0
        dt = _parse_dt(rec.get("updated_at")) or _parse_dt(rec.get("created_at"))
        if not dt:
            return 1.0
        age_days = max(0.0, (datetime.now() - dt).total_seconds() / 86400.0)
        floor = config.KB_TIME_FLOOR
        half = max(1.0, config.KB_TIME_HALF_LIFE_DAYS)
        return floor + (1 - floor) * (0.5 ** (age_days / half))

    @staticmethod
    def _age_days(rec: dict) -> int:
        dt = _parse_dt(rec.get("updated_at")) or _parse_dt(rec.get("created_at"))
        if not dt:
            return -1
        return int(max(0.0, (datetime.now() - dt).total_seconds() // 86400))

    # ---------- 检索 ----------
    def search(self, query: str, k: int = None) -> list[dict]:
        """简化检索接口（知识库页面搜索框）：混合打分后返回 TopK。"""
        k = k or config.TOP_K
        recs = self._recall(query, strict=False)
        out = []
        for r in recs[:k]:
            out.append({"id": r["id"], "title": r["title"], "category": r["category"],
                        "content": r["content"][:800], "similarity": r["similarity"],
                        "match_reason": r["match_reason"],
                        "age_days": r["age_days"], "stale": r["stale"]})
        return out

    def search_rich(self, query: str) -> list[dict]:
        """单 query 知识分层注入（search_rich_multi 的退化形态）。"""
        return self._budget_cut(self._recall(query))

    def search_rich_multi(self, queries: list[str], route: str = "", *,
                          budget_tokens: int | None = None) -> list[dict]:
        """多域联合检索：多个子查询分别召回，按 id 合并（取最高分并累计命中次数），
        全局综合排序后统一预算裁剪。

        多条子查询都命中的条目说明与提问强相关，给予轻微加成；
        模块级证据结论写入 last_evidence，供上层判断「证据不足」。
        """
        if not queries:
            self.last_evidence = {"ok": False, "reason": "空查询", "top": 0.0, "items": 0}
            return []
        merged: dict[str, dict] = {}
        anchor_sem: dict[str, float] = {}
        generic_flags = []
        per_query_best: list[str] = []
        sem_maps: list[dict] = []
        for idx, q in enumerate(queries):
            got = self._recall(q)
            sem_maps.append(dict(self._last_sem))
            if got:
                per_query_best.append(got[0]["id"])
            for r in got:
                cur = merged.get(r["id"])
                if cur is None:
                    merged[r["id"]] = dict(r, hits=1)
                else:
                    cur["hits"] += 1
                    if r["score"] > cur["score"]:
                        keep_hits = cur["hits"]
                        merged[r["id"]] = dict(r, hits=keep_hits)
            generic_flags.append(self._last_generic)
            if idx == 0:
                anchor_sem = dict(self._last_sem)
        all_generic = bool(generic_flags) and all(generic_flags)
        # 锚点校验：查询展开可能把话题带偏（实测「低温超导」被子查询联想成「冷暖色调」，
        # 于是注入电影色彩学笔记）。只保留与原始提问真有关系的条目。
        # 第八轮修正：自然语言长问题单独作为锚点时，词覆盖度被大量功能词稀释，
        # 会把全部结果误杀；改为对「原问题 + 各子查询」取最优覆盖度与最高语义相似度。
        anchor = (queries[0] or "").strip()
        if anchor:
            sem_best: dict[str, float] = {}
            for m in sem_maps:
                for kid, v in m.items():
                    if v > sem_best.get(kid, 0.0):
                        sem_best[kid] = v
            kept = {}
            for kid, r in merged.items():
                pairs = [self._lex.term_coverage_hits(q, kid) for q in queries[:5]]
                best_cov = max((p[0] for p in pairs), default=0.0)
                best_hits = max((p[1] for p in pairs), default=0)
                # 覆盖度达标；或命中 ≥2 个实词（长问题被功能词稀释时，绝对覆盖率必然很低，
                # 但命中两个以上实词已能排除「只沾一个字」的跑偏条目）
                if sem_best.get(kid, 0.0) >= config.KB_SEM_STRONG \
                        or best_cov >= config.KB_ANCHOR_COV \
                        or best_hits >= 2:
                    kept[kid] = r
                elif "领域兜底" in (r.get("match_reason") or ""):
                    kept[kid] = r   # 领域兜底条目本就是域内弱匹配，不适用锚点覆盖度
                else:
                    log.info("锚点校验剔除：%s（与原始提问无实质关联）", (r.get("title") or "")[:24])
            merged = kept
        recs = list(merged.values())
        for r in recs:
            if r["hits"] > 1:
                r["score"] = round(min(1.0, r["score"] * (1 + 0.04 * (r["hits"] - 1))), 4)
        self._demote_population_mismatch(recs, anchor)
        recs.sort(key=lambda x: -x["score"])
        self._diversify_sources(recs, anchor)
        recs = self._dedup(recs)
        recs = self._annotate_conflicts(recs)
        log.info("search_rich_multi: %d 个子查询，合并去重后候选=%d 条",
                 len(queries), len(recs))
        budget = (getattr(config, "KB_BUDGET_BY_ROUTE", {}) or {}).get(route) if route else None
        if budget_tokens:
            budget = min(12000, budget_tokens)
        out = self._budget_cut_diversified(recs, budget_tokens=budget,
                                           anchors=per_query_best)
        # 关联扩展放在预算裁剪之后「只补不挤」：扩展条目是间接参考，绝不能把
        # 直接命中的证据挤出 Top5/Top10（服务器 63 条实测：先扩展会让 recall@5 掉 1.7 个点）
        out = self._append_related(out, budget_tokens=budget)
        # 证据判定用 relevance（不含 importance/时效加成）：importance 回退值给每条书
        # 笔记固定加 0.105 分，用 score 判证据会让弱相关内容被"重要性"抬过门槛。
        # 关联扩展补进来的条目不算主证据（只作补充参考），不参与 top 判定。
        top = max((r["relevance"] for r in recs if not r.get("related")), default=0.0)
        # 领域兜底条目（日程/财务记录）天然词面覆盖低，不能套用知识条目的证据门槛；
        # 同理，语义强证据条目（同义/口语改写，relevance 因词面无重合被压低）也不该被
        # 一刀切清空，否则「我老忍不住吃多怎么办」这类问法会拿到 0 条。
        fallback_ok = any(("领域兜底" in (r.get("match_reason") or "")
                          or "别名兜底" in (r.get("match_reason") or "")) for r in recs[:2])
        # 语义强证据：语义相似度高、但词面完全对不上（同义改写/口语化）时允许入选。
        # 同时要求综合相关度不低于 KB_STRONG_SEM_MIN_REL：否则「语义沾边但整体证据很弱」
        # 的条目（实测「马拉松赛前减量」命中减重档案 rel 0.31~0.34）会被当成有证据，
        # 让模型误以为库里有答案。
        strong_sem = any((r.get("similarity") or 0) >= config.KB_SEM_ADMIT
                         and (r.get("relevance") or 0) >= config.KB_STRONG_SEM_MIN_REL
                         and not EmbeddingProvider.degraded() for r in recs[:3])
        if top < config.KB_MIN_EVIDENCE_SCORE and not fallback_ok and not strong_sem:
            # 证据不足：一条都不注入，避免用弱相关内容硬凑答案
            out = []
        self.last_evidence = {
            "ok": bool(out),
            "reason": "" if out else ("空泛提问" if all_generic else "未找到相关度足够的知识"),
            "top": round(top, 3), "items": len(out), "candidates": len(recs),
            "conflicts": sum(1 for r in out if r.get("conflicts")),
            "embedding": EmbeddingProvider.status(),
        }
        return out

    def _recall(self, query: str, strict: bool = True) -> list[dict]:
        """混合召回：语义 + 关键词双路候选合并，综合打分后返回降序列表（不裁剪）。

        打分：relevance = 0.55*语义 + 0.45*关键词(归一化) + 字段加权
              score     = relevance * 时间衰减 * 0.85 + importance * 0.15
        门槛：relevance 需达到 KB_MIN_SIM；
              语义弱（< KB_SEM_STRONG）时还要求提问词 idf 覆盖度达标，避免只沾高频词就注入；
              财务/日程提问只召回同领域条目，普通提问不召回财务/日程条目；
              空泛提问（去掉虚词后没有任何实体词）直接返回空，交给上层追问。
        strict=False 仅用于知识库页面搜索框（用户明确想按词翻库），不做上述收紧。
        """
        if self.store.count() == 0 or not (query or "").strip():
            return []
        w_sem = config.KB_SEM_WEIGHT
        w_lex = 1.0 - w_sem
        min_sim = config.KB_MIN_SIM
        q_concrete = set(concrete_tokens(query))
        generic_query = len(q_concrete) == 0
        self._last_generic = bool(generic_query and strict)
        if strict and generic_query:
            log.info("检索跳过：问题过于宽泛（无实体词） query=%r", (query or "")[:40])
            return []
        q_domains = self._query_domains(query)
        threshold = min_sim + (config.KB_GENERIC_SIM_MARGIN if generic_query else 0.0)

        # 1) 语义通道
        sem: dict[str, float] = {}
        n_sem = min(config.KB_SEMANTIC_CANDIDATES, max(self.store.count(), 1))
        for r in self.store.query(query, n_sem):
            sim = r.get("sim")
            if sim is not None and sim > 0:
                sem[r["id"]] = float(sim)
        # 嵌入后端变更：同步重建一次后重新取语义候选（只发生一次，代价可接受）
        if getattr(self.store, "need_rebuild", False):
            self.store.need_rebuild = False
            log.warning("检测到嵌入后端变更，触发向量索引全量重建")
            try:
                self.sync(force=True)
                for r in self.store.query(query, n_sem):
                    sim = r.get("sim")
                    if sim is not None and sim > 0:
                        sem[r["id"]] = float(sim)
            except Exception as e:
                log.error("向量索引重建失败，本轮仅用关键词通道: %s", e)
        # 降级嵌入：哈希向量只反映字面巧合，不是语义向量，语义通道直接弃用（权重 0），
        # 权重整体让给关键词通道——否则降级后既没有语义、关键词又被压到 0.45，
        # 正常问题会大面积查不到（实测「一天该吃多少蔬菜」直接 0 条），比不检索更糟。
        degraded = EmbeddingProvider.degraded()
        if degraded:
            w_sem = min(w_sem, config.KB_DEGRADED_SEM_WEIGHT)
            w_lex = 1.0 - w_sem

        # 2) 关键词通道（BM25，按本查询最高分归一化到 0~1）
        lex_raw = self._lex.search(query, config.KB_LEX_CANDIDATES)
        lex = {}
        if lex_raw:
            best = lex_raw[0][1] or 1.0
            lex = {kid: min(1.0, sc / best) for kid, sc in lex_raw}
        # 旁路记录本查询的语义分（供多路召回做「锚点」校验，不额外算一次嵌入）
        self._last_sem = sem

        candidates = set(sem) | set(lex)

        def _make(kid: str, s_sem: float, s_lex: float, relaxed: bool = False,
                  tag: str = "领域兜底") -> dict | None:
            rec = self._entry(kid)
            if not rec or rec.get("deprecated"):
                return None
            if config.KB_DOMAIN_ISOLATION:
                dom = self._domain_of(rec)
                if dom not in q_domains:
                    return None   # 单一领域提问硬隔离；跨领域组合问题按域集合放行
            if generic_query and s_lex <= 0:
                return None       # 泛化提问只认关键词实证，不接受纯语义联想
            cov = self._lex.term_coverage(query, kid) if strict else 1.0
            if strict and degraded and s_lex >= config.KB_LEX_ADMIT and not generic_query:
                # 离线时只靠词面召回。用实词覆盖率补偿自然问句中的虚词，
                # 长问句还需多处标题命中，避免单个高频词把无关记录带进回答。
                hits = q_concrete.intersection(self._lex.docs.get(kid, {}))
                if len(hits) >= 2:
                    cov = max(cov, self._lex.term_coverage(query, kid, content_only=True))
                    title_hits = hits.intersection(tokens(rec["title"]))
                    if (len(title_hits) >= 3 and len(set("".join(title_hits))) >= 4
                            and len(hits) * 4 >= len(q_concrete)):
                        cov = max(cov, config.KB_LEX_EVIDENCE_COV)
            # 只沾了几个高频词（语义弱 + 提问词覆盖度低）的条目不算证据；
            # relaxed 兜底（领域兜底 / 别名兜底）本身就不靠词面覆盖，跳过此门。
            if strict and not relaxed and s_sem < config.KB_SEM_STRONG \
                    and cov < config.KB_LEX_COVERAGE_MIN:
                return None
            # BM25 是按「本查询最高分」归一化的：只要库里有个条目恰好命中两个常见词，
            # 它就能拿到 lex=1.0。再乘问题词覆盖度，把「只命中少数词」的条目压下去，
            # 避免无答案问题在单主题语料上靠"温度/时间/冲突"这类高频词蒙混过关。
            s_lex_eff = s_lex * cov if strict else s_lex
            base = w_sem * s_sem + w_lex * s_lex_eff
            field_bonus, field_hits = self._field_bonus(rec, q_concrete)
            # 软饱和：直接相加会让同一本书的所有条目都顶到 1.0、彼此无法区分；
            # 用 base + bonus*(1-base) 保留排序梯度，同时不越过 1。
            relevance = min(1.0, base + field_bonus * (1.0 - min(base, 0.999)))
            # 准入三条路（取其一即可）：
            #  1) 综合相关度过线（原逻辑）；
            #  2) 关键词强实证 + 覆盖达标（同词命中，专名/型号靠它）；
            #  3) 语义强证据（同义改写、口语化提问，如「贫血」→「补铁」）。
            lex_evidenced = (s_lex >= config.KB_LEX_ADMIT
                             and cov >= config.KB_LEX_EVIDENCE_COV)
            # 语义强证据不受上面"关键词覆盖度"的连坐：同义改写/口语化提问本来就没有
            # 同词命中，靠 bge 相似度过线即可。降级嵌入（哈希）不适用这条。
            sem_evidenced = (not degraded and s_sem >= config.KB_SEM_ADMIT)
            if not relaxed and relevance < threshold \
                    and not lex_evidenced and not sem_evidenced:
                return None
            tf = self._time_factor(rec)
            importance = self._importance(rec, rec.get("source_type") or "other")
            score = relevance * tf * 0.85 + importance * 0.15
            age = self._age_days(rec)
            reasons = [f"语义{s_sem:.2f}", f"关键词{s_lex:.2f}", f"覆盖{cov:.2f}"]
            if field_hits:
                reasons.append("命中" + "/".join(field_hits))
            if tf < 0.999:
                reasons.append(f"时效衰减{tf:.2f}")
            if degraded:
                reasons.append("嵌入降级")
            if relaxed:
                reasons.append(tag)
            return {
                "id": kid, "title": rec["title"], "category": rec["category"],
                "content": rec["content"], "similarity": round(s_sem, 3),
                "relevance": round(relevance, 3),
                "source_type": rec.get("source_type") or "other",
                "source_name": rec.get("source_name") or "未整理",
                "drawer": f"{rec.get('source_type') or 'other'}::{rec.get('source_name') or '未整理'}",
                "importance": importance, "score": round(score, 4),
                "time_factor": round(tf, 3), "age_days": age,
                "stale": 0 <= age > 365,
                "match_reason": "、".join(reasons),
                "hits": 1,
            }

        recs = [r for r in (_make(k, sem.get(k, 0.0), lex.get(k, 0.0)) for k in candidates) if r]
        # 领域兜底：提问明确指向日程/财务（「我早上起不来怎么调整」），但通用准入把
        # 领域条目全滤掉了。这类问题的答案就在那几条领域记录里，域内按语义取一条，
        # 阈值更高（KB_DOMAIN_FALLBACK_SEM），且只在本域内选，不会串到书籍笔记。
        if not recs and not degraded and q_domains & {"finance", "schedule"}:
            for kid, sim in sorted(sem.items(), key=lambda x: -x[1]):
                if sim < config.KB_DOMAIN_FALLBACK_SEM:
                    break
                r = _make(kid, sim, 0.0, relaxed=True)
                if r:
                    recs.append(r)
                if len(recs) >= 2:
                    break
        if not recs:
            # 第八轮「标题/别名/摘要辅助匹配」兜底：口语化说法常与正文措辞不一致，
            # 常规双通道一条都召不回时，用增强层别名做一次低召回兜底（要求命中≥2 个
            # 实体词，宁缺毋滥；降级嵌入下同样适用）。
            recs = self._alias_fallback(query, q_concrete, _make)
        if not recs:
            return []
        # 3) 同抽屉内高度重叠只留一条（避免同一本书的多条笔记反复占预算）
        recs.sort(key=lambda x: -x["score"])
        fused, fused_sets = [], []
        for r in recs[:config.KB_FUSE_SCAN]:
            chars = set(r["content"] or "")
            dup = False
            for kept, kept_chars in zip(fused, fused_sets):
                if kept["drawer"] != r["drawer"]:
                    continue
                if self._set_overlap(chars, kept_chars) >= 0.9:
                    dup = True
                    break
            if dup:
                continue
            fused.append(r)
            fused_sets.append(chars)
        return fused

    def _alias_fallback(self, query: str, q_concrete: set, make) -> list[dict]:
        """别名兜底召回：常规双通道零结果时，按增强层别名与问题实体词的重合度取前 3 条。"""
        enh = enhance_items()
        if not enh or not q_concrete:
            return []
        scored = []
        for kid, e in enh.items():
            aliases = e.get("aliases") or []
            if not aliases:
                continue
            atoks = set()
            for a in aliases:
                atoks |= set(tokens(str(a)))
            inter = q_concrete & atoks
            if len(inter) >= 2:
                scored.append((len(inter), kid))
        if not scored:
            return []
        scored.sort(key=lambda x: -x[0])
        out = []
        for _, kid in scored[:3]:
            r = make(kid, 0.0, 0.0, relaxed=True, tag="别名兜底")
            if r:
                out.append(r)
        return out

    def _field_bonus(self, rec: dict, q_concrete: set) -> tuple[float, list[str]]:
        """字段加权：提问实体词在标题/来源名/标签/分类中出现时给额外加分。"""
        if not q_concrete:
            return 0.0, []
        boosts = config.KB_FIELD_BOOST
        bonus, hits = 0.0, []
        for field, key in (("title", "title"), ("source_name", "source_name"),
                           ("tags", "tags"), ("category", "category"),
                           ("aliases", "aliases"), ("keywords", "keywords")):
            val = rec.get(key) or ""
            if isinstance(val, list):
                val = " ".join(str(v) for v in val)
            ftoks = set(tokens(str(val)))
            inter = q_concrete & ftoks
            if not inter:
                continue
            ratio = min(1.0, len(inter) / max(1, min(2, len(q_concrete))))
            bonus += boosts.get(field, 0.0) * ratio
            hits.append({"title": "标题", "source_name": "来源", "tags": "标签",
                         "category": "分类", "aliases": "别名",
                         "keywords": "增强关键词"}[field])
        return min(0.4, bonus), hits

    def _expand_related(self, recs: list[dict]) -> list[dict]:
        """关联扩展（第八轮）：沿高置信关系补一跳相关条目。

        约束：只走 status=accepted 且 confidence ≥ KB_GRAPH_CONF 的边；
        最多补 KB_GRAPH_MAX_ADD 条；得分按 KB_GRAPH_DECAY 衰减并标记 related，
        不参与「证据是否充足」的判定，也不继承领域隔离之外的领域。
        """
        if not recs or not getattr(config, "KB_GRAPH_ENABLED", False):
            return recs
        edges = graph_edges()
        if not edges:
            return recs
        adj: dict[str, list[tuple[str, dict]]] = {}
        for e in edges:
            if e.get("status") != "accepted":
                continue
            if (e.get("confidence") or 0) < config.KB_GRAPH_CONF:
                continue
            adj.setdefault(e["source_id"], []).append((e["target_id"], e))
            adj.setdefault(e["target_id"], []).append((e["source_id"], e))
        if not adj:
            return recs
        have = {r["id"] for r in recs}
        out = list(recs)
        added = 0
        for r in recs[:3]:
            for nid, e in sorted(adj.get(r["id"], []),
                                 key=lambda x: -(x[1].get("confidence") or 0)):
                if added >= config.KB_GRAPH_MAX_ADD:
                    return out
                if nid in have:
                    continue
                rec = self._entry(nid)
                if not rec or rec.get("deprecated"):
                    continue
                if config.KB_DOMAIN_ISOLATION and \
                        self._domain_of(rec) != self._domain_of(r):
                    continue
                decay = config.KB_GRAPH_DECAY
                rel = round(min(1.0, (r.get("relevance") or 0) * decay), 3)
                out.append({
                    "id": nid, "title": rec["title"], "category": rec["category"],
                    "content": rec["content"], "similarity": 0.0, "relevance": rel,
                    "source_type": rec.get("source_type") or "other",
                    "source_name": rec.get("source_name") or "未整理",
                    "drawer": f"{rec.get('source_type') or 'other'}::"
                              f"{rec.get('source_name') or '未整理'}",
                    "importance": self._importance(rec, rec.get("source_type") or "other"),
                    "score": round((r.get("score") or 0) * decay, 4),
                    "time_factor": 1.0, "age_days": self._age_days(rec), "stale": False,
                    "match_reason": f"关联补充（{e['relation_type']}·{e['confidence']:.2f}）",
                    "hits": 1, "related": True, "related_via": {
                        "id": r["id"], "title": r["title"],
                        "relation": e["relation_type"], "confidence": e["confidence"],
                        "reason": e.get("reason") or ""},
                })
                have.add(nid)
                added += 1
        if added:
            log.info("关联扩展: 补充 %d 条（一跳，置信度≥%.2f）", added, config.KB_GRAPH_CONF)
        return out

    def _append_related(self, recs: list[dict], budget_tokens: int | None = None) -> list[dict]:
        """在已裁剪结果后追加关联条目（只补不挤：不影响已有排名与 Top5/Top10）。"""
        if not recs:
            return recs
        expanded = self._expand_related(recs)
        extras = [r for r in expanded if r.get("related")]
        if not extras:
            return recs
        budget_tokens = budget_tokens or config.KB_BUDGET_TOKENS
        max_chars = config.KB_MAX_ITEM_CHARS
        used = sum(int(len(r.get("content") or "") / 1.5) + 20 for r in recs)
        limit = config.KB_MAX_ITEMS + config.KB_GRAPH_MAX_ADD
        out = list(recs)
        for r in extras:
            if len(out) >= limit:
                break
            body = (r.get("content") or "")[:max_chars]
            est = int(len(body) / 1.5) + 20
            if used + est > budget_tokens:
                continue
            used += est
            out.append({**r, "content": body,
                        "title_note": f"{r['source_name']}·{r['title']}"})
        return out

    def _dedup(self, recs: list[dict]) -> list[dict]:
        """跨来源近重复去重：正文 token 集合 Jaccard 超阈值只保留分高者。

        token 集合只算一次（旧实现每次比较都重新切词，110 条候选要 6 千次切词、
        实测 480ms 以上），这里预计算后同规模只需几毫秒。
        """
        kept: list[dict] = []
        kept_toks: list[set] = []
        for r in recs:
            toks = set(tokens(r["content"][:800]))
            if any(_jaccard(toks, k) >= config.KB_DEDUP_JACCARD for k in kept_toks):
                continue
            kept.append(r)
            kept_toks.append(toks)
        return kept

    @staticmethod
    def _diversify_sources(recs: list[dict], anchor: str) -> None:
        """同来源软性多样化：同一来源已在前面占位时，后续条目按轻微因子降权。

        只调整排序分，不剔除、不设「一本书只能一条」硬上限；当提问里点名了来源
        （书名/文档名）时完全跳过多化，保证「查这本书」能拿到多条相关内容。
        """
        if not recs:
            return
        q = anchor or ""
        factor = config.KB_SAME_SOURCE_FACTOR
        seen: dict[str, int] = {}
        for r in sorted(recs, key=lambda x: -x["score"]):
            src = r.get("source_name") or ""
            if not src or src in q:
                continue
            n = seen.get(src, 0)
            seen[src] = n + 1
            if n >= 2:
                r["score"] = round(r["score"] * (factor ** max(0, n - 1)), 4)
                r["match_reason"] = (r.get("match_reason") or "") + "、同来源多样化"
        recs.sort(key=lambda x: -x["score"])

    @staticmethod
    def _demote_population_mismatch(recs: list[dict], anchor: str) -> None:
        """人群错配降权：提问未指定人群时，特定人群条目轻微下压排序。

        实测「一天喝多少奶够」前 3 名全是学龄儿童/孕妇饮水章节，而通用推荐量条目
        被挤到后面；这类错配是 Precision@5 偏低的主要形态之一。只改 score 排序，
        不改变准入候选集，因此不会降低 Recall@10，Recall@5 也保持稳定。
        """
        q = anchor or ""
        if any(t in q for t in POP_TOKENS):
            return
        factor = config.KB_POP_MISMATCH_FACTOR
        for r in recs:
            blob = f"{r.get('title') or ''}{r.get('source_name') or ''}{(r.get('content') or '')[:120]}"
            hit = next((t for t in POP_TOKENS if t in blob), "")
            if not hit:
                continue
            r["score"] = round(r["score"] * factor, 4)
            r["match_reason"] = (r.get("match_reason") or "") + f"、人群限定({hit})降权"

    @staticmethod
    def _annotate_conflicts(recs: list[dict]) -> list[dict]:
        """冲突标注：同标题（归一化后）但正文不同的条目互相标记，提醒上层说明冲突。"""
        def _key(t: str) -> str:
            return re.sub(r"[\s·｜|，,。.：:；;、（）()《》\-—_]+", "", t or "").lower()
        groups: dict[str, list[dict]] = {}
        for r in recs:
            groups.setdefault(_key(r["title"]), []).append(r)
        for key, items in groups.items():
            if len(items) < 2 or not key:
                continue
            bodies = {hashlib.md5((i["content"] or "")[:400].encode()).hexdigest() for i in items}
            if len(bodies) < 2:
                continue
            for i in items:
                i["conflicts"] = [{"id": o["id"], "title": o["title"],
                                   "updated_at": o.get("updated_at") or "",
                                   "age_days": o.get("age_days", -1)}
                                  for o in items if o["id"] != i["id"]]
                i["match_reason"] = (i.get("match_reason") or "") + "、存在同主题不同版本"
        return recs

    def _budget_cut(self, recs: list[dict]) -> list[dict]:
        """预算裁剪：按 score 降序（须已排序）填充 KB_BUDGET_TOKENS，超预算截断文本。

        至少返回一条（避免空注入）。返回条目带 source_type/source_name/importance
        及 title_note，供注入层标注来源与排序。
        """
        budget_tokens = config.KB_BUDGET_TOKENS
        max_chars = config.KB_MAX_ITEM_CHARS
        out, used_tokens = [], 0
        for r in recs:
            body = r["content"][:max_chars]
            est = int(len(body) / 1.5) + 20  # 含标题/来源标注开销
            if out and used_tokens + est > budget_tokens:
                break
            used_tokens += est
            out.append({**r, "content": body,
                        "title_note": f"{r['source_name']}·{r['title']}"})
        log.info("预算裁剪: 候选=%d 注入=%d 条 ~%d tok", len(recs), len(out), used_tokens)
        return out

    def _budget_cut_diversified(self, recs: list[dict],
                                budget_tokens: int | None = None,
                                anchors: list[str] | None = None) -> list[dict]:
        """预算裁剪（域覆盖均衡版）：先保证每个来源域（source_type::source_name）
        至少注入一条最高分条目，再按 score 填满剩余预算。

        anchors（第八轮）：多主题检索时每个子查询的最优条目 id，阶段 0 优先保底，
        避免「第一个主题分高就挤掉其他主题」导致多主题问题只答一半。
        """
        budget_tokens = budget_tokens or config.KB_BUDGET_TOKENS
        max_chars = config.KB_MAX_ITEM_CHARS
        if budget_tokens > config.KB_BUDGET_TOKENS:
            max_chars = max(max_chars, min(2400, budget_tokens // 5))
        ordered = sorted(recs, key=lambda x: -x["score"])
        if not ordered:
            return []

        def _app(r):
            body = r["content"][:max_chars]
            return ({**r, "content": body,
                     "title_note": f"{r['source_name']}·{r['title']}"},
                    int(len(body) / 1.5) + 20)

        out, used = [], 0
        picked: set[str] = set()
        # 阶段 0：多主题配额（每个子查询的最优条目保底一条，受预算与条数上限约束）
        if anchors and getattr(config, "KB_MULTITOPIC_QUOTA", False):
            by_id = {r["id"]: r for r in ordered}
            for kid in anchors:
                r = by_id.get(kid)
                if not r or kid in picked:
                    continue
                if len(out) >= config.KB_MAX_ITEMS:
                    break
                item, est = _app(r)
                if used + est > budget_tokens:
                    continue
                used += est
                out.append({**item, "topic_quota": True})
                picked.add(kid)
        seen_drawer: set[str] = set()
        # 阶段 1：每个来源域保底 1 条最高分（受预算约束，防止预算被单阶段耗尽）
        for r in ordered:
            if r["id"] in picked:
                continue
            d = r["drawer"]
            if d in seen_drawer:
                continue
            seen_drawer.add(d)
            item, est = _app(r)
            if out and used + est > budget_tokens:
                break
            used += est
            out.append(item)
            picked.add(r["id"])
        # 阶段 2：跨域按 score 填满剩余预算（条目数另有上限，避免同主题条目淹没上下文）
        for r in ordered:
            if r["id"] in picked:
                continue
            if len(out) >= config.KB_MAX_ITEMS:
                break
            item, est = _app(r)
            if used + est > budget_tokens:
                continue
            used += est
            out.append(item)
            picked.add(r["id"])
        log.info("域覆盖裁剪: 候选=%d 域=%d 注入=%d 条 ~%d tok",
                 len(recs), len(seen_drawer), len(out), used)
        return out

    @staticmethod
    def _importance(item: dict, source_type: str) -> float:
        """重要等级(0~1)：显式 importance 字段(高/中/低或0~1) > 来源类型偏置。

        用重要性区分优先级：就算符合度相近，个人档案/企业数据这类与用户决策
        强相关的知识应排在前；同一来源内再按符合度细分。
        """
        raw = item.get("importance") if isinstance(item.get("importance"), (int, float, str)) else ""
        label_map = {"高": 1.0, "中": 0.65, "低": 0.3,
                     "high": 1.0, "medium": 0.65, "low": 0.3,
                     "important": 1.0, "normal": 0.6, "次要": 0.3}
        if raw == "" or raw is None:
            return float(config.KB_IMPORTANCE_BY_SOURCE.get(source_type, 0.4))
        if isinstance(raw, (int, float)):
            return max(0.0, min(1.0, float(raw)))
        s = str(raw).strip().lower()
        return label_map.get(s,
                             float(config.KB_IMPORTANCE_BY_SOURCE.get(source_type, 0.4)))

    @staticmethod
    def _overlap(a: str, b: str) -> float:
        """两段文本的字面重叠度（并集内共同字符占比），用于同抽屉去重。"""
        if not a or not b:
            return 0.0
        return RetrievalIndex._set_overlap(set(a), set(b))

    @staticmethod
    def _set_overlap(sa: set, sb: set) -> float:
        """已切好字符集合的重叠度（批量比较时避免重复建集合）。"""
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / (len(sa | sb) or 1)

    def search_persona(self, query: str, persona: str = "", k: int = 6) -> list[dict]:
        """人物思维召回：检索与 query 相关、且来源对象匹配 persona 的条目。

        供「代入某位顶级人物思考」能力使用。当 persona 为空时退化为全库语义检索。
        """
        if self.store.count() == 0:
            return []
        res = self.store.query(query, min(k * 3, max(self.store.count(), 1)))
        out = []
        for r in res:
            meta = r.get("metadata") or {}
            if persona:
                pname = persona.replace("《", "").replace("》", "").strip()
                sname = (meta.get("source_name") or "").replace("《", "").replace("》", "").strip()
                if persona not in (meta.get("title", "") + (meta.get("source_name") or "")) \
                   and pname not in sname:
                    continue
            sim = r.get("sim")
            if sim is not None and sim < 0.45:
                continue
            item = self.kb.get(r["id"])
            if item:
                out.append({"id": item["id"], "title": item["title"],
                            "category": item["category"], "content": item["content"][:900],
                            "type": meta.get("type", ""), "source_name": meta.get("source_name", ""),
                            "similarity": round(sim, 3) if sim is not None else None})
            if len(out) >= k:
                break
        return out
