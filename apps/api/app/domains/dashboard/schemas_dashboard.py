from pydantic import BaseModel


class DashboardSummaryResponse(BaseModel):
    active_lakes_count: int
    active_stations_count: int
    visible_organizations_count: int
