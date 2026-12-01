-- Migración 041: autenticación propia y tablas faltantes para PostgreSQL + PostGIS propio.
--
-- Se ejecuta DESPUÉS de `database/staging/bootstrap_isolated_supabase.sql` y de las
-- migraciones 000-040. Es idempotente: puede re-ejecutarse sin errores ni cambios.
--
-- Contenido:
--   1. Columnas de autenticación propia en `auth.users` (hash scrypt, nombre, estado).
--   2. `auth.refresh_sessions`: refresh tokens rotables guardados solo como hash SHA-256.
--   3. `public.samples`: muestras limnológicas consumidas por la API (no existía).
--   4. `public.handle_new_user()`: el perfil toma `auth.users.full_name` si viene informado.
--   5. Verificación de compatibilidad de `public.audit_events` y `satellite.scenes`.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. auth.users: columnas de autenticación propia ---------------------------------
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS full_name TEXT;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE auth.users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;

-- Un correo identifica a una sola cuenta, sin importar mayúsculas.
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_unique_idx
    ON auth.users (lower(email));

-- 2. auth.refresh_sessions ----------------------------------------------------------
CREATE TABLE IF NOT EXISTS auth.refresh_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS refresh_sessions_user_id_idx
    ON auth.refresh_sessions (user_id);

COMMENT ON COLUMN auth.refresh_sessions.token_hash IS
    'SHA-256 hexadecimal del refresh token; el token en claro nunca se persiste.';

-- 3. public.samples -----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.samples (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    station_id UUID REFERENCES public.stations(id) ON DELETE SET NULL,
    sampled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    variable TEXT NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    unit TEXT NOT NULL,
    organization_id UUID REFERENCES public.organizations(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS samples_station_sampled_at_idx
    ON public.samples (station_id, sampled_at DESC);
CREATE INDEX IF NOT EXISTS samples_organization_id_idx
    ON public.samples (organization_id);

-- 4. Perfil automático usando full_name propio -------------------------------------
-- Misma firma y comportamiento que 010_add_email_to_profiles.sql; solo antepone
-- la nueva columna `full_name` al metadata heredado de Supabase.
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS $$
BEGIN
  INSERT INTO public.profiles (id, name, email)
  VALUES (
    new.id,
    COALESCE(
      NULLIF(new.full_name, ''),
      NULLIF(new.raw_user_meta_data->>'full_name', ''),
      NULLIF(new.raw_user_meta_data->>'name', ''),
      NULLIF(split_part(COALESCE(new.email, ''), '@', 1), ''),
      'Usuario'
    ),
    new.email
  )
  ON CONFLICT (id) DO UPDATE SET email = EXCLUDED.email;
  RETURN new;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

-- 5. Compatibilidad: tablas que el código debe usar (no crea vistas ni alias) -------
DO $$
BEGIN
    IF to_regclass('public.audit_events') IS NULL THEN
        RAISE EXCEPTION 'Falta public.audit_events (migración 008); usar esa tabla, no audit_logs.';
    END IF;
    IF to_regclass('satellite.scenes') IS NULL THEN
        RAISE EXCEPTION 'Falta satellite.scenes (migración 015); usar esa tabla, no public.scenes.';
    END IF;
END;
$$;
