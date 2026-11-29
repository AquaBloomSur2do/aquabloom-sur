from apps.api.app.core.permissions import CATALOG_ACTIONS

RESOURCE_CREATE_ROLES = {"author", "org_admin"}
REVIEW_ROLES = {"reviewer", "org_admin"}

LIBRARY_MODULE_NAME = "library"
LIBRARY_ROUTE_PREFIX = "/api/v1/library"
LIBRARY_STATUS_ROUTE = f"{LIBRARY_ROUTE_PREFIX}/status"
LIBRARY_READ_PERMISSION = CATALOG_ACTIONS["READ"]
LIBRARY_AUTH_PROVIDER = "core_supabase_jwt_rbac"


class SelfReviewForbiddenError(ValueError):
    """Raised when a version author attempts to review their own request."""


def ensure_not_self_review(reviewer_id: str, author_id: str) -> None:
    if reviewer_id == author_id:
        raise SelfReviewForbiddenError(
            "No puedes revisar ni aprobar tu propia versión."
        )


def extract_authenticated_subject(user_payload: dict | None) -> str | None:
    """Extrae el identificador del sujeto autenticado desde el JWT de Core."""
    if not isinstance(user_payload, dict):
        return None
    for key in ("sub", "id"):
        value = user_payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def is_library_route_registered(route_paths: list[str]) -> bool:
    """Comprueba que la ruta verificable del módulo de biblioteca esté montada."""
    return LIBRARY_STATUS_ROUTE in route_paths
