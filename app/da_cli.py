"""Read-only fallback for a paired Decision stdio connector. Run with the registered Python -I -B."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid


class Failure(Exception):
    pass


def config_path(opts):
    if opts.config:
        if not opts.config.is_absolute():
            raise Failure("请通过 --config 指定已确认的用户级配置绝对路径")
        return opts.config
    home = Path.home()
    if opts.host == "workbuddy":
        return home / ".workbuddy/mcp.json"
    if opts.host == "codex":
        return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml"
    if opts.host == "traework":
        root = os.environ.get("APPDATA")
        if root:
            paths = [
                f
                for f in Path(root).glob("TRAE*/User/mcp.json")
                if f.with_name("settings.json").is_file() and f.is_file()
            ]
            if len(paths) == 1:
                return paths[0]
        raise Failure("请从当前 TraeWork 的用户数据目录确认 User/mcp.json，再指定 --config")
    raise Failure("请指定 --host 或 --config，不自动借用其他工具的连接")


def command(path):
    if not path.is_absolute() or not path.is_file():
        raise Failure("未找到用户配置，请核对当前账号和实际目录，用 --config 指定")
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".toml":
        try:
            import tomllib
        except ImportError:
            raise Failure("解析 Codex 配置需要 Python 3.11+")
        entry = tomllib.loads(raw)["mcp_servers"]["decision"]
    else:
        entry = json.loads(raw)["mcpServers"]["decision"]
    if entry.get("disabled") or entry.get("enabled") is False:
        raise Failure("decision 已禁用，请检查宿主授权")
    exe, args = Path(entry["command"]), entry["args"]
    # Never execute arbitrary programs or extra flags taken from a workspace/config.
    if not exe.is_absolute() or not exe.is_file() or not exe.samefile(sys.executable):
        raise Failure("请核实注册的 Python 路径，并用同一解释器运行本程序")
    if (
        not isinstance(args, list)
        or len(args) not in (8, 10)
        or not all(isinstance(x, str) for x in args)
        or args[:2] != ["-I", "-B"]
        or args[3:5] != ["serve", "--linked"]
        or not re.fullmatch("[a-f0-9]{32}", args[5])
        or args[6] != "--tool"
        or not args[7]
        or (len(args) == 10 and args[8] != "--url")
    ):
        raise Failure("连接参数不符合 setup 输出，请检查注册信息")
    folder = Path.home() / ".decision-projects"
    script = Path(args[2])
    if (
        script.parent != folder
        or script.name not in {"decision_connect.py", "da_bridge.py"}
        or not script.is_file()
        or script.is_symlink()
        or folder.resolve() != folder
    ):
        raise Failure("请核对用户目录下已验证的连接脚本路径")
    return [sys.executable, *args]


def request(cmd, tool, data, check):
    calls = [
        (
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="decision-check", version="1"),
            ),
        ),
        ("notifications/initialized", {}),
        ("tools/list", {}),
    ]
    if tool:
        calls.append(("tools/call", dict(name=tool, arguments=data)))
    payload = []
    for n, (method, params) in enumerate(calls):
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if n != 1:
            msg["id"] = n
        payload.append(json.dumps(msg) + "\n")
    # The bundled server is sequential and reads JSON lines through EOF.
    proc = subprocess.run(
        cmd, input="".join(payload).encode(), capture_output=True, timeout=40, cwd=Path.home()
    )
    if proc.returncode:
        raise Failure("连接器启动失败，请检查脚本完整性、Python 和权限")
    replies = {msg["id"]: msg for msg in map(json.loads, proc.stdout.splitlines()) if "id" in msg}
    if replies[0]["result"]["protocolVersion"] not in (
        "2024-11-05",
        "2025-03-26",
        "2025-06-18",
        "2025-11-25",
    ):
        raise Failure("协议版本不兼容")
    names = [t["name"] for t in replies[2]["result"]["tools"]]
    if not tool:
        return names
    if tool not in names:
        raise Failure("连接器未提供该工具，请检查版本和授权范围")
    result = replies[3]["result"]
    body = result["content"][0]["text"]
    if result.get("isError"):
        if any(s in body for s in ("401", "配对", "连接配置", "连接文件", "不一致", "连接编号")):
            raise Failure("请检查链接、原工具名和服务地址，授权失效时重新配对")
        raise Failure("调用失败，请检查服务、加密通道、权限及参数，尚未查证")
    value = json.loads(body)
    if check:
        if "da_get" not in names or not isinstance(value.get("items"), list):
            raise Failure("个人知识查询未通过")
        return dict(connected=True, tools=len(names), search=True, host_loaded="unknown")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    host = parser.add_mutually_exclusive_group()
    host.add_argument("--host", choices=["workbuddy", "traework", "codex"], type=str.lower)
    host.add_argument("--config", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--list", action="store_true")
    parser.add_argument("tool", nargs="?")
    parser.add_argument("input", nargs="?")
    opts = parser.parse_args()
    tool = opts.tool
    raw = opts.input
    if (opts.check or opts.list) and tool:
        raise Failure("检查模式无需指定工具")
    if opts.check:
        tool, raw = "da_personal_search", uuid.uuid4().hex
    elif not opts.list and tool not in {
        "da_status",
        "da_personal_search",
        "da_get",
        "da_context",
        "da_list",
        "da_receipt",
        "da_board",
    }:
        raise Failure("请指定只读工具或 --check / --list")
    if raw == "-":
        raw = sys.stdin.buffer.read().decode("utf-8-sig")
    if raw is not None and not raw.lstrip().startswith("{") and tool == "da_personal_search":
        data = {"query": raw}
    else:
        data = json.loads(raw if raw is not None else "{}")
    if not isinstance(data, dict) or (tool == "da_board" and set(data) - {"project", "after"}):
        raise Failure("仅支持只读 JSON 对象")
    return request(command(config_path(opts)), tool, data, opts.check)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (
        Failure,
        subprocess.TimeoutExpired,
        PermissionError,
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        message = (
            str(exc)
            if isinstance(exc, Failure)
            else "请检查用户配置、decision 条目、JSON 参数与协议响应"
        )
        if isinstance(exc, subprocess.TimeoutExpired):
            message = "连接超时，请检查加密通道和服务"
        if isinstance(exc, PermissionError):
            message = "无权访问配置或程序，请检查当前用户与权限"
        print(json.dumps(dict(ok=False, error=message), ensure_ascii=True), file=sys.stderr)
        sys.exit(1)
