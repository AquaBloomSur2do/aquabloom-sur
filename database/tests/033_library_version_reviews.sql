BEGIN;

DO $$
DECLARE
    test_org_id UUID;
    test_resource_id UUID;
    test_version_id UUID;
    test_missing_request_version_id UUID;
    test_author_id UUID := gen_random_uuid();
    test_reviewer_id UUID := gen_random_uuid();
    test_suffix TEXT := gen_random_uuid()::TEXT;
    created_review RECORD;
BEGIN
    IF to_regclass('public.profiles') IS NOT NULL THEN
        SELECT id INTO test_author_id FROM public.profiles LIMIT 1;
        SELECT id INTO test_reviewer_id
        FROM public.profiles
        WHERE id <> test_author_id
        LIMIT 1;

        IF test_author_id IS NULL OR test_reviewer_id IS NULL THEN
            RAISE NOTICE 'Se omite la prueba: se necesitan dos perfiles existentes.';
            RETURN;
        END IF;
    ELSIF to_regclass('auth.users') IS NOT NULL THEN
        SELECT id INTO test_author_id FROM auth.users LIMIT 1;
        SELECT id INTO test_reviewer_id
        FROM auth.users
        WHERE id <> test_author_id
        LIMIT 1;

        IF test_author_id IS NULL OR test_reviewer_id IS NULL THEN
            RAISE NOTICE 'Se omite la prueba: se necesitan dos usuarios existentes.';
            RETURN;
        END IF;
    END IF;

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
            USING 'S3-36 org ' || test_suffix, 's3-36-' || test_suffix;
    ELSE
        INSERT INTO public.organizations (name)
        VALUES ('S3-36 org ' || test_suffix)
        RETURNING id INTO test_org_id;
    END IF;

    INSERT INTO library.resources (
        owner_organization_id,
        title,
        resource_type
    )
    VALUES (test_org_id, 'S3-36 resource ' || test_suffix, 'dataset')
    RETURNING id INTO test_resource_id;

    INSERT INTO library.resource_versions (
        resource_id,
        version,
        status,
        author,
        license,
        source
    )
    VALUES (
        test_resource_id,
        '1.0.0',
        'submitted',
        '{"status":"known","name":"S3-36 author","orcid":null}'::JSONB,
        '{"spdx_id":"CC-BY-4.0","url":null}'::JSONB,
        '{"name":"S3-36 source","url":null}'::JSONB
    )
    RETURNING id INTO test_version_id;

    INSERT INTO library.resource_review_requests (version_id, author_id)
    VALUES (test_version_id, test_author_id);

    SELECT *
    INTO created_review
    FROM public.decide_library_version_review(
        test_version_id,
        test_reviewer_id,
        'approved',
        'Metadatos y procedencia verificados.'
    );

    IF created_review.version_id <> test_version_id
       OR created_review.reviewer_id <> test_reviewer_id
       OR created_review.decision <> 'approved'
       OR created_review.reason <> 'Metadatos y procedencia verificados.'
       OR created_review.previous_status <> 'submitted'
       OR created_review.resulting_status <> 'approved'
       OR created_review.reviewed_at IS NULL THEN
        RAISE EXCEPTION 'No se conservaron los datos de la decisión de revisión.';
    END IF;

    IF (SELECT status FROM library.resource_versions WHERE id = test_version_id)
       <> 'approved'
       OR (
           SELECT status
           FROM library.resource_review_requests
           WHERE version_id = test_version_id
       ) <> 'approved' THEN
        RAISE EXCEPTION 'La decisión no actualizó versión y solicitud conjuntamente.';
    END IF;

    UPDATE library.resource_versions
    SET status = 'submitted'
    WHERE id = test_version_id;

    INSERT INTO library.resource_review_requests (version_id, author_id)
    VALUES (test_version_id, test_author_id);

    SELECT *
    INTO created_review
    FROM public.decide_library_version_review(
        test_version_id,
        test_reviewer_id,
        'changes_requested',
        'Falta describir las unidades.'
    );

    IF created_review.decision <> 'changes_requested'
       OR created_review.resulting_status <> 'draft'
       OR (SELECT status FROM library.resource_versions WHERE id = test_version_id)
          <> 'draft'
       OR (
           SELECT status
           FROM library.resource_review_requests
           WHERE version_id = test_version_id
             AND status = 'changes_requested'
       ) IS NULL THEN
        RAISE EXCEPTION 'No se aplicó correctamente la solicitud de cambios.';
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
        test_resource_id,
        '1.0.1',
        'submitted',
        '{"status":"known","name":"S3-36 author","orcid":null}'::JSONB,
        '{"spdx_id":"CC-BY-4.0","url":null}'::JSONB,
        '{"name":"S3-36 source","url":null}'::JSONB
    )
    RETURNING id INTO test_missing_request_version_id;

    BEGIN
        PERFORM *
        FROM public.decide_library_version_review(
            test_missing_request_version_id,
            test_reviewer_id,
            'approved',
            'No existe solicitud activa.'
        );
        RAISE EXCEPTION 'Se permitió decidir sin solicitud activa.';
    EXCEPTION
        WHEN SQLSTATE 'P0001' THEN NULL;
    END;

    IF (SELECT status
        FROM library.resource_versions
        WHERE id = test_missing_request_version_id) <> 'submitted'
       OR EXISTS (
           SELECT 1
           FROM library.version_reviews
           WHERE version_id = test_missing_request_version_id
       ) THEN
        RAISE EXCEPTION 'Falló la atomicidad al no existir solicitud activa.';
    END IF;
END;
$$;

ROLLBACK;
