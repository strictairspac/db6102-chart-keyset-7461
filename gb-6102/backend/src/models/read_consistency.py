"""核收查询一致性支撑表。

* ``read_journal``：主库上与业务写入同事务追加的单调版本日志。
  复演完工（证据）与签字各占一个版本，备库回放位置（applied_version）
  与账号所见水位都以这个全局版本为坐标。
* ``account_read_cursors``：按“账号 + 核收单”记录该账号在任意设备上
  已经见到的版本，换电脑/换会话不丢失，用于单调读（不能倒退）判定。

两张表都只使用通用列类型，保证 MySQL 8 与验收用 SQLite 均可建表。
"""
from sqlalchemy import BigInteger, Column, ForeignKey, Integer, PrimaryKeyConstraint, String, Table

from .base import metadata

read_journal = Table(
    "read_journal", metadata,
    Column("version", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Integer, ForeignKey("runs.id"), nullable=False, index=True),
    # completion=复演完工/证据落库；signature=复核签字
    Column("kind", String(16), nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

account_read_cursors = Table(
    "account_read_cursors", metadata,
    Column("account", String(48), nullable=False),
    Column("run_id", Integer, ForeignKey("runs.id"), nullable=False),
    Column("version", BigInteger, nullable=False, server_default="0"),
    Column("updated_at", BigInteger, nullable=False),
    PrimaryKeyConstraint("account", "run_id", name="pk_account_read_cursors"),
)
