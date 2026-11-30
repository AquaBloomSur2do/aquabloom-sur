# Migración reproducible de staging sobre base aislada (S3-49)

**Ticket:** `S3-49` — Preparar migración reproducible de staging  
**Criterio de aceptación:** Aplicar las migraciones del piloto sobre una base aislada y registrar la revisión y el orden de ejecución.

---

## 1. Resumen de la ejecución verificada

- **Revisión Git base:** `f601365`
- **Modo de ejecución:** `docker-ephemeral`
- **Motor y base aislada:** `docker://postgis/postgis:16-3.4-alpine/aquabloom_staging_isolated`
- **Bootstrap de compatibilidad:** `database/staging/bootstrap_isolated_supabase.sql` (extensiones `pgcrypto` y `postgis`, roles `anon`/`authenticated`/`service_role`, esquemas `auth` y `storage` con RLS en `storage.objects`)
- **Fecha de verificación (UTC):** `2026-11-29T18:18:55.841660+00:00`
- **Resultado:** `38` migraciones descubiertas y aplicadas (`38` aplicadas, `0` omitidas)
- **Tabla de auditoría en BD:** `public.staging_migration_history` (`execution_order`, `filename`, `sha256`, `git_revision`, `applied_at`)
- **Idempotencia y deriva SHA-256 verificadas:** `True`

---

## 2. Regla de ordenamiento y prefijos compartidos

El ejecutor `scripts/run_staging_migrations.py` ordena las migraciones de `database/migrations/` de forma determinista por tupla `(prefijo_numérico, nombre_archivo)`.

Para los **4 prefijos numéricos compartidos** heredados del repositorio, el desempate alfabético queda fijado y auditado así:

| Prefijo | Orden determinista aplicado |
| :---: | :--- |
| `013` | `013_create_dataset_versioning_schema.sql` → `013_create_prepared_inputs_table.sql` → `013_create_scenes_table.sql` |
| `014` | `014_create_prepared_inputs_table.sql` → `014_enforce_dataset_organization_isolation.sql` |
| `017` | `017_add_dataset_version_published_at.sql` → `017_dataset_version_lifecycle.sql` |
| `019` | `019_add_dataset_version_published_at.sql` → `019_create_scientific_jobs_table.sql` |

---

## 3. Inconsistencias detectadas y corregidas en la corrida aislada

Al aplicar la cadena completa sobre una instancia limpia aparecieron dos defectos latentes que impedían reproducir la base desde cero:

1. **`database/migrations/021_add_scene_experimental_flag.sql`:** fallaba con `relation "public.scenes" does not exist` porque `015_create_satellite_scenes_table.sql` mueve `public.scenes` hacia `satellite.scenes`. Se reemplazó por un bloque `DO $$` idempotente que agrega `is_experimental` sobre `satellite.scenes` (y mantiene compatibilidad con `public.scenes` si existiera).
2. **`database/migrations/020_dataset_version_lifecycle.sql`:** restringía `dataset.versions.status` a mayúsculas (`'DRAFT'`, `'IN_REVIEW'`, `'APPROVED'`, `'PUBLISHED'`, `'ARCHIVED'`) sin actualizar el `DEFAULT 'draft'` definido en `013`, haciendo fallar cualquier inserción sin `status` explícito (detectado por `database/tests/014_dataset_rls_isolation.sql`). Se alineó `ALTER COLUMN state SET DEFAULT 'DRAFT'` y `ALTER COLUMN status SET DEFAULT 'DRAFT'`.

---

## 4. Registro de orden de ejecución y hashes SHA-256

