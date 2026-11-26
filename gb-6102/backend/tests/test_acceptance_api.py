"""核收查询主备路由的端到端测试（TestClient + SQLite）。"""
import jwt

from src.config.settings import JWT_SECRET
from src.services.read_topology import topology


def _second_device_token(username="reviewer"):
    """同一账号、另一台电脑：签发一张全新的令牌（服务端水位按账号保存）。"""
    from datetime import datetime, timedelta, timezone
    return jwt.encode(
        {"sub": username, "role": "reviewer",
         "exp": datetime.now(timezone.utc) + timedelta(hours=8)},
        JWT_SECRET, algorithm="HS256")


def test_docket_defaults_to_replica_and_reports_source(client, login, seed_docket):
    run_id = seed_docket(signed=True)
    response = client.get(f"/runs/{run_id}/acceptance", headers=login("viewer"))
    assert response.status_code == 200, response.text
    assert response.headers["x-read-source"] == "replica"
    body = response.json()
    assert body["source"] == "replica"
    assert body["read_source"] == "replica"
    assert body["served_by"] == "replica"
    assert body["source_label"] == "备库"
    assert body["from_replica"] is True
    # 证据与签字在同一个 docket 中一起返回，并带同一快照版本。
    assert body["evidence"]["status"] == "done"
    assert body["review"]["actor"] == "reviewer"
    assert body["signature"]["actor"] == "reviewer"
    assert body["consistent_snapshot"] is True
    assert body["snapshot_version"] == body["receipt_version"]


def test_unauthenticated_is_rejected(client, seed_docket):
    run_id = seed_docket(signed=True)
    assert client.get(f"/runs/{run_id}/acceptance").status_code == 401


def test_legacy_review_endpoint_keeps_body_shape_and_sets_header(client, login, seed_docket):
    run_id = seed_docket(signed=True)
    response = client.get(f"/runs/{run_id}/review", headers=login("viewer"))
    assert response.status_code == 200
    body = response.json()
    # 原四字段保持不变，路由元数据是超集。
    assert {"run_id", "actor", "note", "created_at"} <= set(body)
    assert body["source"] in ("primary", "replica")
    assert response.headers["x-read-source"] in ("primary", "replica")


def test_unsigned_review_still_serializes_null(client, login, seed_docket):
    run_id = seed_docket(signed=False)
    response = client.get(f"/runs/{run_id}/review", headers=login("viewer"))
    assert response.status_code == 200
    assert response.json() is None


def test_signing_journals_new_version_and_docket_sees_it(client, login, seed_docket):
    run_id = seed_docket(signed=False)
    sign = client.post(f"/runs/{run_id}/review", headers=login("reviewer"),
                       json={"note": "现场复演证据与签字一致"})
    assert sign.status_code == 201, sign.text
    body = client.get(f"/runs/{run_id}/acceptance", headers=login("reviewer")).json()
    assert body["review"]["note"] == "现场复演证据与签字一致"
    assert body["signature"]["run_id"] == run_id
    assert body["signature_version"] is not None


def test_only_lagging_receipt_goes_primary_others_stay_replica(client, login, seed_docket):
    first, second = seed_docket(signed=True, run_count=2)
    # 版本顺序：first 完工+签字(v1,v2)，second 完工+签字(v3,v4)。
    topology.pin_applied_version(2)

    affected = client.get(f"/runs/{second}/acceptance", headers=login("viewer"))
    assert affected.json()["source"] == "primary"
    assert affected.headers["x-read-source"] == "primary"

    unaffected = client.get(f"/runs/{first}/acceptance", headers=login("viewer"))
    assert unaffected.json()["source"] == "replica"
    assert unaffected.headers["x-read-source"] == "replica"


