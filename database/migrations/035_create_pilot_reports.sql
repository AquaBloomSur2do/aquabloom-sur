-- Persistencia de informes piloto vinculados a ejecuciones científicas (S3-59)
CREATE TABLE IF NOT EXISTS public.pilot_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL
        REFERENCES public.organizations(id) ON DELETE CASCADE,
    job_id UUID NOT NULL
        REFERENCES public.scientific_jobs(id) ON DELETE CASCADE,
    dataset_version_id UUID,
    model_version_id UUID,
    title TEXT
        CHECK (
            title IS NULL
            OR (title = BTRIM(title) AND length(title) BETWEEN 1 AND 200)
        ),
    report JSONB NOT NULL
        CHECK (
            jsonb_typeof(report) = 'object'
            AND report ? 'job_type'
            AND report ? 'status'
            AND report ? 'generated_at'
            AND report ? 'method'
            AND report ? 'results'
            AND report ? 'limitations'
            AND report ? 'provenance'
            AND report->'results' ? 'unit'
            AND report->'provenance' ? 'dataset_version_id'
            AND report->'provenance' ? 'scene_id'
            AND report->'provenance' ? 'scene_identifier'
            AND report->'provenance' ? 'model_version_id'
            AND report->'provenance' ? 'execution_job_id'
            AND report->'provenance'->'manifest' ? 'manifest_checksum'
            AND report->'provenance'->'manifest' ? 'storage_path'
            AND report->'provenance'->'manifest' ? 'sources'
        ),
    created_by UUID
        REFERENCES auth.users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_pilot_reports_organization_job
        UNIQUE (organization_id, job_id)
);

CREATE INDEX IF NOT EXISTS idx_pilot_reports_organization_created
    ON public.pilot_reports (organization_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_pilot_reports_job_id
    ON public.pilot_reports (job_id);

CREATE INDEX IF NOT EXISTS idx_pilot_reports_dataset_version_id
    ON public.pilot_reports (dataset_version_id);

ALTER TABLE public.pilot_reports ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.pilot_reports FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE public.pilot_reports FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE public.pilot_reports FROM authenticated;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON TABLE public.pilot_reports TO service_role;
    END IF;
END $$;
