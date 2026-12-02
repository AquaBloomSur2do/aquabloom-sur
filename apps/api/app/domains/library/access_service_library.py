"""Reglas de acceso de la biblioteca, según "Permisos que se repiten" de `ENDPOINTS_API.md`.

| Permiso | Regla |
|---|---|
| Autor | Membresía activa `admin` o `member` **y** rol global `administrador`, `admin`, `investigador` o `supervisor`. |
| Visibilidad | El propietario con membresía activa lee su versión. Publicada `public`: cualquier usuario con Bearer. Publicada `organization`: membresía activa. Sin publicar: miembros activos con rol de organización `admin` o rol global `supervisor`, `administrador` o `admin`. |
| Revisor | Membresía activa y rol de organización `admin` o rol global `supervisor`, `administrador` o `admin`; debe poder leer la versión y no ser quien pidió la revisión. |

- Las membresías salen de `get_user_memberships`: solo las efectivas (usuario, membresía y
  organización activos). El rol global NO da acceso a organizaciones ajenas: siempre se
  exige membresía activa en la organización del recurso.
- Una versión publicada `private` solo la ve su propietario, no los revisores.
- `can_author`, `can_read_version` y `can_review` son puras (sin BD): se prueban por rol y
  membresía sin red. `load_actor` es la única que consulta la base.
- Los errores de reglas usan los códigos del contrato: `400 invalid_request`,
  `403 forbidden`, `404 not_found` y `409 version_conflict`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from apps.api.app.core.auth import get_user_memberships
from apps.api.app.core.security_guards import consume_attempt

AUTHOR_ORGANIZATION_ROLES = frozenset({"admin", "member"})
AUTHOR_GLOBAL_ROLES = frozenset(
    {"administrador", "admin", "investigador", "supervisor"}
)
REVIEWER_ORGANIZATION_ROLES = frozenset({"admin"})
REVIEWER_GLOBAL_ROLES = frozenset({"supervisor", "administrador", "admin"})

PUBLISHED_STATUS = "published"
PUBLIC_VISIBILITY = "public"
ORGANIZATION_VISIBILITY = "organization"

# Límite de escrituras de biblioteca por usuario (contrato: "Las escrituras de biblioteca
# e informes aplican un límite de solicitudes y pueden devolver 429"). Se cuenta ANTES de
# validar, con `consume_attempt` de la Tanda 2. Todas las escrituras de la línea A
# comparten la misma clave.
LIBRARY_WRITE_MAX_ATTEMPTS = 30
LIBRARY_WRITE_WINDOW_SECONDS = 60


# --- Errores de reglas de biblioteca --------------------------------------------------


class LibraryRuleError(Exception):
    """Error de regla con el código en minúsculas que fija el contrato."""

    status_code: int = 400
    code: str = "invalid_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class LibraryInvalidRequestError(LibraryRuleError):
    status_code = 400
    code = "invalid_request"


class LibraryForbiddenError(LibraryRuleError):
    status_code = 403
    code = "forbidden"


class LibraryNotFoundError(LibraryRuleError):
    status_code = 404
    code = "not_found"


class LibraryConflictError(LibraryRuleError):
    status_code = 409
    code = "version_conflict"


# --- Lector -------------------------------------------------------------------------


def _normalize_role(role: Any) -> str:
    return str(role or "").strip().lower()


def _as_uuid(value: UUID | str) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


@dataclass(frozen=True)
class LibraryActor:
    """Usuario autenticado con sus membresías EFECTIVAS (`organización -> rol`)."""

    user_id: UUID
    global_role: str
    organization_roles: Mapping[UUID, str] = field(default_factory=dict)

    @property
    def member_org_ids(self) -> list[UUID]:
        return sorted(self.organization_roles)

    @property
    def reviewer_org_ids(self) -> list[UUID]:
        """Organizaciones donde puede leer versiones sin publicar (y revisar)."""
        return sorted(
            org_id for org_id in self.organization_roles if is_reviewer_in(self, org_id)
        )

    def membership_role(self, organization_id: UUID | str) -> str | None:
        return self.organization_roles.get(_as_uuid(organization_id))

    def sql_params(self) -> dict[str, Any]:
        """Parámetros de `access_model_library.VISIBLE_VERSION_SQL`."""
        return {
            "viewer_id": self.user_id,
            "member_org_ids": self.member_org_ids,
            "reviewer_org_ids": self.reviewer_org_ids,
        }


def build_actor(
    user_id: UUID | str,
    global_role: str | None,
    memberships: Iterable[Mapping[str, Any]],
) -> LibraryActor:
    """Arma el lector desde filas de `get_user_memberships` (sin consultar la BD)."""
    return LibraryActor(
        user_id=_as_uuid(user_id),
        global_role=_normalize_role(global_role),
        organization_roles={
            _as_uuid(row["organization_id"]): _normalize_role(row["role"])
            for row in memberships
        },
    )


def load_actor(principal: Mapping[str, Any]) -> LibraryActor:
    """Lector desde `get_current_principal`: rol global de la BD + membresías efectivas."""
    user_id = principal["user_id"]
    return build_actor(user_id, principal.get("role"), get_user_memberships(user_id))


# --- Datos de acceso de una versión -----------------------------------------------------


@dataclass(frozen=True)
class VersionAccess:
    """Lo mínimo para decidir el acceso a una versión."""

    organization_id: UUID
    owner_id: UUID
    status: str
    visibility: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> VersionAccess:
        return cls(
            organization_id=_as_uuid(row["organization_id"]),
            owner_id=_as_uuid(row["owner_id"]),
            status=str(row["status"]),
            visibility=str(row["visibility"]),
        )


# --- Reglas -------------------------------------------------------------------------


def can_author(actor: LibraryActor, organization_id: UUID | str) -> bool:
    """Autor de biblioteca en esa organización."""
    return (
        actor.membership_role(organization_id) in AUTHOR_ORGANIZATION_ROLES
        and actor.global_role in AUTHOR_GLOBAL_ROLES
    )


def is_reviewer_in(actor: LibraryActor, organization_id: UUID | str) -> bool:
    """Membresía activa con rol de organización `admin` o rol global de revisión."""
    role = actor.membership_role(organization_id)
    if role is None:
        return False
    return (
        role in REVIEWER_ORGANIZATION_ROLES
        or actor.global_role in REVIEWER_GLOBAL_ROLES
    )


def can_read_version(actor: LibraryActor, version: VersionAccess) -> bool:
    """Visibilidad de biblioteca para UNA versión (misma regla que `VISIBLE_VERSION_SQL`)."""
    is_member = actor.membership_role(version.organization_id) is not None
    if version.owner_id == actor.user_id and is_member:
        return True
    if version.status == PUBLISHED_STATUS:
        if version.visibility == PUBLIC_VISIBILITY:
            return True
        if version.visibility == ORGANIZATION_VISIBILITY:
            return is_member
        # Publicada `private`: solo el propietario (ya evaluado arriba).
        return False
    return is_reviewer_in(actor, version.organization_id)


def can_review(
    actor: LibraryActor, version: VersionAccess, *, requester_id: UUID | str
) -> bool:
    """Revisor de biblioteca: rol de revisión, puede leer la versión y no la solicitó."""
    return (
        is_reviewer_in(actor, version.organization_id)
        and can_read_version(actor, version)
        and actor.user_id != _as_uuid(requester_id)
    )


# --- Límite de escrituras y auditoría -------------------------------------------------


def library_write_rate_limit_key(user_id: UUID | str) -> str:
    return f"library_write:{user_id}"


def consume_library_write_attempt(user_id: UUID | str) -> None:
    """Cuenta la escritura antes de validarla; 429 con `Retry-After` si supera el límite."""
    consume_attempt(
        library_write_rate_limit_key(user_id),
        max_attempts=LIBRARY_WRITE_MAX_ATTEMPTS,
        window_seconds=LIBRARY_WRITE_WINDOW_SECONDS,
    )


def audit_correlation_uuid(correlation_id: str) -> UUID:
    """`library.audit.correlation_id` es UUID; la API también acepta otros formatos.

    Un `X-Correlation-ID` que ya es UUID se guarda tal cual. Si no lo es, se guarda un
    UUID derivado de forma determinista (`uuid5`), así el mismo valor da el mismo UUID.
    """
    try:
        return UUID(correlation_id)
    except ValueError:
        return uuid5(NAMESPACE_URL, f"aquabloom-sur:correlation:{correlation_id}")
