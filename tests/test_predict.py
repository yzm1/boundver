"""Hypothetical routing uses captured declarations and leaves Git state intact."""

import json

import pytest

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


def test_prediction_keeps_overlapping_ownership_and_explicit_indirect_inputs():
    from boundver._predict import predict_paths

    config = {
        "components": {
            "parent": {
                "path": "services",
                "version_source": {"repo_file": "versions/shared.json", "field": "version"},
                "vendored_copies": ["vendor/mirror"],
            },
            "nested": {
                "path": "services/nested",
                "version_source": {"component": "parent"},
            },
            "unrelated": {"path": "other"},
        },
        "derivations": {
            "generate": {
                "inputs": ["schemas/*.json"],
                "outputs": ["services/*/generated.json"],
                "evidence": "receipts/generate.json",
            }
        },
    }
    report = predict_paths(
        config, "boundary.config.json",
        ["vendor/mirror/file", "schemas/new.json", "versions/shared.json", "services/nested/new"],
        transitive=False,
    )
    assert report["selection"]["possible_components"] == ["nested", "parent"]
    reasons = {(row["path"], row["component"], row["field"]) for row in report["reasons"]}
    assert ("vendor/mirror/file", "parent", "vendored_copies") in reasons
    assert ("schemas/new.json", "nested", "derivations.generate.inputs") in reasons
    assert ("versions/shared.json", "nested", "version_source") in reasons
    assert ("services/nested/new", "parent", "path") in reasons
    assert ("services/nested/new", "nested", "path") in reasons


def test_predict_does_not_suppress_gitignored_paths(tmp_path):
    from tests._repo_fixtures import commit_all

    _make_range(tmp_path)
    (tmp_path / ".gitignore").write_text("layer/proposed.txt\n", encoding="utf-8")
    commit_all(tmp_path, "declare ignored working-tree paths")
    result = _run_cli(tmp_path, "predict", "--format", "json", "layer/proposed.txt")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["selection"]["possible_components"] == ["layer"]


@pytest.mark.parametrize("intermediate", ["intermediate/*.json", "intermediate/"])
def test_predict_propagates_chained_outputs_to_inherited_version_sources(intermediate):
    from boundver._predict import predict_paths

    config = {
        "components": {
            "api": {
                "path": "services/api",
                "version_source": {"repo_file": "versions/api.json", "field": "version"},
            },
            "client": {"path": "clients/api", "version_source": {"component": "api"}},
            "docs": {"path": "docs"},
            "unrelated": {"path": "other"},
        },
        "derivations": {
            "model": {
                "inputs": ["schemas/source.json"],
                "outputs": [intermediate],
            },
            "version": {
                "inputs": ["intermediate/model.json"],
                "outputs": ["versions/api.json", "docs/generated.md"],
            },
            "cycle": {
                "inputs": ["docs/generated.md"],
                "outputs": ["intermediate/model.json"],
            },
        },
    }
    report = predict_paths(config, "boundary.config.json", ["schemas/source.json"], transitive=False)
    assert report["selection"]["possible_components"] == ["api", "client", "docs"]
    indirect = {
        (row["path"], row["component"], row["field"]) for row in report["reasons"]
    }
    assert ("schemas/source.json", "client", "derivations.version.inputs") in indirect
    assert ("schemas/source.json", "docs", "derivations.version.inputs") in indirect



def test_predict_matches_descendant_globs_for_proposed_directories():
    from boundver._predict import predict_paths

    config = {
        "components": {"api": {"path": "services/api"}},
        "derivations": {
            "model": {
                "inputs": ["schemas/*/incoming/**/source.json"],
                "outputs": ["services/api/generated.json"],
            },
        },
    }
    report = predict_paths(
        config, "boundary.config.json",
        ["schemas/new/incoming", "schemas/new/unrelated", "docs/new"],
        transitive=False,
    )
    assert report["selection"]["possible_components"] == ["api"]
    assert {row["path"] for row in report["reasons"]} == {"schemas/new/incoming"}
