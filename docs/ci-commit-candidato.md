# Registro de CI del Commit Candidato (`S3-73`)

**Ticket:** `S3-73` — Ejecutar la CI del commit candidato  
**Criterio de aceptación:** Registrar resultados de pruebas críticas, análisis estático y comprobación de secretos sobre el commit de entrega.  
**Commit candidato evaluado:** `e9994e3` (`e9994e35fc48ffca2e4538beb5fbecfac9eb48a9`)  
**Fecha de ejecución (UTC):** `2026-11-29T22:44:04.162438+00:00`  
**Ejecutor reproducible:** [`scripts/run_candidate_ci.py`](../scripts/run_candidate_ci.py)  
**Pruebas del ejecutor y escáner:** [`apps/api/tests/test_candidate_ci.py`](../apps/api/tests/test_candidate_ci.py)

---

## 1. Resumen Ejecutivo

- **Workflows oficiales de CI (`.github/workflows/ci.yml` y `satellite-ci.yml`) + Web Vitest + Scripts:** **100 % en verde** (`Ruff · API`, `Ruff · Satellite`, `Ruff · Scripts`, `ESLint · Web`, `TypeScript + Vite Build · Web`, `Pytest · API` con `244 passed`, `Pytest · Satellite` con `41 passed`, `Vitest · Web` en verde).
- **Comprobación de secretos:** **En verde** (`366` archivos rastreados por Git escaneados, `0` secretos detectados, `0` archivos `.env` reales rastreados).
- **Cobertura extendida local (`apps/scientific/`):** `276 passed` y **4 observaciones abiertas** (`1` error de `ruff` y `3` fallos en `pytest`) documentadas en la Sección 3 como seguimiento previo al cierre final (`S3-76`).

---

## 2. Matriz Completa de Resultados (`e9994e3`)

| Categoría | Verificación | Comando | Estado | Duración | Resumen |
| :--- | :--- | :--- | :---: | ---: | :--- |
| `static_analysis` | Ruff · API | `ruff check apps/api/` | `passed` | 0.04s | All checks passed! |
| `static_analysis` | Ruff · Satellite | `ruff check apps/satellite/` | `passed` | 0.04s | All checks passed! |
| `static_analysis` | Ruff · Scientific | `ruff check apps/scientific/` | `failed` | 0.04s | Found 1 error (`DTZ001`). |
| `static_analysis` | Ruff · Scripts | `ruff check scripts/` | `passed` | 0.04s | All checks passed! |
| `static_analysis` | ESLint · Web | `(cd apps/web && pnpm run lint)` | `passed` | 9.07s | `eslint .` sin errores. |
| `static_analysis` | TypeScript + Vite Build · Web | `(cd apps/web && pnpm run build)` | `passed` | 7.28s | `✓ built in 719ms`. |
| `critical_tests` | Pytest · API | `python -m pytest apps/api/tests/ -q` | `passed` | 12.75s | `244 passed, 3 warnings in 11.28s` |
| `critical_tests` | Pytest · Satellite | `python -m pytest apps/satellite/tests/ -q` | `passed` | 4.94s | `41 passed, 1 warning in 3.52s` |
| `critical_tests` | Pytest · Scientific | `python -m pytest apps/scientific/tests/ -q` | `failed` | 17.74s | `3 failed, 276 passed, 1 warning in 16.43s` |
| `critical_tests` | Vitest · Web | `(cd apps/web && pnpm run test)` | `passed` | 9.65s | Suite Vitest en verde (`Duration 8.27s`). |
| `secret_scan` | Comprobación de secretos · Git tracked | `python scripts/run_candidate_ci.py --secrets-only` | `passed` | 0.52s | `366 archivos escaneados; 0 secretos detectados.` |

---

## 3. Hallazgos Registrados en `apps/scientific/` (Seguimiento para `S3-76`)

Los siguientes hallazgos se observaron en la ejecución extendida local sobre `e9994e3` (este servicio aún no tiene job propio en `.github/workflows/ci.yml`):

| Tipo | Ubicación | Detalle observado | Causa raíz / Acción recomendada |
| :--- | :--- | :--- | :--- |
| Análisis estático (`Ruff`) | `apps/scientific/tests/test_evaluation.py:82` | `DTZ001`: `datetime(2026, 1, 2, 18, 30)` sin `tzinfo`. | Agregar `tzinfo=UTC` (o marcar explícitamente si el caso prueba fechas *naive*). |
| Prueba (`Pytest`) | `apps/scientific/tests/test_library_fixture.py:25` | `AssertionError: assert 238 == 242` en tamaño de `sample_library.csv`. | El checkout en Windows convirtió saltos `LF` a `CRLF` (+4 bytes en 4 líneas). Fijar `*.csv text eol=lf` en `.gitattributes` para consistencia multiplataforma. |
| Prueba (`Pytest`) | `apps/scientific/tests/test_worker_inference.py:585` | Espera `"artefacto"` en `error_message`; recibe `"Error interno durante la ejecución del trabajo científico."`. | El worker aplica mensajes seguros (`S3-17`) y oculta `TypeError` interno; alinear la aserción del test al contrato seguro o mapear la excepción como error de dominio controlado. |
| Prueba (`Pytest`) | `apps/scientific/tests/test_worker_inference.py:637` | Espera `"checksum"` en `error_message`; recibe `"Error interno durante la ejecución del trabajo científico."`. | Misma causa: `ValueError` de checksum se enmascara como error interno; alinear contrato de mensaje seguro y test. |

---

## 4. Alcance de la Comprobación de Secretos

`scripts/run_candidate_ci.py` inspecciona todos los archivos de texto rastreados por `git ls-files` (`366` archivos en `e9994e3`) aplicando las siguientes reglas deterministas:

1. **Archivos `.env` reales rastreados** (`tracked_env_file`), excluyendo únicamente plantillas `.env.example`, `.env.template` y `.env.sample`.
2. **Bloques de claves privadas** PEM/OpenSSH (`private_key_block`).
3. **Claves de acceso AWS** (`AKIA...`) y **tokens personales de GitHub** (`ghp_`, `github_pat_`).
4. **Tokens secretos de Supabase** (`sbp_`, `sb_secret_`), **URIs PostgreSQL con credenciales hacia hosts externos**, **literales JWT completos** y **asignaciones hardcodeadas** de variables críticas (`SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_KEY`, `SUPABASE_JWT_SECRET`, `INTERNAL_SERVICE_TOKEN`, `AWS_SECRET_ACCESS_KEY`), excluyendo placeholders documentales (`<...>`, `tu_clave_de_servicio_aqui`, `example`, `test`).

Resultado sobre `e9994e3`: **`0` hallazgos**.

---

## 5. Comandos de Reproducción

```bash
# Pruebas unitarias del ejecutor y del escáner de secretos
PYTHONPATH=. python -m pytest apps/api/tests/test_candidate_ci.py -v

# Comprobación rápida de secretos (JSON)
python scripts/run_candidate_ci.py --secrets-only --format json

# Corrida completa de CI del commit candidato en formato Markdown
python scripts/run_candidate_ci.py --format markdown
```
