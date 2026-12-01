-- Esquema estructural de PostgreSQL 17.12 equivalente al entorno desplegado (Kubero).
--
-- SOLO DDL: esquemas, tipos, funciones, tablas, PK, FK, CHECK, índices y triggers.
-- NO contiene datos: cero filas COPY/INSERT, cero usuarios, hashes, sesiones,
-- large objects ni secretos. Derivado del snapshot estructural del 2026-11-30
-- (pg_dump 17.12, sin owners ni privilegios).
--
-- Uso exclusivo para bases de PRUEBA desechables (local y CI):
--   psql -v ON_ERROR_STOP=1 -d <base_vacía> -f apps/api/tests/schema_pg_real.sql
--
-- NO ejecutar contra el servidor desplegado: allí el esquema ya existe y se
-- gestiona con su historial canónico (`public.schema_migrations`, 001-007).
-- Si el esquema desplegado cambia, regenerar este archivo con
-- `pg_dump --schema-only --no-owner --no-privileges` y revisar el diff.

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

CREATE SCHEMA dataset;

CREATE SCHEMA library;

CREATE SCHEMA satellite;

CREATE SCHEMA scientific;

CREATE TYPE scientific.job_status AS ENUM (
    'PENDING',
    'IN_PROGRESS',
    'COMPLETED',
    'FAILED',
    'CANCELLED'
);

CREATE TYPE scientific.job_type AS ENUM (
    'TRAINING',
    'ESTIMATION'
);

CREATE FUNCTION library.keep_published_file() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF EXISTS(SELECT 1 FROM library.versions WHERE id=OLD.version_id AND status='published') THEN
        RAISE EXCEPTION 'Published library files are immutable';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION library.keep_published_version() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF OLD.status='published' THEN
        RAISE EXCEPTION 'Published library versions are immutable';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.handle_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

CREATE FUNCTION public.prevent_audit_update() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.actor <> OLD.actor OR NEW.action <> OLD.action OR NEW.event_date <> OLD.event_date THEN
        RAISE EXCEPTION 'Operación denegada: no se permite modificar actor, acción ni fecha de un evento de auditoría';
    END IF;
    RETURN NEW;
END;
$$;

SET default_tablespace = '';

SET default_table_access_method = heap;

CREATE TABLE dataset.datasets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    description text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    organization_id uuid,
    CONSTRAINT datasets_name_check CHECK ((length(TRIM(BOTH FROM name)) > 0))
);

CREATE TABLE dataset.decisions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    membership_id uuid NOT NULL,
    decision text NOT NULL,
    reason text,
    decided_by uuid,
    decided_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT decisions_decision_check CHECK ((decision = ANY (ARRAY['accepted'::text, 'rejected'::text])))
);

CREATE TABLE dataset.memberships (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    version_id uuid NOT NULL,
    scene_provider text NOT NULL,
    scene_external_id text NOT NULL,
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT memberships_scene_external_id_check CHECK ((length(TRIM(BOTH FROM scene_external_id)) > 0)),
    CONSTRAINT memberships_scene_provider_check CHECK ((length(TRIM(BOTH FROM scene_provider)) > 0))
);

CREATE TABLE dataset.training_manifests (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    version_id uuid NOT NULL,
    storage_path text NOT NULL,
    checksum text NOT NULL,
    variables text[] DEFAULT '{temperatura,clorofila_a,turbidez,ph}'::text[] NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    manifest_version text DEFAULT '1.0.0'::text NOT NULL,
    sources text[] DEFAULT '{}'::text[] NOT NULL,
    is_experimental boolean DEFAULT false NOT NULL,
    is_synthetic boolean DEFAULT false NOT NULL,
    CONSTRAINT training_manifests_checksum_check CHECK ((checksum ~ '^[a-f0-9]{64}$'::text))
);

