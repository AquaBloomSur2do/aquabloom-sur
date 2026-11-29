BEGIN;

DO $$
DECLARE
    test_reporter_id UUID := gen_random_uuid();
    test_resolver_id UUID := gen_random_uuid();
    lake_report_id UUID;
    station_report_id UUID;
    resolved_report_id UUID;
    test_resource_id UUID := gen_random_uuid();
    violation_constraint TEXT;
BEGIN
    INSERT INTO auth.users (
        id,
        aud,
        role,
        email,
        encrypted_password,
        email_confirmed_at,
        raw_app_meta_data,
        raw_user_meta_data,
        created_at,
        updated_at
    )
    VALUES
        (
            test_reporter_id,
            'authenticated',
            'authenticated',
            's3-71-reporter-' || test_reporter_id::TEXT || '@example.test',
            '',
            NOW(),
            '{}'::JSONB,
            '{}'::JSONB,
            NOW(),
            NOW()
        ),
        (
            test_resolver_id,
            'authenticated',
            'authenticated',
            's3-71-resolver-' || test_resolver_id::TEXT || '@example.test',
            '',
            NOW(),
            '{}'::JSONB,
            '{}'::JSONB,
            NOW(),
            NOW()
        );

    IF NOT EXISTS (
        SELECT 1
        FROM pg_class
        WHERE oid = 'public.resource_reports'::REGCLASS
          AND relrowsecurity
    ) THEN
        RAISE EXCEPTION 'RLS no está habilitado en public.resource_reports.';
    END IF;

    INSERT INTO public.resource_reports (
        resource_type,
        resource_id,
        reported_by,
        reason
    )
    VALUES ('lake', test_resource_id, test_reporter_id, 'Reporte válido de lago')
    RETURNING id INTO lake_report_id;

    INSERT INTO public.resource_reports (
        resource_type,
        resource_id,
        reported_by,
        reason
    )
    VALUES (
        'station',
        gen_random_uuid(),
        test_reporter_id,
        'Reporte válido de estación'
    )
    RETURNING id INTO station_report_id;

    IF NOT EXISTS (
        SELECT 1
        FROM public.resource_reports
        WHERE id = lake_report_id
          AND resource_type = 'lake'
          AND status = 'open'
    ) OR NOT EXISTS (
        SELECT 1
        FROM public.resource_reports
        WHERE id = station_report_id
          AND resource_type = 'station'
          AND status = 'open'
    ) THEN
        RAISE EXCEPTION 'No se guardaron los reportes válidos en estado open.';
    END IF;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason
        )
        VALUES ('river', gen_random_uuid(), test_reporter_id, 'Motivo válido');
        RAISE EXCEPTION 'Se permitió un resource_type inválido.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason
        )
        VALUES ('lake', gen_random_uuid(), test_reporter_id, '');
        RAISE EXCEPTION 'Se permitió un motivo vacío.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason
        )
        VALUES ('lake', gen_random_uuid(), test_reporter_id, '   ');
        RAISE EXCEPTION 'Se permitió un motivo compuesto por espacios.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason
        )
        VALUES ('lake', gen_random_uuid(), test_reporter_id, repeat('x', 2001));
        RAISE EXCEPTION 'Se permitió un motivo de más de 2000 caracteres.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason, details
        )
        VALUES (
            'lake',
            gen_random_uuid(),
            test_reporter_id,
            'Motivo válido',
            repeat('x', 5001)
        );
        RAISE EXCEPTION 'Se permitió details de más de 5000 caracteres.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason, resolution_reason
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido', 'Resolución'
        );
        RAISE EXCEPTION 'Se permitió resolution_reason en estado open.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason, resolved_by
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido', test_resolver_id
        );
        RAISE EXCEPTION 'Se permitió resolved_by en estado open.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason, resolved_at
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido', NOW()
        );
        RAISE EXCEPTION 'Se permitió resolved_at en estado open.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason,
            status, resolved_by, resolved_at
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido',
            'resolved', test_resolver_id, NOW()
        );
        RAISE EXCEPTION 'Se permitió resolution_reason nulo en estado resolved.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason,
            status, resolution_reason, resolved_by, resolved_at
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido',
            'resolved', '   ', test_resolver_id, NOW()
        );
        RAISE EXCEPTION 'Se permitió resolution_reason compuesto por espacios.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason,
            status, resolution_reason, resolved_by, resolved_at
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido',
            'resolved', repeat('x', 2001), test_resolver_id, NOW()
        );
        RAISE EXCEPTION 'Se permitió resolution_reason de más de 2000 caracteres.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason,
            status, resolution_reason, resolved_at
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido',
            'resolved', 'Resolución válida', NOW()
        );
        RAISE EXCEPTION 'Se permitió un reporte resolved sin resolved_by.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    BEGIN
        INSERT INTO public.resource_reports (
            resource_type, resource_id, reported_by, reason,
            status, resolution_reason, resolved_by
        )
        VALUES (
            'lake', gen_random_uuid(), test_reporter_id, 'Motivo válido',
            'resolved', 'Resolución válida', test_resolver_id
        );
        RAISE EXCEPTION 'Se permitió un reporte resolved sin resolved_at.';
    EXCEPTION
        WHEN check_violation THEN NULL;
    END;

    UPDATE public.resource_reports
    SET status = 'resolved',
        resolution_reason = 'Resolución válida',
        resolved_by = test_resolver_id,
        resolved_at = NOW(),
        updated_at = NOW()
    WHERE id = lake_report_id
      AND status = 'open'
    RETURNING id INTO resolved_report_id;

    IF resolved_report_id IS DISTINCT FROM lake_report_id
       OR NOT EXISTS (
            SELECT 1
            FROM public.resource_reports
            WHERE id = lake_report_id
              AND status = 'resolved'
              AND resolution_reason = 'Resolución válida'
              AND resolved_by = test_resolver_id
              AND resolved_at IS NOT NULL
       ) THEN
        RAISE EXCEPTION 'No se pudo actualizar válidamente el reporte a resolved.';
    END IF;

    BEGIN
        DELETE FROM auth.users WHERE id = test_reporter_id;
        RAISE EXCEPTION 'Se pudo borrar reported_by referenciado por un reporte.';
    EXCEPTION
        WHEN foreign_key_violation THEN
            GET STACKED DIAGNOSTICS violation_constraint = CONSTRAINT_NAME;
            IF violation_constraint <> 'resource_reports_reported_by_fkey' THEN
                RAISE;
            END IF;
    END;

    BEGIN
        DELETE FROM auth.users WHERE id = test_resolver_id;
        RAISE EXCEPTION 'Se pudo borrar resolved_by referenciado por un reporte.';
    EXCEPTION
        WHEN foreign_key_violation THEN
            GET STACKED DIAGNOSTICS violation_constraint = CONSTRAINT_NAME;
            IF violation_constraint <> 'resource_reports_resolved_by_fkey' THEN
                RAISE;
            END IF;
    END;
END;
$$;

ROLLBACK;
