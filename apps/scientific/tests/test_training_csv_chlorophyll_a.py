import hashlib

from apps.scientific.app.domains.execution.domain_execution import parse_training_csv


def test_validate_training_csv_accepts_chlorophyll_a_header():
    csv_bytes = (
        b"acquisition_date,ndci,chlorophyll_a\r\n"
        b"2026-10-01T12:00:00+00:00,0.42,12.5\r\n"
    )
    checksum = hashlib.sha256(csv_bytes).hexdigest()

    rows = parse_training_csv(csv_bytes, checksum)

    assert len(rows) == 1
    assert rows[0]["chlorophyll_a"] == 12.5
    assert rows[0]["clorofila_a"] == 12.5