CREATE TABLE dataset.versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    dataset_id uuid NOT NULL,
    version_number integer NOT NULL,
    status text DEFAULT 'DRAFT'::text NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    published_at timestamp with time zone,
    state character varying(50) DEFAULT 'DRAFT'::character varying,
    CONSTRAINT dataset_versions_state_check CHECK (((state)::text = ANY ((ARRAY['DRAFT'::character varying, 'IN_REVIEW'::character varying, 'APPROVED'::character varying, 'PUBLISHED'::character varying, 'ARCHIVED'::character varying])::text[]))),
    CONSTRAINT dataset_versions_status_check CHECK ((status = ANY (ARRAY['DRAFT'::text, 'IN_REVIEW'::text, 'APPROVED'::text, 'PUBLISHED'::text, 'ARCHIVED'::text]))),
    CONSTRAINT versions_version_number_check CHECK ((version_number > 0))
);

CREATE TABLE library.audit (
    id uuid NOT NULL,
    organization_id uuid NOT NULL,
    resource_id uuid NOT NULL,
    version_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL,
    correlation_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE library.files (
    version_id uuid NOT NULL,
    filename text NOT NULL,
    content_type text NOT NULL,
    checksum text NOT NULL,
    size integer NOT NULL,
    content bytea NOT NULL,
    CONSTRAINT files_check CHECK ((size = octet_length(content))),
    CONSTRAINT files_checksum_check CHECK ((checksum ~ '^[a-f0-9]{64}$'::text)),
    CONSTRAINT files_content_check CHECK (((octet_length(content) >= 1) AND (octet_length(content) <= 1048576))),
    CONSTRAINT files_content_type_check CHECK ((content_type = 'text/plain; charset=utf-8'::text)),
    CONSTRAINT files_size_check CHECK (((size >= 1) AND (size <= 1048576)))
);

CREATE TABLE library.resource_reports (
    id uuid NOT NULL,
    version_id uuid NOT NULL,
    reported_by uuid NOT NULL,
    reason text NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    resolved_by uuid,
    resolution text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    CONSTRAINT resource_reports_reason_check CHECK (((length(reason) >= 1) AND (length(reason) <= 2000))),
    CONSTRAINT resource_reports_resolution_check CHECK ((length(resolution) <= 2000)),
    CONSTRAINT resource_reports_status_check CHECK ((status = ANY (ARRAY['open'::text, 'resolved'::text])))
);

CREATE TABLE library.resources (
    id uuid NOT NULL,
    organization_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    selected_version_id uuid,
    published_version_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE library.reviews (
    id uuid NOT NULL,
    version_id uuid NOT NULL,
    version_revision integer NOT NULL,
    requested_by uuid NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    decided_by uuid,
    decided_at timestamp with time zone,
    reason text,
    CONSTRAINT reviews_reason_check CHECK ((length(reason) <= 2000)),
    CONSTRAINT reviews_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'withdrawn'::text])))
);

CREATE TABLE library.versions (
    id uuid NOT NULL,
    resource_id uuid NOT NULL,
    number integer NOT NULL,
    revision integer DEFAULT 1 NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    title text NOT NULL,
    author text,
    resource_type text NOT NULL,
    license text NOT NULL,
    source_url text NOT NULL,
    lake_id uuid NOT NULL,
    visibility text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    published_by uuid,
    published_at timestamp with time zone,
    CONSTRAINT versions_author_check CHECK ((length(author) <= 200)),
    CONSTRAINT versions_description_check CHECK ((length(description) <= 8000)),
    CONSTRAINT versions_license_check CHECK (((length(license) >= 1) AND (length(license) <= 200))),
    CONSTRAINT versions_number_check CHECK ((number > 0)),
    CONSTRAINT versions_resource_type_check CHECK ((resource_type = ANY (ARRAY['article'::text, 'report'::text, 'protocol'::text, 'data_reference'::text]))),
    CONSTRAINT versions_revision_check CHECK ((revision > 0)),
    CONSTRAINT versions_source_url_check CHECK ((length(source_url) <= 2000)),
    CONSTRAINT versions_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'in_review'::text, 'approved'::text, 'rejected'::text, 'published'::text]))),
    CONSTRAINT versions_title_check CHECK (((length(title) >= 1) AND (length(title) <= 200))),
    CONSTRAINT versions_visibility_check CHECK ((visibility = ANY (ARRAY['private'::text, 'organization'::text, 'public'::text])))
);

