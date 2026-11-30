CREATE OR REPLACE FUNCTION public.list_authorized_library_resources(
    p_owner_organization_id UUID
)
RETURNS JSONB
LANGUAGE sql
SECURITY INVOKER
SET search_path = pg_catalog, public, library
AS $$
    SELECT COALESCE(
        jsonb_agg(
            jsonb_build_object(
                'id', resource.id,
                'owner_organization_id', resource.owner_organization_id,
                'title', resource.title,
                'resource_type', resource.resource_type,
                'lake_id', resource.lake_id,
                'visibility', resource.visibility,
                'created_at', resource.created_at,
                'version', to_jsonb(version_row)
            )
            ORDER BY resource.created_at DESC, resource.id
        ),
        '[]'::jsonb
    )
    FROM library.resources AS resource
    LEFT JOIN LATERAL (
        SELECT candidate_version.*
        FROM library.resource_versions AS candidate_version
        WHERE candidate_version.resource_id = resource.id
          AND (
              resource.owner_organization_id = p_owner_organization_id
              OR candidate_version.status = 'published'
          )
        ORDER BY candidate_version.created_at DESC, candidate_version.id DESC
        LIMIT 1
    ) AS version_row ON TRUE
    WHERE resource.owner_organization_id = p_owner_organization_id
       OR (
           resource.visibility = 'public'
           AND EXISTS (
               SELECT 1
               FROM library.resource_versions AS published_version
               WHERE published_version.resource_id = resource.id
                 AND published_version.status = 'published'
           )
       );
$$;

REVOKE ALL ON FUNCTION public.list_authorized_library_resources(UUID)
    FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.list_authorized_library_resources(UUID)
            TO service_role;
    END IF;
END;
$$;
