# -*- coding: utf-8 -*-
"""规则执行模块：Markdown 知识条目中内嵌 python 代码块，可提取参数并执行。

规则即知识：凡是 frontmatter 含 类型(计算规则/评分规则/条件判断规则/流程规则)
且正文含 ```python 代码块的知识条目，即为可执行规则。
"""
import ast
import re

import config
from app.knowledge import extract_code_blocks
from app.logging_util import get_logger

log = get_logger()

RULE_TYPES = ["计算规则", "评分规则", "条件判断规则", "流程规则"]
# 允许执行的内置（受限命名空间）
_SAFE_BUILTINS = {"abs": abs, "min": min, "max": max, "round": round, "sum": sum,
                  "len": len, "sorted": sorted, "float": float, "int": int, "str": str,
                  "range": range, "pow": pow, "enumerate": enumerate, "zip": zip, "map": map}


def _func_signature(code: str) -> list[dict]:
    """提取代码块中所有函数名与形参名（支持中文形参）。"""
    funcs = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return funcs
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            funcs.append({
                "name": node.name,
                "params": [a.arg for a in node.args.args],
            })
    return funcs


class RuleEngine:

    def __init__(self, kb):
        self.kb = kb

    # ---------- 规则发现 ----------
    def list_rules(self) -> list[dict]:
        rules = []
        for e in self.kb.all_entries():
            if not e.get("has_code"):
                continue
            item = self.kb.get(e["id"])
            if not item:
                continue
            codes = extract_code_blocks(item["content"])
            if not codes:
                continue
            funcs = []
            for c in codes:
                funcs.extend(_func_signature(c))
            rules.append({
                "id": e["id"], "title": e["title"], "category": e["category"],
                "type": item.get("type") or "计算规则",
                "functions": funcs,
                "content": item["content"],
            })
        return rules

    def match(self, message: str) -> dict | None:
        """按分类关键词 + 规则标题命中匹配候选规则。"""
        from app.knowledge import classify
        best = None
        for r in self.list_rules():
            title = r["title"]
            if title and (title.split("_")[-1] in message or title in message):
                return r
            if classify(message) == r["category"] and classify(message) != config.DEFAULT_CATEGORY:
                best = r
        return best

    # ---------- 执行 ----------
    def execute(self, rule_id: str, params: dict, function: str | None = None) -> dict:
        item = self.kb.get(rule_id)
        if not item:
            return {"ok": False, "error": "规则不存在"}
        codes = extract_code_blocks(item["content"])
        if not codes:
            return {"ok": False, "error": "该知识条目无可执行代码块"}
        code = "\n".join(codes)
        namespace = {"__builtins__": _SAFE_BUILTINS}
        try:
            exec(code, namespace)  # noqa: S102 - 本地个人系统，规则由用户自己编写
        except Exception as e:
            return {"ok": False, "error": f"规则代码加载失败: {e}"}
        # 选择目标函数：显式指定 > 与参数匹配 > 最后定义的函数
        funcs = _func_signature(code)
        target = None
        if function:
            target = function
        elif funcs:
            for f in funcs:
                if all(p in params for p in f["params"]):
                    target = f["name"]
                    break
            if not target:
                target = funcs[-1]["name"]
        if not target or target not in namespace or not callable(namespace[target]):
            return {"ok": False, "error": "未找到可执行函数"}
        sig = next((f for f in funcs if f["name"] == target), {"params": []})
        missing = [p for p in sig["params"] if p not in params]
        if missing:
            return {"ok": False, "error": f"缺少参数: {', '.join(missing)}",
                    "required_params": sig["params"]}
        # 类型转换：数值型参数转 float
        call_args = {}
        for p in sig["params"]:
            v = params[p]
            if isinstance(v, (int, float)):
                call_args[p] = v
            else:
                try:
                    call_args[p] = float(v)
                except (TypeError, ValueError):
                    call_args[p] = v
        try:
            result = namespace[target](**call_args)
        except Exception as e:
            return {"ok": False, "error": f"规则执行出错: {e}", "required_params": sig["params"]}
        return {
            "ok": True, "rule": item["title"], "id": rule_id, "function": target,
            "params": call_args, "result": result if isinstance(result, (str, int, float, bool, list, dict)) else str(result),
        }

    def extract_params_with_llm(self, rule: dict, message: str, llm) -> dict | None:
        """用 LLM 从用户输入提取规则参数（中文形参名直接作为 JSON key）。"""
        funcs = rule.get("functions") or []
        if not funcs:
            return None
        f = funcs[-1]
        prompt = (
            f"从下面的用户输入中提取调用函数所需参数，只输出 JSON（无法确定时对应值设为 null，不要输出其他内容）。\n"
            f"函数形参: {f['params']}\n用户输入: {message}"
        )
        raw = llm.chat_text([{"role": "user", "content": prompt}])
        if not raw:
            return None
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        import json
        try:
            params = json.loads(m.group(0))
            return {k: v for k, v in params.items() if v is not None}
        except Exception:
            return None