CREATE TABLE public.audit_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    actor uuid NOT NULL,
    action character varying(255) NOT NULL,
    resource_type character varying(255) NOT NULL,
    resource_id uuid NOT NULL,
    event_date timestamp with time zone DEFAULT now() NOT NULL,
    organization_id uuid,
    metadata jsonb DEFAULT '{}'::jsonb
);

CREATE TABLE public.audit_logs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL,
    resource_type text NOT NULL,
    resource_id text NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.auth_sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    refresh_hash text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_activity_at timestamp with time zone DEFAULT now() NOT NULL,
    mfa_verified boolean DEFAULT false NOT NULL
);

CREATE TABLE public.imports (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    filename text NOT NULL,
    content_type text,
    checksum character(64) NOT NULL,
    file_size bigint NOT NULL,
    idempotency_key character varying(255),
    storage_path text NOT NULL,
    status character varying(50) DEFAULT 'pending'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT imports_file_size_check CHECK ((file_size > 0))
);

CREATE TABLE public.lakes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(255) NOT NULL,
    region character varying(255) NOT NULL,
    description text,
    geom jsonb NOT NULL,
    status character varying(50) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    organization_id uuid,
    is_active boolean GENERATED ALWAYS AS (((status)::text = 'active'::text)) STORED,
    CONSTRAINT lakes_geojson_polygon CHECK ((((geom ->> 'type'::text) = 'Polygon'::text) AND (jsonb_typeof((geom -> 'coordinates'::text)) = 'array'::text)))
);

CREATE TABLE public.login_attempts (
    key text NOT NULL,
    attempts integer NOT NULL,
    window_start timestamp with time zone NOT NULL
);

CREATE TABLE public.memberships (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    role character varying(50) NOT NULL,
    status character varying(50) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE TABLE public.mfa_recovery_codes (
    user_id uuid NOT NULL,
    code_hash text NOT NULL
);

CREATE TABLE public.model_artifacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    training_job_id uuid NOT NULL,
    filename text NOT NULL,
    content_type text NOT NULL,
    file_size bigint NOT NULL,
    checksum text NOT NULL,
    storage_path text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT model_artifacts_checksum_check CHECK ((checksum ~ '^[a-f0-9]{64}$'::text)),
    CONSTRAINT model_artifacts_file_size_check CHECK ((file_size > 0))
);

CREATE TABLE public.organizations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(255) NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    status character varying(50) DEFAULT 'active'::character varying NOT NULL,
    identifier character varying(100) NOT NULL
);

CREATE TABLE public.prepared_inputs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    original_import_id uuid NOT NULL,
    source_key character varying(255) NOT NULL,
    metadata jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT prepared_inputs_source_key_check CHECK ((length(btrim((source_key)::text)) > 0))
);

CREATE TABLE public.profiles (
    id uuid NOT NULL,
    name text NOT NULL,
    status character varying(50) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    email text
);

CREATE TABLE public.real_dataset_imports (
    id text NOT NULL,
    checksum text NOT NULL,
    manifest jsonb NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.roles (
    id uuid NOT NULL,
    name character varying(50) NOT NULL
);

CREATE TABLE public.samples (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    station_id uuid NOT NULL,
    collected_at timestamp with time zone DEFAULT now() NOT NULL,
    value double precision,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
);

CREATE TABLE public.schema_migrations (
    name text NOT NULL,
    checksum text NOT NULL,
    applied_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.stations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    lake_id uuid NOT NULL,
    code character varying(100) NOT NULL,
    name character varying(255) NOT NULL,
    point jsonb NOT NULL,
    description text,
    status character varying(50) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT stations_geojson_point CHECK ((((point ->> 'type'::text) = 'Point'::text) AND (jsonb_typeof((point -> 'coordinates'::text)) = 'array'::text)))
);

CREATE TABLE public.user_mfa (
    user_id uuid NOT NULL,
    encrypted_secret text NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    last_counter bigint DEFAULT '-1'::integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    email text NOT NULL,
    password_hash text NOT NULL,
    role text DEFAULT 'auditor'::text NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT users_email_check CHECK ((email = lower(email))),
    CONSTRAINT users_role_check CHECK ((role = ANY (ARRAY['administrador'::text, 'supervisor'::text, 'investigador'::text, 'auditor'::text]))),
    CONSTRAINT users_status_check CHECK ((status = ANY (ARRAY['active'::text, 'inactive'::text])))
);

CREATE TABLE satellite.acquisition_jobs (
    id uuid NOT NULL,
    lake_id uuid NOT NULL,
    requested_by uuid,
    idempotency_key uuid NOT NULL,
    peer_hash text NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    lease_token uuid,
    lease_until timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    error_code text,
    summary jsonb,
    CONSTRAINT acquisition_jobs_check CHECK (((end_date >= start_date) AND ((end_date - start_date) <= 30))),
    CONSTRAINT acquisition_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'succeeded'::text, 'failed'::text])))
);

