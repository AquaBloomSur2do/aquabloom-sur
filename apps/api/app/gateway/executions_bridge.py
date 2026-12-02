from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Request,
    status,
)
from pydantic import BaseModel, Field

from apps.api.app.domains.dataset.training_service_dataset import (
    get_dataset_version_for_training,
)
from apps.scientific.app.core.database import supabase
from apps.scientific.app.core.dependencies import require_authenticated_user
from apps.scientific.app.domains.execution.schemas_execution import (
    EstimationConfig,
    JobCreate,
    JobResponse,
    TrainingConfig,
)
from apps.scientific.app.domains.execution.service_execution import (
    create_execution_job_service,
)

router = APIRouter(prefix="/api/v1/executions", tags=["Gateway"])

WEB_EXECUTION_ERROR_RESPONSES = {
    401: {"description": "No autenticado o token inválido."},
    404: {"description": "No se encontró la versión del dataset."},
    409: {"description": "La versión del dataset no está publicada."},
    503: {"description": "Servicio de base de datos no disponible."},
}


class WebExecutionJobCreate(BaseModel):
    dataset_version_id: UUID | None = None
    job_type: Literal["TRAINING", "ESTIMATION", "training", "estimation"]
    config: dict[str, Any] = Field(default_factory=dict)


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )
    return supabase


def _invalid_config_detail(prefix: str, exc: ValueError) -> str:
    """Mensaje 422 seguro: nombra los campos, sin texto interno ni URLs de Pydantic."""
    errors = getattr(exc, "errors", None)
    fields = (
        sorted({".".join(str(part) for part in error.get("loc", ())) for error in errors()})
        if callable(errors)
        else []
    )
    fields = [field for field in fields if field]
    if fields:
        return f"{prefix}: revisa {', '.join(fields)}."
    return f"{prefix}."


def _extract_user_id(user: dict[str, Any]) -> UUID:
    try:
        return UUID(str(user.get("sub")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario válido.",
        ) from exc


def _build_training_job_create(
    client,
    payload: WebExecutionJobCreate,
    organization_id: UUID,
) -> JobCreate:
    raw_version_id = payload.dataset_version_id or payload.config.get("version_id")
    if raw_version_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Debe indicar una versión publicada del dataset para entrenar.",
        )

    try:
        version_id = UUID(str(raw_version_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="El identificador de versión del dataset no es un UUID válido.",
        ) from exc

    # La versión se valida siempre (organización y estado PUBLISHED), también
    # cuando el cliente envía config.dataset_id: ese valor no evita la consulta.
    version_record = get_dataset_version_for_training(
        client, version_id, organization_id
    )
    if not version_record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del dataset.",
        )
    if str(version_record.get("state", "")).upper() != "PUBLISHED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden entrenar versiones publicadas.",
        )

    try:
        dataset_id = UUID(str(version_record.get("dataset_id")))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="El identificador del dataset no es un UUID válido.",
        ) from exc

    raw_dataset_id = payload.config.get("dataset_id")
    if raw_dataset_id is not None:
        try:
            requested_dataset_id = UUID(str(raw_dataset_id))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="El identificador del dataset no es un UUID válido.",
            ) from exc
        if requested_dataset_id != dataset_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="La versión no pertenece al dataset indicado.",
            )

    training_kwargs: dict[str, Any] = {
        "dataset_id": dataset_id,
        "version_id": version_id,
    }
    if "epochs" in payload.config:
        training_kwargs["epochs"] = payload.config["epochs"]
    if "learning_rate" in payload.config:
        training_kwargs["learning_rate"] = payload.config["learning_rate"]

    try:
        training_config = TrainingConfig(**training_kwargs)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_invalid_config_detail("Configuración de entrenamiento inválida", exc),
        ) from exc

    return JobCreate(job_type="training", config=training_config)


def _build_estimation_job_create(payload: WebExecutionJobCreate) -> JobCreate:
    model_id = payload.config.get("model_id")
    scene_id = payload.config.get("scene_id")
    if not model_id or not scene_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La estimación requiere model_id y scene_id en config.",
        )

    try:
        model_version_id = UUID(str(model_id))
        normalized_scene_id = UUID(str(scene_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="model_id y scene_id deben ser UUID válidos.",
        ) from exc

    extra_config: dict[str, Any] = {}
    if "points" in payload.config and payload.config["points"] is not None:
        extra_config["points"] = payload.config["points"]

    raw_model_name = payload.config.get("model_name")
    if raw_model_name is not None:
        if not isinstance(raw_model_name, str) or not raw_model_name.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="model_name debe ser un texto no vacío.",
            )
        extra_config["model_name"] = raw_model_name.strip()

    for uuid_field in (
        "model_version_id",
        "training_job_id",
        "dataset_id",
        "dataset_version_id",
    ):
        raw_value = payload.config.get(uuid_field)
        if (
            raw_value is None
            and uuid_field == "dataset_version_id"
            and payload.dataset_version_id is not None
        ):
            raw_value = payload.dataset_version_id
        if raw_value is not None:
            try:
                extra_config[uuid_field] = UUID(str(raw_value))
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"{uuid_field} debe ser un UUID válido.",
                ) from exc

    try:
        estimation_config = EstimationConfig(
            model_id=model_version_id,
            scene_id=normalized_scene_id,
            **extra_config,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_invalid_config_detail("Configuración de estimación inválida", exc),
        ) from exc

    return JobCreate(
        job_type="estimation",
        config=estimation_config,
    )


@router.post(
    "/jobs",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=WEB_EXECUTION_ERROR_RESPONSES,
)
def submit_web_execution_job(
    payload: WebExecutionJobCreate,
    background_tasks: BackgroundTasks,
    request: Request,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    user: Annotated[dict[str, Any], Depends(require_authenticated_user)],
    x_idempotency_key: Annotated[
        str | None, Header(alias="X-Idempotency-Key", max_length=255)
    ] = None,
):
    client = _require_database()
    user_id = _extract_user_id(user)

    # `is not None`: "" y "   " se rechazan igual; solo la ausencia equivale a None.
    idempotency_key = (
        x_idempotency_key.strip() if x_idempotency_key is not None else None
    )
    if idempotency_key == "":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave de idempotencia no puede estar vacía.",
        )

    normalized_type = payload.job_type.lower()
    if normalized_type == "training":
        job_create = _build_training_job_create(
            client,
            payload,
            organization_id,
        )
    else:
        job_create = _build_estimation_job_create(payload)

    return create_execution_job_service(
        client,
        payload=job_create,
        background_tasks=background_tasks,
        idempotency_key=idempotency_key,
        user_id=user_id,
        organization_id=organization_id,
        correlation_id=request.state.correlation_id,
    )
