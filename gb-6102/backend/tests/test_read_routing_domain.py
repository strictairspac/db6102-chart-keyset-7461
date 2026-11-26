"""路由决策表的纯逻辑测试：不依赖数据库与 FastAPI。"""
from src.domain.read_routing import (
    PRIMARY,
    REPLICA,
    ReadRouter,
    merge_cursor,
    plan_read,
)


def test_healthy_replica_serves_when_caught():
    plan = plan_read(seen_version=3, required_version=5, applied_version=5,
                     primary_version=5, replica_accepting=True)
    assert plan.available and plan.source == REPLICA
    assert plan.snapshot_version == 5


def test_only_affected_receipt_goes_primary_when_lagging():
    # 这张单需要 v8，备库只到 v6 -> 受影响，转主库。
    affected = plan_read(seen_version=0, required_version=8, applied_version=6)
    assert affected.source == PRIMARY
    # 另一张单最新只需要 v4，备库已有 -> 照常备库。
    other = plan_read(seen_version=0, required_version=4, applied_version=6)
    assert other.source == REPLICA


def test_account_cursor_newer_than_replica_forces_primary():
    plan = plan_read(seen_version=9, required_version=9, applied_version=6)
    assert plan.source == PRIMARY


def test_primary_down_replica_safe_if_it_covers_cursor():
    # 备库位置 >= 账号已见水位：能确认没倒退，照常备库（可能略旧于主库最新）。
    plan = plan_read(seen_version=4, required_version=8, applied_version=5,
                     primary_available=False)
    assert plan.available and plan.source == REPLICA
    assert plan.snapshot_version == 5  # 备库给得出的快照上限


def test_primary_down_and_replica_behind_cursor_is_unavailable():
    plan = plan_read(seen_version=9, required_version=9, applied_version=6,
                     primary_available=False)
    assert not plan.available and plan.source is None
    assert plan.status == "unavailable"


def test_primary_down_fresh_account_always_servable_from_replica():
    plan = plan_read(seen_version=0, required_version=8, applied_version=2,
                     primary_available=False)
    assert plan.source == REPLICA


def test_interrupted_replica_does_not_take_routine_traffic():
    plan = plan_read(required_version=1, applied_version=10,
                     replica_accepting=False)
    assert plan.source == PRIMARY
    assert "suspended" in plan.reason


def test_interrupted_but_primary_down_safety_rule_still_applies():
    # 主库也断时，最高优先级是“不倒退”：备库能证明就照常查。
    safe = plan_read(seen_version=3, required_version=9, applied_version=4,
                     primary_available=False, replica_accepting=False)
    assert safe.source == REPLICA
    risky = plan_read(seen_version=8, required_version=9, applied_version=4,
                      primary_available=False, replica_accepting=False)
    assert not risky.available


def test_cursor_merge_is_monotonic():
    assert merge_cursor(5, 3) == 5
    assert merge_cursor(5, 9) == 9
    assert merge_cursor(None, 2) == 2


def test_router_holder_and_aliases():
    router = ReadRouter(applied_version=7, primary_version=7)
    assert router.plan(required_version=3).source == REPLICA
    assert router.route(required_version=9).source == PRIMARY
