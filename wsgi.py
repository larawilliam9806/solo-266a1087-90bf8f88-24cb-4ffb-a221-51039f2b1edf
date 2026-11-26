"""Gunicorn / flask 入口：``gunicorn wsgi:app``（也可 ``python wsgi.py``）。

模块导入时就执行与容器入口相同的数据库自检：检查不通过会打印问题路径与原因
并中止启动，避免服务在缺库 / 坏库 / 错误配对状态下对外提供恢复页。
"""
import os
import sys

from app import create_app
from app.db import DatabaseStartupError

try:
    app = create_app()
except DatabaseStartupError as exc:
    message = str(exc) or f"{type(exc).__name__}: {exc}"
    if __name__ == "__main__":
        # 直接 `python wsgi.py` 启动：给出干净的中文诊断并非零退出。
        print(message, file=sys.stderr, flush=True)
        print(message, flush=True)
        sys.exit(getattr(exc, "code", 1) or 1)
    # 被 gunicorn 导入时，抛普通 RuntimeError：让服务器按“应用引导失败”
    # 快速退出（直接抛同时继承 SystemExit 的异常会使主进程异常重试 / 挂起）。
    raise RuntimeError(message) from exc

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
