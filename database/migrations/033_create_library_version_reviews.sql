-- S3-36: Historial de decisiones de revisión sobre library.resource_versions.

CREATE TABLE IF NOT EXISTS library.version_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL
        REFERENCES library.resource_versions(id) ON DELETE CASCADE,
    reviewer_id UUID NOT NULL,
    decision TEXT NOT NULL
        CHECK (decision IN ('approved', 'changes_requested')),
    reason TEXT NOT NULL
        CHECK (length(BTRIM(reason)) BETWEEN 1 AND 1000),
    previous_status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (previous_status IN ('submitted')),
    resulting_status TEXT NOT NULL
        CHECK (resulting_status IN ('approved', 'draft')),
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_library_version_reviews_transition_pair
        CHECK (
            (decision = 'approved' AND resulting_status = 'approved')
            OR (decision = 'changes_requested' AND resulting_status = 'draft')
        )
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'library_version_reviews_reviewer_id_fkey'
          AND conrelid = 'library.version_reviews'::REGCLASS
    ) THEN
        IF to_regclass('public.profiles') IS NOT NULL THEN
            ALTER TABLE library.version_reviews
                ADD CONSTRAINT library_version_reviews_reviewer_id_fkey
                FOREIGN KEY (reviewer_id)
                REFERENCES public.profiles(id)
                ON DELETE RESTRICT;
        ELSIF to_regclass('auth.users') IS NOT NULL THEN
            ALTER TABLE library.version_reviews
                ADD CONSTRAINT library_version_reviews_reviewer_id_fkey
                FOREIGN KEY (reviewer_id)
                REFERENCES auth.users(id)
                ON DELETE RESTRICT;
        END IF;
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_library_version_reviews_version_reviewed_at
    ON library.version_reviews (version_id, reviewed_at DESC);

CREATE INDEX IF NOT EXISTS idx_library_version_reviews_reviewer_id
    ON library.version_reviews (reviewer_id);

ALTER TABLE library.version_reviews ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.decide_library_version_review(
    p_version_id UUID,
    p_reviewer_id UUID,
    p_decision TEXT,
    p_reason TEXT
)
RETURNS TABLE (
    id UUID,
    version_id UUID,
    reviewer_id UUID,
    decision TEXT,
    reason TEXT,
    previous_status TEXT,
    resulting_status TEXT,
    reviewed_at TIMESTAMPTZ
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_resulting_status TEXT;
    v_reason TEXT := BTRIM(p_reason);
    v_request_author_id UUID;
BEGIN
    IF p_decision NOT IN ('approved', 'changes_requested')
       OR p_decision IS NULL
       OR v_reason IS NULL
       OR length(v_reason) NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'Invalid library version review decision'
            USING ERRCODE = '23514';
    END IF;

    v_resulting_status := CASE p_decision
        WHEN 'approved' THEN 'approved'
        ELSE 'draft'
    END;

    UPDATE library.resource_versions AS version
    SET status = v_resulting_status
    WHERE version.id = p_version_id
      AND version.status = 'submitted';

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Library version is not submitted'
            USING ERRCODE = 'P0001';
    END IF;

    UPDATE library.resource_review_requests AS review_request
    SET status = p_decision
    WHERE review_request.version_id = p_version_id
      AND review_request.status = 'submitted'
    RETURNING review_request.author_id INTO v_request_author_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Active library review request not found'
            USING ERRCODE = 'P0001';
    END IF;

    IF v_request_author_id = p_reviewer_id THEN
        RAISE EXCEPTION 'A reviewer cannot decide their own library version'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    INSERT INTO library.version_reviews AS review (
        version_id,
        reviewer_id,
        decision,
        reason,
        previous_status,
        resulting_status
    )
    VALUES (
        p_version_id,
        p_reviewer_id,
        p_decision,
        v_reason,
        'submitted',
        v_resulting_status
    )
    RETURNING
        review.id,
        review.version_id,
        review.reviewer_id,
        review.decision,
        review.reason,
        review.previous_status,
        review.resulting_status,
        review.reviewed_at;
END;
$$;

REVOKE ALL ON SCHEMA library FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA library FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA library FROM PUBLIC;
REVOKE ALL ON FUNCTION public.decide_library_version_review(UUID, UUID, TEXT, TEXT)
    FROM PUBLIC;

DO $$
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
        REVOKE ALL ON FUNCTION public.decide_library_version_review(
            UUID, UUID, TEXT, TEXT
        ) FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON TABLES FROM authenticated;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON SEQUENCES FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT USAGE ON SCHEMA library TO service_role;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA library TO service_role;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA library TO service_role;
        GRANT EXECUTE ON FUNCTION public.decide_library_version_review(
            UUID, UUID, TEXT, TEXT
        ) TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO service_role;
        ALTER DEFAULT PRIVILEGES IN SCHEMA library
            GRANT USAGE, SELECT ON SEQUENCES TO service_role;
    END IF;

    ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON TABLES FROM PUBLIC;
    ALTER DEFAULT PRIVILEGES IN SCHEMA library REVOKE ALL ON SEQUENCES FROM PUBLIC;
END;
$$;