CREATE TABLE satellite.acquisition_results (
    id uuid NOT NULL,
    job_id uuid NOT NULL,
    station_id uuid NOT NULL,
    lake_id uuid NOT NULL,
    scene_id text NOT NULL,
    processing_version text NOT NULL,
    acquired_at timestamp with time zone NOT NULL,
    raster_sha256 text NOT NULL,
    raster bytea,
    provenance jsonb NOT NULL,
    quality jsonb NOT NULL,
    prediction jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT acquisition_results_raster_check CHECK ((octet_length(raster) <= 1048576))
);

CREATE TABLE satellite.acquisition_worker (
    id integer NOT NULL,
    heartbeat_at timestamp with time zone NOT NULL,
    CONSTRAINT acquisition_worker_id_check CHECK ((id = 1))
);

CREATE TABLE satellite.scenes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    lake_id uuid NOT NULL,
    scene_identifier text NOT NULL,
    acquisition_date date NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb,
    file_references jsonb DEFAULT '[]'::jsonb,
    provider text DEFAULT 'Sentinel-2'::text,
    capture_date date GENERATED ALWAYS AS (acquisition_date) STORED
);

CREATE TABLE satellite.spectral_observations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    scene_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    bands jsonb NOT NULL,
    spectral_index character varying(50) NOT NULL,
    index_value double precision NOT NULL,
    unit character varying(50) NOT NULL,
    quality character varying(20) NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);

CREATE TABLE scientific.backprop_estimates (
    id uuid NOT NULL,
    model_id uuid NOT NULL,
    lake_id uuid NOT NULL,
    station_id uuid NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE scientific.backprop_models (
    id uuid NOT NULL,
    version text NOT NULL,
    artifact jsonb NOT NULL,
    checksum text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE scientific.jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    job_type text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    dataset_version_id uuid,
    model_version_id uuid,
    requested_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    result_metadata jsonb DEFAULT '{}'::jsonb,
    error_message text,
    organization_id uuid,
    config jsonb DEFAULT '{}'::jsonb NOT NULL,
    idempotency_key text,
    result jsonb,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT scientific_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'queued'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text]))),
    CONSTRAINT scientific_jobs_type_check CHECK ((job_type = ANY (ARRAY['training'::text, 'modeling'::text, 'estimation'::text])))
);

CREATE TABLE scientific.pilot_reports (
    id uuid NOT NULL,
    organization_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    visibility text NOT NULL,
    title text NOT NULL,
    method text NOT NULL,
    limitations text NOT NULL,
    estimate_id uuid NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pilot_reports_limitations_check CHECK (((length(limitations) >= 1) AND (length(limitations) <= 8000))),
    CONSTRAINT pilot_reports_method_check CHECK (((length(method) >= 1) AND (length(method) <= 8000))),
    CONSTRAINT pilot_reports_title_check CHECK (((length(title) >= 1) AND (length(title) <= 200))),
    CONSTRAINT pilot_reports_visibility_check CHECK ((visibility = ANY (ARRAY['private'::text, 'organization'::text])))
);

ALTER TABLE dataset.datasets
    ADD CONSTRAINT datasets_organization_required CHECK ((organization_id IS NOT NULL)) NOT VALID;

