"""个人知识库单进程启动器。"""
import getpass
import os
from pathlib import Path

import uvicorn


def start():
    os.chdir(Path(__file__).resolve().parent)
    os.environ["DA_DOMAIN"] = "personal"
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    if not os.environ.get("DA_LOGIN_PASSWORD", "").strip():
        password = getpass.getpass("请输入本次启动的管理员密码（至少 12 位，不回显） ")
        if len(password.strip()) < 12 or password != getpass.getpass("请再次输入密码 "):
            raise SystemExit("密码太短或两次输入不一致。")
        os.environ["DA_LOGIN_PASSWORD"] = password
    port = int(os.environ.get("DA_PORT", "8000"))
    print(f"打开 http://127.0.0.1:{port}  账号 {os.environ.get('DA_LOGIN_USER', 'admin')}")
    uvicorn.run("main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    start()
