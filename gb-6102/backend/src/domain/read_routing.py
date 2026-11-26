"""核收查询的备库路由决策（纯逻辑，不依赖 FastAPI / SQLAlchemy）。

四条业务口径全部收敛到 :func:`plan_read` 这一张决策表：

1. 证据与签字必须来自同一时点 —— 由上层在同一个数据库快照/事务里读取，
   本模块负责给出该快照的版本坐标（``snapshot_version``）。
2. 同一账号换电脑不能倒退 —— 调用方传入该账号对这张核收单已见到的
   最高版本 ``seen_version``，备库回放位置必须不低于它。
3. 备库没追上时只有受影响的查询转主库 —— 这张单需要的版本
   ``required_version`` 备库已经回放，就仍走备库；否则才转主库。
4. 主库断开 —— 备库位置能证明 ``applied_version >= seen_version``
   （不会倒退）时降级走备库；不能证明就返回不可查，由接口给 503
   与“暂不可查”口径。

“同步中断 → 恢复 → 追上后重新接单”由拓扑状态 ``replica_accepting``
表达：中断/追赶期间备库不接常规单，追平后恢复接单。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

PRIMARY = "primary"
REPLICA = "replica"

# 常见命名别名，方便不同调用/验收口径对接。
MASTER = PRIMARY
STANDBY = REPLICA
SOURCE_PRIMARY = PRIMARY
SOURCE_REPLICA = REPLICA

STATUS_OK = "ok"
STATUS_UNAVAILABLE = "unavailable"

# 决策原因码。
REPLICA_SNAPSHOT = "replica_snapshot"
PRIMARY_REPLICA_BEHIND = "primary_replica_behind"
PRIMARY_REPLICATION_SUSPENDED = "primary_replication_suspended"
PRIMARY_MONOTONIC = "primary_monotonic_read"
PRIMARY_DOWN_REPLICA_SAFE = "primary_down_replica_no_regression"
UNAVAILABLE_REGRESSION_RISK = "unavailable_replica_behind_seen_cursor"
UNAVAILABLE_NO_SOURCE = "unavailable_no_source"

READ_UNAVAILABLE_MESSAGE = "当前核收单暂不可查：备库还不能确认您见过的进度，请稍后再试。"


class ReadUnavailableError(RuntimeError):
    """两个来源都无法在不破坏单调性的前提下提供这张核收单。"""

    def __init__(self, message: str = READ_UNAVAILABLE_MESSAGE, **context: Any):
        super().__init__(message)
        self.message = message
        self.context = context


def _non_negative_int(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


@dataclass(frozen=True)
class ReadPlan:
    """一次核收查询的路由结果。"""

    status: str
    source: str | None
    reason: str
    seen_version: int
    required_version: int
    applied_version: int
    primary_version: int
    primary_available: bool
    replica_present: bool = True
    replica_accepting: bool = True
    snapshot_version: int | None = None

    # ---- 便捷判定 ----
    @property
    def available(self) -> bool:
        return self.status == STATUS_OK and self.source is not None

    @property
    def from_replica(self) -> bool:
        return self.source == REPLICA

    @property
    def from_primary(self) -> bool:
        return self.source == PRIMARY

    @property
    def source_label(self) -> str | None:
        if self.source == PRIMARY:
            return "主库"
        if self.source == REPLICA:
            return "备库"
        return None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["available"] = self.available
        data["from_primary"] = self.from_primary
        data["from_replica"] = self.from_replica
        data["source_label"] = self.source_label
        return data


def plan_read(
    *,
    seen_version: int | None = 0,
    required_version: int | None = 0,
    applied_version: int | None = 0,
    primary_version: int | None = None,
    primary_available: bool = True,
    replica_present: bool = True,
    replica_accepting: bool = True,
) -> ReadPlan:
    """按上述决策表计算一次查询该走哪边。

    参数均以全局单调版本号为坐标：

    * ``seen_version``：该账号此前查看这张单时见到的快照版本（跨设备持久化）。
    * ``required_version``：这张单最新证据/签字所需要的版本。
    * ``applied_version``：备库已经回放到位的版本。
    * ``primary_version``：主库当前版本，仅用于回显，缺省取 required/applied。
    * ``replica_accepting``：备库是否处于“接单”状态（同步正常且已追平）。
    """
    seen = _non_negative_int(seen_version)
    required = _non_negative_int(required_version)
    applied = _non_negative_int(applied_version)
    pversion = _non_negative_int(primary_version) if primary_version is not None else max(required, applied)

    monotonic_safe = applied >= seen
    # 备库要直接接单，既要装得下这张单的最新状态，也不能旧于该账号已见水位。
    replica_fresh = applied >= required and monotonic_safe

    # 1) 备库在线、在接单且已具备这张单需要的版本：照常走备库，
    #    其他没受延迟影响的核收单都落在这个分支。
    if replica_present and replica_accepting and replica_fresh:
        snapshot = required if required > 0 else applied
        return ReadPlan(
            status=STATUS_OK, source=REPLICA, reason=REPLICA_SNAPSHOT,
            seen_version=seen, required_version=required, applied_version=applied,
            primary_version=pversion, primary_available=primary_available,
            replica_present=replica_present, replica_accepting=replica_accepting,
            snapshot_version=snapshot,
        )

    # 2) 备库不满足这张单的新鲜度：主库正常时，仅这张受影响的查询转主库。
    if primary_available:
        reason = PRIMARY_REPLICATION_SUSPENDED if replica_present and not replica_accepting else PRIMARY_REPLICA_BEHIND
        if seen > applied and not replica_accepting:
            reason = PRIMARY_MONOTONIC
        return ReadPlan(
            status=STATUS_OK, source=PRIMARY, reason=reason,
            seen_version=seen, required_version=required, applied_version=applied,
            primary_version=pversion, primary_available=True,
            replica_present=replica_present, replica_accepting=replica_accepting,
            snapshot_version=required,
        )

    # 3) 主库断开：只有备库能证明“不会比该账号见过的更旧”时才降级服务。
    if replica_present and monotonic_safe:
        # 备库给得出的一致快照上限就是它的回放位置；它可能略旧于主库最新，
        # 但只要 >= seen，对这个账号就不构成倒退。
        snapshot = applied
        return ReadPlan(
            status=STATUS_OK, source=REPLICA, reason=PRIMARY_DOWN_REPLICA_SAFE,
            seen_version=seen, required_version=required, applied_version=applied,
            primary_version=pversion, primary_available=False,
            replica_present=replica_present, replica_accepting=replica_accepting,
            snapshot_version=snapshot,
        )

    # 4) 主库断、备库又给不出不倒退的保证：暂不可查。
    reason = UNAVAILABLE_REGRESSION_RISK if replica_present else UNAVAILABLE_NO_SOURCE
    return ReadPlan(
        status=STATUS_UNAVAILABLE, source=None, reason=reason,
        seen_version=seen, required_version=required, applied_version=applied,
        primary_version=pversion, primary_available=False,
        replica_present=replica_present, replica_accepting=replica_accepting,
        snapshot_version=None,
    )


def merge_cursor(current_version: int | None, observed_version: int | None) -> int:
    """单调合并账号水位：只进不退。"""
    return max(_non_negative_int(current_version), _non_negative_int(observed_version))


# 面向“选源器/路由器”命名习惯的薄封装。
class ReadRouter:
    """有状态默认参数的路由器，方便服务层以依赖注入方式使用。"""

    def __init__(self, **defaults: Any):
        self.defaults = defaults

    def plan(self, **overrides: Any) -> ReadPlan:
        params = {**self.defaults, **overrides}
        return plan_read(**params)

    # 常见别名。
    choose = plan
    route = plan


def choose_source(**kwargs: Any) -> str | None:
    """只取来源标识的便捷函数；不可查时返回 ``None``。"""
    return plan_read(**kwargs).source