| Orden | Prefijo | Archivo | SHA-256 (12) | Estado | Duración (ms) |
| :---: | :---: | :--- | :---: | :---: | :---: |
| 01 | `000` | `000_create_roles_table.sql` | `b55737639b68` | `applied` | 289.5 |
| 02 | `001` | `001_create_profiles_table.sql` | `3413ce0a713b` | `applied` | 301.5 |
| 03 | `002` | `002_create_organizations_table.sql` | `3cb5f0a8357f` | `applied` | 305.8 |
| 04 | `003` | `003_create_memberships_table.sql` | `035a5529dd27` | `applied` | 323.9 |
| 05 | `004` | `004_create_lakes_table.sql` | `151372f10202` | `applied` | 327.8 |
| 06 | `005` | `005_create_stations_table.sql` | `ff3f780d6beb` | `applied` | 316.9 |
| 07 | `006` | `006_add_btree_gist_indexes.sql` | `fc6727e211d5` | `applied` | 314.0 |
| 08 | `007` | `007_add_organization_status.sql` | `662fa2e5e601` | `applied` | 302.3 |
| 09 | `008` | `008_create_audit_events_table.sql` | `b8e2828b2de3` | `applied` | 309.6 |
| 10 | `009` | `009_organization_member_support.sql` | `d3554be8ab9e` | `applied` | 310.7 |
| 11 | `010` | `010_add_email_to_profiles.sql` | `f2bf118c8e25` | `applied` | 295.4 |
| 12 | `011` | `011_create_imports_table.sql` | `a4a23107a187` | `applied` | 308.9 |
| 13 | `012` | `012_allow_profiles_read_rls.sql` | `98b9c93a0ff5` | `applied` | 297.2 |
| 14 | `013` | `013_create_dataset_versioning_schema.sql` | `32e941ea7f45` | `applied` | 357.6 |
| 15 | `013` | `013_create_prepared_inputs_table.sql` | `3278787e712a` | `applied` | 318.9 |
| 16 | `013` | `013_create_scenes_table.sql` | `141bd33cbdec` | `applied` | 323.4 |
| 17 | `014` | `014_create_prepared_inputs_table.sql` | `a8c971324eae` | `applied` | 293.7 |
| 18 | `014` | `014_enforce_dataset_organization_isolation.sql` | `d28d353bceb5` | `applied` | 347.5 |
| 19 | `015` | `015_create_satellite_scenes_table.sql` | `10b5ba61eb83` | `applied` | 304.9 |
| 20 | `016` | `016_create_sprectral_observations_table.sql` | `d4db185c763c` | `applied` | 305.9 |
| 21 | `017` | `017_add_dataset_version_published_at.sql` | `8fd36b19ebab` | `applied` | 308.6 |
| 22 | `017` | `017_dataset_version_lifecycle.sql` | `32d58ecd0242` | `applied` | 301.3 |
| 23 | `018` | `018_create_training_manifests.sql` | `e582fc28ae4c` | `applied` | 306.2 |
| 24 | `019` | `019_add_dataset_version_published_at.sql` | `3617d5e2468e` | `applied` | 291.1 |
| 25 | `019` | `019_create_scientific_jobs_table.sql` | `06c9ca99b437` | `applied` | 328.6 |
| 26 | `020` | `020_dataset_version_lifecycle.sql` | `15a2885bec03` | `applied` | 300.9 |
| 27 | `021` | `021_add_scene_experimental_flag.sql` | `3753966d8b6f` | `applied` | 307.5 |
| 28 | `022` | `022_scientific_jobs_idempotency.sql` | `36eb3dcc164c` | `applied` | 321.1 |
| 29 | `023` | `023_scientific_jobs_organization_scope.sql` | `1ebc89ac168a` | `applied` | 305.4 |
| 30 | `024` | `024_create_scientific_model_scopes.sql` | `0bb530fa33e1` | `applied` | 311.5 |
| 31 | `025` | `025_create_scientific_predictions.sql` | `d14dc78b4657` | `applied` | 305.7 |
| 32 | `026` | `026_add_organization_scope_to_scientific_predictions.sql` | `85851589bd83` | `applied` | 315.5 |
| 33 | `027` | `027_link_estimation_jobs.sql` | `0f7a8c923028` | `applied` | 297.3 |
| 34 | `028` | `028_create_private_model_artifacts_bucket.sql` | `07d93b030d79` | `applied` | 292.8 |
| 35 | `029` | `029_create_library_resources.sql` | `3a8df2999826` | `applied` | 343.9 |
| 36 | `030` | `030_add_dataset_version_id_to_public_scientific_jobs.sql` | `aa6efec7adc2` | `applied` | 309.8 |
| 37 | `031` | `031_create_library_resource_rpc.sql` | `edb1456d41e3` | `applied` | 301.9 |
| 38 | `035` | `035_create_library_review_requests.sql` | `accbcf3482de` | `applied` | 322.5 |

### Pruebas SQL ejecutadas sobre el esquema migrado

| Prueba SQL | Estado | Duración (ms) |
| :--- | :---: | :---: |
| `014_dataset_rls_isolation.sql` | `passed` | 208.1 |
| `028_model_artifacts_storage_policy.sql` | `passed` | 170.7 |
| `029_library_resources.sql` | `passed` | 168.2 |

---

## 5. Cómo reproducir la migración

1. **Inspeccionar el plan y los hashes sin tocar ninguna base de datos:**

   ```bash
   python scripts/run_staging_migrations.py --mode plan --format markdown
   ```

2. **Ejecutar las 38 migraciones sobre una base PostgreSQL/PostGIS aislada en Docker (se destruye automáticamente al finalizar):**

   ```bash
   python scripts/run_staging_migrations.py \
     --mode docker-ephemeral \
     --verify-idempotency \
     --run-sql-tests \
     --format markdown
   ```

3. **Aplicar contra una instancia PostgreSQL/Supabase de staging gestionada (omitir `--no-bootstrap` solo en PostgreSQL sin esquemas `auth`/`storage`):**

   ```bash
   python scripts/run_staging_migrations.py \
     --mode database-url \
     --database-url "\$STAGING_DATABASE_URL" \
     --no-bootstrap \
     --verify-idempotency \
     --format text
   ```

4. **Ejecutar las pruebas unitarias y de CLI sin requerir Docker:**

   ```bash
   PYTHONPATH=. python -m pytest apps/api/tests/test_staging_migrations.py -v
   ```



   
