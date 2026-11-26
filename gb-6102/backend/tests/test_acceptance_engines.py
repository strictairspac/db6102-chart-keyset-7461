"""用两个独立 SQLite 引擎验证选源确实切到不同库，并防止证据/签字跨快照。"""
from sqlalchemy import create_engine, insert, select

from src.config.resources import engine as primary_engine
from src.models.base import metadata
from src.models.cases import cases as cases_table
from src.models.reviews import reviews as reviews_table
from src.models.runs import runs as runs_table
from src.services.read_topology import topology


def _build_replica(tmp_path, run_id, case_id, *, with_review):
    replica = create_engine(f"sqlite+pysqlite:///{tmp_path}/replica.db")
    metadata.create_all(replica)
    with replica.begin() as db:
        db.execute(insert(cases_table).values(
            id=case_id, code=f"REPLICA-{run_id}", title="备库资料",
            description="独立备库", payload={}, created_by="system"))
        db.execute(insert(runs_table).values(
            id=run_id, case_id=case_id, status="done", parameter=2, actor="operator",
            created_at=1_700_000_000, finished_at=1_700_000_010,
            result={"summary": "REPLICA-ONLY-MARKER", "metrics": {}, "rows": []},
            digest="r" * 64))
        if with_review:
            db.execute(insert(reviews_table).values(
                run_id=run_id, actor="reviewer", note="备库上的签字", created_at=1_700_000_020))
    return replica


def test_routing_switches_real_engines_and_avoids_mixed_snapshot(
        tmp_path, client, login, seed_docket):
    run_id = seed_docket(signed=True)
    with primary_engine.connect() as db:
        case_id = db.scalar(select(runs_table.c.case_id).where(runs_table.c.id == run_id))

    # 备库只回放到“完工”版本：有证据、没签字。路由必须选主库，
    # 不能从备库拿证据再拼主库签字（那会破坏同一时点）。
    replica = _build_replica(tmp_path, run_id, case_id, with_review=False)
    topology.configure_engines(replica=replica)
    topology.pin_applied_version(1)

    mixed = client.get(f"/runs/{run_id}/acceptance", headers=login("viewer"))
    assert mixed.status_code == 200, mixed.text
    assert mixed.json()["source"] == "primary"
    assert mixed.json()["review"] is not None
    assert mixed.json()["result"]["summary"] != "REPLICA-ONLY-MARKER"

    # 备库回放签字并追平后，查询真正落到备库引擎（用备库独有标记证明）。
    with replica.begin() as db:
        db.execute(insert(reviews_table).values(
            run_id=run_id, actor="reviewer", note="备库上的签字", created_at=1_700_000_020))
    topology.catch_up()

    from src.services import read_state
    with primary_engine.connect() as db:
        latest = read_state.primary_version(db)
    topology.state(latest)  # 触发状态刷新

    on_replica = client.get(f"/runs/{run_id}/acceptance", headers=login("viewer"))
    assert on_replica.json()["source"] == "replica"
    assert on_replica.json()["result"]["summary"] == "REPLICA-ONLY-MARKER"
    assert on_replica.json()["review"]["note"] == "备库上的签字"
    replica.dispose()
