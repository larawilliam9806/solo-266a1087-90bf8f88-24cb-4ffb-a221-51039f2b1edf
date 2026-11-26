"""服务启动前的数据库自检 / 自动初始化入口。

容器入口（Dockerfile 的 ``python -m app.seed``）、``wsgi.py`` 与 Flask
工厂 :func:`app.create_app` 都复用同一套策略：

- 两份库都不存在：自动生成一对带 ``app_meta.db_role=demo`` 标记的演示库；
- 上次演示播种中断、只残留一份带演示标记的库：重启后自动补齐另一份；
- 已存在的文件无法读取 / 缺少 devices、ports、links 表：保留文件并中止启动；
- 只有一份无标记原库，或原库与残留演示库混用：保留所有文件、拒绝配对，
  等两份配套原库齐备后才放行恢复页。

测试 / 自动化也可以直接调用 :func:`ensure_startup` 或 :func:`ensure_seed`。
"""
from __future__ import annotations

import os
import sys
from typing import Optional, Sequence

try:  # 作为 app 包模块导入
    from .db import (
        DatabaseInitError,
        DatabaseStartupError,
        DatabaseStateError,
        DatabaseValidationError,
        InitializationError,
        StartupError,
        inspect_database,
        is_initialized,
    )
    from .seed import (
        StartupPlan,
        analyze_startup,
        ensure_seed,
        init_databases,
        seed_if_needed,
        validate_databases,
    )
except ImportError:  # 兼容 python app/startup.py 直接按路径执行
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from app.db import (  # type: ignore
        DatabaseInitError,
        DatabaseStartupError,
        DatabaseStateError,
        DatabaseValidationError,
        InitializationError,
        StartupError,
        inspect_database,
        is_initialized,
    )
    from app.seed import (  # type: ignore
        StartupPlan,
        analyze_startup,
        ensure_seed,
        init_databases,
        seed_if_needed,
        validate_databases,
    )


def default_paths():
    data_dir = os.environ.get(
        "DATA_DIR",
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"),
    )
    live = os.environ.get("LIVE_DB", os.path.join(data_dir, "live.db"))
    backup = os.environ.get("BACKUP_DB", os.path.join(data_dir, "backup.db"))
    return live, backup


def ensure_startup(
    live_path: Optional[str] = None,
    backup_path: Optional[str] = None,
    *,
    exit_on_error: bool = False,
):
    """执行启动自检。

    - ``exit_on_error=False``（默认）：有阻断问题时抛
      :class:`DatabaseStartupError`；
    - ``exit_on_error=True``：打印路径与原因后以非零码退出，适合作为入口脚本。

    成功时返回 :class:`~app.seed.StartupPlan`。
    """
    env_live, env_backup = default_paths()
    live_path = live_path or env_live
    backup_path = backup_path or env_backup
    try:
        ensure_seed(live_path, backup_path)
    except DatabaseStartupError as exc:
        if exit_on_error:
            message = str(exc)
            print(message, file=sys.stderr, flush=True)
            print(message, flush=True)
            sys.exit(getattr(exc, "code", 1) or 1)
        raise
    return analyze_startup(live_path, backup_path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        ensure_startup(exit_on_error=True)
    except SystemExit as exc:  # pragma: no cover - 透传退出码
        return int(exc.code or 1)
    live, backup = default_paths()
    print(f"[startup] 数据库检查通过：\n  live={live}\n  backup={backup}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
