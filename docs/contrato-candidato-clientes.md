# Contrato Candidato Publicado para Clientes (`S3-51`)

**Ticket:** `S3-51` — Publicar el contrato candidato para clientes  
**Commit candidato:** `e9994e3`  
**Especificación OpenAPI adjunta:** [`contracts/openapi/gateway-candidate.json`](../contracts/openapi/gateway-candidate.json) (OpenAPI `3.1.0`, `47` rutas)  
**Reglas de compatibilidad:** [`docs/reglas-cambio-contrato-publico.md`](./reglas-cambio-contrato-publico.md)  
**Contrato específico de estimaciones y trabajos:** [`docs/contrato-candidato-estimaciones-trabajos.md`](./contrato-candidato-estimaciones-trabajos.md)

---

## 1. Enlaces a Pruebas y Herramientas de Compatibilidad

| Artefacto | Propósito |
| :--- | :--- |
| [`contracts/openapi/gateway-candidate.json`](../contracts/openapi/gateway-candidate.json) | Especificación OpenAPI `3.1.0` del commit candidato `e9994e3` con metadatos `x-candidate-contract` y ejemplos de clientes. |
| [`scripts/compare_openapi_contracts.py`](../scripts/compare_openapi_contracts.py) | Comparador local que detecta cambios de ruptura (*breaking changes*) entre revisiones OpenAPI (`S3-26`). |
| [`scripts/export_candidate_openapi.py`](../scripts/export_candidate_openapi.py) | Exportador y verificador reproducible del contrato candidato (`--output` / `--check`). |
| [`apps/api/tests/test_candidate_openapi_contract.py`](../apps/api/tests/test_candidate_openapi_contract.py) | Prueba automatizada de compatibilidad hacia atrás entre `gateway-candidate.json` y el esquema vivo de la API. |
| [`apps/api/tests/test_openapi_contract_diff.py`](../apps/api/tests/test_openapi_contract_diff.py) | Pruebas unitarias del comparador de contratos OpenAPI (rutas eliminadas, campos requeridos y cambios aditivos). |
| [`apps/api/tests/test_openapi_contracts.py`](../apps/api/tests/test_openapi_contracts.py) | Verificación de respuestas reales contra OpenAPI. |
| [`apps/api/tests/test_openapi_duplicate_routes.py`](../apps/api/tests/test_openapi_duplicate_routes.py) | Garantía de ausencia de rutas duplicadas en el Gateway. |

---

## 2. Cabeceras Estándar para Clientes Web y Móvil

- `Authorization: Bearer <SUPABASE_JWT>`: obligatoria en rutas protegidas.
- `X-Organization-ID: <UUID>`: obligatoria en operaciones multi-organización (biblioteca, ejecuciones y revisiones).
- `X-Correlation-ID: <ID>`: opcional en solicitud; siempre devuelta por el Gateway en la respuesta para trazabilidad.

---

## 3. Ejemplos de Consumo del Contrato Candidato

### 3.1 Versión y Salud del Candidato

```bash
curl -sS "\$API_BASE_URL/api/v1/version"
curl -sS "\$API_BASE_URL/api/v1/health"
```

```json
{
  "service": "AquaBloom Sur",
  "version": "v1",
  "commit": "e9994e3"
}
```

### 3.2 Consulta de Catálogo de Lagos

```bash
curl -sS "\$API_BASE_URL/api/v1/lakes?page=1&page_size=10"
```

```json
{
  "data": [
    {
      "id": "44444444-4444-4444-8444-444444444444",
      "name": "Lago Villarrica",
      "region": "La Araucanía",
      "status": "active"
    }
  ],
  "meta": {
    "total": 1,
    "page": 1,
    "page_size": 10
  }
}
```

### 3.3 Crear y Listar Recursos de Biblioteca

```bash
curl -sS -X POST "\$API_BASE_URL/api/v1/library/resources" \
  -H "Authorization: Bearer \$ACCESS_TOKEN" \
  -H "X-Organization-ID: \$ORG_ID" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Guía de monitoreo del Lago Villarrica",
    "resource_type": "document",
    "lake_id": "44444444-4444-4444-8444-444444444444",
    "visibility": "private",
    "version": "1.0.0",
    "author": {"status": "known", "name": "Equipo de monitoreo"},
    "license": {"spdx_id": "CC-BY-4.0", "url": "[https://creativecommons.org/licenses/by/4.0/](https://creativecommons.org/licenses/by/4.0/)"},
    "source": {"name": "Repositorio AquaBloom Sur", "url": null}
  }'
```

```bash
curl -sS "\$API_BASE_URL/api/v1/library/resources" \
  -H "Authorization: Bearer \$ACCESS_TOKEN" \
  -H "X-Organization-ID: \$ORG_ID"
```

### 3.4 Decisión de Revisión en Biblioteca

```bash
curl -sS -X POST "$API_BASE_URL/api/v1/library/review-requests/$REVIEW_ID/decision" \
  -H "Authorization: Bearer \$ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "decision": "approved",
    "reason": "Metadatos, atribución y licencia validados."
  }'
```

---

## 4. Cómo Reproducir y Validar Compatibilidad Localmente

1. **Verificar que el contrato publicado sigue siendo compatible hacia atrás con la API actual:**

   ```bash
   python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json
   ```

2. **Ejecutar la suite de compatibilidad OpenAPI:**

   ```bash
   PYTHONPATH=. python -m pytest \
     apps/api/tests/test_candidate_openapi_contract.py \
     apps/api/tests/test_openapi_contract_diff.py \
     apps/api/tests/test_openapi_contracts.py \
     apps/api/tests/test_openapi_duplicate_routes.py -v
   ```

3. **Regenerar el artefacto candidato ante una nueva revisión aprobada:**

   ```bash
   python scripts/export_candidate_openapi.py \
     --output contracts/openapi/gateway-candidate.json
   ```

