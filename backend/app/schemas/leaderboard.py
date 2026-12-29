"""通过人数统计与脱敏 Top 10 排行榜 DTO（接口 5：GET /api/v1/assignments/{id}/leaderboard）。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class LeaderboardEntryResponse(BaseModel):
    """脱敏排行榜单行记录（按 final_score DESC, reviewed_at ASC, submit_attempts ASC 排序）。"""

    rank_no: int = Field(..., ge=1)
    masked_display_name: str
    masked_student_no: str | None = None
    final_score: float = Field(..., ge=0, le=100)
    reviewed_at: datetime
    submit_attempts: int = Field(..., ge=1)
    is_me: bool = False


class LeaderboardResponse(BaseModel):
    """GET /api/v1/assignments/{id}/leaderboard 排行榜完整响应体。"""

    assignment_id: UUID
    is_public_training: bool = False
    passed_count: int = Field(default=0, ge=0)
    participant_count: int = Field(default=0, ge=0)
    my_rank: int | None = Field(default=None, ge=1)
    my_final_score: float | None = Field(default=None, ge=0, le=100)
    my_status_hint: str = "暂未通过教师终审，暂未上榜"
    top_entries: list[LeaderboardEntryResponse] = Field(default_factory=list)