ALTER TABLE ONLY dataset.datasets
    ADD CONSTRAINT datasets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY dataset.decisions
    ADD CONSTRAINT decisions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY dataset.memberships
    ADD CONSTRAINT memberships_pkey PRIMARY KEY (id);

ALTER TABLE ONLY dataset.memberships
    ADD CONSTRAINT memberships_version_id_scene_provider_scene_external_id_key UNIQUE (version_id, scene_provider, scene_external_id);

ALTER TABLE ONLY dataset.training_manifests
    ADD CONSTRAINT training_manifests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY dataset.training_manifests
    ADD CONSTRAINT training_manifests_version_id_key UNIQUE (version_id);

ALTER TABLE ONLY dataset.versions
    ADD CONSTRAINT versions_dataset_id_version_number_key UNIQUE (dataset_id, version_number);

ALTER TABLE ONLY dataset.versions
    ADD CONSTRAINT versions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.audit
    ADD CONSTRAINT audit_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.files
    ADD CONSTRAINT files_pkey PRIMARY KEY (version_id);

ALTER TABLE ONLY library.resource_reports
    ADD CONSTRAINT resource_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.resources
    ADD CONSTRAINT resources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.reviews
    ADD CONSTRAINT reviews_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_resource_id_id_key UNIQUE (resource_id, id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_resource_id_number_key UNIQUE (resource_id, number);

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.auth_sessions
    ADD CONSTRAINT auth_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.auth_sessions
    ADD CONSTRAINT auth_sessions_refresh_hash_key UNIQUE (refresh_hash);

ALTER TABLE ONLY public.imports
    ADD CONSTRAINT imports_checksum_key UNIQUE (checksum);

ALTER TABLE ONLY public.imports
    ADD CONSTRAINT imports_idempotency_key_key UNIQUE (idempotency_key);

ALTER TABLE ONLY public.imports
    ADD CONSTRAINT imports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.imports
    ADD CONSTRAINT imports_storage_path_key UNIQUE (storage_path);

ALTER TABLE ONLY public.lakes
    ADD CONSTRAINT lakes_name_key UNIQUE (name);

ALTER TABLE ONLY public.lakes
    ADD CONSTRAINT lakes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.login_attempts
    ADD CONSTRAINT login_attempts_pkey PRIMARY KEY (key);

ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_user_id_organization_id_key UNIQUE (user_id, organization_id);

ALTER TABLE ONLY public.mfa_recovery_codes
    ADD CONSTRAINT mfa_recovery_codes_pkey PRIMARY KEY (user_id, code_hash);

ALTER TABLE ONLY public.model_artifacts
    ADD CONSTRAINT model_artifacts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.model_artifacts
    ADD CONSTRAINT model_artifacts_storage_path_key UNIQUE (storage_path);

ALTER TABLE ONLY public.model_artifacts
    ADD CONSTRAINT model_artifacts_training_job_id_key UNIQUE (training_job_id);

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.prepared_inputs
    ADD CONSTRAINT prepared_inputs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.prepared_inputs
    ADD CONSTRAINT prepared_inputs_source_key_key UNIQUE (source_key);

ALTER TABLE ONLY public.profiles
    ADD CONSTRAINT profiles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.real_dataset_imports
    ADD CONSTRAINT real_dataset_imports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_name_key UNIQUE (name);

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.schema_migrations
    ADD CONSTRAINT schema_migrations_pkey PRIMARY KEY (name);

ALTER TABLE ONLY public.stations
    ADD CONSTRAINT stations_lake_id_code_key UNIQUE (lake_id, code);

ALTER TABLE ONLY public.stations
    ADD CONSTRAINT stations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.user_mfa
    ADD CONSTRAINT user_mfa_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

ALTER TABLE ONLY satellite.acquisition_jobs
    ADD CONSTRAINT acquisition_jobs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY satellite.acquisition_jobs
    ADD CONSTRAINT acquisition_jobs_requested_by_idempotency_key_key UNIQUE (requested_by, idempotency_key);

ALTER TABLE ONLY satellite.acquisition_results
    ADD CONSTRAINT acquisition_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY satellite.acquisition_results
    ADD CONSTRAINT acquisition_results_station_id_scene_id_processing_version_key UNIQUE (station_id, scene_id, processing_version);

ALTER TABLE ONLY satellite.acquisition_worker
    ADD CONSTRAINT acquisition_worker_pkey PRIMARY KEY (id);

ALTER TABLE ONLY satellite.scenes
    ADD CONSTRAINT scenes_lake_identifier_unique UNIQUE (lake_id, scene_identifier);

ALTER TABLE ONLY satellite.scenes
    ADD CONSTRAINT scenes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY satellite.spectral_observations
    ADD CONSTRAINT spectral_observations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY scientific.backprop_estimates
    ADD CONSTRAINT backprop_estimates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY scientific.backprop_models
    ADD CONSTRAINT backprop_models_pkey PRIMARY KEY (id);

ALTER TABLE ONLY scientific.backprop_models
    ADD CONSTRAINT backprop_models_version_key UNIQUE (version);

ALTER TABLE ONLY scientific.jobs
    ADD CONSTRAINT jobs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY scientific.pilot_reports
    ADD CONSTRAINT pilot_reports_pkey PRIMARY KEY (id);

ALTER TABLE scientific.jobs
    ADD CONSTRAINT scientific_jobs_organization_id_required CHECK ((organization_id IS NOT NULL)) NOT VALID;

CREATE INDEX idx_dataset_datasets_organization ON dataset.datasets USING btree (organization_id);

CREATE INDEX idx_dataset_decisions_membership_decided ON dataset.decisions USING btree (membership_id, decided_at DESC);

CREATE INDEX idx_dataset_versions_dataset_created ON dataset.versions USING btree (dataset_id, created_at DESC);

CREATE INDEX library_audit_expiry ON library.audit USING btree (created_at);

CREATE UNIQUE INDEX library_one_pending_review ON library.reviews USING btree (version_id) WHERE (status = 'pending'::text);

CREATE INDEX library_resource_org ON library.resources USING btree (organization_id);

CREATE INDEX library_version_lake ON library.versions USING btree (lake_id, status, visibility);

CREATE INDEX auth_sessions_user_id_idx ON public.auth_sessions USING btree (user_id);

CREATE UNIQUE INDEX idx_organizations_identifier ON public.organizations USING btree (identifier);

CREATE INDEX idx_organizations_status ON public.organizations USING btree (status);

CREATE INDEX lakes_region_status_idx ON public.lakes USING btree (region, status);

CREATE INDEX memberships_user_id_status_idx ON public.memberships USING btree (user_id, status);

CREATE INDEX pilot_report_audit_expiry ON public.audit_logs USING btree (created_at) WHERE (resource_type = 'pilot_report'::text);

CREATE INDEX stations_lake_id_status_idx ON public.stations USING btree (lake_id, status);

CREATE UNIQUE INDEX acquisition_active_lake ON satellite.acquisition_jobs USING btree (lake_id) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));

