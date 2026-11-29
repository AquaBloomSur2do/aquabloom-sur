-- S3-35: Crear tabla library.resource_review_requests vinculada a
-- library.resource_versions(id) con control de solicitud activa única.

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
        CHECK (
            notes IS NULL
            OR length(BTRIM(notes)) BETWEEN 1 AND 1000
        ),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'library_resource_review_requests_author_id_fkey'
          AND conrelid = 'library.resource_review_requests'::REGCLASS
    ) THEN
        IF to_regclass('public.profiles') IS NOT NULL THEN
            ALTER TABLE library.resource_review_requests
                ADD CONSTRAINT library_resource_review_requests_author_id_fkey
                FOREIGN KEY (author_id)
                REFERENCES public.profiles(id)
                ON DELETE RESTRICT;
        ELSIF to_regclass('auth.users') IS NOT NULL THEN
            ALTER TABLE library.resource_review_requests
                ADD CONSTRAINT library_resource_review_requests_author_id_fkey
                FOREIGN KEY (author_id)
                REFERENCES auth.users(id)
                ON DELETE RESTRICT;
        END IF;
    END IF;
END;
$$;  CREATE INDEX IF NOT EXISTS idx_library_resource_review_requests_version_created ON library.resource_review_requests (version_id, created_at DESC);  CREATE UNIQUE INDEX IF NOT EXISTS uq_library_resource_review_requests_active_version ON library.resource_review_requests (version_id) WHERE status = 'submitted';  ALTER TABLE library.resource_review_requests ENABLE ROW LEVEL SECURITY;  REVOKE ALL ON SCHEMA library FROM PUBLIC; REVOKE ALL ON ALL TABLES IN SCHEMA library FROM PUBLIC; REVOKE ALL ON ALL SEQUENCES IN SCHEMA library FROM PUBLIC;  DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON SCHEMA library FROM anon;
        REVOKE ALL ON ALL TABLES IN SCHEMA library FROM anon;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA library FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON TABLES FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON SEQUENCES FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON SCHEMA library FROM authenticated;
        REVOKE ALL ON ALL TABLES IN SCHEMA library FROM authenticated;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA library FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON TABLES FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON SEQUENCES FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT USAGE ON SCHEMA library TO service_role;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA library TO service_role;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA library TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library GRANT USAGE, SELECT ON SEQUENCES TO service_role;
    END IF;

    ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON TABLES FROM PUBLIC;
    ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON SEQUENCES FROM PUBLIC;
END;
$$; EOF  cat << 'EOF' > database/tests/032_library_review_requests.sql BEGIN;  DO $$
DECLARE
    test_org_id UUID;
    test_resource_id UUID;
    test_version_id UUID;
    test_request_id UUID;
    test_author_id UUID := gen_random_uuid();
    test_suffix TEXT := gen_random_uuid()::TEXT;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_attribute
        WHERE attrelid = 'public.organizations'::REGCLASS
          AND attname = 'identifier'
          AND attnotnull
          AND NOT attisdropped
    ) THEN
        EXECUTE
            'INSERT INTO public.organizations (name, identifier) VALUES ($1, $2) RETURNING id' INTO test_org_id USING 'S3-35 org ' \vert{}\vert{} test_suffix, 's3-35-' \vert{}\vert{} test_suffix; ELSE INSERT INTO public.organizations (name) VALUES ('S3-35 org ' \vert{}\vert{} test_suffix) RETURNING id INTO test_org_id; END IF;      INSERT INTO library.resources (owner_organization_id, title, resource_type) VALUES (test_org_id, 'S3-35 resource ' \vert{}\vert{} test_suffix, 'dataset') RETURNING id INTO test_resource_id;      INSERT INTO library.resource_versions ( resource_id, version, author, license, source ) VALUES ( test_resource_id, '1.0.0', '{"status":"known","name":"S3-35 author","orcid":null}'::JSONB, '{"spdx_id":"CC-BY-4.0","url":null}'::JSONB, '{"name":"S3-35 source","url":null}'::JSONB ) RETURNING id INTO test_version_id;      INSERT INTO library.resource_review_requests (version_id, author_id, notes) VALUES (test_version_id, test_author_id, 'Solicitud inicial para revisión técnica.') RETURNING id INTO test_request_id;      IF NOT EXISTS ( SELECT 1 FROM library.resource_review_requests WHERE id = test_request_id AND version_id = test_version_id AND author_id = test_author_id AND status = 'submitted' ) THEN RAISE EXCEPTION 'No se persistió la solicitud de revisión en library.resource_review_requests.'; END IF;      BEGIN INSERT INTO library.resource_review_requests (version_id, author_id, notes) VALUES (test_version_id, test_author_id, 'Segunda solicitud simultánea'); RAISE EXCEPTION 'Se permitió crear dos solicitudes activas para la misma versión.'; EXCEPTION WHEN unique_violation THEN NULL; END;      UPDATE library.resource_review_requests SET status = 'changes_requested' WHERE id = test_request_id;      INSERT INTO library.resource_review_requests (version_id, author_id, notes) VALUES (test_version_id, test_author_id, 'Reenvío tras correcciones.');      BEGIN INSERT INTO library.resource_review_requests (version_id, author_id, status, notes) VALUES (test_version_id, test_author_id, 'withdrawn', '   '); RAISE EXCEPTION 'Se permitió notes compuesta solo por espacios.'; EXCEPTION WHEN check_violation THEN NULL; END;      BEGIN INSERT INTO library.resource_review_requests (version_id, author_id, status, notes) VALUES (test_version_id, test_author_id, 'withdrawn', repeat('a', 1001)); RAISE EXCEPTION 'Se permitió notes excediendo 1000 caracteres.'; EXCEPTION WHEN check_violation THEN NULL; END;      BEGIN INSERT INTO library.resource_review_requests (version_id, author_id) VALUES (gen_random_uuid(), test_author_id); RAISE EXCEPTION 'Se permitió referenciar una versión de biblioteca inexistente.'; EXCEPTION WHEN foreign_key_violation THEN NULL; END; END; $$;

ROLLBACK;
