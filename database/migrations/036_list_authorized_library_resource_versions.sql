CREATE OR REPLACE FUNCTION public.list_authorized_library_resource_versions(
    p_resource_id UUID,
    p_owner_organization_id UUID
)
RETURNS JSONB
LANGUAGE sql
SECURITY INVOKER
SET search_path = pg_catalog, public, library
AS $$
    SELECT CASE
        WHEN EXISTS (
            SELECT 1
            FROM library.resources AS resource
            WHERE resource.id = p_resource_id
              AND (
                  resource.owner_organization_id = p_owner_organization_id
                  OR (
                      resource.visibility = 'public'
                      AND EXISTS (
                          SELECT 1
                          FROM library.resource_versions AS published_version
                          WHERE published_version.resource_id = resource.id
                            AND published_version.status = 'published'
                      )
                  )
              )
        )
        THEN COALESCE(
            (
                SELECT jsonb_agg(
                    to_jsonb(version_row)
                    ORDER BY version_row.created_at DESC, version_row.id DESC
                )
                FROM library.resource_versions AS version_row
                JOIN library.resources AS resource
                  ON resource.id = version_row.resource_id
                WHERE resource.id = p_resource_id
                  AND (
                      resource.owner_organization_id = p_owner_organization_id
                      OR (
                          resource.visibility = 'public'
                          AND version_row.status = 'published'
                      )
                  )
            ),
            '[]'::jsonb
        )
        ELSE NULL
    END;
$$;

REVOKE ALL ON FUNCTION public.list_authorized_library_resource_versions(
    UUID, UUID
) FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.list_authorized_library_resource_versions(
            UUID, UUID
        ) TO service_role;
    END IF;
END;
$$;
