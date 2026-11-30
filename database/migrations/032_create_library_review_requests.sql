-- S3-35: registrar solicitudes de revisión para versiones de biblioteca.

CREATE SCHEMA IF NOT EXISTS library;

CREATE TABLE IF NOT EXISTS library.resource_review_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL
        REFERENCES library.resource_versions(id) ON DELETE CASCADE,
    author_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (
            status IN ('submitted', 'approved', 'changes_requested', 'withdrawn')
        ),
    notes TEXT
        CHECK (notes IS NULL OR length(BTRIM(notes)) BETWEEN 1 AND 1000),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS library_resource_review_requests_version_created_idx
    ON library.resource_review_requests (version_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS library_resource_review_requests_one_open_version_idx
    ON library.resource_review_requests (version_id)
    WHERE status = 'submitted';

ALTER TABLE library.resource_review_requests ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON library.resource_review_requests FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON library.resource_review_requests FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON library.resource_review_requests FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON library.resource_review_requests TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO service_role;
    END IF;

    ALTER DEFAULT PRIVILEGES IN SCHEMA library
        REVOKE ALL ON TABLES FROM PUBLIC;
END;
$$;
