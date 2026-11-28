from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints


class ReviewDecisionInput(BaseModel):
    decision: Literal["approved", "changes_requested"]
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ]
