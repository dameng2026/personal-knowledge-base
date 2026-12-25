# -*- coding: utf-8 -*-
"""联网搜索工具：Bing 网页搜索（主）+ DuckDuckGo（备选，需网络可达）。

供模型通过 function calling 自主调用。
"""
import html
import re

import httpx

from app.logging_util import get_logger

log = get_logger()

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 提供给模型的工具定义（OpenAI function 格式）
WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "搜索互联网获取最新信息。当用户问题涉及实时数据、新闻、近期行情、"
            "最新政策或知识库未覆盖的内容时，应调用此工具。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词，简洁明确，可用中文"},
            },
            "required": ["query"],
        },
    },
}

# 知识保存工具：模型可自主将提炼的知识点录入用户知识库（新增）
SAVE_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "save_knowledge",
        "description": (
            "将知识保存到知识库（新增一条）。当用户要求记录、保存、录入知识"
            "（如「录入知识库」「记下来」「提炼要点并保存」「记住」），提供长期有效"
            "信息（身份/背景/习惯/偏好），或设定对话规则/原则时，必须调用此工具；"
            "只有工具确认保存成功后才能告知用户已保存。\n"
            "内容要求：先用你的推理能力对信息重新整理——提炼要点、精简表达、捋顺逻辑，"
            "输出为结构化 Markdown（可用小标题/列表），使其成为独立可读、LLM 可直接"
            "引用的知识条目；禁止原样粘贴用户原话或对话片段。\n"
            "边界（重要）：不要把用户要求润色/改写/整理/捋顺口吻的待处理业务文本"
            "（产品文案、话术、稿件等）当作知识入库——那是改写任务而非可复用知识；"
            "只有在用户明确表达「记住这个技巧/规则/原则」时才保存。\n"
            "分类：优先使用已有分类（可调用 list_categories 查看）；若内容属于全新主题、"
            "现有分类均不合适，可先调用 create_category 新建分类再保存。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "知识标题，简洁明了"},
                "content": {"type": "string", "description": "知识正文（Markdown，包含核心要点，尽量结构化）"},
                "category": {"type": "string", "description": "分类名称（已有分类或新建分类）"},
            },
            "required": ["title", "content"],
        },
    },
}

# 知识查询工具：从用户知识库检索已有内容
SEARCH_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "查询知识库中的已有知识。当用户询问「我记过什么」「知识库里有没有…」、"
            "需要调用既有原则/规则/决策记录，或需要「先看完某分类全部知识再动笔」时调用。"
            "传 query 做语义检索（返回条目标题、id 与内容摘要）；传 category 则全量读取该分类条目"
            "（返回 id、标题与完整内容）。query 与 category 至少提供一个。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "查询关键词（语义检索，用中文）"},
                "category": {"type": "string",
                             "description": "分类名称：传该分类名可全量读取其下全部条目（用于全面掌握某分类后再作答）"},
            },
        },
    },
}

# 知识更新工具：按 id 修改已有条目
UPDATE_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "update_knowledge",
        "description": (
            "更新用户知识库中已有的知识条目（按 search_knowledge 返回的 id）。"
            "当用户要求修改、更正、补充之前记录的内容时调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kid": {"type": "string", "description": "待更新的知识条目 id"},
                "title": {"type": "string", "description": "新标题（可选）"},
                "content": {"type": "string", "description": "新正文（Markdown，可选）"},
                "category": {"type": "string", "description": "新分类名称（已有分类或新建分类，可选）"},
            },
            "required": ["kid"],
        },
    },
}

# 知识删除工具：按 id 删除已有条目
DELETE_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "delete_knowledge",
        "description": (
            "删除用户知识库中已有的知识条目（按 search_knowledge 返回的 id）。"
            "仅在用户明确要求删除某条知识时调用；删除前应向用户确认条目标题。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kid": {"type": "string", "description": "待删除的知识条目 id"},
            },
            "required": ["kid"],
        },
    },
}

