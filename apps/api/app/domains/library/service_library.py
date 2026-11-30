import hashlib
import hmac
import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from postgrest.exceptions import APIError

from apps.api.app.core.config import Settings
from apps.api.app.domains.library import domain_library
from apps.api.app.domains.library.domain_library import (
    LIBRARY_AUTH_PROVIDER,
    LIBRARY_MODULE_NAME,
    LIBRARY_READ_PERMISSION,
    LIBRARY_ROUTE_PREFIX,
    LIBRARY_STATUS_ROUTE,
    RESOURCE_CREATE_ROLES,
    REVIEW_ROLES,
    LibraryAccessDeniedError,
    LibraryFileValidationError,
    LibraryIntegrityError,
    LibraryResourceNotFoundError,
    LibraryVersionNotFoundError,
    SelfReviewForbiddenError,
    build_library_storage_path,
    build_library_version_record,
    can_create_library_version,
    can_read_library_version,
    compute_library_file_checksum,
    ensure_not_self_review,
    extract_authenticated_subject,
    is_library_route_registered,
    reconstruct_library_version_response,
    validate_library_checksum,
    validate_library_upload,
    verify_library_file_integrity,
)
from apps.api.app.domains.library.model_library import (
    LIBRARY_STORAGE_BUCKET,
    LibraryStorageError,
    download_library_file_from_storage,
    fetch_active_memberships,
    fetch_active_organization_membership,
    fetch_library_resource,
    fetch_library_resource_by_id,
    fetch_library_resource_version_by_id,
    fetch_library_version,
    get_library_environment_snapshot,
    get_library_file_metadata,
    get_library_file_metadata_by_version_id,
    insert_library_file_metadata,
    insert_library_publication_event,
    insert_library_resource_version,
    publish_approved_library_version,
    remove_library_file_from_storage,
    upload_library_file_to_storage,
    upload_library_version_file_to_storage,
)
from apps.api.app.domains.library.schemas_library import (
    LibraryAuthorizationInfo,
    LibraryFileUploadResponse,
    LibraryResourceCreate,
    LibraryResourceCreated,
    LibraryResourceListItem,
    LibraryResourceVersionCreate,
    LibraryResourceVersionDetails,
    LibraryResourceVersionUpdate,
    LibraryStartupStatus,
    LibraryVersionCreate,
    ReviewDecisionInput,
)

logger = logging.getLogger(__name__)


def upload_library_file_service(
    client: Any,
    *,
    raw_filename: str | None,
    content_type: str | None,
    content: bytes,
    uploaded_by: str,
    max_bytes: int | None = None,
) -> LibraryFileUploadResponse:
    """Valida el archivo antes de subirlo y coordina el envío a Storage."""
    effective_max_bytes = (
        domain_library.MAX_LIBRARY_FILE_BYTES if max_bytes is None else max_bytes
    )
    try:
        safe_name, extension, resolved_mime = validate_library_upload(
            filename=raw_filename,
            content_type=content_type,
            size_bytes=len(content),
            max_bytes=effective_max_bytes,
        )
    except LibraryFileValidationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
        ) from exc

    digest = hashlib.sha256(content).hexdigest()[:16]
    storage_path = f"{uploaded_by}/{uuid4()}-{digest}{extension}"

    try:
        stored = upload_library_file_to_storage(
            client,
            storage_path=storage_path,
            content=content,
            content_type=resolved_mime,
            bucket=LIBRARY_STORAGE_BUCKET,
        )
    except LibraryStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return LibraryFileUploadResponse(
        filename=safe_name,
        extension=extension,
        content_type=resolved_mime,
        size_bytes=len(content),
        bucket=stored["bucket"],
        storage_path=stored["storage_path"],
        uploaded_by=uploaded_by,
    )


def collect_application_route_paths(
    container: Any,
    *,
    prefix: str = "",
) -> list[str]:
    """Recopila rutas registradas en apps, routers incluidos y montajes."""
    collected: list[str] = []
    for route in getattr(container, "routes", ()):
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_context = getattr(route, "include_context", None)
            nested_prefix = getattr(include_context, "prefix", "") or ""
            collected.extend(
                collect_application_route_paths(
                    original_router,
                    prefix=f"{prefix}{nested_prefix}",
                )
            )
            continue

        route_path = getattr(route, "path", None)
        nested_routes = getattr(route, "routes", None)
        if nested_routes is not None:
            nested_prefix = (
                f"{prefix}{route_path}"
                if isinstance(route_path, str)
                else prefix
            )
            collected.extend(
                collect_application_route_paths(route, prefix=nested_prefix)
            )
            continue

        if isinstance(route_path, str):
            collected.append(f"{prefix}{route_path}")
    return collected


