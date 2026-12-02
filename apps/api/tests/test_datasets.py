import pytest
from pydantic import ValidationError

from apps.api.app.domains.dataset.review_service_dataset import (
    ReviewError,
    validate_state_transition,
)
from apps.api.app.domains.dataset.schemas_dataset import (
    DatasetVersionStateUpdate,
    PilotFixtureMetadata,
    VersionState,
)


def test_schema_accepts_all_five_states():
    for state in ["DRAFT", "IN_REVIEW", "APPROVED", "PUBLISHED", "ARCHIVED"]:
        model = DatasetVersionStateUpdate(state=VersionState(state))
        assert model.state.value == state


def test_schema_rejects_invalid_state():
    with pytest.raises(ValidationError):
        DatasetVersionStateUpdate(state="INVALID_STATE")


def test_pilot_fixture_metadata_rejects_non_boolean_provenance():
    with pytest.raises(ValidationError):
        PilotFixtureMetadata(
            dataset_version="pilot-fixture-v1",
            dataset_is_synthetic=True,
            scene_identifier="SYNTHETIC_SENTINEL2_L2A_PILOT_20250115",
            scene_is_synthetic="true",
            random_seed=20250115,
            inputs=[{"name": "B04", "is_synthetic": True}],
        )


def test_valid_version_state_transitions():
    validate_state_transition(VersionState.DRAFT, VersionState.IN_REVIEW)
    validate_state_transition(VersionState.IN_REVIEW, VersionState.APPROVED)
    validate_state_transition(VersionState.APPROVED, VersionState.PUBLISHED)
    validate_state_transition(VersionState.DRAFT, VersionState.ARCHIVED)


def test_invalid_version_state_transitions_raise_400():
    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.DRAFT, VersionState.PUBLISHED)
    assert exc_info.value.status_code == 400

    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.PUBLISHED, VersionState.DRAFT)
    assert exc_info.value.status_code == 400

    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.ARCHIVED, VersionState.DRAFT)
    assert exc_info.value.status_code == 400