CREATE INDEX acquisition_jobs_queue ON satellite.acquisition_jobs USING btree (status, created_at);

CREATE INDEX acquisition_jobs_rate ON satellite.acquisition_jobs USING btree (created_at, requested_by);

CREATE INDEX acquisition_raster_expiry ON satellite.acquisition_results USING btree (created_at) WHERE (raster IS NOT NULL);

CREATE INDEX acquisition_results_lake ON satellite.acquisition_results USING btree (lake_id, acquired_at DESC);

CREATE INDEX idx_scenes_lake_acquisition_date ON satellite.scenes USING btree (lake_id, acquisition_date DESC);

CREATE INDEX idx_spectral_observations_sample_id ON satellite.spectral_observations USING btree (sample_id);

CREATE INDEX idx_spectral_observations_scene_id ON satellite.spectral_observations USING btree (scene_id);

CREATE INDEX backprop_estimates_lake ON scientific.backprop_estimates USING btree (lake_id);

CREATE INDEX idx_scientific_jobs_dataset_version ON scientific.jobs USING btree (dataset_version_id);

CREATE UNIQUE INDEX idx_scientific_jobs_idempotency_key ON scientific.jobs USING btree (organization_id, idempotency_key) WHERE (idempotency_key IS NOT NULL);

CREATE INDEX idx_scientific_jobs_organization_id ON scientific.jobs USING btree (organization_id);

