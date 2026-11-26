"""核收查询编排：版本水位 → 路由决策 → 单快照读取 → 账号水位推进。

HTTP 层与（可能存在的）其他调用方都走 :func:`get_docket` /
:func:`read_review`，保证口径一致。
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.exc import OperationalError, SQLAlchemyError

from src.config import resources
from src.domain.read_routing import (
    PRIMARY,
    ReadUnavailableError,
    plan_read,
)
from src.services import read_state, reviews as reviews_service, runs as runs_service
from src.services.read_topology import topology

logger = logging.getLogger(__name__)


# ---------- 引擎选择 ----------
def control_engine():
    return topology.primary_engine_override() or resources.engine


def primary_engine():
    return topology.primary_engine_override() or resources.engine


def replica_engine():
    return topology.replica_engine_override() or resources.replica_engine


def engine_for(source: str):
    return primary_engine() if source == PRIMARY else replica_engine()


# ---------- 评估 ----------
def evaluate(run_id: int, account: str | None):
    """读取版本坐标并产出路由计划与拓扑快照。"""
    control = control_engine()
    with control.connect() as db:
        primary_version = read_state.primary_version(db)
        required_version = read_state.receipt_version(db, run_id)
        seen_version = read_state.seen_version(db, account, run_id)
        kinds = read_state.kind_versions(db, run_id)
    topo = topology.state(primary_version)
    replica_info = topo["replica"]
    plan = plan_read(
        seen_version=seen_version,
        required_version=required_version,
        applied_version=replica_info["applied_version"],
        primary_version=primary_version,
        primary_available=topo["primary_available"],
        replica_present=replica_info["present"],
        replica_accepting=replica_info["accepting"],
    )
    return plan, topo, kinds, seen_version


def _read_pair(source: str, run_id: int) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
    """在同一个连接/事务快照里读取批次证据、签字与该单版本坐标。

    InnoDB REPEATABLE READ / PostgreSQL MVCC 下，同一事务的连续读共享一个
    读视图，因此不会拿到“新证据配旧签字”或反之的拼接结果；在同一快照内
    回读的 receipt 版本就是本次所见状态的准确水位。
    """
    engine = engine_for(source)
    with engine.begin() as db:
        run = runs_service.get(db, run_id)
        review = reviews_service.get(db, run_id)
        observed_version = read_state.receipt_version(db, run_id)
    return run, review, observed_version


def _unavailable_kwargs(plan, topo, seen) -> dict[str, Any]:
    return {
        "source": None,
        "reason": plan.reason,
        "routing": plan.to_dict(),
        "topology": topo,
        "seen_version": seen,
    }


def _read_routed(plan, topo, seen, run_id: int, account: str | None):
    """按计划读数据；若主库发生真实连接中断，按“主库断开”重新决策一次。"""
    try:
        pair = _read_pair(plan.source, run_id)
        return pair, plan, topo
    except OperationalError:
        if plan.source != PRIMARY or not topology.primary_available:
            raise
        logger.warning("primary read failed; re-evaluating with primary down", exc_info=True)
        topology.set_primary_available(False)
        new_plan, new_topo, _kinds, new_seen = evaluate(run_id, account)
        if not new_plan.available:
            raise ReadUnavailableError(**_unavailable_kwargs(new_plan, new_topo, new_seen))
        return _read_pair(new_plan.source, run_id), new_plan, new_topo


def _advance(account: str | None, run_id: int, version: int | None) -> int:
    if not account or not version:
        return 0
    try:
        with control_engine().begin() as db:
            return read_state.advance_cursor(db, account, run_id, version)
    except SQLAlchemyError:
        # 主库真实断开时水位写入可能失败；已持久化的旧水位仍是不倒退的地板，
        # 不能因为记录失败让本次正常读取报错。
        logger.warning("advance read cursor failed for %s/%s", account, run_id, exc_info=True)
        return 0


def _headers(response, plan, version=None) -> None:
    if response is None:
        return
    response.headers["X-Read-Source"] = plan.source or "none"
    response.headers["X-Served-By"] = plan.source or "none"
    coordinate = version if version is not None else plan.snapshot_version
    if coordinate is not None:
        response.headers["X-Read-Version"] = str(coordinate)


# ---------- 对外读取 ----------
def get_docket(run_id: int, user: dict[str, Any] | None, response=None) -> dict[str, Any]:
    account = user.get("username") if user else None
    plan, topo, kinds, seen = evaluate(run_id, account)

    if not plan.available:
        _headers(response, plan)
        raise ReadUnavailableError(**_unavailable_kwargs(plan, topo, seen))

    (run, review, observed_version), plan, topo = _read_routed(plan, topo, seen, run_id, account)

    watermark = max(plan.snapshot_version or 0, observed_version or 0)
    cursor_version = _advance(account, run_id, watermark)
    _headers(response, plan, watermark)
    return _serialize(run, review, plan, topo, kinds, seen, cursor_version, watermark)


def read_review(run_id: int, user: dict[str, Any] | None, response=None):
    """供既有 ``GET /runs/{id}/review`` 使用：原字段不变，附来源与快照元数据。"""
    account = user.get("username") if user else None
    plan, topo, kinds, seen = evaluate(run_id, account)
    if not plan.available:
        _headers(response, plan)
        raise ReadUnavailableError(**_unavailable_kwargs(plan, topo, seen))
    (_run, review, observed_version), plan, _topo = _read_routed(plan, topo, seen, run_id, account)
    watermark = max(plan.snapshot_version or 0, observed_version or 0)
    _advance(account, run_id, watermark)
    _headers(response, plan, watermark)
    if review is None:
        return None
    review.update({
        "source": plan.source,
        "read_source": plan.source,
        "read_from": plan.source,
        "served_by": plan.source,
        "source_label": plan.source_label,
        "snapshot_version": watermark,
        "consistent_snapshot": True,
        "routing_reason": plan.reason,
    })
    return review


def _serialize(run, review, plan, topo, kinds, seen, cursor_version, snapshot=None) -> dict[str, Any]:
    snapshot = snapshot if snapshot is not None else (plan.snapshot_version or 0)
    evidence = {
        "kind": "completion",
        "run_id": run["id"],
        "status": run["status"],
        "result": run.get("result"),
        "digest": run.get("digest"),
        "failure": run.get("failure"),
        "finished_at": run.get("finished_at"),
        "version": kinds.get("completion"),
    }
    payload = dict(run)
    payload.update({
        "run_id": run["id"],
        "evidence": evidence,
        "review": review,
        # “签字”口径的别名字段。
        "signature": review,
        "evidence_version": kinds.get("completion"),
        "signature_version": kinds.get("signature"),
        "version": snapshot,
        "snapshot_version": snapshot,
        "receipt_version": plan.required_version,
        "seen_version": seen,
        "cursor_version": max(cursor_version, seen, snapshot),
        "consistent_snapshot": True,
        "source": plan.source,
        "read_source": plan.source,
        "read_from": plan.source,
        "origin": plan.source,
        "served_by": plan.source,
        "source_label": plan.source_label,
        "from_primary": plan.from_primary,
        "from_replica": plan.from_replica,
        "routing_reason": plan.reason,
        "routing": plan.to_dict(),
        "primary": topo["primary"],
        "replica": topo["replica"],
    })
    return payload


# 命名别名：核收单 / 回执等不同叫法。
get_receipt = get_docket
get_acceptance = get_docket
