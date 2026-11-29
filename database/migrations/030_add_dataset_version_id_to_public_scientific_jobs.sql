ALTER TABLE public.scientific_jobs
    ADD COLUMN IF NOT EXISTS dataset_version_id UUID;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'scientific_jobs_dataset_version_id_fkey'
          AND conrelid = 'public.scientific_jobs'::regclass
    ) THEN
        ALTER TABLE public.scientific_jobs
            ADD CONSTRAINT scientific_jobs_dataset_version_id_fkey
            FOREIGN KEY (dataset_version_id)
            REFERENCES dataset.versions(id)
            ON DELETE SET NULL;
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_scientific_jobs_dataset_version_id
    ON public.scientific_jobs (dataset_version_id);

COMMENT ON COLUMN public.scientific_jobs.dataset_version_id IS
    'Vincula el trabajo científico con la versión del dataset usada como procedencia.';

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.scientific_jobs TO service_role;
