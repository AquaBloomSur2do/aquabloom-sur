CREATE TABLE IF NOT EXISTS library.review_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    resource_version_id UUID NOT NULL
        REFERENCES library.resource_versions(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL
        REFERENCES public.organizations(id) ON DELETE CASCADE,
    author_id UUID NOT NULL
        REFERENCES auth.users(id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted', 'approved', 'changes_requested')),
    decision TEXT
        CHECK (decision IN ('approved', 'changes_requested')),
    reason TEXT,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_by UUID REFERENCES auth.users(id) ON DELETE RESTRICT,
    decided_at TIMESTAMPTZ,
    CONSTRAINT library_review_requests_not_self_review_check
        CHECK (decided_by IS NULL OR decided_by <> author_id),
    CONSTRAINT library_review_requests_decision_state_check
        CHECK (
            (
                status = 'submitted'
                AND decision IS NULL
                AND reason IS NULL
                AND decided_by IS NULL
                AND decided_at IS NULL
            )
            OR (
                status IN ('approved', 'changes_requested')
                AND decision = status
                AND reason IS NOT NULL
                AND length(BTRIM(reason)) BETWEEN 1 AND 2000
                AND decided_by IS NOT NULL
                AND decided_at IS NOT NULL
            )
        )
);

CREATE UNIQUE INDEX IF NOT EXISTS library_review_requests_one_pending_per_version_idx
    ON library.review_requests (resource_version_id)
    WHERE status = 'submitted';

CREATE INDEX IF NOT EXISTS library_review_requests_organization_status_idx
    ON library.review_requests (organization_id, status, submitted_at DESC);

ALTER TABLE library.review_requests ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON library.review_requests FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON library.review_requests FROM anon;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON library.review_requests FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            REVOKE ALL ON TABLES FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON library.review_requests TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO service_role;
    END IF;
END;
$$;