def ensure_library_module_enabled(config: Settings | None = None) -> None:
    """Rechaza el acceso cuando el módulo de biblioteca está deshabilitado."""
    snapshot = get_library_environment_snapshot(config)
    if not snapshot.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El módulo de biblioteca no está habilitado.",
        )


def get_library_startup_status(
    user_payload: dict[str, Any] | None = None,
    *,
    registered_paths: Iterable[str] | None = None,
    config: Settings | None = None,
) -> LibraryStartupStatus:
    """Construye el reporte de estado y autorización del módulo de biblioteca."""
    snapshot = get_library_environment_snapshot(config)
    routes = (
        sorted(
            {
                path
                for path in registered_paths
                if isinstance(path, str)
                and path.startswith(LIBRARY_ROUTE_PREFIX)
            }
        )
        if registered_paths is not None
        else [LIBRARY_STATUS_ROUTE]
    )
    return LibraryStartupStatus(
        module=LIBRARY_MODULE_NAME,
        status="ready" if snapshot.enabled else "disabled",
        enabled=snapshot.enabled,
        environment=snapshot.environment,
        authorization=LibraryAuthorizationInfo(
            provider=LIBRARY_AUTH_PROVIDER,
            required_permission=LIBRARY_READ_PERMISSION,
            authenticated_subject=extract_authenticated_subject(user_payload),
        ),
        routes=routes,
    )


def verify_library_module_startup(
    application: Any,
    *,
    config: Settings | None = None,
) -> LibraryStartupStatus:
    """Verifica que el módulo de biblioteca quedó registrado en Core."""
    route_paths = collect_application_route_paths(application)
    if not is_library_route_registered(route_paths):
        raise RuntimeError(
            f"El módulo '{LIBRARY_MODULE_NAME}' no registró la ruta "
            f"'{LIBRARY_STATUS_ROUTE}'."
        )

    startup_status = get_library_startup_status(
        registered_paths=route_paths,
        config=config,
    )
    logger.info(
        "Arranque del módulo de biblioteca verificado | "
        "enabled=%s | status=%s | env=%s",
        startup_status.enabled,
        startup_status.status,
        startup_status.environment,
    )
    return startup_status


def create_library_version_service(
    client: Any,
    payload: LibraryVersionCreate,
    user_id: UUID,
) -> dict[str, Any]:
    resource = fetch_library_resource_by_id(client, payload.resource_id)
    if resource is None:
        raise LibraryResourceNotFoundError(
            "No se encontró el recurso de biblioteca."
        )

    owner_org_id = str(resource.get("owner_organization_id") or "")
    membership = fetch_active_organization_membership(client, owner_org_id, user_id)
    if membership is None:
        # Oculta existencia de recursos de otras organizaciones para evitar enumeración.
        raise LibraryResourceNotFoundError(
            "No se encontró el recurso de biblioteca."
        )

    if not can_create_library_version(membership.get("role")):
        raise LibraryAccessDeniedError(
            "No tienes permisos para crear versiones en este recurso de biblioteca."
        )

    record = build_library_version_record(payload, user_id)
    inserted = insert_library_resource_version(client, record)
    return reconstruct_library_version_response(inserted)