def test_account_cursor_does_not_regress_across_devices_and_blocks_on_stale_replica(
        client, login, seed_docket):
    run_id = seed_docket(signed=True)

    # 备库落后时，reviewer 的查询转主库，并在服务端按账号记下高水位。
    topology.pin_applied_version(1)
    seen_on_primary = client.get(f"/runs/{run_id}/acceptance", headers=login("reviewer"))
    assert seen_on_primary.json()["source"] == "primary"
    cursor = seen_on_primary.json()["cursor_version"]
    assert cursor >= seen_on_primary.json()["receipt_version"]

    # 换一台电脑（全新令牌、不带任何本地状态），账号水位仍在。
    other_device = {"Authorization": f"Bearer {_second_device_token()}"}

    # 主库断开且备库位置低于该账号已见水位：不能保证没倒退 -> 503 暂不可查。
    topology.set_primary_available(False)
    blocked = client.get(f"/runs/{run_id}/acceptance", headers=other_device)
    assert blocked.status_code == 503
    assert "暂不可查" in blocked.text
    assert blocked.json()["code"] == "read_temporarily_unavailable"

    # 没见过这张单的另一个账号：备库可证明不倒退，照常从备库查。
    fresh_account = client.get(f"/runs/{run_id}/acceptance", headers=login("operator"))
    assert fresh_account.status_code == 200
    assert fresh_account.json()["source"] == "replica"

    # 备库追上后，同一 reviewer 在主库仍断开时也恢复查询（备库覆盖其水位）。
    topology.catch_up()
    recovered = client.get(f"/runs/{run_id}/acceptance", headers=other_device)
    assert recovered.status_code == 200
    assert recovered.json()["source"] == "replica"
    assert recovered.json()["snapshot_version"] >= cursor


def test_replication_interrupt_resume_catchup_resumes_replica(client, login, seed_docket):
    run_id = seed_docket(signed=True)
    headers = login("viewer")

    state = client.get("/read-topology", headers=headers).json()
    latest = state["primary_version"]

    topology.interrupt_replication(latest)
    assert client.get(f"/runs/{run_id}/acceptance", headers=headers).json()["source"] == "primary"

    topology.resume_replication()
    assert topology.replication == "catching_up"
    assert client.get(f"/runs/{run_id}/acceptance", headers=headers).json()["source"] == "primary"

    topology.catch_up()
    body = client.get(f"/runs/{run_id}/acceptance", headers=headers).json()
    assert body["source"] == "replica"


def test_topology_control_endpoints(client, login):
    headers = login("operator")
    assert client.get("/read-topology", headers=headers).status_code == 200

    down = client.post("/read-topology/primary/down", headers=headers).json()
    assert down["primary_available"] is False
    up = client.post("/read-topology/primary/up", headers=headers).json()
    assert up["primary_available"] is True

    lag = client.post("/read-topology/lag", headers=headers, json={"behind": 1}).json()
    assert lag["lag"] >= 0
    caught = client.post("/read-topology/catch-up", headers=headers).json()
    assert caught["caught_up"] is True

    assert client.post("/read-topology/interrupt", headers=headers).status_code == 200
    assert client.post("/read-topology/resume", headers=headers).status_code == 200
    reset = client.post("/read-topology/reset", headers=headers).json()
    assert reset["primary_available"] is True and reset["replication"] == "streaming"

    # /admin 别名同样可用。
    assert client.get("/admin/read-topology", headers=headers).status_code == 200
    # 常见只读别名。
    assert client.get("/replica/state", headers=headers).status_code == 200


def test_docket_path_aliases(client, login, seed_docket):
    run_id = seed_docket(signed=True)
    headers = login("viewer")
    for path in (f"/runs/{run_id}/docket", f"/runs/{run_id}/receipt",
                 f"/runs/{run_id}/read", f"/runs/{run_id}/verification",
                 f"/acceptance/{run_id}", f"/dockets/{run_id}", f"/receipts/{run_id}",
                 f"/verifications/{run_id}", f"/read/{run_id}"):
        response = client.get(path, headers=headers)
        assert response.status_code == 200, path
        assert response.json()["run_id"] == run_id
