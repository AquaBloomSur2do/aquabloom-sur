"""Reglas de negocio de observaciones espectrales.

Ámbito organizacional (contrato: "membresía activa en la organización del lago
asociado a la escena"). La organización se obtiene del lago de la escena, no de
un header:
- Lago con organización: el usuario debe tener una membresía EFECTIVA en ella
  (usuario, membresía y organización activos). Si no, 403. El rol global no
  concede acceso a organizaciones ajenas.
- `X-Organization-ID` es opcional: si llega y no es la organización del lago, 403.
- Lago con `organization_id` NULL: solo el administrador global (decisión de
  equipo, CONTEXTO §5). El resto recibe 403.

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
    """Sin membresía efectiva en la organización del lago, header que no coincide,
    o lago sin organización para un usuario que no es administrador global (403)."""


def _ensure_scope(
    connection: Any,
    scope: dict[str, Any],
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    requested_organization_id: UUID | str | None,
) -> None:
    lake_organization = scope["organization_id"]
    if lake_organization is None:
        if not is_global_admin:
            raise OrganizationScopeError(str(scope["scene_id"]))
        return
    if requested_organization_id is not None and str(requested_organization_id) != str(
        lake_organization
    ):
        raise OrganizationScopeError(str(scope["scene_id"]))
    if not model_observations.has_active_membership(
        connection, user_id, lake_organization
    ):
        raise OrganizationScopeError(str(scope["scene_id"]))


def create_observation(
    data: SpectralObservationCreate,
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    requested_organization_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Valida escena, ámbito y muestra, e inserta, todo en UNA transacción."""
    with get_db_connection() as connection:
        scope = model_observations.get_scene_scope(connection, data.scene_id)
        if scope is None:
            raise SceneNotFoundError(str(data.scene_id))
        _ensure_scope(
            connection,
            scope,
            user_id=user_id,
            is_global_admin=is_global_admin,
            requested_organization_id=requested_organization_id,
        )
        sample = model_observations.get_sample_lake(connection, data.sample_id)
        if sample is None:
            raise SampleNotFoundError(str(data.sample_id))
        if str(sample["lake_id"]) != str(scope["lake_id"]):
            raise SampleOutsideSceneLakeError(str(data.sample_id))
        return model_observations.insert_observation(
            connection, data.model_dump(mode="python")
        )


def list_observations(
    *,
    scene_id: UUID,
    sample_id: UUID,
    user_id: UUID | str,
    is_global_admin: bool,
    requested_organization_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Observaciones de la escena y la muestra (`[]` si no hay filas)."""
    with get_db_connection() as connection:
        scope = model_observations.get_scene_scope(connection, scene_id, lock=False)
        if scope is None:
            raise SceneNotFoundError(str(scene_id))
        _ensure_scope(
            connection,
            scope,
            user_id=user_id,
            is_global_admin=is_global_admin,
            requested_organization_id=requested_organization_id,
        )
        return model_observations.list_observations(
            connection, scene_id=scene_id, sample_id=sample_id
        )