def get_library_version_service(
    client: Any,
    version_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    row = fetch_library_resource_version_by_id(client, version_id)
    if row is None:
        raise LibraryVersionNotFoundError(
            "Versión de biblioteca no encontrada."
        )

    resource_id = UUID(str(row["resource_id"]))
    resource = fetch_library_resource_by_id(client, resource_id)
    if resource is None:
        raise LibraryVersionNotFoundError(
            "Versión de biblioteca no encontrada."
        )

    owner_org_id = str(resource.get("owner_organization_id") or "")
    membership = fetch_active_organization_membership(client, owner_org_id, user_id)
    if not can_read_library_version(
        resource_visibility=resource.get("visibility"),
        version_status=row.get("status"),
        has_active_membership=membership is not None,
    ):
        raise LibraryVersionNotFoundError(
            "Versión de biblioteca no encontrada."
        )

    return reconstruct_library_version_response(row)


def _validate_membership(
    client,
    user_id: UUID,
    organization_id: UUID,
    allowed_roles: set[str] | None = None,
) -> None:
    response = (
        client.table("memberships")
        .select("role")
        .eq("user_id", str(user_id))
        .eq("organization_id", str(organization_id))
        .eq("status", "active")
        .limit(1)
        .execute()
    )
    memberships = response.data or []
    authorized = bool(memberships) and (
        allowed_roles is None
        or any(
            str(membership.get("role", "")).strip().lower() in allowed_roles
            for membership in memberships
        )
    )
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Se requiere una membresía activa con rol "
                f"{' u '.join(sorted(allowed_roles))}."
                if allowed_roles is not None
                else "Se requiere una membresía activa en la organización."
            ),
        )


def _parse_user_id(user_id: str) -> UUID:
    try:
        return UUID(user_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc


def _fetch_rows(query) -> list[dict]:
    response = query.execute()
    return response.data or []


def decide_review_request_service(
    client,
    review_request_id: UUID,
    reviewer_id: str,
    decision_input: ReviewDecisionInput,
) -> dict:
    reviewer_id = str(_parse_user_id(reviewer_id))

    library_client = client.schema("library")
    requests = _fetch_rows(
        library_client.table("review_requests")
        .select("id, resource_version_id, organization_id, author_id, status")
        .eq("id", str(review_request_id))
        .limit(1)
    )
    if not requests:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La solicitud de revisión no existe.",
        )

    review_request = requests[0]
    memberships = _fetch_rows(
        client.table("memberships")
        .select("role")
        .eq("user_id", reviewer_id)
        .eq("organization_id", str(review_request["organization_id"]))
        .eq("status", "active")
    )
    if not any(
        str(membership.get("role", "")).strip().lower() in REVIEW_ROLES
        for membership in memberships
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para revisar esta solicitud.",
        )

    try:
        author_id = str(UUID(str(review_request["author_id"])))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La solicitud de revisión no tiene un autor válido.",
        ) from exc

    try:
        ensure_not_self_review(reviewer_id, author_id)
    except SelfReviewForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
            headers={"X-Error-Code": "SELF_REVIEW_FORBIDDEN"},
        ) from exc

    if review_request.get("status") != "submitted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La solicitud ya no está pendiente de revisión.",
            headers={"X-Error-Code": "REVIEW_REQUEST_NOT_PENDING"},
        )

    decided_at = datetime.now(UTC).isoformat()
    updated = _fetch_rows(
        library_client.table("review_requests")
        .update(
            {
                "status": decision_input.decision,
                "decision": decision_input.decision,
                "reason": decision_input.reason,
                "decided_by": reviewer_id,
                "decided_at": decided_at,
            }
        )
        .eq("id", str(review_request_id))
        .eq("status", "submitted")
        .neq("author_id", reviewer_id)
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La solicitud cambió mientras se registraba la decisión.",
            headers={"X-Error-Code": "REVIEW_REQUEST_NOT_PENDING"},
        )
    return updated[0]


