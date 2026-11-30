CREATE TABLE IF NOT EXISTS library.version_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resource_version_id UUID NOT NULL
        REFERENCES library.resource_versions(id) ON DELETE CASCADE,
    bucket TEXT NOT NULL CHECK (length(BTRIM(bucket)) > 0),
    storage_path TEXT NOT NULL CHECK (length(BTRIM(storage_path)) > 0),
    filename TEXT NOT NULL CHECK (length(BTRIM(filename)) > 0),
    content_type TEXT NOT NULL CHECK (length(BTRIM(content_type)) > 0),
    size_bytes BIGINT NOT NULL CHECK (size_bytes > 0),
    checksum CHAR(64) NOT NULL CHECK (checksum ~ '^[a-f0-9]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT library_version_files_bucket_storage_path_key
        UNIQUE (bucket, storage_path)
);

CREATE INDEX IF NOT EXISTS library_version_files_resource_version_id_idx
    ON library.version_files (resource_version_id);

ALTER TABLE library.version_files ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE library.version_files FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE library.version_files FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE library.version_files FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON TABLE library.version_files TO service_role;
    END IF;

    ALTER DEFAULT PRIVILEGES IN SCHEMA library
        REVOKE ALL ON TABLES FROM PUBLIC;
END;
$$;