CREATE INDEX idx_scientific_jobs_requested_by ON scientific.jobs USING btree (requested_by);

CREATE INDEX idx_scientific_jobs_status ON scientific.jobs USING btree (status);

CREATE INDEX pilot_reports_owner ON scientific.pilot_reports USING btree (organization_id, owner_id);

CREATE TRIGGER keep_published_library_file BEFORE UPDATE ON library.files FOR EACH ROW EXECUTE FUNCTION library.keep_published_file();

CREATE TRIGGER keep_published_library_version BEFORE UPDATE ON library.versions FOR EACH ROW EXECUTE FUNCTION library.keep_published_version();

CREATE TRIGGER enforce_audit_events_immutability BEFORE UPDATE ON public.audit_events FOR EACH ROW EXECUTE FUNCTION public.prevent_audit_update();

CREATE TRIGGER set_lakes_updated_at BEFORE UPDATE ON public.lakes FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

CREATE TRIGGER set_memberships_updated_at BEFORE UPDATE ON public.memberships FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

CREATE TRIGGER set_organizations_updated_at BEFORE UPDATE ON public.organizations FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

CREATE TRIGGER set_profiles_updated_at BEFORE UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

CREATE TRIGGER set_stations_updated_at BEFORE UPDATE ON public.stations FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

CREATE TRIGGER set_scientific_jobs_updated_at BEFORE UPDATE ON scientific.jobs FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

ALTER TABLE ONLY dataset.datasets
    ADD CONSTRAINT datasets_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY dataset.datasets
    ADD CONSTRAINT datasets_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY dataset.decisions
    ADD CONSTRAINT decisions_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY dataset.decisions
    ADD CONSTRAINT decisions_membership_id_fkey FOREIGN KEY (membership_id) REFERENCES dataset.memberships(id) ON DELETE CASCADE;

ALTER TABLE ONLY dataset.memberships
    ADD CONSTRAINT memberships_version_id_fkey FOREIGN KEY (version_id) REFERENCES dataset.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY dataset.training_manifests
    ADD CONSTRAINT training_manifests_version_id_fkey FOREIGN KEY (version_id) REFERENCES dataset.versions(id) ON DELETE CASCADE;

ALTER TABLE ONLY dataset.versions
    ADD CONSTRAINT versions_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY dataset.versions
    ADD CONSTRAINT versions_dataset_id_fkey FOREIGN KEY (dataset_id) REFERENCES dataset.datasets(id) ON DELETE CASCADE;

ALTER TABLE ONLY library.audit
    ADD CONSTRAINT audit_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id);

ALTER TABLE ONLY library.audit
    ADD CONSTRAINT audit_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);

ALTER TABLE ONLY library.audit
    ADD CONSTRAINT audit_resource_id_fkey FOREIGN KEY (resource_id) REFERENCES library.resources(id);

ALTER TABLE ONLY library.audit
    ADD CONSTRAINT audit_version_id_fkey FOREIGN KEY (version_id) REFERENCES library.versions(id);

ALTER TABLE ONLY library.files
    ADD CONSTRAINT files_version_id_fkey FOREIGN KEY (version_id) REFERENCES library.versions(id);

