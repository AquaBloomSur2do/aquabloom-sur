# Auditoría de Licencias y Atribuciones de la Demo (`S3-83`)

> **Tarea:** `[S3-83]` (`AQU-417`) — Revisar licencias y atribuciones de la demo  
> **Criterio de aceptación:** Cada recurso usado muestra licencia o permiso y fuente. Los datos sintéticos están identificados.

## 1. Matriz de Recursos, Licencias y Procedencia de la Demo

| Recurso | Tipo | Autor | Licencia SPDX / Permiso | Fuente | ¿Sintético? (sí/no) | Consistencia con UI y Contrato |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| **Lago Panguipulli y estaciones de monitoreo** | Catálogo geográfico (`lake` / `station`) | Equipo AquaBloom Sur / Catálogo Piloto | Uso interno piloto / Datos abiertos referenciales | Catálogo Core API (`GET /api/v1/lakes`) | No *(metadatos geográficos reales de referencia)* | Visible en `/lakes` y detalle del lago con fuente y coordenadas verificadas. |
| **Escena e insumo preparado Sentinel-2 (`B04`, `B05`, `water_mask`, `NDCI`)** | Insumo satelital (`AQU-154` / `S3-03` / `S3-19`) | Generador piloto AquaBloom Sur (`prepare_pilot_data.py`, `--seed 20250115`) | Permiso de prueba interno del piloto (datos sintéticos reproducibles) | Pipeline satelital (`apps/satellite/scripts/prepare_pilot_data.py`) | **Sí** (`is_synthetic: true`) | Identificado como sintético en manifiesto de evidencia (`S3-44`) y procedencia del informe piloto. |
| **Versión oficial de dataset de entrenamiento** | Dataset versionado (`dataset.versions`) | Equipo Científico AquaBloom Sur | Permiso de uso controlado por organización (`published`) | Manifiesto de entrenamiento (`GET /api/v1/datasets/versions/{id}/manifest`) | **Sí** (`origin: synthetic` / `pilot_fixture: true`) | Trazado por UUID, checksum SHA-256 y bandera explícita de origen sintético. |
| **Modelo baseline y resultado de estimación Clorofila-a** | Ejecución científica (`scientific_jobs` / `pilot_report`) | Módulo Científico AquaBloom Sur | Uso experimental piloto (`RN-10`: indicador de biomasa algal, no confirma toxicidad) | Gateway `GET /api/v1/executions/{job_id}` y `PilotReportPanel` | **Sí** *(ejecutado sobre insumo piloto sintético)* | La ficha web muestra unidad, estado, advertencia experimental y vínculos o `«No informado»` si faltan. |
| **Archivo de prueba de biblioteca (`sample_library.csv`)** | Recurso de Biblioteca (`library.resources` / `S3-10`) | Equipo de Limnología / AquaBloom Sur | `CC-BY-4.0` *(y caso explícito `Sin licencia declarada` / `null` en pruebas de borde)* | Biblioteca científica (`GET /api/v1/library/resources` y `/library`) | **Sí** *(fixture reproducible de prueba)* | Tarjeta y ficha `/library` muestran autor, enlace/identificador SPDX, visibilidad y etiqueta ajena al dataset oficial. |
| **Cartografía base del visor web** | Componente visual (`BaseMap.tsx`) | Colaboradores de OpenStreetMap / proveedor de tiles configurado | `ODbL-1.0` / Atribución abierta estándar de mapa base | Renderizado en visor de catálogo y detalle de lago (`apps/web`) | No | Atribución visible en el contenedor del mapa sin alterar datos científicos. |

## 2. Verificación de Reglas de Atribución y Datos Sintéticos

1. **Distinción entre autor desconocido y licencia ausente:** Conforme a `docs/library-attribution-format.md` (`S3-06`), cuando un recurso carece de licencia declarada (`license: null`), la interfaz muestra explícitamente `Sin licencia declarada` en lugar de asumir una licencia por defecto.
2. **Identificación inequívoca de datos sintéticos:** Todo insumo generado mediante `prepare_pilot_data.py` o fixtures de prueba conserva `is_synthetic: true` en el manifiesto y se presenta en el informe piloto y en la vista web con advertencia de carácter experimental.
3. **Separación Biblioteca vs. Dataset oficial:** Los recursos publicados en `/library` muestran visiblemente que pertenecen a la biblioteca y no al dataset oficial validado.
4. **Vínculos ausentes:** Cuando una ejecución o informe no posee `scene_id` o `model_version_id`, la web muestra `No informado` sin fabricar enlaces ni atribución ficticia.
