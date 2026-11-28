from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class LibraryPublicationResponse(BaseModel):
    version_id: UUID
    actor: UUID
    event_date: datetime
    version: str
    operation: Literal["publish"]
    status: Literal["published"]
