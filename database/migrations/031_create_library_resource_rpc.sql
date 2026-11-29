CREATE OR REPLACE FUNCTION public.create_library_resource_with_initial_version(
    p_owner_organization_id UUID,
    p_title TEXT,
    p_resource_type TEXT,
    p_lake_id UUID,
    p_visibility TEXT,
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
    created_resource library.resources%ROWTYPE;
    created_version library.resource_versions%ROWTYPE;
BEGIN
    INSERT INTO library.resources (
        owner_organization_id,
        title,
        resource_type,
        lake_id,
        visibility
    )
    VALUES (
        p_owner_organization_id,
        p_title,
        p_resource_type,
        p_lake_id,
        p_visibility
    )
    RETURNING * INTO created_resource;

    INSERT INTO library.resource_versions (
        resource_id,
        version,
        status,
        author,
        license,
        source
    )
    VALUES (
        created_resource.id,
        p_version,
        'draft',
        p_author,
        p_license,
        p_source
    )
    RETURNING * INTO created_version;

    RETURN jsonb_build_object(
        'resource', to_jsonb(created_resource),
        'version', to_jsonb(created_version)
    );
END;
$$;

REVOKE ALL ON FUNCTION public.create_library_resource_with_initial_version(
    UUID, TEXT, TEXT, UUID, TEXT, TEXT, JSONB, JSONB, JSONB
) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.create_library_resource_with_initial_version(
            UUID, TEXT, TEXT, UUID, TEXT, TEXT, JSONB, JSONB, JSONB
        ) TO service_role;
    END IF;
END;
$$;