def create_library_resource_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_input: LibraryResourceCreate,
) -> LibraryResourceCreated:
    creator_id = _parse_user_id(user_id)
    _validate_membership(
        client, creator_id, organization_id, RESOURCE_CREATE_ROLES
    )

    params = {
        "p_owner_organization_id": str(organization_id),
        "p_title": resource_input.title,
        "p_resource_type": resource_input.resource_type,
        "p_lake_id": (
            str(resource_input.lake_id) if resource_input.lake_id else None
        ),
        "p_visibility": resource_input.visibility,
        "p_version": resource_input.version,
        "p_author": resource_input.author.model_dump(mode="json"),
        "p_license": (
            resource_input.license.model_dump(mode="json")
            if resource_input.license
            else None
        ),
        "p_source": resource_input.source.model_dump(mode="json"),
    }

    try:
        response = client.rpc(
            "create_library_resource_with_initial_version", params
        ).execute()
    except APIError as exc:
        if str(getattr(exc, "code", "")) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe un recurso con ese título en la organización.",
            ) from exc
        raise

    result = response.data
    if not isinstance(result, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron los datos del recurso creado.",
        )

    try:
        return LibraryResourceCreated.model_validate(
            {
                **result["resource"],
                "initial_version": result["version"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió un recurso con formato inválido.",
        ) from exc


def create_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
    version_input: LibraryResourceVersionCreate,
) -> LibraryResourceVersionDetails:
    creator_id = _parse_user_id(user_id)
    _validate_membership(
        client, creator_id, organization_id, RESOURCE_CREATE_ROLES
    )

    params = {
        "p_resource_id": str(resource_id),
        "p_owner_organization_id": str(organization_id),
        "p_version": version_input.version,
        "p_author": version_input.author.model_dump(mode="json"),
        "p_license": (
            version_input.license.model_dump(mode="json")
            if version_input.license
            else None
        ),
        "p_source": version_input.source.model_dump(mode="json"),
    }

    try:
        response = client.rpc("create_library_resource_version", params).execute()
    except APIError as exc:
        if str(getattr(exc, "code", "")) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La versión indicada ya existe para este recurso.",
            ) from exc
        if str(getattr(exc, "code", "")) == "P0002":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No se encontró el recurso en la organización.",
            ) from exc
        raise

    if not isinstance(response.data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron los datos de la versión creada.",
        )

    try:
        return LibraryResourceVersionDetails.model_validate(response.data)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def get_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
    version_id: UUID,
) -> LibraryResourceVersionDetails:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "get_library_resource_version",
        {
            "p_resource_id": str(resource_id),
            "p_version_id": str(version_id),
            "p_owner_organization_id": str(organization_id),
        },
    ).execute()
    if response.data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del recurso en la organización.",
        )
    if not isinstance(response.data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        )

    try:
        return LibraryResourceVersionDetails.model_validate(response.data)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def list_library_resource_versions_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
) -> list[LibraryResourceVersionDetails]:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "list_authorized_library_resource_versions",
        {
            "p_resource_id": str(resource_id),
            "p_owner_organization_id": str(organization_id),
        },
    ).execute()
    if response.data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el recurso en la organización.",
        )
    if not isinstance(response.data, list):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvió un historial válido de versiones.",
        )

    try:
        if any(not isinstance(version, dict) for version in response.data):
            raise TypeError("Una versión no es un objeto.")
        return [
            LibraryResourceVersionDetails.model_validate(version)
            for version in response.data
        ]
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def list_library_resources_service(
    client,
    user_id: str,
    organization_id: UUID,
) -> list[LibraryResourceListItem]:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "list_authorized_library_resources",
        {"p_owner_organization_id": str(organization_id)},
    ).execute()
    if not isinstance(response.data, list):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvió un listado válido de recursos.",
        )

    resources = []
    try:
        for resource in response.data:
            if not isinstance(resource, dict):
                raise TypeError("El recurso no es un objeto.")

            is_owned_by_organization = str(
                resource.get("owner_organization_id")
            ) == str(organization_id)
            version = resource.get("version")
            has_published_public_version = (
                resource.get("visibility") == "public"
                and isinstance(version, dict)
                and version.get("status") == "published"
            )
            if not is_owned_by_organization and not has_published_public_version:
                continue

            resources.append(LibraryResourceListItem.model_validate(resource))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió un recurso con formato inválido.",
        ) from exc

    return resources