ALTER TABLE ONLY library.resources
    ADD CONSTRAINT published_library_version FOREIGN KEY (id, published_version_id) REFERENCES library.versions(resource_id, id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY library.resource_reports
    ADD CONSTRAINT resource_reports_reported_by_fkey FOREIGN KEY (reported_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.resource_reports
    ADD CONSTRAINT resource_reports_resolved_by_fkey FOREIGN KEY (resolved_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.resource_reports
    ADD CONSTRAINT resource_reports_version_id_fkey FOREIGN KEY (version_id) REFERENCES library.versions(id);

ALTER TABLE ONLY library.resources
    ADD CONSTRAINT resources_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);

ALTER TABLE ONLY library.resources
    ADD CONSTRAINT resources_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY library.reviews
    ADD CONSTRAINT reviews_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.reviews
    ADD CONSTRAINT reviews_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.reviews
    ADD CONSTRAINT reviews_version_id_fkey FOREIGN KEY (version_id) REFERENCES library.versions(id);

ALTER TABLE ONLY library.resources
    ADD CONSTRAINT selected_library_version FOREIGN KEY (id, selected_version_id) REFERENCES library.versions(resource_id, id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_published_by_fkey FOREIGN KEY (published_by) REFERENCES public.users(id);

ALTER TABLE ONLY library.versions
    ADD CONSTRAINT versions_resource_id_fkey FOREIGN KEY (resource_id) REFERENCES library.resources(id);

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.auth_sessions
    ADD CONSTRAINT auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.lakes
    ADD CONSTRAINT lakes_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);

ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.memberships
    ADD CONSTRAINT memberships_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.mfa_recovery_codes
    ADD CONSTRAINT mfa_recovery_codes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.model_artifacts
    ADD CONSTRAINT model_artifacts_training_job_id_fkey FOREIGN KEY (training_job_id) REFERENCES scientific.jobs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.prepared_inputs
    ADD CONSTRAINT prepared_inputs_original_import_id_fkey FOREIGN KEY (original_import_id) REFERENCES public.imports(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.profiles
    ADD CONSTRAINT profiles_id_fkey FOREIGN KEY (id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.samples
    ADD CONSTRAINT samples_station_id_fkey FOREIGN KEY (station_id) REFERENCES public.stations(id);

ALTER TABLE ONLY public.stations
    ADD CONSTRAINT stations_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY public.user_mfa
    ADD CONSTRAINT user_mfa_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY satellite.acquisition_jobs
    ADD CONSTRAINT acquisition_jobs_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY satellite.acquisition_jobs
    ADD CONSTRAINT acquisition_jobs_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.users(id);

ALTER TABLE ONLY satellite.acquisition_results
    ADD CONSTRAINT acquisition_results_job_id_fkey FOREIGN KEY (job_id) REFERENCES satellite.acquisition_jobs(id);

ALTER TABLE ONLY satellite.acquisition_results
    ADD CONSTRAINT acquisition_results_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY satellite.acquisition_results
    ADD CONSTRAINT acquisition_results_station_id_fkey FOREIGN KEY (station_id) REFERENCES public.stations(id);

ALTER TABLE ONLY satellite.scenes
    ADD CONSTRAINT scenes_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY satellite.spectral_observations
    ADD CONSTRAINT spectral_observations_scene_id_fkey FOREIGN KEY (scene_id) REFERENCES satellite.scenes(id) ON DELETE CASCADE;

ALTER TABLE ONLY scientific.backprop_estimates
    ADD CONSTRAINT backprop_estimates_lake_id_fkey FOREIGN KEY (lake_id) REFERENCES public.lakes(id);

ALTER TABLE ONLY scientific.backprop_estimates
    ADD CONSTRAINT backprop_estimates_model_id_fkey FOREIGN KEY (model_id) REFERENCES scientific.backprop_models(id);

ALTER TABLE ONLY scientific.backprop_estimates
    ADD CONSTRAINT backprop_estimates_station_id_fkey FOREIGN KEY (station_id) REFERENCES public.stations(id);

ALTER TABLE ONLY scientific.jobs
    ADD CONSTRAINT jobs_dataset_version_id_fkey FOREIGN KEY (dataset_version_id) REFERENCES dataset.versions(id) ON DELETE SET NULL;

ALTER TABLE ONLY scientific.jobs
    ADD CONSTRAINT jobs_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE CASCADE;

ALTER TABLE ONLY scientific.jobs
    ADD CONSTRAINT jobs_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY scientific.pilot_reports
    ADD CONSTRAINT pilot_reports_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);

ALTER TABLE ONLY scientific.pilot_reports
    ADD CONSTRAINT pilot_reports_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);
