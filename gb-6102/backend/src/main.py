import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from scripts.seed_demo import seed, setup_schema
from src.config.settings import SEED_DEMO
from src.domain.read_routing import ReadUnavailableError
from src.domain.scenario import CONFIG
from src.middlewares.errors import catch_errors
from src.middlewares.request_id import request_id
from src.routes import acceptance, cases, read_topology, runs, session, system


@asynccontextmanager
async def lifespan(_app):
    setup_schema()
    if SEED_DEMO:
        try:
            seed()
        except Exception:
            logging.getLogger(__name__).exception("Demo seed failed")
    yield


app = FastAPI(title=CONFIG["title"], lifespan=lifespan)
app.middleware("http")(catch_errors)
app.middleware("http")(request_id)


@app.exception_handler(ReadUnavailableError)
async def read_unavailable_handler(_request: Request, exc: ReadUnavailableError):
    # “暂不可查”是显式的 503 业务口径，附带路由上下文便于前端/验收识别。
    return JSONResponse(
        status_code=503,
        content={
            "detail": exc.message,
            "code": "read_temporarily_unavailable",
            **exc.context,
        },
        headers={"Retry-After": "2", "X-Read-Source": "none", "X-Served-By": "none"},
    )


for group in (system, session, cases, runs, acceptance, read_topology):
    app.include_router(group.router)

# 拓扑控制面额外挂一份 /admin 前缀别名，路径契约不变。
app.include_router(read_topology.router, prefix="/admin")