def store_library_file_with_checksum(
    client: Any,
    *,
    resource_id: UUID | str,
    version_id: UUID | str,
    filename: str,
    content: bytes,
    content_type: str | None = "text/csv",
    expected_checksum: str | None = None,
    bucket: str = LIBRARY_STORAGE_BUCKET,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """Valida, calcula SHA-256, sube el archivo a Storage y persiste metadatos."""
    normalized_resource_id = UUID(str(resource_id))
    normalized_version_id = UUID(str(version_id))
    storage_path = build_library_storage_path(
        normalized_resource_id,
        normalized_version_id,
        filename,
    )
    effective_max_bytes = (
        domain_library.MAX_LIBRARY_FILE_BYTES if max_bytes is None else max_bytes
    )
    safe_name, _extension, resolved_mime = validate_library_upload(
        filename=filename,
        content_type=content_type,
        size_bytes=len(content),
        max_bytes=effective_max_bytes,
    )

    checksum = compute_library_file_checksum(content)
    if expected_checksum is not None:
        normalized_expected = validate_library_checksum(expected_checksum)
        if not hmac.compare_digest(checksum, normalized_expected):
            raise ValueError(
                "El checksum SHA-256 calculado no coincide con el checksum esperado."
            )

    upload_library_version_file_to_storage(
        client,
        storage_path,
        content,
        content_type=resolved_mime,
        bucket=bucket,
    )
    metadata = {
        "bucket": bucket,
        "storage_path": storage_path,
        "filename": safe_name,
        "content_type": resolved_mime,
        "size_bytes": len(content),
        "checksum": checksum,
        "resource_version_id": str(normalized_version_id),
    }
    try:
        return insert_library_file_metadata(client, metadata)
    except Exception:
        try:
            remove_library_file_from_storage(client, storage_path, bucket=bucket)
        except Exception as cleanup_error:
            logger.error(
                "No se pudo eliminar el archivo huérfano en Storage tras fallar "
                "la persistencia de metadatos | bucket=%s | storage_path=%s",
                bucket,
                storage_path,
            )
            raise LibraryStorageError(
                "No se pudieron guardar los metadatos ni limpiar el archivo de Storage."
            ) from cleanup_error
        raise


def _verify_and_download_from_metadata(
    client: Any,
    metadata: dict[str, Any],
    *,
    expected_checksum: str | None = None,
) -> bytes:
    stored_checksum = metadata.get("checksum")
    if not isinstance(stored_checksum, str):
        raise LibraryIntegrityError("El checksum persistido del archivo no es válido.")
    normalized_expected = validate_library_checksum(stored_checksum)
    if expected_checksum is not None and not hmac.compare_digest(
        validate_library_checksum(expected_checksum),
        normalized_expected,
    ):
        raise ValueError("El checksum esperado no coincide con los metadatos guardados.")

    storage_path = metadata.get("storage_path")
    if not isinstance(storage_path, str) or not storage_path.strip():
        raise LibraryIntegrityError(
            "Los metadatos del archivo no contienen una ruta de Storage válida."
        )
    bucket = metadata.get("bucket") or LIBRARY_STORAGE_BUCKET
    if not isinstance(bucket, str) or not bucket.strip():
        raise LibraryIntegrityError(
            "Los metadatos del archivo no contienen un bucket válido."
        )

    recovered_bytes = download_library_file_from_storage(
        client,
        storage_path,
        bucket=bucket,
    )
    if not verify_library_file_integrity(recovered_bytes, normalized_expected):
        raise ValueError(
            "Los bytes recuperados de Storage no coinciden con el checksum registrado."
        )
    return recovered_bytes


def retrieve_and_verify_library_file(
    client: Any,
    *,
    storage_path: str,
    expected_checksum: str | None = None,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> bytes:
    """Recupera los bytes desde Storage por ruta y verifica su checksum."""
    metadata = get_library_file_metadata(client, storage_path, bucket=bucket)
    return _verify_and_download_from_metadata(
        client,
        metadata,
        expected_checksum=expected_checksum,
    )


def retrieve_and_verify_library_file_by_version_id(
    client: Any,
    *,
    version_id: UUID | str,
    expected_checksum: str | None = None,
) -> bytes:
    """Recupera los bytes desde Storage por version_id y verifica su checksum."""
    metadata = get_library_file_metadata_by_version_id(client, version_id)
    return _verify_and_download_from_metadata(
        client,
        metadata,
        expected_checksum=expected_checksum,
    )


def publish_library_version_service(
    client,
    version_id: UUID,
    actor_id: UUID,
    organization_id: UUID | None = None,
) -> dict:
    try:
        version = fetch_library_version(client, str(version_id))
    except Exception as exc:
        logger.exception(
            "No se pudo consultar la versión de biblioteca | version_id=%s",
            version_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo consultar la versión de biblioteca.",
        ) from exc

    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión de biblioteca no existe.",
        )

    try:
        resource = fetch_library_resource(client, version["resource_id"])
    except Exception as exc:
        logger.exception(
            "No se pudo consultar el recurso de biblioteca | version_id=%s",
            version_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo consultar el recurso de biblioteca.",
        ) from exc

    if resource is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión de biblioteca no existe.",
        )

    owner_organization_id = str(resource["owner_organization_id"])
    if (
        organization_id is not None
        and str(organization_id) != owner_organization_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión de biblioteca no existe.",
        )

    try:
        memberships = fetch_active_memberships(
            client, str(actor_id), owner_organization_id
        )
    except Exception as exc:
        logger.exception(
            "No se pudo comprobar la membresía de biblioteca | "
            "version_id=%s organization_id=%s",
            version_id,
            owner_organization_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo comprobar la membresía de biblioteca.",
        ) from exc

    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión de biblioteca no existe.",
        )

    if not any(
        str(membership.get("role", "")).strip().lower() == "org_admin"
        for membership in memberships
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para publicar esta versión.",
        )

    if version.get("status") != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden publicar versiones aprobadas.",
        )

    event_date = datetime.now(UTC)
    published_at = event_date.isoformat()
    try:
        updated_versions = publish_approved_library_version(
            client,
            str(version_id),
            str(actor_id),
            published_at,
        )
    except Exception as exc:
        logger.exception(
            "No se pudo publicar la versión de biblioteca | "
            "version_id=%s organization_id=%s",
            version_id,
            owner_organization_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo publicar la versión de biblioteca.",
        ) from exc

    if not updated_versions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La versión cambió antes de poder publicarse.",
        )

    event = {
        "actor": str(actor_id),
        "action": "publish",
        "resource_type": "library_resource_version",
        "resource_id": str(version_id),
        "event_date": published_at,
        "organization_id": owner_organization_id,
        "metadata": {"version": version["version"]},
    }

    try:
        insert_library_publication_event(client, event)
    except Exception as exc:
        logger.exception(
            "No se pudo registrar la auditoría de publicación | "
            "version_id=%s organization_id=%s",
            version_id,
            owner_organization_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La versión se publicó, pero no se pudo registrar su auditoría.",
        ) from exc

    return {
        "version_id": version_id,
        "actor": actor_id,
        "event_date": event_date,
        "published_by": actor_id,
        "published_at": event_date,
        "version": version["version"],
        "operation": "publish",
        "status": "published",
    }


