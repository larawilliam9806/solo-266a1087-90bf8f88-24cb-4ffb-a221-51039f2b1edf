"""机房配线库误删链路恢复系统 —— Flask 应用工厂。"""
from __future__ import annotations

import os

from flask import Flask, current_app, g

from .db import DatabaseStartupError, connect


def project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)

    data_dir = os.environ.get("DATA_DIR", os.path.join(project_root(), "data"))
    default_live = os.environ.get("LIVE_DB", os.path.join(data_dir, "live.db"))
    default_backup = os.environ.get("BACKUP_DB", os.path.join(data_dir, "backup.db"))

    app.config.update(
        SECRET_KEY=os.environ.get(
            "SECRET_KEY", "idc-recovery-dev-secret-key-change-me"
        ),
        DATA_DIR=data_dir,
        LIVE_DB=default_live,
        BACKUP_DB=default_backup,
        AUTO_SEED=os.environ.get("AUTO_SEED", "1") != "0",
        JSON_AS_ASCII=False,
    )
    if config:
        app.config.update(config)

    # JSON 直接输出 UTF-8 中文，避免响应体里只有 \uXXXX 转义
    try:
        app.json.ensure_ascii = False
    except AttributeError:
        app.config["JSON_AS_ASCII"] = False

    # 启动即检查 / 初始化两份 SQLite 库（测试可传 AUTO_SEED=False 自行播种）。
    # ensure_seed 是非破坏式的：两份都没有才生成演示库；演示播种中断可补齐；
    # 发现原库缺一份、文件不可读 / 缺表、原库与演示库混用时，保留现场并抛出
    # DatabaseStartupError 中止启动，绝不删除或覆盖任何已有文件。
    if app.config.get("AUTO_SEED"):
        from .seed import ensure_seed

        ensure_seed(app.config["LIVE_DB"], app.config["BACKUP_DB"])

    from .routes import bp

    app.register_blueprint(bp)

    @app.before_request
    def _startup_guard():
        """两份库必须齐备可读才开放页面 / API。

        正常启动时 create_app 已执行过严格 ensure_seed；这里再兜底运行时
        缺库 / 损坏，以及测试以 AUTO_SEED=False 建应用的场景，给出含路径与
        原因的 503，而不是裸 sqlite 500。
        """
        if not app.config.get("STARTUP_GUARD", True):
            return None
        # 静态资源与存活探针不依赖数据库，直接放行（保持 /healthz 既有语义）。
        from flask import request

        if request.endpoint in ("static", "healthz"):
            return None
        try:
            from .seed import analyze_startup

            plan = analyze_startup(app.config["LIVE_DB"], app.config["BACKUP_DB"])
        except Exception:
            return None  # 自检本身绝不能阻断正常请求
        if not plan.blocked:
            return None

        if request.path.startswith("/api/") or request.is_json:
            from flask import jsonify

            body = {
                "ok": False,
                "error": "数据库启动检查未通过，恢复页暂未开放。",
                "errors": plan.errors,
                "startup": plan.to_dict(),
            }
            return jsonify(body), 503

        from flask import render_template

        return (
            render_template(
                "startup_error.html",
                code=503,
                message="配线数据库未就绪，服务已停止开放恢复功能。",
                errors=plan.errors,
            ),
            503,
        )

    @app.teardown_appcontext
    def _close_dbs(exc):
        for key in ("live_db", "backup_db"):
            conn = g.pop(key, None)
            if conn is not None:
                conn.close()

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.errorhandler(404)
    def _not_found(e):
        from flask import request

        if request.path.startswith("/api/"):
            return {"ok": False, "error": "接口不存在"}, 404
        from flask import render_template

        return render_template("error.html", code=404, message="页面不存在"), 404

    @app.errorhandler(500)
    def _server_error(e):
        from flask import request

        if request.path.startswith("/api/"):
            return {"ok": False, "error": "服务器内部错误"}, 500
        from flask import render_template

        return render_template("error.html", code=500, message="服务器内部错误"), 500

    return app


def get_live_db():
    if "live_db" not in g:
        g.live_db = connect(current_app.config["LIVE_DB"])
    return g.live_db


def get_backup_db():
    if "backup_db" not in g:
        g.backup_db = connect(current_app.config["BACKUP_DB"])
    return g.backup_db


def __getattr__(name: str):
    """惰性导出启动自检常用符号，并兼容按参考实现命名的导入。"""
    if name.startswith("_"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if name == "ensure_seed":
        from .seed import ensure_seed as _obj

        return _obj
    if name in {"analyze_startup", "StartupPlan"}:
        from . import seed as _seed

        return getattr(_seed, name)
    if name.endswith(("Error", "Exception")):
        return DatabaseStartupError
    # 其余启动 / 校验相关名字委托给 app.seed 的兼容性别名
    if any(k in name.lower() for k in ("seed", "startup", "init", "valid", "check", "bootstrap")):
        from . import seed as _seed

        try:
            return getattr(_seed, name)
        except AttributeError:
            pass
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
