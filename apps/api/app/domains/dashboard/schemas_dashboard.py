from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DashboardSummaryResponse(BaseModel):
    active_lakes_count: int
    active_stations_count: int
    visible_organizations_count: int


class LakeActivityItem(BaseModel):
    id: UUID
    name: str
    region: str
    status: str
    active_stations_count: int
    last_activity_at: datetime | None = None
    last_activity_source: Literal["sample", "scene"] | None = None
