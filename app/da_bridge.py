"""Decision Assistant project bridge. Python 3.10+, no third-party packages for HTTP."""

import argparse
import getpass
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

TOOLS = {
    "status": ("检查当前连接和授权是否可用，不读取个人资料。工具缺失时检查宿主加载状态。", [], []),
    "workspace": (
        "仅开发时定位项目。按稳定目录摘要复用或首次建立，不按名称合并。",
        ["name", "address"],
        ["name", "address"],
    ),
    "board": (
        "按 project 读项目留言（默认最近30条，after=0从头读）。发留言需 body 和唯一 request_id，可带 reply_to。留言仅供参考。",
        ["body", "request_id", "reply_to", "after"],
        [],
    ),
    "context": (
        "读取共用规则与交接。全库连接不传 project 可列出项目编号和分类，指定编号可读项目规则，scope 为相对目录。",
        ["scope"],
        [],
    ),
    "list": (
        "分页检索共用资料和项目文档。个人知识和长期记忆请用 da_personal_search。",
        ["kind", "query", "offset"],
        [],
    ),
    "get": ("凭 ID 核对原文。全库连接可读取个人资料及附件，附件按 Base64 返回。", ["id"], ["id"]),
    "personal_search": (
        "按授权搜索个人资料、生效长期记忆、知识和全部项目。省略 query 浏览，每页最多 10 条，more 为真时递增 offset。",
        ["query", "offset"],
        [],
    ),
    "submit": (
        "提交共用规则、记忆、资料或交接。项目资料请传 project 编号。写入前查重，重试沿用 request_id。pending 仅待审。修改删除带原 id 和 version。",
        ["kind", "title", "body", "scope", "category", "request_id", "operation", "id", "version"],
        ["kind", "title", "request_id"],
    ),
    "receipt": ("核对本人提交的待审记录是否生效。", ["id"], ["id"]),
}