def _serialize_version_updates(
    version_update: LibraryResourceVersionUpdate,
) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if "version" in version_update.model_fields_set:
        updates["version"] = version_update.version
    if (
        "author" in version_update.model_fields_set
        and version_update.author is not None
    ):
        updates["author"] = version_update.author.model_dump(mode="json")
    if "license" in version_update.model_fields_set:
        updates["license"] = (
            version_update.license.model_dump(mode="json")
            if version_update.license is not None
            else None
        )
    if (
        "source" in version_update.model_fields_set
        and version_update.source is not None
    ):
        updates["source"] = version_update.source.model_dump(mode="json")
    return updates


def update_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    version_id: UUID,
    version_update: LibraryResourceVersionUpdate,
) -> LibraryResourceVersionDetails:
    """Actualiza metadatos de una versión de biblioteca solo en estado draft."""
    editor_id = _parse_user_id(user_id)
    _validate_membership(
        client, editor_id, organization_id, RESOURCE_CREATE_ROLES
    )

    library_client = client.schema("library")
    version_rows = _fetch_rows(
        library_client.table("resource_versions")
        .select("*")
        .eq("id", str(version_id))
        .limit(1)
    )
    if not version_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del recurso.",
        )

    version_row = version_rows[0]
    resource_rows = _fetch_rows(
        library_client.table("resources")
        .select("id, owner_organization_id")
        .eq("id", str(version_row.get("resource_id")))
        .limit(1)
    )
    if not resource_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el recurso asociado a la versión.",
        )

    if str(resource_rows[0].get("owner_organization_id")) != str(
        organization_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo la organización propietaria puede editar esta versión.",
        )

    if version_row.get("status") != "draft":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden editar versiones en estado borrador.",
            headers={"X-Error-Code": "LIBRARY_VERSION_NOT_DRAFT"},
        )

    updates = _serialize_version_updates(version_update)
    try:
        updated_rows = _fetch_rows(
            library_client.table("resource_versions")
            .update(updates)
            .eq("id", str(version_id))
            .eq("status", "draft")
        )
    except APIError as exc:
        if str(getattr(exc, "code", "")) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La versión indicada ya existe para este recurso.",
            ) from exc
        raise

    if not updated_rows:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La versión dejó de estar en borrador mientras se editaba.",
            headers={"X-Error-Code": "LIBRARY_VERSION_NOT_DRAFT"},
        )

    try:
        return LibraryResourceVersionDetails.model_validate(updated_rows[0])
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc
