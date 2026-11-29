RESOURCE_CREATE_ROLES = {"author", "org_admin"}
REVIEW_ROLES = {"reviewer", "org_admin"}


class SelfReviewForbiddenError(ValueError):
    """Raised when a version author attempts to review their own request."""


def ensure_not_self_review(reviewer_id: str, author_id: str) -> None:
    if reviewer_id == author_id:
        raise SelfReviewForbiddenError(
            "No puedes revisar ni aprobar tu propia versión."
        )
