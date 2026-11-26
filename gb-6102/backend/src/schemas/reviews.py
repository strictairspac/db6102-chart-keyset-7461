from pydantic import BaseModel, Field, field_validator


class ReviewInput(BaseModel):
    note: str = Field(min_length=3, max_length=500)

    @field_validator("note")
    @classmethod
    def check_note(cls, note):
        if len(note.strip()) < 3:
            raise ValueError("复核意见至少需要三个字符")
        return note.strip()


class ReviewEntry(ReviewInput):
    run_id: int
    actor: str
    created_at: int


class RoutedReviewEntry(ReviewEntry):
    """既有签字结构的超集：额外携带本次主备来源与一致快照版本。"""

    source: str | None = None
    read_source: str | None = None
    served_by: str | None = None
    source_label: str | None = None
    snapshot_version: int | None = None
    consistent_snapshot: bool | None = None
    routing_reason: str | None = None
