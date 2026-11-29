CREATE OR REPLACE FUNCTION public.create_library_resource_version(
    p_resource_id UUID,
    p_owner_organization_id UUID,
    p_version TEXT,
    p_author JSONB,
    p_license JSONB,
    p_source JSONB
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public, library
AS $$
DECLARE
    created_version library.resource_versions%ROWTYPE;
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM library.resources
        WHERE id = p_resource_id
          AND owner_organization_id = p_owner_organization_id
    ) THEN
        RAISE EXCEPTION 'Resource not found in organization'
            USING ERRCODE = 'P0002';
    END IF;

    INSERT INTO library.resource_versions (
        resource_id,
        version,
        status,
        author,
        license,
        source
    )
    VALUES (
        p_resource_id,
        p_version,
        'draft',
        p_author,
        p_license,
        p_source
    )
    RETURNING * INTO created_version;

    RETURN to_jsonb(created_version);
END;
$$;

CREATE OR REPLACE FUNCTION public.get_library_resource_version(
    p_resource_id UUID,
    p_version_id UUID,
    p_owner_organization_id UUID
)
RETURNS JSONB
LANGUAGE sql
SECURITY INVOKER
SET search_path = pg_catalog, public, library
AS $$
    SELECT to_jsonb(version_row)
    FROM library.resource_versions AS version_row
    JOIN library.resources AS resource
      ON resource.id = version_row.resource_id
    WHERE version_row.id = p_version_id
      AND version_row.resource_id = p_resource_id
      AND resource.owner_organization_id = p_owner_organization_id
    LIMIT 1;
$$;

REVOKE ALL ON FUNCTION public.create_library_resource_version(
    UUID, UUID, TEXT, JSONB, JSONB, JSONB
) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.get_library_resource_version(
    UUID, UUID, UUID
) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.create_library_resource_version(
            UUID, UUID, TEXT, JSONB, JSONB, JSONB
        ) TO service_role;
        GRANT EXECUTE ON FUNCTION public.get_library_resource_version(
            UUID, UUID, UUID
        ) TO service_role;
    END IF;
END;
$$;
