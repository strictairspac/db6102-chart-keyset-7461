"""验收测试公共夹具：在导入应用前就绪 SQLite 文件库与环境变量。"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_DB_FD, _DB_PATH = tempfile.mkstemp(prefix="gb6102-test-", suffix=".db")
os.environ.setdefault("DATABASE_URL", f"sqlite+pysqlite:///{_DB_PATH}")
os.environ.setdefault("JWT_SECRET", "test-secret-key-gb6102")
os.environ.setdefault("DEMO_PASSWORD", "Demo-DbWorkbench-2026")
os.environ.setdefault("SEED_DEMO", "false")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")

from fastapi.testclient import TestClient  # noqa: E402

from src.config.resources import engine  # noqa: E402
from src.config.settings import DEMO_PASSWORD  # noqa: E402
from src.main import app  # noqa: E402
from src.models.audit import audit  # noqa: E402
from src.models.cases import cases as cases_table  # noqa: E402
from src.models.read_consistency import (  # noqa: E402
    account_read_cursors,
    read_journal,
)
from src.models.reviews import reviews as reviews_table  # noqa: E402
from src.models.runs import runs as runs_table  # noqa: E402
from src.models.users import users as users_table  # noqa: E402
from src.services.read_topology import topology  # noqa: E402
from src.utils.passwords import hash_password  # noqa: E402

ALL_TABLES = (
    account_read_cursors, read_journal, reviews_table, audit,
    runs_table, cases_table, users_table,
)


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client
    engine.dispose()


@pytest.fixture(autouse=True)
def reset_world(client):
    """每个用例干净起步：清空业务表、重建演示账号、复位拓扑。"""
    from sqlalchemy import delete

    topology.reset()
    with engine.begin() as db:
        for table in ALL_TABLES:
            db.execute(delete(table))
        for name, role in (("operator", "operator"), ("reviewer", "reviewer"), ("viewer", "viewer")):
            db.execute(users_table.insert().values(
                username=name, role=role, password_hash=hash_password(DEMO_PASSWORD)))
    yield
    topology.reset()
    topology.reset_engines()


@pytest.fixture()
def passwords():
    return DEMO_PASSWORD


@pytest.fixture()
def login(client, passwords):
    tokens = {}

    def _login(username):
        if username not in tokens:
            response = client.post("/auth/login", json={"username": username, "password": passwords})
            assert response.status_code == 200, response.text
            tokens[username] = response.json()["token"]
        return {"Authorization": f"Bearer {tokens[username]}"}

    return _login


@pytest.fixture()
def seed_docket(login):
    """造资料 + 已完工批次，并登记完工版本；返回辅助函数集合。"""
    from time import time

    from sqlalchemy import insert

    from src.services import read_state

    def _seed(*, signed=False, run_count=1):
        ids = []
        now = int(time())
        with engine.begin() as db:
            case_id = db.execute(insert(cases_table).values(
                code=f"CN-TEST-{now}-{len(ids)}", title="CN-1124-航标勘误",
                description="测试资料", payload={"initial": [], "arrivals": []},
                created_by="operator")).inserted_primary_key[0]
            for index in range(run_count):
                run_id = db.execute(insert(runs_table).values(
                    case_id=case_id, status="done", parameter=2, actor="operator",
                    created_at=now - 20, finished_at=now - 10,
                    result={"summary": f"判定 {index}", "metrics": {"差异": 0}, "rows": []},
                    failure=None, digest=f"{now:064d}"[-64:],
                )).inserted_primary_key[0]
                read_state.record_change(db, run_id, read_state.KIND_COMPLETION, at=now - 10)
                if signed:
                    db.execute(reviews_table.insert().values(
                        run_id=run_id, actor="reviewer", note="核对无误同意签收", created_at=now - 5))
                    read_state.record_change(db, run_id, read_state.KIND_SIGNATURE, at=now - 5)
                ids.append(run_id)
        return ids[0] if run_count == 1 else ids

    return _seed
