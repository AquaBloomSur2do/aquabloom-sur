import logging

from apps.scientific.app.core.config import settings
from supabase import Client, create_client

logger = logging.getLogger(__name__)


def get_supabase_client() -> Client | None:
    """Crea el cliente evaluando los atributos reales de Settings sin detener la API."""
    try:
        # Extracción dinámica previendo inconsistencias en Pydantic Settings
        url = getattr(settings, "SUPABASE_URL", getattr(settings, "supabase_url", None))
        key = getattr(
            settings, "SUPABASE_SERVICE_KEY", getattr(settings, "supabase_key", None)
        )

        if not url or not key:
            logger.warning(
                "Credenciales de Supabase ausentes o mal nombradas en el entorno."
            )
            return None

        clave_plana = (
            key.get_secret_value() if hasattr(key, "get_secret_value") else key
        )

        return create_client(supabase_url=url, supabase_key=clave_plana)
    except Exception as e:  # noqa: BLE001
        logger.error(
            "Fallo crítico al inicializar cliente Supabase | exception_type=%s",
            type(e).__name__,
        )
        return None


# Instancia segura
supabase = get_supabase_client()


def check_supabase_connection() -> dict:
    """Diagnóstico explícito sin exponer claves ni trazas sensibles."""
    if not supabase:
        return {
            "status": "error",
            "detail": "Cliente inactivo por falta de credenciales.",
        }

    try:
        supabase.table("scientific_jobs").select("id").limit(1).execute()
        return {"status": "ok", "connection": "successful"}
    except Exception:  # noqa: BLE001
        return {"status": "error", "detail": "Fallo de red o permisos insuficientes."}
