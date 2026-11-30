"""Pruebas de publicación y compatibilidad del contrato candidato (S3-51)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from apps.api.app.main import app as gateway_app
from scripts.export_candidate_openapi import (
    CLIENT_OPERATION_EXAMPLES,
    COMPATIBILITY_TEST_PATHS,
    DEFAULT_OUTPUT_PATH,
    check_contract_compatibility,
    enrich_openapi_with_client_examples,
    validate_published_candidate_spec,
)
from scripts.export_candidate_openapi import (
    main as cli_main,
)


def test_published_candidate_openapi_exists_and_is_compatible_with_live_api():
    assert DEFAULT_OUTPUT_PATH.is_file(), (
        f"Debe existir el contrato candidato en {DEFAULT_OUTPUT_PATH}"
    )
    published = json.loads(DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8"))
    live = gateway_app.openapi()

    errors = validate_published_candidate_spec(published, live)
    assert errors == []

    metadata = published["info"]["x-candidate-contract"]
    assert metadata["ticket"] == "S3-51"
    assert metadata["commit"] != "unknown"
    for test_path in COMPATIBILITY_TEST_PATHS:
        assert Path(test_path).is_file()


def test_enrich_openapi_preserves_bidirectional_contract_compatibility():
    live = gateway_app.openapi()
    enriched = enrich_openapi_with_client_examples(live, commit="e9994e3")

    forward_ok, forward_detail = check_contract_compatibility(live, enriched)
    backward_ok, backward_detail = check_contract_compatibility(enriched, live)

    assert forward_ok is True, forward_detail
    assert backward_ok is True, backward_detail
    assert enriched["info"]["x-candidate-contract"]["commit"] == "e9994e3"
    assert (
        enriched["info"]["x-candidate-contract"]["documented_examples_count"]
        == len(CLIENT_OPERATION_EXAMPLES)
    )


def test_compatibility_validation_detects_removed_route_breaking_change():
    published = json.loads(DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8"))
    broken_live = copy.deepcopy(gateway_app.openapi())
    broken_live["paths"].pop("/api/v1/lakes", None)

    errors = validate_published_candidate_spec(published, broken_live)

    assert any("Ruptura de compatibilidad" in err for err in errors)


def test_cli_check_passes_for_published_candidate_contract(capsys):
    exit_code = cli_main(["--check", str(DEFAULT_OUTPUT_PATH)])

    assert exit_code == 0
    assert "OK:" in capsys.readouterr().out


def test_cli_export_writes_valid_candidate_file(tmp_path: Path, capsys):
    target = tmp_path / "candidate.json"

    exit_code = cli_main(
        [
            "--output",
            str(target),
            "--commit",
            "e9994e3",
        ]
    )

    assert exit_code == 0
    assert target.is_file()
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["info"]["x-candidate-contract"]["commit"] == "e9994e3"
    assert "/api/v1/library/resources" in exported["paths"]
    assert "Exportado:" in capsys.readouterr().out