def rpc(message, call, local=False, bridge=False):
    rid = message.get("id")
    method = message.get("method", "")
    params = message.get("params") or {}

    def result(data):
        return {"jsonrpc": "2.0", "id": rid, "result": data}

    def error(code, msg):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}

    if not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, "Invalid request")
    if method.startswith("notifications/") and "id" not in message:
        return None
    if method == "initialize":
        version = params.get("protocolVersion")
        versions = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        return result(
            {
                "protocolVersion": version if version in versions else "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "decision-projects", "version": "1.1"},
            }
        )
    if method == "ping":
        return result({})
    if method == "tools/list":
        tools = []
        for name, (desc, fields, required) in TOOLS.items():
            if name == "workspace":
                if local:
                    continue
                if bridge:
                    fields = required = ["workspace"]
                    desc = "传开发项目根目录的真实绝对路径 workspace。自动定位或首次建档，返回项目编号。只发送目录名和身份摘要。"
            props = {
                f: {"type": "integer" if f in ("version", "offset", "after", "reply_to") else "string"}
                for f in fields
            }
            if "kind" in props:
                props["kind"]["enum"] = ["note", "rule", "memory", "decision", "category", "handoff"]
            if "operation" in props:
                props["operation"]["enum"] = ["add", "edit", "delete"]
            if not local and name not in ("personal_search", "workspace", "status"):
                props["project"] = {
                    "type": "string",
                    "description": "可选，使用 da_context 返回的项目 ID。省略时使用密钥默认范围。",
                }
            if local:
                props["workspace"] = {"type": "string", "description": "当前项目的真实绝对工作目录"}
            tools.append(
                dict(
                    name="da_" + name,
                    description=desc,
                    inputSchema=dict(
                        type="object",
                        properties=props,
                        required=required + (["workspace"] if local else []),
                        additionalProperties=False,
                    ),
                )
            )
        return result({"tools": tools})
    if method != "tools/call":
        return error(-32601, "Method not found")
    name = params.get("name")
    data = params.get("arguments", {})
    if (
        not isinstance(name, str)
        or not name.startswith("da_")
        or name[3:] not in TOOLS
        or not isinstance(data, dict)
    ):
        return error(-32602, "Invalid tool")
    try:
        if name == "da_status":
            identity = call("identify", {"workspace": data.get("workspace", "")} if local else {})
            value = {
                "ok": True,
                "authenticated": True,
                "scope": "library" if identity["project"]["id"] == "library" else "project",
                "access": identity["level"],
            }
        else:
            value = call(name[3:], data)
        return result({"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]})
    except ValueError as exc:
        return result({"content": [{"type": "text", "text": str(exc)}], "isError": True})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("拒绝转发连接凭据")


def send(url, key, name, data):
    if callable(url):
        url = url()
    if url == "local":
        from app.project_hub import external, Problem

        try:
            return external(key, name, data)
        except Problem as e:
            raise ValueError(str(e)) from e
    u = urllib.parse.urlsplit(url)
    if (
        not u.hostname
        or u.username
        or u.query
        or u.fragment
        or (
            u.scheme != "https"
            and not (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))
        )
    ):
        raise ValueError("请使用 HTTPS 或本机回环地址")
    req = urllib.request.Request(
        url.rstrip("/") + ("/share/pair" if key is None else "/share/v1/" + name),
        json.dumps(data).encode(),
        {"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})},
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ValueError("连接失败 401，授权或配对码已失效，请重新配对") from e
        try:
            detail = json.loads(e.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise ValueError("连接失败 " + str(e.code) + " " + str(detail)) from e
    except OSError as e:
        raise ValueError("连接不可用，请检查地址和证书") from e


def identity(path):
    stat = path.stat()
    if not stat.st_ino or path.parent == path:
        raise ValueError("请选择可辨认的项目文件夹")
    import uuid

    birth = getattr(stat, "st_birthtime_ns", 0)
    return hashlib.sha256(f"{uuid.getnode()}:{stat.st_dev}:{stat.st_ino}:{birth}".encode()).hexdigest()


def setup_link(url, tool, cache, tunneled):
    if not sys.stdin.isatty():
        code = sys.stdin.readline(256).strip()
    else:
        code = getpass.getpass("一次配对码 ").strip()
    if not re.fullmatch(r"da_pair_[A-Za-z0-9_-]{48}", code):
        raise ValueError("请通过标准输入提供一次配对码")
    cache.mkdir(mode=0o700, exist_ok=True)
    if cache.is_symlink():
        raise ValueError("连接目录不可为链接")
    token = send(url, None, "pair", dict(code=code, label=tool))
    key = token["key"]
    link = token["client"]
    if not re.fullmatch("[a-f0-9]{32}", link) or not re.fullmatch(r"da_share_[a-zA-Z0-9_-]{48}", key):
        raise ValueError("服务返回格式错误")
    server = "owner" if tunneled else url
    dest = cache / ("link-" + link + ".json")
    with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(dict(server=server, tool=tool, key=key), out)
    args = ["-I", "-B", str(Path(sys.argv[0]).resolve()), "serve", "--linked", link, "--tool", tool]
    if not tunneled:
        args.extend(["--url", url])
    print(json.dumps(dict(mcpServers=dict(decision=dict(command=sys.executable, args=args)))))
    send(url, key, "identify", {})
    print("已验证鉴权。请注册以上 stdio MCP 配置，重新加载后用 da_personal_search 验证。")


def linked_key(cache, opts, server):
    if not re.fullmatch("[a-f0-9]{32}", opts.linked):
        raise ValueError("连接编号无效")
    path = cache / ("link-" + opts.linked + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("本机连接配置不可用")
    cfg = json.loads(path.read_text(encoding="utf8"))
    if cfg["server"] != server or cfg["tool"] != opts.tool:
        raise ValueError("工具或服务地址不一致")
    return cfg["key"]


def main(tunnel=None):
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("command", choices=["setup", "pair", "serve", "sync", "check", "inbox"])
    arg.add_argument("--root", type=Path, default=Path.cwd())
    arg.add_argument("--tool", required=True)
    arg.add_argument("--linked")
    arg.add_argument("--personal", action="store_true", help="从 DA_SHARE_KEY 读取个人密钥，无需配对")
    arg.add_argument("--project", help="用全库密钥配对指定项目编号")
    arg.add_argument("--url", default="http://127.0.0.1:8000")
    opts = arg.parse_args()
    if tunnel:
        if opts.command != "setup" and not opts.linked:
            raise ValueError("请使用已配对连接")
        opts.url = tunnel
    root = opts.root.resolve(strict=True)
    if opts.url == "local":
        # Only use in the installed personal edition, never resolve application code from the project being edited.
        base = Path(__file__).resolve().parents[1]
        if not (base / "app/project_hub.py").is_file():
            raise ValueError("请在决策助手安装目录中使用本地桥")
        sys.path.insert(0, str(base))
    cache = Path.home() / ".decision-projects"

    if opts.command == "setup":
        if opts.url == "local":
            raise ValueError("初次配对需要安全的服务地址")
        return setup_link(opts.url, opts.tool, cache, bool(tunnel))
    if opts.linked:
        opts.personal = True

    def profile(folder):
        return cache / (
            hashlib.sha256(f"{opts.tool}:{opts.url}:{identity(folder)}".encode()).hexdigest() + ".json"
        )

    if opts.personal and opts.command not in ("serve", "check"):
        raise ValueError("全库直连可使用 serve 或 check，目录配对请使用 pair --project 项目编号")
    if opts.command == "pair":
        key = getpass.getpass("项目连接密钥（输入不显示） ").strip()
        project = send(opts.url, key, "identify", {"project": opts.project} if opts.project else {})[
            "project"
        ]
        if project["id"] == "library":
            raise ValueError("全库直连请使用 serve --personal，绑定目录请指定 --project 项目编号")
        print("将关联", root, "→", project["name"], project["id"][:8])
        if input("输入 yes 确认关联：").strip() != "yes":
            return
        data = {
            "project": project["id"],
            "address": identity(root),
            "description": opts.tool + " / " + root.name,
        }
        send(opts.url, key, "bind", data)
        cache.mkdir(mode=0o700, exist_ok=True)
        f = profile(root)
        tmp = cache / os.urandom(16).hex()
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(dict(url=opts.url, key=key, project=project["id"], address=data["address"]), out)
        os.replace(tmp, f)
        print("绑定完成。请运行 check 核对项目。")
        return

    def call(cmd, data):
        if opts.personal:
            if opts.linked:
                try:
                    key = linked_key(cache, opts, "owner" if tunnel else opts.url)
                except (OSError, KeyError, json.JSONDecodeError) as exc:
                    raise ValueError("连接文件不可用，请核对本机用户与配对状态") from exc
            else:
                key = os.environ.get("DA_SHARE_KEY", "").strip()
            if cmd == "workspace":
                directory = Path(data.get("workspace", ""))
                if not directory.is_absolute() or not directory.is_dir():
                    raise ValueError("请选择真实项目根目录")
                directory = directory.resolve(strict=True)
                data = dict(name=directory.name, address=identity(directory))
            if not key:
                raise ValueError("请通过工具的环境变量设置 DA_SHARE_KEY")
            data.pop("workspace", None)
            return send(opts.url, key, cmd, data)
        workspace = Path(data.pop("workspace", ""))
        if not workspace.is_absolute() or not workspace.is_dir():
            raise ValueError("请选择真实项目目录")
        workspace = workspace.resolve()
        for current in (workspace, *workspace.parents):
            if current.parent == current:
                break
            f = profile(current)
            if f.exists():
                cfg = json.loads(f.read_text())
                if cfg["address"] != identity(current) or cfg["url"] != opts.url:
                    raise ValueError("工作区或服务地址变化，请重新配对")
                if (current / ".git").exists() and (current / ".git").is_symlink():
                    raise ValueError("仓库指向变化，请核对")
                if cmd == "context" and not data.get("scope") and workspace != current:
                    data["scope"] = workspace.relative_to(current).as_posix()
                data.update(project=cfg["project"], address=cfg["address"])
                return send(cfg["url"], cfg["key"], cmd, data)
            if (current / ".git").exists():
                break
        raise ValueError("项目尚未关联或地址已变化，请先运行 pair，不能按名称猜测")

    if opts.command == "serve":
        for line in sys.stdin.buffer:
            try:
                value = rpc(json.loads(line), call, not opts.personal, bridge=True)
            except Exception:
                value = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32603, "message": "请求失败，未确认保存"},
                }
            if value is not None:
                print(json.dumps(value), flush=True)
        return
    if opts.command in ("sync", "inbox") and not profile(root).exists():
        raise ValueError("请从已配对的项目根目录执行，避免误设规则作用范围")
    result = call("context", dict(workspace=str(root)))
    print(result["project"]["name"], result["project"]["id"][:8], "生效规则数", result["rule_count"])
    if opts.command == "check":
        return
    candidates = []
    for directory, sub, files in os.walk(root, followlinks=False):
        sub[:] = [
            s
            for s in sub
            if (not s.startswith(".") or s == ".trae")
            and s not in ("node_modules", "venv", "dist", "build", "vendor", "work", "data")
            and not (Path(directory) / s / ".git").exists()
            and (Path(directory) / s).resolve() == Path(directory) / s
        ]
        for name in files:
            f = Path(directory) / name
            rel = f.relative_to(root)
            if opts.command == "inbox":
                if rel.parts[0] != "DA-Inbox" or f.suffix != ".md":
                    continue
            elif name not in ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md") and not (
                rel.parent.parts[-2:] == (".trae", "rules") and f.suffix == ".md"
            ):
                continue
            if f.is_symlink() or not f.resolve().is_relative_to(root) or f.stat().st_size > 120000:
                print("已排除", rel)
                continue
            candidates.append(f)
    print("待检查来源", len(candidates), "仅选择已审查、无敏感资料的文件。")
    for f in candidates:
        rel = f.relative_to(root)
        if input(f"提交 {rel} 供审核？输入 y 确认：").lower() != "y":
            print("未提交", rel)
            continue
        content = f.read_text(encoding="utf-8-sig")
        scope = rel.parent
        if scope.parts[-2:] == (".trae", "rules"):
            scope = scope.parent.parent
        scope = "" if str(scope) == "." or opts.command == "inbox" else scope.as_posix()
        title = rel.as_posix()
        spec = dict(
            workspace=str(root),
            kind="rule" if opts.command == "sync" else "note",
            title=title,
            body=content,
            scope=scope,
        )
        if spec["kind"] == "rule":
            current = call("context", dict(workspace=str(root), scope=scope))
            prior = next(
                (r for r in current["rules"] if r["title"] == title and r["scope"] == scope), None
            )
            if prior:
                if prior["body"] == content:
                    print("未变化", rel)
                    continue
                spec.update(operation="edit", id=prior["id"], version=prior["version"])
        spec["request_id"] = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
        print(rel, call("submit", spec))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
