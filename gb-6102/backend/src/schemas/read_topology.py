from pydantic import BaseModel, Field


class PrimaryStateInput(BaseModel):
    available: bool = True


class LagInput(BaseModel):
    # 让备库落后主库多少个版本；与 applied_version 二选一。
    behind: int | None = Field(default=1, ge=1, le=1_000_000)
    applied_version: int | None = Field(default=None, ge=0)
