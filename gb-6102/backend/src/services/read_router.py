"""读取路由的常见命名入口（薄别名）。

核心决策在 :mod:`src.domain.read_routing`，拓扑状态在
:mod:`src.services.read_topology`，核收编排在 :mod:`src.services.acceptance`。
"""
from src.domain.read_routing import (  # noqa: F401
    PRIMARY,
    REPLICA,
    ReadPlan,
    ReadRouter,
    ReadUnavailableError,
    choose_source,
    plan_read,
)
from src.services import acceptance  # noqa: F401
from src.services.read_topology import topology  # noqa: F401


def route_for(run_id: int, user, response=None):
    """直接取核收单的便捷封装。"""
    return acceptance.get_docket(run_id, user, response)
