ALTER TABLE library.resource_versions
    ADD COLUMN IF NOT EXISTS published_by UUID,
    ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;

ALTER TABLE library.resource_versions
    ADD CONSTRAINT library_resource_versions_publication_metadata_check
    CHECK (
        (published_by IS NULL AND published_at IS NULL)
        OR (published_by IS NOT NULL AND published_at IS NOT NULL)
    );

CREATE OR REPLACE FUNCTION public.publish_library_version(
    p_version_id UUID,
    p_owner_organization_id UUID,
    p_published_by UUID
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public, library
AS $$
DECLARE
    current_version library.resource_versions%ROWTYPE;
    published_version library.resource_versions%ROWTYPE;
BEGIN
    SELECT version_row.*
    INTO current_version
    FROM library.resource_versions AS version_row
    JOIN library.resources AS resource
      ON resource.id = version_row.resource_id
    WHERE version_row.id = p_version_id
      AND resource.owner_organization_id = p_owner_organization_id
    FOR UPDATE OF version_row;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Version not found in organization'
            USING ERRCODE = 'P0002';
    END IF;

    IF current_version.status <> 'approved' THEN
        RAISE EXCEPTION 'Only approved versions can be published'
            USING ERRCODE = 'P0001',
                  DETAIL = current_version.status;
    END IF;

    UPDATE library.resource_versions
    SET status = 'published',
        published_by = p_published_by,
        published_at = NOW()
    WHERE id = p_version_id
    RETURNING * INTO published_version;

    RETURN to_jsonb(published_version);
END;
$$;

REVOKE ALL ON FUNCTION public.publish_library_version(UUID, UUID, UUID)
    FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.publish_library_version(UUID, UUID, UUID)
            TO service_role;
    END IF;
END;
$$;
