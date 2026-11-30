ALTER TABLE library.resource_versions
    ADD COLUMN IF NOT EXISTS published_by UUID,
    ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;

ALTER TABLE library.resource_versions
    ADD CONSTRAINT library_resource_versions_publication_metadata_check
    CHECK (
        (published_by IS NULL AND published_at IS NULL)
        OR (published_by IS NOT NULL AND published_at IS NOT NULL)
    );
