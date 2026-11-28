from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.schemas_library import ReviewDecisionInput
from apps.api.app.domains.library.service_library import (
    decide_review_request_service,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


@router.post("/review-requests/{review_request_id}/decision")
def decide_review_request(
    review_request_id: UUID,
    decision_input: ReviewDecisionInput,
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    reviewer_id = payload.get("sub")
    if not reviewer_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return decide_review_request_service(
        supabase, review_request_id, str(reviewer_id), decision_input
    )
