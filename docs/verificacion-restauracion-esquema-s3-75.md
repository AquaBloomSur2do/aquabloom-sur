# Restauracion de esquema en entorno aislado (S3-75 / AQU-411)

- **Proyecto:** AquaBloom Sur · Sprint 3 · Semana 4
- **Rama:** `feat/S3-75-restauracion-esquema-aislado` (`origin/main` en `3d5ce39`)
- **Estado:** Verificado en entorno aislado local con pruebas en verde.

## 1. Objetivo y criterio de aceptacion

El requerimiento **S3-75 (AQU-411)** busca comprobar que, ante un escenario
de recuperacion o respaldo, el esquema y los datos pueden restaurarse en
un entorno aislado preservando la coherencia relacional del sistema.

Para dar por validada la restauracion se cotejan tres elementos clave:

1. **Un registro de catalogo:** `Lago Panguipulli` en la entidad `lakes`.
2. **Un recurso:** `Informe Limnologico Lago Panguipulli` en
   `library_resources`, incluyendo su digest SHA-256.
3. **Sus referencias:** enlace de `library_resources.lake_id` hacia
   `lakes.id`, referencias cruzadas hacia catalogo de lago y estacion en
   `library_resource_references`, y revision integral de claves foraneas.

## 2. Contexto del entorno de ejecucion

- **Estado de Docker:** el daemon de Docker Desktop no estaba activo al
  momento de la ejecucion, por lo que no se levanto un contenedor
  PostgreSQL local en esa corrida.
- **Estrategia de aislamiento:** se utilizo SQLite con restriccion activa
  de claves foraneas (`PRAGMA foreign_keys = ON`), generacion de
  respaldo logico (`iterdump`) y re-restauracion en una base limpia.
- **Migraciones del repositorio:** se inspeccionan y evaluan las
  migraciones SQL en `database/migrations/` para aplicar las sentencias
  `CREATE TABLE` y referencias compatibles con el entorno aislado y
  asegurar las tablas base (`lakes`, `stations`, `library_resources` y
  `library_resource_references`).
- **Relacion con S3-81:** este reporte documenta la restauracion aislada y
  cotejo estructural de `S3-75`. Cuando exista un entorno remoto con
  credenciales y variables de recuperacion configuradas, se complementa
  con la corrida de integracion descrita en
  `docs/acta-recuperacion-s3-75-s3-81.md`.

## 3. Registros y referencias cotejados

### 3.1 Registro de catalogo (`lakes`)

- **Identificador (`id`):** `11111111-1111-4111-8111-111111111111`
- **Nombre (`name`):** `Lago Panguipulli`
- **Region (`region`):** `Los Rios`
- **Estado (`status`):** `active`

### 3.2 Recurso restaurado (`library_resources`)

- **Identificador (`id`):** `33333333-3333-4333-8333-333333333333`
- **Titulo (`title`):** `Informe Limnologico Lago Panguipulli`
- **Tipo y visibilidad:** `report` / `public`
- **Lago asociado (`lake_id`):** `11111111-1111-4111-8111-111111111111`
- **Estacion asociada (`station_id`):** `22222222-2222-4222-8222-222222222222`
- **Integridad de contenido:** digest SHA-256 calculado sobre el payload
  de prueba y cotejado tras la re-restauracion.

### 3.3 Cotejos de integridad y referencias

- **Catalogo (Lago Panguipulli):** verifica `id`, `name`, `region` y
  `status` exactos en `lakes`.
- **Recurso y digest SHA-256:** confirma que metadatos, enlaces y
  checksum no sufren alteraciones al restaurar.
- **Referencia a catalogo de lago:** valida que `library_resources.lake_id`
  apunta al registro restaurado de `Lago Panguipulli`.
- **Referencias cruzadas:** comprueba que las entradas de
  `library_resource_references` (`lake_catalog` y `monitoring_station`)
  resuelven correctamente contra `lakes` y `stations`.
- **Claves foraneas globales:** ejecuta `PRAGMA foreign_key_check` sobre
  la base re-restaurada exigiendo cero violaciones.

## 4. Verificacion y formatos disponibles

- **Linting:** `ruff check scripts/verify_isolated_schema_restore.py` y
  `apps/api/tests/test_isolated_schema_restore.py` sin observaciones.
- **Pruebas automatizadas:** `PYTHONPATH=. python -m pytest` sobre
  `apps/api/tests/test_isolated_schema_restore.py -v` en verde,
  cubriendo restauracion con respaldo/re-restauracion, deteccion de
  referencias rotas y ejecucion por CLI.
- **Modos de salida del script:** soporta `--format text`, `--format json`
  y `--format markdown`, ademas de `--sqlite-file` y `--dump-file` para
  inspeccionar o exportar el respaldo generado.

## 5. Consideraciones operativas

- No se incluyen credenciales, tokens ni secretos en este documento ni en
  los scripts de verificacion.
- Si en el futuro se habilita una instancia PostgreSQL/Supabase aislada
  para pruebas de recuperacion completas, se puede registrar el resultado
  en la Seccion 4 de `docs/acta-recuperacion-s3-75-s3-81.md`.

  