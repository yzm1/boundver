"""Hypothetical routing uses captured declarations and leaves Git state intact."""

import json

from tests.test_review import _make_range, _run_cli


def test_predict_routes_a_new_path_using_captured_declarations(tmp_path):
    _make_range(tmp_path)
    lock = tmp_path / "boundary.lock.json"
    index = tmp_path / ".git" / "index"
    before = lock.read_bytes(), index.read_bytes()
    config_path = tmp_path / "boundary.config.json"
    config_path.write_text("invalid uncommitted configuration", encoding="utf-8")
    result = _run_cli(
        tmp_path, "predict", "--format", "json", "--transitive", "layer/new-file.txt",
    )
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["evidence"]["class"] == "hypothetical"
    assert plan["selection"]["possible_components"] == ["layer"]
    assert "app" in plan["selection"]["impacted_components"]
    assert plan["selection"]["changed_components"] == []
    assert any(item["field"] == "path" for item in plan["reasons"])
    assert (lock.read_bytes(), index.read_bytes()) == before

    refused = _run_cli(tmp_path, "predict", "--format", "json", "../outside")
    assert refused.returncode == 2
    assert not refused.stdout


def test_v2_schema_distinguishes_prediction_from_reconciled_plan(tmp_path):
    import pytest
    from tests.test_review import ROOT

    jsonschema = pytest.importorskip("jsonschema")
    base, target = _make_range(tmp_path)
    schema = json.loads((ROOT / "spec" / "cli-output.plan-v2.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)

    proposed = tmp_path / "paths.txt"
    proposed.write_text("layer/api.json\nlayer/behavior.txt\n", encoding="utf-8")
    prediction = _run_cli(tmp_path, "predict", "--paths-file", str(proposed), "--format", "json")
    assert prediction.returncode == 0, prediction.stderr
    predicted = json.loads(prediction.stdout)
    validator.validate(predicted)
    interpretations = {(row["path"], row["field"]) for row in predicted["reasons"]}
    assert ("layer/api.json", "boundary.paths") in interpretations
    assert ("layer/behavior.txt", "behavior.paths") in interpretations
    predicted["evidence"]["class"] = "reconciled"
    assert not validator.is_valid(predicted)

    review = _run_cli(
        tmp_path, "review", f"{base}..{target}", "--format", "plan", "--plan-version", "2",
    )
    assert review.returncode == 0, review.stderr
    reconciled = json.loads(review.stdout)
    validator.validate(reconciled)
    assert reconciled["evidence"] == {"class": "reconciled"}
