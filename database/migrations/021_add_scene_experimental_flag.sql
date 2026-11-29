DO $$
BEGIN
    IF to_regclass('satellite.scenes') IS NOT NULL THEN
        ALTER TABLE satellite.scenes
            ADD COLUMN IF NOT EXISTS is_experimental BOOLEAN NOT NULL DEFAULT FALSE;
    END IF;

    IF to_regclass('public.scenes') IS NOT NULL THEN
        ALTER TABLE public.scenes
            ADD COLUMN IF NOT EXISTS is_experimental BOOLEAN NOT NULL DEFAULT FALSE;
    END IF;

    IF to_regclass('satellite.scenes') IS NULL
       AND to_regclass('public.scenes') IS NULL THEN
        RAISE EXCEPTION
            'No existe satellite.scenes ni public.scenes para agregar is_experimental.';
    END IF;
END;
$$;
