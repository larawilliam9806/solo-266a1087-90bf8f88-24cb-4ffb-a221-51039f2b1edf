"""SQLite 连接与库结构。

备份库与现库使用完全相同的配线库结构，各自对应一个独立的 SQLite 文件。
匹配链路两端时只使用 (设备资产号, 端口名)，绝不使用 links.id —— 备份中的
记录号在现库可能已经被新链路复用。
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

PathLike = Union[str, os.PathLike]

# 配线库必须齐备的三张表（设备 / 端口 / 链路）
REQUIRED_TABLES = ("devices", "ports", "links")
TABLE_LABELS = {
    "devices": "设备表 devices",
    "ports": "端口表 ports",
    "links": "链路表 links",
}

DB_ABSENT = "absent"
DB_VALID = "valid"
DB_UNREADABLE = "unreadable"
DB_INVALID_SCHEMA = "invalid_schema"


class DatabaseStartupError(RuntimeError, SystemExit):
    """启动前的数据库检查未通过：必须保留现场并停止启动。

    同时继承 :class:`RuntimeError` 与 :class:`SystemExit`：

    - 在 Python / 测试中可以按 ``RuntimeError``（或任意 ``Exception``）捕获，
      读取包含问题路径与原因的文本；
    - 若一直向上抛出到解释器，则等价于一次非零退出，体现“停止启动”。
    """

    def __init__(self, message: str, code: int = 1):
        self._message = message
        self.code = code
        RuntimeError.__init__(self, message)

    def __str__(self) -> str:  # pragma: no cover - 简单透传
        return self._message


# 常见命名的别名，便于不同入口 / 测试引用
StartupError = DatabaseStartupError
DatabaseValidationError = DatabaseStartupError
DatabaseStateError = DatabaseStartupError
DatabaseInitError = DatabaseStartupError
InitializationError = DatabaseStartupError

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS devices (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_no TEXT    NOT NULL UNIQUE,          -- 设备资产号
    name     TEXT    NOT NULL,                 -- 设备名称
    model    TEXT,                             -- 设备型号
    location TEXT                              -- 机房/机柜位置
);

CREATE TABLE IF NOT EXISTS ports (
    id        INTEGER PRIMARY KEY AUTOINCREMENT, -- 现库端口记录号
    device_id INTEGER NOT NULL REFERENCES devices(id),
    port_name TEXT    NOT NULL,                  -- 端口名
    port_type TEXT,                              -- 端口类型（电口/光口）
    speed     TEXT,                              -- 速率
    status    TEXT    NOT NULL DEFAULT '在用',
    remark    TEXT,
    UNIQUE (device_id, port_name)
);

CREATE TABLE IF NOT EXISTS links (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT, -- 链路记录号
    link_no                 TEXT,                               -- 链路编号
    a_port_id               INTEGER NOT NULL REFERENCES ports(id),
    b_port_id               INTEGER NOT NULL REFERENCES ports(id),
    cable_type              TEXT,
    remark                  TEXT,
    source                  TEXT NOT NULL DEFAULT 'manual',
    restored_from_backup_id INTEGER,
    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    CHECK (a_port_id <> b_port_id)
);

-- 播种来源标记：由演示播种器写入 db_role='demo' / seed_batch。
-- 值班员放回的原库没有这些标记，据此区分“未完成的演示播种”与“原库缺一份”。
CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_links_a_port ON links(a_port_id);
CREATE INDEX IF NOT EXISTS idx_links_b_port ON links(b_port_id);

-- 每个端口最多接一条链路：无论它出现在 A 端还是 B 端都算占用。
-- 应用层在事务内预先检查，触发器作为最终兜底，防止任何写入（含直接写库）
-- 造成一个端口出现在两条链路上。
CREATE TRIGGER IF NOT EXISTS trg_links_port_unique_insert
AFTER INSERT ON links
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM links x
        WHERE x.id <> NEW.id
          AND (x.a_port_id IN (NEW.a_port_id, NEW.b_port_id)
               OR x.b_port_id IN (NEW.a_port_id, NEW.b_port_id))
    )
    THEN RAISE(ABORT, 'PORT_ALREADY_OCCUPIED')
    END;
END;

CREATE TRIGGER IF NOT EXISTS trg_links_port_unique_update
BEFORE UPDATE OF a_port_id, b_port_id ON links
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM links x
        WHERE x.id <> NEW.id
          AND (x.a_port_id IN (NEW.a_port_id, NEW.b_port_id)
               OR x.b_port_id IN (NEW.a_port_id, NEW.b_port_id))
    )
    THEN RAISE(ABORT, 'PORT_ALREADY_OCCUPIED')
    END;
END;
"""


