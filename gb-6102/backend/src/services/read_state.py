"""版本日志与账号读水位的持久化辅助。

所有函数都接收调用方已经开启的连接/事务，确保版本日志与业务写入
（完工、签字）在同一事务里提交。
"""
from __future__ import annotations

from time import time

from sqlalchemy import func, insert, select

from src.domain.read_routing import merge_cursor
from src.models.read_consistency import account_read_cursors, read_journal

KIND_COMPLETION = "completion"
KIND_SIGNATURE = "signature"


def record_change(db, run_id: int, kind: str, at: int | None = None) -> int:
    """在当前事务追加一条版本日志，返回全局单调版本号。"""
    result = db.execute(insert(read_journal).values(
        run_id=run_id, kind=kind, created_at=int(at if at is not None else time()),
    ))
    return int(result.inserted_primary_key[0])


def primary_version(db) -> int:
    return int(db.scalar(select(func.coalesce(func.max(read_journal.c.version), 0))) or 0)


def receipt_version(db, run_id: int) -> int:
    """这张核收单最新一条变更（证据或签字）的版本。"""
    return int(db.scalar(
        select(func.coalesce(func.max(read_journal.c.version), 0))
        .where(read_journal.c.run_id == run_id)
    ) or 0)


def kind_versions(db, run_id: int) -> dict[str, int]:
    rows = db.execute(
        select(read_journal.c.kind, func.max(read_journal.c.version))
        .where(read_journal.c.run_id == run_id)
        .group_by(read_journal.c.kind)
    ).all()
    return {str(kind): int(version) for kind, version in rows}


def seen_version(db, account: str | None, run_id: int) -> int:
    if not account:
        return 0
    value = db.scalar(
        select(account_read_cursors.c.version).where(
            account_read_cursors.c.account == account,
            account_read_cursors.c.run_id == run_id,
        )
    )
    return int(value or 0)


def advance_cursor(db, account: str | None, run_id: int, observed_version: int | None,
                   at: int | None = None) -> int:
    """把账号对这张单的水位单调推进到 observed_version，返回新水位。"""
    if not account:
        return 0
    observed = max(0, int(observed_version or 0))
    row = db.execute(
        select(account_read_cursors.c.version).where(
            account_read_cursors.c.account == account,
            account_read_cursors.c.run_id == run_id,
        )
    ).first()
    current = int(row[0]) if row else 0
    merged = merge_cursor(current, observed)
    timestamp = int(at if at is not None else time())
    if row is not None:
        if merged != current:
            db.execute(
                account_read_cursors.update().where(
                    account_read_cursors.c.account == account,
                    account_read_cursors.c.run_id == run_id,
                ).values(version=merged, updated_at=timestamp)
            )
    else:
        db.execute(insert(account_read_cursors).values(
            account=account, run_id=run_id, version=merged, updated_at=timestamp,
        ))
    return merged