# 分类列表工具：查看全部知识分类
LIST_CATEGORIES_TOOL = {
    "type": "function",
    "function": {
        "name": "list_categories",
        "description": (
            "查看用户知识库的全部分类（含各分类条目数与关键词）。"
            "保存/移动知识前如需确认有哪些分类、或用户询问「有哪些分类」时调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}

# 分类创建工具：为知识库新建分类
CREATE_CATEGORY_TOOL = {
    "type": "function",
    "function": {
        "name": "create_category",
        "description": (
            "为用户知识库新建一个分类。当用户要求创建/新增一个分类，"
            "或保存的知识属于全新主题、现有分类均不合适时调用；创建成功后再用该分类保存知识。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "新分类名称，简洁明确（2-6 字为宜）"},
                "keywords": {"type": "array", "items": {"type": "string"},
                             "description": "该分类的识别关键词（用于自动归类，可选）"},
            },
            "required": ["name"],
        },
    },
}

# 分类重命名工具
RENAME_CATEGORY_TOOL = {
    "type": "function",
    "function": {
        "name": "rename_category",
        "description": (
            "重命名知识库中的分类，其下全部条目随之迁移。"
            "当用户要求把某分类改名时调用；先调用 list_categories 确认原分类名。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "原分类名称"},
                "new_name": {"type": "string", "description": "新分类名称"},
            },
            "required": ["name", "new_name"],
        },
    },
}

# 分类删除工具
DELETE_CATEGORY_TOOL = {
    "type": "function",
    "function": {
        "name": "delete_category",
        "description": (
            "删除知识库中的一个分类，其下条目会迁移到「其他」分类（不丢失内容）。"
            "当用户明确要求删除某分类时调用；先调用 list_categories 确认分类名及其条目数，"
            "删除前应向用户说明条目将迁移到「其他」。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "待删除的分类名称"},
                "move_to": {"type": "string", "description": "条目迁移目标分类（默认「其他」，可选）"},
            },
            "required": ["name"],
        },
    },
}

KNOWLEDGE_TOOLS = [
    SAVE_KNOWLEDGE_TOOL, SEARCH_KNOWLEDGE_TOOL,
    UPDATE_KNOWLEDGE_TOOL, DELETE_KNOWLEDGE_TOOL,
    LIST_CATEGORIES_TOOL, CREATE_CATEGORY_TOOL,
    RENAME_CATEGORY_TOOL, DELETE_CATEGORY_TOOL,
]


def _strip_tags(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _bing_search(query: str, max_results: int = 5) -> list[dict]:
    r = httpx.get(
        "https://www.bing.com/search",
        params={"q": query, "count": max_results * 2},
        headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"},
        timeout=15, follow_redirects=True,
    )
    r.raise_for_status()
    items = []
    for m in re.finditer(r'<li class="b_algo".*?</li>', r.text, re.S):
        block = m.group(0)
        tm = re.search(r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>', block, re.S)
        if not tm:
            continue
        sm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        items.append({
            "title": _strip_tags(tm.group(2)),
            "url": tm.group(1),
            "snippet": _strip_tags(sm.group(1))[:300] if sm else "",
        })
        if len(items) >= max_results:
            break
    return items


def _ddgs_search(query: str, max_results: int = 5) -> list[dict]:
    from ddgs import DDGS
    with DDGS() as d:
        raw = list(d.text(query, max_results=max_results))
    return [{"title": x.get("title", ""), "url": x.get("href") or x.get("url", ""),
             "snippet": (x.get("body") or "")[:300]} for x in raw]


def web_search(query: str, max_results: int = 5) -> list[dict]:
    """执行搜索：Bing 优先，失败降级 DuckDuckGo。返回结果列表（供模型使用）。"""
    for backend in (_bing_search, _ddgs_search):
        try:
            items = backend(query, max_results)
            if items:
                log.info("web_search[%s]: %s -> %s 条", backend.__name__, query, len(items))
                return items
        except Exception as e:
            log.warning("web_search 后端 %s 失败: %s", backend.__name__, e)
    return []


def tool_result(query: str) -> str:
    """工具调用返回值：序列化的搜索结果文本。"""
    items = web_search(query)
    if not items:
        return "搜索未返回结果，请基于已有知识回答并说明信息可能不是最新。"
    lines = [f"搜索「{query}」结果："]
    for i, x in enumerate(items, 1):
        lines.append(f"{i}. {x['title']}\n   链接: {x['url']}\n   摘要: {x['snippet']}")
    return "\n".join(lines)