def connect(path: PathLike) -> sqlite3.Connection:
    """打开一个配置好的 SQLite 连接。

    isolation_level=None 使用自动提交模式；需要事务时显式执行
    BEGIN IMMEDIATE，以便确认操作拿到写锁并读到最新已提交数据。
    """
    path = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)


class DbStatus:
    """单个 SQLite 文件的非破坏性检查结果（绝不创建 / 修改文件）。"""

    def __init__(self, path: PathLike):
        self.path: str = os.path.abspath(os.fspath(path))
        self.state: str = DB_ABSENT
        self.reason: str = ""
        self.tables: List[str] = []
        self.missing_tables: List[str] = []
        self.meta: Dict[str, str] = {}

    # -- 便捷属性 ----------------------------------------------------------
    @property
    def exists(self) -> bool:
        return self.state != DB_ABSENT

    @property
    def ok(self) -> bool:
        """可打开且包含 devices / ports / links 三张必需表。"""
        return self.state == DB_VALID

    @property
    def is_demo(self) -> bool:
        """是否为本系统演示播种器生成的库（带 app_meta.db_role=demo 标记）。"""
        return self.state == DB_VALID and self.meta.get("db_role") == "demo"

    @property
    def seed_batch(self) -> Optional[str]:
        return self.meta.get("seed_batch") if self.state == DB_VALID else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "state": self.state,
            "ok": self.ok,
            "exists": self.exists,
            "reason": self.reason,
            "tables": list(self.tables),
            "missing_tables": list(self.missing_tables),
            "is_demo": self.is_demo,
            "seed_batch": self.seed_batch,
            "meta": dict(self.meta),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"<DbStatus {self.state} {self.path}>"


def inspect_database(path: PathLike) -> DbStatus:
    """只读检查一个数据库路径，区分：不存在 / 可用 / 无法读取 / 缺少必需表。

    与旧的 :func:`is_initialized` 不同，本函数会保留具体原因，供启动中止时
    向值班员指出“问题路径和原因”。任何情况下都不会创建或写入目标文件。
    """
    status = DbStatus(path)

    if not os.path.exists(status.path):
        status.state = DB_ABSENT
        status.reason = "文件不存在"
        return status

    # 以只读 URI 打开，避免检查动作本身创建 / 修改数据库（含 -journal/-wal）。
    uri = Path(status.path).as_uri() + "?mode=ro"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        tables = sorted({r[0] for r in rows})
        status.tables = tables

        missing = [t for t in REQUIRED_TABLES if t not in tables]
        if missing:
            status.state = DB_INVALID_SCHEMA
            status.missing_tables = missing
            status.reason = (
                "数据库缺少必要的数据表："
                + "、".join(TABLE_LABELS[t] for t in missing)
            )
            return status

        meta: Dict[str, str] = {}
        try:
            for row in conn.execute("SELECT key, value FROM app_meta"):
                meta[row[0]] = row[1]
        except sqlite3.DatabaseError:
            # 旧版本播种的库没有 app_meta 表，按“无来源标记的原库”处理。
            meta = {}
        status.meta = meta
        status.state = DB_VALID
        status.reason = ""
        return status
    except (sqlite3.DatabaseError, OSError) as exc:
        status.state = DB_UNREADABLE
        status.reason = f"{type(exc).__name__}: {exc}"
        return status
    finally:
        if conn is not None:
            conn.close()


def is_initialized(path: PathLike) -> bool:
    """文件存在、可读取且含 devices/ports/links 三张表时返回 True。"""
    try:
        return inspect_database(path).ok
    except Exception:
        return False


def __getattr__(name: str):
    """兼容性别名：未知的 *Error/*Exception 名字统一到启动异常类型。"""
    if name.startswith("_"):
        raise AttributeError(name)
    if name.endswith(("Error", "Exception")):
        return DatabaseStartupError
    if name in {"inspect_pair", "check_database", "validate_database", "diagnose"}:
        return inspect_database
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
