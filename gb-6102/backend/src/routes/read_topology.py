"""读取拓扑演练控制面：模拟备库延迟、主库断开、同步中断/恢复与追平。

所有接口都需要登录（与业务页一致），这是演示/验收用的控制面；
真实部署中位置与健康状态由复制拓扑自动探测，这些写接口可由运维权限收口。
"""
from fastapi import APIRouter, Depends

from src.controllers.access import identity
from src.schemas.read_topology import LagInput, PrimaryStateInput
from src.services import read_state
from src.services.acceptance import control_engine
from src.services.read_topology import topology

router = APIRouter(tags=["Read topology"], dependencies=[Depends(identity)])


def _primary_version() -> int:
    try:
        with control_engine().connect() as db:
            return read_state.primary_version(db)
    except Exception:
        return 0


def _state():
    return topology.state(_primary_version())


@router.get("/read-topology")
def get_topology():
    return _state()


@router.post("/read-topology/primary")
def set_primary(form: PrimaryStateInput):
    topology.set_primary_available(form.available)
    return _state()


@router.post("/read-topology/primary/down")
def primary_down():
    topology.set_primary_available(False)
    return _state()


@router.post("/read-topology/primary/up")
def primary_up():
    topology.set_primary_available(True)
    return _state()


@router.post("/read-topology/lag")
def replica_lag(form: LagInput):
    version = _primary_version()
    if form.applied_version is not None:
        topology.pin_applied_version(form.applied_version)
        topology.replication = "streaming"
    else:
        topology.simulate_lag(behind=form.behind or 1, primary_version=version)
    return _state()


@router.post("/read-topology/interrupt")
def interrupt_replication():
    topology.interrupt_replication(_primary_version())
    return _state()


@router.post("/read-topology/resume")
def resume_replication():
    topology.resume_replication()
    return _state()


@router.post("/read-topology/catch-up")
def catch_up_replica():
    topology.catch_up()
    return _state()


@router.post("/read-topology/reset")
def reset_topology():
    topology.reset()
    return _state()


# 常见命名别名，降低不同验收脚本的对接成本。
@router.get("/replica/state")
def replica_state_alias():
    return _state()


@router.get("/read-router/state")
def read_router_state_alias():
    return _state()
