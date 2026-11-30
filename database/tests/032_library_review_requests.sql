BEGIN;

DO $$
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
            'INSERT INTO public.organizations (name, identifier) VALUES ($1, $2) RETURNING id'
            INTO test_org_id
            USING 'S3-35 org ' || test_suffix, 's3-35-' || test_suffix;
    ELSE
        INSERT INTO public.organizations (name)
        VALUES ('S3-35 org ' || test_suffix)
        RETURNING id INTO test_org_id;
    END IF;

    INSERT INTO library.resources (owner_organization_id, title, resource_type)
    VALUES (test_org_id, 'S3-35 resource ' || test_suffix, 'dataset')
    RETURNING id INTO test_resource_id;

    INSERT INTO library.resource_versions (
        resource_id, version, author, license, source
    )
    VALUES (
        test_resource_id,
        '1.0.0',
        '{"status":"known","name":"S3-35 author","orcid":null}'::JSONB,
        '{"spdx_id":"CC-BY-4.0","url":null}'::JSONB,
        '{"name":"S3-35 source","url":null}'::JSONB
    )
    RETURNING id INTO test_version_id;

    INSERT INTO library.resource_review_requests (version_id, author_id, notes)
    VALUES (test_version_id, test_author_id, 'Solicitud inicial para revisión técnica.')
    RETURNING id INTO test_request_id;

    IF NOT EXISTS (
        SELECT 1
        FROM library.resource_review_requests
        WHERE id = test_request_id
          AND version_id = test_version_id
          AND author_id = test_author_id
          AND status = 'submitted'
          AND created_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'No se persistieron los datos iniciales de la solicitud de revisión.';
    END IF;

    BEGIN
        INSERT INTO library.resource_review_requests (version_id, author_id, notes)
        VALUES (test_version_id, test_author_id, 'Segunda solicitud simultánea');
        RAISE EXCEPTION 'Se permitió crear dos solicitudes activas para la misma versión.';
    EXCEPTION
        WHEN unique_violation THEN
            NULL;
    END;

    UPDATE library.resource_review_requests
    SET status = 'changes_requested'
    WHERE id = test_request_id;

    INSERT INTO library.resource_review_requests (version_id, author_id, notes)
    VALUES (test_version_id, test_author_id, 'Reenvío tras correcciones.');

    BEGIN
        INSERT INTO library.resource_review_requests (version_id, author_id, status, notes)
        VALUES (test_version_id, test_author_id, 'withdrawn', '   ');
        RAISE EXCEPTION 'Se permitió notes compuesta solo por espacios.';
    EXCEPTION
        WHEN check_violation THEN
            NULL;
    END;

    BEGIN
        INSERT INTO library.resource_review_requests (version_id, author_id, status, notes)
        VALUES (test_version_id, test_author_id, 'withdrawn', repeat('a', 1001));
        RAISE EXCEPTION 'Se permitió notes excediendo 1000 caracteres.';
    EXCEPTION
        WHEN check_violation THEN
            NULL;
    END;

    BEGIN
        INSERT INTO library.resource_review_requests (version_id, author_id)
        VALUES (gen_random_uuid(), test_author_id);
        RAISE EXCEPTION 'Se permitió referenciar una versión de biblioteca inexistente.';
    EXCEPTION
        WHEN foreign_key_violation THEN
            NULL;
    END;
END;
$$;

ROLLBACK;
