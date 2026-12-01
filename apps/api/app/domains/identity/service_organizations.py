from uuid import UUID

from apps.api.app.domains.identity import model_organizations


def list_user_organizations(user_id: UUID | str) -> list[dict]:
    return model_organizations.list_user_organizations(user_id)
