# Límites y Tiempos del API Gateway (`S3-52`)

**Ticket:** `S3-52` — Comprobar límites y tiempos del Gateway  
**Criterio de aceptación:** Una dependencia lenta responde dentro del límite configurado con un error controlado y correlacionable.

---

## 1. Variables de Configuración

Definidas en `apps/api/app/core/config.py` y validadas obligatoriamente al arrancar en `staging` y `production`:

| Variable | Por defecto | Regla de validación | Propósito |
| :--- | :---: | :--- | :--- |
| `GATEWAY_UPSTREAM_TIMEOUT_SECONDS` | `10.0` | `> 0` | Tiempo máximo total (segundos) que el Gateway espera respuesta de `satellite` o `scientific`. |
| `GATEWAY_CONNECT_TIMEOUT_SECONDS` | `3.0` | `> 0` y `<= GATEWAY_UPSTREAM_TIMEOUT_SECONDS` | Tiempo máximo (segundos) para establecer conexión TCP con la dependencia. |
| `GATEWAY_MAX_REQUEST_BODY_BYTES` | `10485760` (`10 MiB`) | `> 0` | Tamaño máximo de cuerpo reenviado por el Gateway antes de rechazar la solicitud. |

---

## 2. Respuestas Controladas y Correlacionables

Todas las respuestas de error del Gateway devuelven la cabecera `X-Correlation-ID` (propagada desde el cliente o generada como UUID) y registran un evento `WARNING` en `apps.api.app.gateway.service_gateway` con `correlation_id` y `elapsed_ms`.

| Escenario | HTTP | `error` | Cuerpo JSON |
| :--- | :---: | :--- | :--- |
| Dependencia lenta excede `GATEWAY_UPSTREAM_TIMEOUT_SECONDS` | `504` | `GatewayTimeout` | `{"error": "GatewayTimeout", "message": "La dependencia excedió el tiempo límite configurado.", "details": {"timeout_seconds": <float>, "correlation_id": "<id>"}}` |
| Cuerpo excede `GATEWAY_MAX_REQUEST_BODY_BYTES` | `413` | `PayloadTooLarge` | `{"error": "PayloadTooLarge", "message": "El cuerpo de la solicitud excede el límite configurado en el Gateway.", "details": {"max_body_bytes": <int>, "correlation_id": "<id>"}}` |
| Dependencia caída o inalcanzable (`ConnectError`, `ConnectTimeout`, `ReadError`) | `503` | `ServiceUnavailable` | `{"error": "ServiceUnavailable", "message": "La dependencia solicitada no está disponible.", "details": null}` |

---

## 3. Verificación Automatizada

```bash
PYTHONPATH=. python -m pytest \
  apps/api/tests/test_gateway_limits.py \
  apps/api/tests/test_gateway.py \
  apps/api/tests/test_gateway_routing.py -v
```

La suite `apps/api/tests/test_gateway_limits.py` ejecuta:
- Un servidor HTTP TCP real en `127.0.0.1` con retardo de `1.2s` frente a un límite configurado de `0.2s`, confirmando corte oportuno (`HTTP 504`), ausencia de filtración de URLs internas y trazabilidad completa por `X-Correlation-ID` en cabecera, payload y log.
- Respuesta exitosa (`HTTP 200`) cuando la dependencia real responde dentro del límite.
- Corte asíncrono (`asyncio.wait_for`) en `/api/v1/satellite/*` y `/api/v1/scientific/*` con y sin `X-Correlation-ID` entrante.
- Rechazo anticipado (`HTTP 413`) sin invocar la dependencia cuando el cuerpo excede `GATEWAY_MAX_REQUEST_BODY_BYTES`.
- Rechazo al arranque en `staging` ante límites inválidos (`<= 0` o `connect > upstream`).
