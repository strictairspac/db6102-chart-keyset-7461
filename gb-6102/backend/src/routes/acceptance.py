"""核收单查询接口：证据+签字同一快照，并显式回报本次来源。"""
from fastapi import APIRouter, Depends, Response

from src.controllers.access import identity
from src.services import acceptance

router = APIRouter(tags=["Acceptance"])


def _docket(run_id: int, response: Response, user=Depends(identity)):
    return acceptance.get_docket(run_id, user, response)


# 主路径沿用 /runs 聚合根；同时给出核收单/回执的独立资源叫法。
for _path in (
    "/runs/{run_id}/acceptance",
    "/runs/{run_id}/docket",
    "/runs/{run_id}/receipt",
    "/runs/{run_id}/read",
    "/runs/{run_id}/verification",
    "/acceptance/{run_id}",
    "/dockets/{run_id}",
    "/receipts/{run_id}",
    "/verifications/{run_id}",
    "/read/{run_id}",
):
    router.add_api_route(
        _path, _docket, methods=["GET"],
        name="acceptance_docket",
        summary="核收单（证据与签字同一时点，带来源标识）",
    )
