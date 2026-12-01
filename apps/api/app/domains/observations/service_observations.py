"""Reglas de negocio de observaciones espectrales.

Ámbito organizacional (contrato: "membresía activa en la organización del lago
asociado a la escena"):
- La membresía se comprueba con `require_organization_role` sobre `X-Organization-ID`.
- Aquí se exige además que esa organización sea la del lago de la escena. Si no
  coincide, 403.
- Un lago con `organization_id` NULL **no** es público (CONTEXTO §5): 403 para todos,
  incluido el administrador global. El rol global no concede acceso organizacional.

Sin observaciones "de demostración": si la base falla, el handler global responde 503.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.observations import model_observations
from apps.api.app.domains.observations.schemas_observations import (
    SpectralObservationCreate,
)


class SceneNotFoundError(LookupError):
    """La escena no existe o su lago no existe o está inactivo (404)."""


class SampleNotFoundError(LookupError):
    """La muestra no existe en `public.samples` (404)."""


class SampleOutsideSceneLakeError(ValueError):
    """La muestra pertenece a una estación de otro lago (422)."""


class OrganizationScopeError(PermissionError):
    """La organización de la membresía no es la del lago, o el lago no tiene (403)."""


def _ensure_scope(scope: dict[str, Any], organization_id: UUID | str) -> None:
    lake_organization = scope["organization_id"]
    if lake_organization is None or str(lake_organization) != str(organization_id):
        raise OrganizationScopeError(str(scope["scene_id"]))


def create_observation(
    data: SpectralObservationCreate, *, organization_id: UUID | str
) -> dict[str, Any]:
    """Valida escena, ámbito y muestra, e inserta, todo en UNA transacción."""
    with get_db_connection() as connection:
        scope = model_observations.get_scene_scope(connection, data.scene_id)
        if scope is None:
            raise SceneNotFoundError(str(data.scene_id))
        _ensure_scope(scope, organization_id)
        sample = model_observations.get_sample_lake(connection, data.sample_id)
        if sample is None:
            raise SampleNotFoundError(str(data.sample_id))
        if str(sample["lake_id"]) != str(scope["lake_id"]):
            raise SampleOutsideSceneLakeError(str(data.sample_id))
        return model_observations.insert_observation(
            connection, data.model_dump(mode="python")
        )


def list_observations(
    *, scene_id: UUID, sample_id: UUID, organization_id: UUID | str
) -> list[dict[str, Any]]:
    """Observaciones de la escena y la muestra (`[]` si no hay filas)."""
    scope = model_observations.scene_scope(scene_id)
    if scope is None:
        raise SceneNotFoundError(str(scene_id))
    _ensure_scope(scope, organization_id)
    return model_observations.list_observations(scene_id=scene_id, sample_id=sample_id)
