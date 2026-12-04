"""Focused tests for shipped installation and release interfaces."""

from __future__ import annotations

import ast
import base64
import email.parser
import importlib.metadata as importlib_metadata
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import venv
from argparse import Namespace
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

import yaml

from tests._project_metadata import CURRENT_TAG, CURRENT_VERSION


REPO_ROOT = Path(__file__).resolve().parents[1]


def _inline_toml_helpers(workflow_path: Path, job_name: str, step_name: str) -> dict:
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    step = next(
        item
        for item in workflow["jobs"][job_name]["steps"]
        if item.get("name") == step_name
    )
    source = step["run"].split("<<'PY'\n", 1)[1].split("\nPY", 1)[0]
    tree = ast.parse(source)
    selected = []
    assignments = {"MAX_TOML_INTEGER_DIGITS"}
    functions = {"toml_has_oversized_numeric_token", "strict_toml_loads"}
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import) and any(
                alias.name == "tomllib" for alias in node.names
            ):
                continue
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in assignments
            for target in node.targets
        ):
            selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in functions:
            selected.append(node)
    try:
        toml_parser = __import__("tomllib")
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        toml_parser = __import__("tomli")
    namespace: dict = {"tomllib": toml_parser}
    module = ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[]))
    exec(compile(module, "<workflow-toml-helpers>", "exec"), namespace)
    return namespace


def _recovered_archive_helpers() -> dict:
    path = REPO_ROOT / "scripts" / "release_workflow.py"
    name = "boundver_distribution_release_workflow_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.__dict__


def _load_testpypi_verifier():
    path = REPO_ROOT / "scripts" / "verify_testpypi_release.py"
    spec = importlib.util.spec_from_file_location("testpypi_verifier", path)
    if spec is None or spec.loader is None:  # pragma: no cover - import invariant
        raise AssertionError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_fake_distributions(dist: Path, version: str = CURRENT_VERSION) -> None:
    dist.mkdir()
    metadata = (
        "Metadata-Version: 2.4\n"
        "Name: boundver\n"
        f"Version: {version}\n\n"
    ).encode()
    wheel = dist / f"boundver-{version}-py3-none-any.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr(f"boundver-{version}.dist-info/METADATA", metadata)

    sdist = dist / f"boundver-{version}.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        member = tarfile.TarInfo(f"boundver-{version}/PKG-INFO")
        member.size = len(metadata)
        archive.addfile(member, io.BytesIO(metadata))


class _FakeHTTPHeaders:
    def __init__(self, content_lengths: list[str] | None):
        self._content_lengths = content_lengths

    def get_all(self, name: str):
        if name != "Content-Length":  # pragma: no cover - verifier invariant
            raise AssertionError(name)
        return self._content_lengths


class _FakeHTTPResponse:
    def __init__(
        self,
        payload: bytes | int,
        url: str,
        content_lengths: list[str] | None = None,
    ):
        self._stream = io.BytesIO(payload) if isinstance(payload, bytes) else None
        self._remaining = payload if isinstance(payload, int) else 0
        self._url = url
        self.headers = _FakeHTTPHeaders(content_lengths)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self._url

    def read(self, size=-1):
        if self._stream is not None:
            return self._stream.read(size)
        requested = self._remaining if size < 0 else min(size, self._remaining)
        self._remaining -= requested
        return b"x" * requested


def _release_changelog(version: str, notes: str = "- Shipped safely.\n") -> str:
    upgrade_contract = ""
    version_tuple = tuple(int(part) for part in version.split("."))
    if version_tuple >= (0, 16, 0):
        upgrade_contract = (
            "### Upgrade contract\n\n"
            "- Semantic config: `boundver-semantic-config/v3`\n"
            "- Lock schema: `boundary-lock/v4`\n"
            "- Fingerprint compatibility: `digest-changing`\n"
            "- Lock regeneration: `required`\n\n"
        )
    elif version_tuple >= (0, 14, 0):
        upgrade_contract = (
            "### Upgrade contract\n\n"
            "- Semantic config: `boundver-semantic-config/v2`\n"
            "- Lock schema: `boundary-lock/v3`\n"
            "- Fingerprint compatibility: `digest-neutral`\n"
            "- Lock regeneration: `not-required`\n\n"
        )
    return (
        "# Changelog\n\n"
        "## [Unreleased]\n\nNo changes yet.\n\n"
        f"## [{version}] - 2026-08-12\n\n{upgrade_contract}{notes}\n"
        "## [0.10.0] - 2026-08-11\n\n- Previous release.\n\n"
        f"[Unreleased]: https://github.com/yzm1/boundver/compare/v{version}...HEAD\n"
        f"[{version}]: https://github.com/yzm1/boundver/compare/v0.10.0...v{version}\n"
        "[0.10.0]: https://github.com/yzm1/boundver/releases/tag/v0.10.0\n"
    )


class StandaloneDistributionTests(unittest.TestCase):
    def test_zipapp_has_version_metadata_license_and_unique_staging(self):
        expected_version = CURRENT_VERSION
        with tempfile.TemporaryDirectory() as td:
            output_dir = Path(td)
            legacy_stage = output_dir / "_stage_boundver"
            legacy_stage.mkdir()
            sentinel = legacy_stage / "do-not-delete.txt"
            sentinel.write_text("owned by caller", encoding="utf-8")
            output = output_dir / "boundver.pyz"

            subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "build_standalone.py"),
                    "--output",
                    str(output),
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(sentinel.read_text(encoding="utf-8"), "owned by caller")
            self.assertFalse(any(output_dir.glob(".boundver-standalone-*")))
            with ZipFile(output) as archive:
                names = set(archive.namelist())
                metadata_name = next(
                    name for name in names if name.endswith(".dist-info/METADATA")
                )
                metadata = email.parser.BytesParser().parsebytes(
                    archive.read(metadata_name)
                )
                self.assertEqual(metadata["Name"], "boundver")
                self.assertEqual(metadata["Version"], expected_version)
                self.assertEqual(
                    archive.read("LICENSE"), (REPO_ROOT / "LICENSE").read_bytes()
                )
                self.assertTrue(
                    any(name.endswith(".dist-info/licenses/LICENSE") for name in names)
                )
                vendored_name = next(
                    name for name in names if name.endswith(".dist-info/VENDORED")
                )
                self.assertEqual(
                    archive.read(vendored_name), b"PyYAML==6.0.3\n"
                )
                self.assertIn("yaml/__init__.py", names)
                self.assertIn("yaml/loader.py", names)
                self.assertFalse(
                    any(
                        name.startswith("yaml/_yaml.")
                        and name.endswith((".pyd", ".so"))
                        for name in names
                    )
                )
                pyyaml = importlib_metadata.distribution("PyYAML")
                pyyaml_license = next(
                    member
                    for member in pyyaml.files or ()
                    if str(member)
                    .replace("\\", "/")
                    .casefold()
                    .endswith(".dist-info/licenses/license")
                )
                license_name = next(
                    name
                    for name in names
                    if name.endswith(".dist-info/licenses/PyYAML-LICENSE")
                )
                self.assertEqual(
                    archive.read(license_name),
                    Path(pyyaml.locate_file(pyyaml_license)).read_bytes(),
                )

            result = subprocess.run(
                [sys.executable, str(output), "--version"],
                cwd=output_dir,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertTrue(result.stdout.strip().endswith(f" {expected_version}"))

    def test_zipapp_supports_yaml_config_version_source_and_openapi(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            output = root / "boundver.pyz"
            subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "build_standalone.py"),
                    "--output",
                    str(output),
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )

            environment = root / "venv"
            venv.EnvBuilder(with_pip=False).create(environment)
            runtime = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            no_external_yaml = subprocess.run(
                [
                    str(runtime),
                    "-I",
                    "-c",
                    "import importlib.util; assert importlib.util.find_spec('yaml') is None",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(no_external_yaml.returncode, 0, no_external_yaml.stderr)

            repository = root / "repo"
            service = repository / "service"
            service.mkdir(parents=True)
            (repository / "boundary.config.yaml").write_text(
                "project: standalone-yaml\n"
                "components:\n"
                "  api:\n"
                "    path: service\n"
                "    version_source:\n"
                "      file: openapi.yaml\n"
                "      field: info.version\n"
                "    boundary:\n"
                "      provider: openapi-canonical\n"
                "      paths: [openapi.yaml]\n"
                "slices: {}\n",
                encoding="utf-8",
            )
            (service / "openapi.yaml").write_text(
                "openapi: 3.0.0\n"
                "info:\n"
                "  title: Standalone smoke\n"
                "  version: 1.2.3\n"
                "paths:\n"
                "  /health:\n"
                "    get:\n"
                "      responses:\n"
                "        '200':\n"
                "          description: OK\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
            subprocess.run(
                ["git", "config", "user.email", "smoke@example.com"],
                cwd=repository,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Standalone Smoke"],
                cwd=repository,
                check=True,
            )
            subprocess.run(["git", "add", "."], cwd=repository, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "fixture"], cwd=repository, check=True
            )

            command = [str(runtime), "-I", str(output)]
            subprocess.run(
                command + ["validate-config"], cwd=repository, check=True
            )
            subprocess.run(
                command + ["generate", "--source", "head"],
                cwd=repository,
                check=True,
            )
            lock = json.loads(
                (repository / "boundary.lock.json").read_text(encoding="utf-8")
            )
            self.assertEqual(lock["components"]["api"]["version"], "1.2.3")
            subprocess.run(
                ["git", "add", "boundary.lock.json"], cwd=repository, check=True
            )
            subprocess.run(
                ["git", "commit", "-qm", "lock"], cwd=repository, check=True
            )
            subprocess.run(
                command + ["verify", "--source", "head"],
                cwd=repository,
                check=True,
            )


class AutomationContractTests(unittest.TestCase):
    @unittest.skipUnless(
        hasattr(sys, "set_int_max_str_digits"),
        "runtime integer digit limit requires Python 3.11+",
    )
    def test_inline_project_toml_parsing_is_digit_limit_independent(self):
        locations = (
            (
                REPO_ROOT / ".github/workflows/publish.yml",
                "verify-release",
                "Validate main, tag, commit, and package version",
            ),
            (
                REPO_ROOT / ".github/workflows/create-release-tag.yml",
                "verify-candidate",
                "Validate inputs, version, and current main commit",
            ),
        )
        ignored_digits = "7" * 1000
        valid_document = (
            f"{ignored_digits} = 'numeric bare key'\n"
            f"note = '{ignored_digits}' # {ignored_digits}\n"
            "[project]\nname = 'boundver'\nversion = '0.11.0'\n"
        )
        oversized_value = valid_document + f"ignored = {ignored_digits}\n"
        original_limit = sys.get_int_max_str_digits()
        try:
            for workflow_path, job_name, step_name in locations:
                helpers = _inline_toml_helpers(workflow_path, job_name, step_name)
                strict_loads = helpers["strict_toml_loads"]
                for limit in (640, 4300, 0):
                    with self.subTest(
                        workflow=workflow_path.name,
                        limit=limit,
                    ):
                        sys.set_int_max_str_digits(limit)
                        parsed = strict_loads(valid_document)
                        self.assertEqual(parsed["project"]["version"], "0.11.0")
                        with self.assertRaisesRegex(
                            SystemExit,
                            "TOML numeric token exceeds the 640-digit safety limit",
                        ):
                            strict_loads(oversized_value)
        finally:
            sys.set_int_max_str_digits(original_limit)

    def test_release_runs_bind_deduplication_to_tag_sha_alias_and_resume_identity(self):
        create = (REPO_ROOT / ".github/workflows/create-release-tag.yml").read_text(
            encoding="utf-8"
        )
        publish = (REPO_ROOT / ".github/workflows/publish.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "run-name: release-tag:${{ inputs.release_tag }}@${{ inputs.release_sha }}:alias=${{ inputs.compatibility_alias }}",
            create,
        )
        self.assertIn(
            "run-name: publish:${{ inputs.release_tag }}@${{ inputs.release_sha }}:alias=${{ inputs.compatibility_alias }}:resume=${{ inputs.resume_run_id }}${{ inputs.container_run_id != '' && format(':container={0}', inputs.container_run_id) || '' }}",
            publish,
        )
        self.assertIn("EXPECTED_RUN_TITLE:", create)
        self.assertIn('run.get("display_title") == expected_title', create)
        self.assertIn('run.get("event") == "workflow_dispatch"', create)
        self.assertIn("PUBLICATION_RUN_STATE_PROGRAM: |", create)
        self.assertIn("MAX_PAGES = 100", create)
        self.assertIn("MAX_ITEMS = 10_000", create)
        self.assertIn("def iter_runs(endpoint):", create)
        self.assertIn(
            'actions/workflows/publish.yml/runs?per_page=100', create
        )
        self.assertNotIn("gh api --paginate --slurp", create)

    def test_packaged_config_schema_matches_the_root_contract(self):
        self.assertEqual(
            (REPO_ROOT / "boundary.config.schema.json").read_bytes(),
            (REPO_ROOT / "src" / "boundver" / "boundary.config.schema.json").read_bytes(),
        )

    def test_manifest_explicitly_prunes_repository_only_content(self):
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for directory in ("tests", "scripts", ".github"):
            self.assertIn(f"prune {directory}", manifest)
        for path in (
            ".pre-commit-hooks.yaml",
            "Dockerfile",
            "action.yml",
            "boundary.config.json",
            "boundary.lock.json",
        ):
            self.assertIn(f"exclude {path}", manifest)

    def test_manifest_includes_field_report_public_schemas(self):
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        self.assertIn("recursive-include spec *.json", manifest)
        for schema_name in (
            "verify-baseline.schema.json",
            "cli-output.migrate-lock.schema.json",
            "cli-output.coverage.schema.json",
            "cli-output.deployment.schema.json",
            "cli-output.verification-scope.schema.json",
            "cli-output.slice-explanation.schema.json",
            "cli-output.lock-changes.schema.json",
            "derivation.schema.json",
        ):
            with self.subTest(schema=schema_name):
                schema_path = REPO_ROOT / "spec" / schema_name
                self.assertTrue(schema_path.is_file())
                schema = json.loads(schema_path.read_text(encoding="utf-8"))
                schema_ref = CURRENT_TAG
                self.assertEqual(
                    schema["$id"],
                    "https://raw.githubusercontent.com/yzm1/boundver/"
                    f"{schema_ref}/spec/{schema_name}",
                )

    def test_packaging_smoke_removes_stale_build_outputs(self):
        script = (REPO_ROOT / "scripts/packaging_smoke.sh").read_text(
            encoding="utf-8"
        )
        guard = script.index(
            'if [[ "$invocation_root" != "$repository_root" ]]'
        )
        install = script.index(
            "python -I scripts/install_locked_tools.py release"
        )
        delete = script.index(
            "python -I scripts/build_release_artifacts.py --clean"
        )
        self.assertLess(guard, install)
        self.assertLess(install, delete)
        self.assertNotIn("rm -rf -- dist build", script)
        self.assertIn('if [[ -L "$script_source" || ! -f "$script_source" ]]', script)

    def test_release_workflow_orders_marketplace_before_production_and_uses_explicit_alias(self):
        import yaml

        publish_path = REPO_ROOT / ".github/workflows/publish.yml"
        workflow = publish_path.read_text(encoding="utf-8")
        jobs = yaml.safe_load(workflow)["jobs"]
        self.assertIn("prepare-release-draft", jobs["verify-marketplace"]["needs"])
        self.assertEqual(
            jobs["pypi-preflight"]["needs"],
            ["verify-release", "verify-marketplace"],
        )
        self.assertIn("pypi-preflight", jobs["publish-pypi"]["needs"])
        self.assertIn("verify-marketplace", jobs["publish-pypi"]["needs"])
        self.assertIn("publish-pypi", jobs["verify-pypi"]["needs"])
        self.assertEqual(
            jobs["publish-container"]["needs"], ["verify-release", "verify-pypi"]
        )
        self.assertEqual(
            jobs["publish-container"]["uses"],
            "./.github/workflows/publish-container.yml",
        )
        self.assertEqual(jobs["publish-container"]["permissions"]["actions"], "read")
        self.assertEqual(
            jobs["publish-container"]["with"]["reuse_retained_artifact"],
            "${{ needs.verify-release.outputs.container-artifact-id != '' }}",
        )
        self.assertEqual(
            jobs["publish-container"]["with"]["retained_artifact_name"],
            "${{ needs.verify-release.outputs.container-artifact-name }}",
        )
        self.assertEqual(
            jobs["advance-compatibility-alias"]["needs"],
            ["verify-pypi", "publish-container"],
        )
        alias_job = jobs["advance-compatibility-alias"]
        self.assertEqual(alias_job["permissions"]["actions"], "write")
        self.assertEqual(alias_job["permissions"]["contents"], "read")
        self.assertEqual(alias_job["environment"], "action-alias")
        alias_step = next(
            step
            for step in alias_job["steps"]
            if step.get("name")
            == "Dispatch exact-tag alias handoff verification"
        )
        self.assertIn(".release-control/scripts/release_alias.py\" dispatch", alias_step["run"])
        self.assertIn('publication-run-id "$GITHUB_RUN_ID"', alias_step["run"])
        self.assertIn('publication-attempt "$GITHUB_RUN_ATTEMPT"', alias_step["run"])
        self.assertIn('publication-ref "$GITHUB_REF_NAME"', alias_step["run"])
        self.assertIn('publication-sha "$GITHUB_SHA"', alias_step["run"])
        self.assertIn("compatibility_alias:", workflow)
        self.assertIn("COMPATIBILITY_ALIAS: ${{ inputs.compatibility_alias }}", workflow)
        self.assertIn("inputs.compatibility_alias == 'none'", workflow)
        self.assertIn("inputs.compatibility_alias != 'none'", workflow)
        self.assertIn("verification_alias_args=(--skip-alias)", workflow)
        self.assertIn("--phase complete", workflow)
        self.assertNotIn("refs/tags/v0", workflow)

        alias_workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/advance-release-alias.yml").read_text(
                encoding="utf-8"
            )
        )
        advance = alias_workflow["jobs"]["advance"]
        self.assertEqual(advance["permissions"]["actions"], "read")
        self.assertEqual(advance["permissions"]["contents"], "read")
        steps = advance["steps"]
        preflight = next(
            step
            for step in steps
            if step.get("name")
            == "Verify every public surface before alias handoff confirmation"
        )
        mutation = next(
            step
            for step in steps
            if step.get("name")
            == "Require the externally advanced leased compatibility alias"
        )
        postflight = next(
            step
            for step in steps
            if step.get("name")
            == "Verify every public surface after alias handoff confirmation"
        )
        self.assertLess(steps.index(preflight), steps.index(mutation))
        self.assertLess(steps.index(mutation), steps.index(postflight))
        self.assertIn("--skip-alias", preflight["run"])
        self.assertNotIn("--skip-alias", postflight["run"])

    def test_publish_requires_dispatch_main_ancestry_and_distribution_smoke(self):
        workflow = (REPO_ROOT / ".github/workflows/publish.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("\n  push:\n", workflow)
        self.assertIn("refs/heads/main", workflow)
        self.assertIn("merge-base", workflow)
        self.assertIn("release commit is not on main", workflow.lower())
        self.assertIn("Version tag moved or disappeared", workflow)
        self.assertIn(
            "Require current reviews for the exact fresh release commit", workflow
        )
        self.assertIn(
            'bash scripts/audit_release_reviews.sh "$RELEASE_SHA" "$RELEASE_TAG"',
            workflow,
        )
        self.assertIn("scripts/verify_release_candidate.py", workflow)
        self.assertNotIn("bash scripts/packaging_smoke.sh", workflow)
        self.assertIn("dist/*.whl", workflow)
        self.assertIn("dist/*.tar.gz", workflow)
        self.assertGreaterEqual(
            workflow.count("scripts/release_changelog.py"), 2
        )
        # Recovery skips the fresh-build verifier, so readiness remains an
        # explicit release-source gate for both fresh and resumed promotion.
        self.assertIn("scripts/verify_release_readiness.py", workflow)
        self.assertIn('--notes-file "$notes_file"', workflow)
        self.assertIn("find_release_id()", workflow)
        self.assertIn("RELEASE_DRAFT_API_PROGRAM:", workflow)
        self.assertIn("MAX_PAGES = 100", workflow)
        self.assertIn("MAX_ITEMS = 10_000", workflow)
        self.assertIn("GitHub Release list page is malformed", workflow)
        self.assertNotIn("gh api --paginate --slurp", workflow)
        self.assertIn("--draft", workflow)
        self.assertIn("SHA256SUMS", workflow)
        self.assertIn("name: marketplace", workflow)
        self.assertIn("pypi-attestations verify pypi", workflow)
        self.assertNotIn("--generate-notes", workflow)
        self.assertNotIn("--clobber", workflow)
        self.assertNotIn("git tag --force v0 ", workflow)
        self.assertEqual(workflow.count("retention-days: 90"), 3)

    def test_alias_workflow_uses_exact_tag_verification_and_no_maintainer_secret(self):
        import yaml

        path = REPO_ROOT / ".github/workflows/advance-release-alias.yml"
        text = path.read_text(encoding="utf-8")
        workflow = yaml.safe_load(text)
        self.assertEqual(
            workflow["concurrency"]["group"],
            "boundver-release-alias-${{ inputs.compatibility_alias }}",
        )
        advance = workflow["jobs"]["advance"]
        first = advance["steps"][0]
        self.assertEqual(
            first["name"], "Bind verification authority to the exact release tag"
        )
        binding = first["run"]
        for invariant in (
            '"$PUBLICATION_REF" == "$RELEASE_TAG"',
            '"$PUBLICATION_REF" == main',
            '"$DISPATCH_REF_TYPE" != tag',
            '"$DISPATCH_REF_NAME" != "$RELEASE_TAG"',
            '"$DISPATCH_SHA" != "$RELEASE_SHA"',
        ):
            self.assertIn(invariant, binding)
        self.assertNotIn('expected_ref_type=branch', binding)
        self.assertNotIn('"$DISPATCH_SHA" != "$PUBLICATION_SHA"', binding)
        parent = next(
            step
            for step in advance["steps"]
            if step.get("name")
            == "Require the active originating publication and verified PyPI job"
        )
        handoff = next(
            step
            for step in advance["steps"]
            if step.get("name")
            == "Require the externally advanced leased compatibility alias"
        )
        self.assertIn('scripts/release_alias.py" verify', parent["run"])
        self.assertIn('scripts/release_alias.py" require', handoff["run"])
        self.assertIn(".release-control/scripts/release_alias.py", parent["run"])
        control_checkout = next(
            step
            for step in advance["steps"]
            if step.get("name") == "Checkout the reviewed publication-control commit"
        )
        self.assertEqual(
            control_checkout["with"]["ref"], "${{ inputs.publication_sha }}"
        )
        self.assertEqual(control_checkout["with"]["path"], ".release-control")
        self.assertNotIn("secrets.", text)
        self.assertNotIn("personal access token", text.lower())

    def test_publish_is_bound_to_exact_tag_sha_and_serializes_all_promotions(self):
        import yaml

        workflow_text = (
            REPO_ROOT / ".github/workflows/publish.yml"
        ).read_text(encoding="utf-8")
        workflow = yaml.safe_load(workflow_text)
        self.assertEqual(
            workflow["concurrency"]["group"], "boundver-release-promotion"
        )
        self.assertIs(workflow["concurrency"]["cancel-in-progress"], False)
        first_step = workflow["jobs"]["verify-release"]["steps"][0]
        self.assertEqual(
            first_step["name"],
            "Bind this dispatch to the exact version tag and commit",
        )
        binding = first_step["run"]
        self.assertIn('"$DISPATCH_REF_TYPE" != tag', binding)
        self.assertIn('"$DISPATCH_REF_NAME" != "$RELEASE_TAG"', binding)
        self.assertIn(
            '"$DISPATCH_REF" != "refs/tags/$RELEASE_TAG"', binding
        )
        self.assertIn('"$DISPATCH_SHA" != "$RELEASE_SHA"', binding)
        self.assertIn(
            '"$COMPATIBILITY_ALIAS" != none', binding
        )
        fresh_review = next(
            step
            for step in workflow["jobs"]["verify-release"]["steps"]
            if step.get("name")
            == "Require current reviews for the exact fresh release commit"
        )
        self.assertEqual(fresh_review["if"], "inputs.resume_run_id == ''")
        self.assertEqual(fresh_review["env"]["GH_TOKEN"], "${{ github.token }}")
        self.assertIn(
            '"$RELEASE_SHA" "$RELEASE_TAG"', fresh_review["run"]
        )
        self.assertNotIn("publish-${{ inputs.release_tag }}", workflow_text)
        create_workflow = yaml.safe_load(
            (
                REPO_ROOT / ".github/workflows/create-release-tag.yml"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            create_workflow["concurrency"]["group"],
            "boundver-release-promotion",
        )

    def test_release_reconciliation_by_numeric_id_and_asset_resume_fail_closed(self):
        workflow = (REPO_ROOT / ".github/workflows/publish.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("find_release_id()", workflow)
        self.assertIn("wait_for_created_release_id()", workflow)
        self.assertIn("RELEASE_DRAFT_API_PROGRAM:", workflow)
        self.assertIn('mode not in {"find", "wait", "capture"}', workflow)
        self.assertIn("MAX_VISIBILITY_ATTEMPTS = 6", workflow)
        self.assertIn("VISIBILITY_RETRY_SECONDS = 2", workflow)
        self.assertIn("time.sleep(VISIBILITY_RETRY_SECONDS)", workflow)
        self.assertIn("remained absent from ", workflow)
        self.assertIn("the authenticated release list after ", workflow)
        self.assertIn("for page_number in range(1, MAX_PAGES + 1):", workflow)
        self.assertIn("MAX_PAGE_BYTES = 8 * 1024 * 1024", workflow)
        self.assertIn("MAX_DETAIL_BYTES = 32 * 1024 * 1024", workflow)
        self.assertIn("MAX_TOTAL_BYTES = 32 * 1024 * 1024", workflow)
        self.assertIn("subprocess.Popen(", workflow)
        self.assertIn("kill_process(process)", workflow)
        self.assertNotIn("gh api --paginate --slurp", workflow)
        self.assertNotIn("release_json_path).read_text", workflow)
        self.assertIn(
            'f"repos/{repository}/releases/{release_id}"', workflow
        )
        self.assertIn("GitHub Release contains unexpected assets", workflow)
        self.assertIn("GitHub Release asset conflicts with candidate bytes", workflow)
        self.assertIn('gh release upload "$RELEASE_TAG"', workflow)
        self.assertIn("Public GitHub Release is missing assets", workflow)
        self.assertIn(
            "Public GitHub Release is not immutable",
            workflow,
        )
        self.assertIn(
            "GitHub Release API failed during final draft verification",
            workflow,
        )
        self.assertLess(
            workflow.index("cmp --silent"),
            workflow.index('gh release upload "$RELEASE_TAG"'),
        )
        self.assertNotIn('gh release view "$RELEASE_TAG"', workflow)

    def test_release_draft_visibility_wait_recovers_after_initial_list_miss(self):
        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )
        step = next(
            item
            for item in workflow["jobs"]["prepare-release-draft"]["steps"]
            if item.get("name") == "Create or reconcile the exact release draft"
        )
        program = step["env"]["RELEASE_DRAFT_API_PROGRAM"]
        responses = [
            b"[]",
            json.dumps([{"id": 42, "tag_name": CURRENT_TAG}]).encode("utf-8"),
        ]

        class FakeProcess:
            def __init__(self, payload):
                self.stdout = io.BytesIO(payload)
                self.stderr = io.BytesIO()
                self.killed = False

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.killed = True

        processes = [FakeProcess(payload) for payload in responses]
        output = io.StringIO()
        diagnostic = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary:
            environment = {
                "GITHUB_WORKSPACE": str(REPO_ROOT),
                "RUNNER_TEMP": temporary,
            }
            with (
                mock.patch.dict(os.environ, environment, clear=False),
                mock.patch.object(
                    sys,
                    "argv",
                    ["release-draft-api", "wait", "yzm1/boundver", CURRENT_TAG],
                ),
                mock.patch("shutil.which", return_value=os.__file__),
                mock.patch("subprocess.Popen", side_effect=processes) as popen,
                mock.patch("time.sleep") as sleep,
                mock.patch.object(sys, "stdout", output),
                mock.patch.object(sys, "stderr", diagnostic),
            ):
                exec(compile(program, "<release-draft-api>", "exec"), {})

        self.assertEqual(output.getvalue(), "42\n")
        self.assertIn("not visible yet", diagnostic.getvalue())
        self.assertEqual(popen.call_count, 2)
        for invocation in popen.call_args_list:
            command_environment = invocation.kwargs["env"]
            self.assertEqual(command_environment["GH_HOST"], "github.com")
            self.assertTrue(command_environment["GH_CONFIG_DIR"])
        sleep.assert_called_once_with(2)

    def test_release_draft_capture_rejects_boolean_release_identity(self):
        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )
        step = next(
            item
            for item in workflow["jobs"]["prepare-release-draft"]["steps"]
            if item.get("name") == "Create or reconcile the exact release draft"
        )
        program = step["env"]["RELEASE_DRAFT_API_PROGRAM"]

        class FakeProcess:
            def __init__(self):
                self.stdout = io.BytesIO(b'{"id":true}')
                self.stderr = io.BytesIO()

            def wait(self, timeout=None):
                return 0

            def kill(self):
                return None

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "release.json"
            output.touch()
            environment = {
                "GITHUB_WORKSPACE": str(REPO_ROOT),
                "RUNNER_TEMP": temporary,
            }
            with (
                mock.patch.dict(os.environ, environment, clear=False),
                mock.patch.object(
                    sys,
                    "argv",
                    [
                        "release-draft-api",
                        "capture",
                        "yzm1/boundver",
                        "1",
                        str(output),
                    ],
                ),
                mock.patch("shutil.which", return_value=os.__file__),
                mock.patch("subprocess.Popen", return_value=FakeProcess()),
                self.assertRaisesRegex(SystemExit, "detail disagrees"),
            ):
                exec(compile(program, "<release-draft-api>", "exec"), {})

    def test_elevated_registry_and_release_jobs_isolate_code_execution(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        elevated = {
            name: job
            for name, job in jobs.items()
            if job.get("permissions", {}).get("contents") == "write"
            or job.get("permissions", {}).get("id-token") == "write"
        }
        self.assertEqual(
            set(elevated),
            {
                "publish-testpypi",
                "prepare-release-draft",
                "publish-pypi",
                "publish-container",
            },
        )
        container_call = elevated.pop("publish-container")
        self.assertEqual(
            container_call["uses"], "./.github/workflows/publish-container.yml"
        )
        self.assertNotIn("steps", container_call)

        for job_name, job in elevated.items():
            steps = job["steps"]
            scripts = "\n".join(str(step.get("run", "")) for step in steps)
            self.assertFalse(
                any(
                    str(step.get("uses", "")).startswith("actions/checkout@")
                    for step in steps
                ),
                job_name,
            )
            self.assertNotIn("scripts/", scripts, job_name)
            self.assertNotIn("python3 - ", scripts, job_name)
            self.assertNotIn("python3 -c ", scripts, job_name)

        container_workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish-container.yml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            container_workflow["env"]["DOCKER_BUILD_RECORD_UPLOAD"], "false"
        )
        container_jobs = container_workflow["jobs"]
        self.assertEqual(
            container_jobs["build"]["permissions"],
            {"actions": "read", "contents": "read"},
        )
        self.assertEqual(
            container_jobs["build"]["outputs"]["artifact-name"],
            "${{ steps.artifact.outputs.name }}",
        )
        build_steps = container_jobs["build"]["steps"]
        artifact_binding = next(
            step for step in build_steps if step.get("id") == "artifact"
        )
        self.assertIn("artifact-producing attempt", artifact_binding["name"])
        for step in build_steps:
            if str(step.get("uses", "")).startswith(
                ("actions/upload-artifact@", "actions/download-artifact@")
            ):
                self.assertEqual(
                    step["with"]["name"], "${{ steps.artifact.outputs.name }}"
                )
        self.assertEqual(container_jobs["publish"]["needs"], "build")
        publisher_steps = container_jobs["publish"]["steps"]
        publisher_download = next(
            step
            for step in publisher_steps
            if str(step.get("uses", "")).startswith("actions/download-artifact@")
        )
        self.assertEqual(
            publisher_download["with"]["name"],
            "${{ needs.build.outputs.artifact-name }}",
        )
        self.assertFalse(
            any(
                str(step.get("uses", "")).startswith("actions/checkout@")
                for step in publisher_steps
            )
        )
        self.assertFalse(
            any(
                str(step.get("uses", "")).startswith("docker/build-push-action@")
                for step in publisher_steps
            )
        )
        publisher_scripts = "\n".join(
            str(step.get("run", "")) for step in publisher_steps
        )
        self.assertIn("oras cp --from-oci-layout", publisher_scripts)

        draft_script = next(
            step["run"]
            for step in jobs["prepare-release-draft"]["steps"]
            if step.get("name") == "Create or reconcile the exact release draft"
        )
        self.assertIn('clean_python_cwd=$(mktemp -d)', draft_script)
        self.assertIn('(cd "$clean_python_cwd" && python3 -I "$@")', draft_script)
        self.assertNotIn("git ls-remote origin", draft_script)

        for job_name in ("publish-testpypi", "publish-pypi"):
            steps = jobs[job_name]["steps"]
            self.assertTrue(steps)
            self.assertTrue(all("run" not in step for step in steps), job_name)
            self.assertEqual(
                sum(
                    str(step.get("uses", "")).startswith(
                        "pypa/gh-action-pypi-publish@"
                    )
                    for step in steps
                ),
                1,
                job_name,
            )

        alias_workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/advance-release-alias.yml").read_text(
                encoding="utf-8"
            )
        )
        alias_job = alias_workflow["jobs"]["advance"]
        self.assertEqual(
            alias_job["permissions"], {"actions": "read", "contents": "read"}
        )
        checkout = next(
            step
            for step in alias_job["steps"]
            if step.get("name") == "Checkout the exact released commit"
        )
        self.assertEqual(checkout["with"]["ref"], "${{ inputs.release_sha }}")
        self.assertIs(checkout["with"]["persist-credentials"], False)
        handoff = next(
            step
            for step in alias_job["steps"]
            if step.get("name")
            == "Require the externally advanced leased compatibility alias"
        )
        self.assertIn("python3 -I", handoff["run"])
        self.assertIn(
            '"$GITHUB_WORKSPACE/.release-control/scripts/release_alias.py" require',
            handoff["run"],
        )
        self.assertNotIn("gh auth setup-git", handoff["run"])

    def test_token_scoped_steps_cannot_import_from_the_candidate_checkout(self):
        import re
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        token_python_steps = []
        for job_name, job in jobs.items():
            for step in job.get("steps", []):
                if "GH_TOKEN" not in (step.get("env") or {}):
                    continue
                script = str(step.get("run", ""))
                self.assertIsNone(
                    re.search(r"\bpython(?:3)?\s+-(?:c|\s)", script),
                    f"{job_name}: {step.get('name')}",
                )
                self.assertNotIn("python3 scripts/", script, job_name)
                self.assertNotIn("python3 .release-control/", script, job_name)
                if "python" in script:
                    token_python_steps.append((job_name, step["name"]))
                    self.assertIn("python3 -I", script, step["name"])
                    self.assertIn("clean_python_cwd=$(mktemp -d)", script, step["name"])
        self.assertEqual(
            token_python_steps,
            [
                (
                    "verify-release",
                    "Require exact-tree semantic-provider release evidence",
                ),
                ("verify-release", "Locate the exact source-run artifacts for recovery"),
                ("verify-release", "Bind recovery policy to the source verification log"),
                (
                    "verify-release",
                    "Locate the exact later-run container artifact for recovery",
                ),
                (
                    "verify-release",
                    "Bind later-run container policy to its verification log",
                ),
                (
                    "verify-release",
                    "Fail on any recovered artifact archive digest mismatch",
                ),
                ("prepare-release-draft", "Create or reconcile the exact release draft"),
                (
                    "advance-compatibility-alias",
                    "Dispatch exact-tag alias handoff verification",
                ),
            ],
        )

        testpypi_steps = jobs["testpypi-preflight"]["steps"]
        fetch = next(step for step in testpypi_steps if step.get("id") == "fetch-github-release")
        parse = next(step for step in testpypi_steps if step.get("id") == "github-release-probe")
        public_verify = next(
            step
            for step in testpypi_steps
            if step.get("name") == "Verify an existing public Release without a token"
        )
        self.assertIn("GH_TOKEN", fetch["env"])
        self.assertNotIn("python", fetch["run"])
        for step in (parse, public_verify):
            self.assertNotIn("GH_TOKEN", step.get("env", {}))
            self.assertIn("python3 -I", step["run"])

        alias_workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/advance-release-alias.yml").read_text(
                encoding="utf-8"
            )
        )
        alias_token_python_steps = []
        for step in alias_workflow["jobs"]["advance"]["steps"]:
            if "GH_TOKEN" not in (step.get("env") or {}):
                continue
            script = str(step.get("run", ""))
            self.assertIsNone(re.search(r"\bpython(?:3)?\s+-(?:c|\s)", script))
            self.assertNotIn("python3 scripts/", script)
            if "python" in script:
                alias_token_python_steps.append(step["name"])
                self.assertIn("python3 -I", script)
                self.assertIn("clean_python_cwd=$(mktemp -d)", script)
        self.assertEqual(
            alias_token_python_steps,
            [
                "Require the active originating publication and verified PyPI job",
                "Require the externally advanced leased compatibility alias",
            ],
        )

    def test_publish_python_and_pip_startup_is_always_isolated(self):
        import re
        import yaml

        workflow_paths = (
            REPO_ROOT / ".github/workflows/publish.yml",
            REPO_ROOT / ".github/workflows/advance-release-alias.yml",
        )
        scripts = "\n".join(
            str(step.get("run", ""))
            for path in workflow_paths
            for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values()
            for step in job.get("steps", [])
        )
        forbidden = (
            r"\bpython(?:3)?\s+scripts/install_locked_tools\.py\b",
            r"\bpython(?:3)?\s+-m\s+(?:pip|twine|venv)\b",
            r"/python\"?\s+-m\s+(?:pip|boundver)\b",
            r"/python\"?\s+-c\b",
            r"\bpython(?:3)?\s+-(?:c|\s)",
        )
        for pattern in forbidden:
            self.assertIsNone(re.search(pattern, scripts), pattern)
        self.assertIsNone(
            re.search(
                r"(?<![/\w-])python(?:3)?[ \t]+(?!-I(?:[ \t]|$))",
                scripts,
            ),
            "every literal workflow Python startup must enter isolated mode",
        )
        self.assertGreaterEqual(
            scripts.count("-I scripts/install_locked_tools.py"), 4
        )
        self.assertGreaterEqual(scripts.count("-I -m pip --isolated"), 3)

    def test_release_notes_and_alias_dispatch_are_read_only_handoffs(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        notes = jobs["prepare-release-notes"]
        self.assertEqual(notes["permissions"], {"contents": "read"})
        upload_notes = next(
            step
            for step in notes["steps"]
            if step.get("id") == "upload-release-notes"
        )
        self.assertEqual(
            upload_notes["with"]["name"],
            "release-notes-${{ inputs.release_sha }}-"
            "${{ github.run_id }}-${{ github.run_attempt }}",
        )
        self.assertIn("prepare-release-notes", jobs["prepare-release-draft"]["needs"])
        self.assertEqual(
            jobs["prepare-release-draft"]["steps"][1]["with"]["artifact-ids"],
            "${{ needs.prepare-release-notes.outputs.release-notes-artifact-id }}",
        )
        alias_dispatch = jobs["advance-compatibility-alias"]
        self.assertEqual(
            alias_dispatch["permissions"],
            {"actions": "write", "contents": "read"},
        )
        control_checkout = next(
            step
            for step in alias_dispatch["steps"]
            if step.get("name") == "Checkout the reviewed release-control commit"
        )
        self.assertEqual(control_checkout["with"]["ref"], "${{ github.sha }}")
        self.assertEqual(control_checkout["with"]["path"], ".release-control")
        self.assertIs(control_checkout["with"]["persist-credentials"], False)
        dispatch_step = next(
            step
            for step in alias_dispatch["steps"]
            if step.get("name")
            == "Dispatch exact-tag alias handoff verification"
        )
        self.assertEqual(alias_dispatch["environment"], "action-alias")
        self.assertIn("python3 -I", dispatch_step["run"])
        self.assertIn("clean_python_cwd=$(mktemp -d)", dispatch_step["run"])
        self.assertIn('--repo-root "$GITHUB_WORKSPACE"', dispatch_step["run"])
        self.assertNotIn("gh auth setup-git", dispatch_step["run"])

    def test_publish_promotes_one_artifact_id_through_testpypi(self):
        import yaml

        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )
        jobs = workflow["jobs"]
        artifact_id = "${{ needs.verify-release.outputs.python-dist-artifact-id }}"
        upload = next(
            step
            for step in jobs["verify-release"]["steps"]
            if str(step.get("uses", "")).startswith("actions/upload-artifact@")
        )
        self.assertEqual(upload["id"], "upload-python-dist")
        self.assertEqual(
            jobs["verify-release"]["outputs"]["python-dist-artifact-id"],
            "${{ steps.select-artifacts.outputs.python-dist-artifact-id }}",
        )
        self.assertEqual(
            set(jobs["verify-release"]["outputs"]),
            {
                "source-run-id",
                "python-dist-artifact-id",
                "release-assets-artifact-id",
                "container-source-run-id",
                "container-artifact-id",
                "container-artifact-name",
            },
        )
        self.assertEqual(
            set(jobs["testpypi-preflight"]["outputs"]),
            {"upload-required"},
        )
        self.assertEqual(
            set(jobs["pypi-preflight"]["outputs"]),
            {"upload-required"},
        )
        selector = next(
            step
            for step in jobs["verify-release"]["steps"]
            if step.get("id") == "select-artifacts"
        )
        self.assertIn("RECOVERED_PYTHON_ID", selector["env"])
        self.assertIn("FRESH_PYTHON_ID", selector["env"])
        self.assertIn("dist/*.whl", upload["with"]["path"])
        self.assertIn("dist/*.tar.gz", upload["with"]["path"])
        self.assertNotIn("pyz", upload["with"]["path"])

        consuming_jobs = [
            "testpypi-preflight",
            "publish-testpypi",
            "verify-testpypi",
            "verify-marketplace",
            "pypi-preflight",
            "verify-pypi",
        ]
        for job_name in consuming_jobs:
            downloads = [
                step
                for step in jobs[job_name]["steps"]
                if str(step.get("uses", "")).startswith(
                    "actions/download-artifact@"
                )
            ]
            matching = [
                item
                for item in downloads
                if item["with"]["artifact-ids"] == artifact_id
            ]
            self.assertEqual(len(matching), 1, job_name)
            self.assertNotIn("name", matching[0]["with"])

        self.assertEqual(jobs["publish-testpypi"]["environment"], "testpypi")
        self.assertEqual(
            jobs["publish-testpypi"]["permissions"]["id-token"], "write"
        )
        test_publish = next(
            step
            for step in jobs["publish-testpypi"]["steps"]
            if str(step.get("uses", "")).startswith(
                "pypa/gh-action-pypi-publish@"
            )
        )
        self.assertEqual(
            test_publish["with"]["repository-url"],
            "https://test.pypi.org/legacy/",
        )
        self.assertIs(test_publish["with"]["skip-existing"], True)
        publisher_tls_env = {
            "SSL_CERT_FILE": "/etc/ssl/certs/ca-certificates.crt",
            "SSL_CERT_DIR": "/etc/ssl/certs",
        }
        self.assertEqual(test_publish["env"], publisher_tls_env)
        self.assertEqual(workflow["env"]["SSL_CERT_FILE"], "")
        self.assertEqual(workflow["env"]["SSL_CERT_DIR"], "")
        self.assertEqual(
            test_publish["if"],
            "needs.testpypi-preflight.outputs.upload-required == 'true'",
        )
        marketplace_environment = jobs["verify-marketplace"]["environment"]
        self.assertEqual(marketplace_environment["name"], "marketplace")
        self.assertEqual(
            marketplace_environment["url"],
            "${{ needs.prepare-release-draft.outputs.release-url }}",
        )
        self.assertIn("prepare-release-draft", jobs["verify-marketplace"]["needs"])
        self.assertEqual(jobs["publish-pypi"]["environment"], "pypi")
        self.assertIn("pypi-preflight", jobs["publish-pypi"]["needs"])
        self.assertIn("verify-release", jobs["publish-pypi"]["needs"])
        self.assertEqual(
            jobs["publish-pypi"]["permissions"]["id-token"], "write"
        )
        production_publish = next(
            step
            for step in jobs["publish-pypi"]["steps"]
            if str(step.get("uses", "")).startswith(
                "pypa/gh-action-pypi-publish@"
            )
        )
        # A failed publisher job may already have uploaded one immutable file.
        # Retrying the failed job must reuse the complete bound artifact and
        # tolerate that exact filename; verify-pypi checks all public bytes.
        self.assertIs(production_publish["with"]["skip-existing"], True)
        self.assertEqual(production_publish["with"]["packages-dir"], "dist")
        self.assertEqual(production_publish["env"], publisher_tls_env)
        self.assertEqual(
            production_publish["if"],
            "needs.pypi-preflight.outputs.upload-required == 'true'",
        )
        expected_tls_steps = {
            (
                "publish-testpypi",
                "Publish missing candidate files to TestPyPI",
            ),
            (
                "verify-testpypi",
                "Cryptographically verify TestPyPI trusted-publisher provenance",
            ),
            (
                "publish-pypi",
                "Upload the exact candidate to PyPI with retry-safe duplicates",
            ),
            (
                "verify-pypi",
                "Cryptographically verify PyPI trusted-publisher provenance",
            ),
        }
        actual_tls_steps = set()
        for job_name, job in jobs.items():
            for step in job.get("steps", []):
                environment = step.get("env", {})
                if (
                    environment.get("SSL_CERT_FILE")
                    == publisher_tls_env["SSL_CERT_FILE"]
                    and environment.get("SSL_CERT_DIR")
                    == publisher_tls_env["SSL_CERT_DIR"]
                ):
                    actual_tls_steps.add((job_name, step.get("name")))
        self.assertEqual(actual_tls_steps, expected_tls_steps)
        production_steps = jobs["publish-pypi"]["steps"]
        production_download = next(
            step
            for step in production_steps
            if str(step.get("uses", "")).startswith("actions/download-artifact@")
        )
        self.assertEqual(
            production_download["with"]["artifact-ids"],
            "${{ needs.verify-release.outputs.python-dist-artifact-id }}",
        )
        self.assertEqual(production_download["with"]["path"], "dist")
        self.assertEqual(
            production_download["with"]["run-id"],
            "${{ needs.verify-release.outputs.source-run-id }}",
        )
        self.assertFalse(
            any(
                str(step.get("uses", "")).startswith("actions/upload-artifact@")
                for step in jobs["pypi-preflight"]["steps"]
            ),
            "the production preflight must not freeze a stale missing-file subset",
        )
        production_script = "\n".join(
            str(step.get("run", ""))
            for step in production_steps
        )
        self.assertEqual(production_script, "\n")
        testpypi_script = "\n".join(
            str(step.get("run", ""))
            for step in jobs["publish-testpypi"]["steps"]
        )
        self.assertEqual(testpypi_script, "\n")
        self.assertFalse(
            any(str(step.get("uses", "")).startswith("actions/checkout@")
                for step in jobs["publish-testpypi"]["steps"])
        )

    def test_marketplace_handoff_names_the_exact_prepared_release(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        prepare = jobs["prepare-release-draft"]
        step = next(
            item
            for item in prepare["steps"]
            if item.get("name") == "Create or reconcile the exact release draft"
        )

        self.assertEqual(step["id"], "release-draft")
        self.assertEqual(
            prepare["outputs"],
            {
                "release-id": "${{ steps.release-draft.outputs.release-id }}",
                "release-url": "${{ steps.release-draft.outputs.release-url }}",
            },
        )
        script = step["run"]
        self.assertIn("GitHub Release identity changed during reconciliation", script)
        self.assertIn("GitHub Release draft URL is malformed", script)
        self.assertIn(
            'type(payload.get("id")) is not int',
            step["env"]["RELEASE_DRAFT_API_PROGRAM"],
        )
        self.assertIn('type(release.get("id")) is not int', script)
        self.assertIn("release-id=%s", script)
        self.assertIn("release-url=%s", script)
        self.assertIn("$GITHUB_STEP_SUMMARY", script)
        self.assertIn("Do not create another release", script)

        marketplace_script = next(
            item["run"]
            for item in jobs["verify-marketplace"]["steps"]
            if item.get("name")
            == "Require public immutable Release and Marketplace version"
        )
        self.assertIn(
            '--release-id "${{ needs.prepare-release-draft.outputs.release-id }}"',
            marketplace_script,
        )

    def test_testpypi_install_cannot_resolve_boundver_from_pypi(self):
        workflow = (REPO_ROOT / ".github/workflows/publish.yml").read_text(
            encoding="utf-8"
        )
        self.assertGreaterEqual(
            workflow.count("scripts/verify_testpypi_release.py"), 3
        )
        self.assertIn("https://test-files.pythonhosted.org/*#sha256=*", workflow)
        self.assertIn('--no-index --no-deps "$TESTPYPI_WHEEL_URL"', workflow)
        self.assertIn('PIP_NO_INDEX: "1"', workflow)
        self.assertIn("Reverify TestPyPI candidate", workflow)
        self.assertIn("https://files.pythonhosted.org/*#sha256=*", workflow)
        self.assertIn("pypi-attestations verify pypi", workflow)
        self.assertIn("verify_testpypi_release.py provenance", workflow)
        self.assertNotIn("MAX_PROVENANCE_BYTES =", workflow)

    def test_every_downstream_artifact_download_uses_selected_source_run(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        downstream = []
        allowed_ids = {
            "${{ needs.verify-release.outputs.python-dist-artifact-id }}",
            "${{ needs.verify-release.outputs.release-assets-artifact-id }}",
        }
        for job_name, job in jobs.items():
            if job_name == "verify-release":
                continue
            downloads = [
                step
                for step in job.get("steps", [])
                if str(step.get("uses", "")).startswith(
                    "actions/download-artifact@"
                )
            ]
            if not downloads:
                continue
            self.assertEqual(job["permissions"]["actions"], "read", job_name)
            for download in downloads:
                options = download["with"]
                if options.get("artifact-ids") not in allowed_ids:
                    continue
                self.assertEqual(
                    options["run-id"],
                    "${{ needs.verify-release.outputs.source-run-id }}",
                    job_name,
                )
                self.assertEqual(
                    options["github-token"], "${{ github.token }}", job_name
                )
                self.assertEqual(
                    options["repository"], "${{ github.repository }}", job_name
                )
                self.assertIs(options["merge-multiple"], True, job_name)
                self.assertIn(options["path"], {"dist", "release-assets"})
                self.assertNotIn("name", options)
                self.assertIn(options["artifact-ids"], allowed_ids)
                downstream.append((job_name, download))
        self.assertEqual(len(downstream), 12)

    def test_public_release_checks_use_reviewed_control_code(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]
        control_jobs = [
            job_name
            for job_name, job in jobs.items()
            if any(
                step.get("name")
                == "Checkout the reviewed release-control commit"
                for step in job.get("steps", [])
            )
        ]
        self.assertEqual(
            control_jobs,
            [
                "testpypi-preflight",
                "verify-marketplace",
                "advance-compatibility-alias",
                "verify-public-surfaces",
            ],
        )
        for job_name in control_jobs:
            checkout = next(
                step
                for step in jobs[job_name]["steps"]
                if step.get("name")
                == "Checkout the reviewed release-control commit"
            )
            self.assertEqual(checkout["with"]["ref"], "${{ github.sha }}")
            self.assertEqual(checkout["with"]["path"], ".release-control")
            self.assertIs(checkout["with"]["persist-credentials"], False)

        for job_name in (
            "testpypi-preflight",
            "verify-marketplace",
            "verify-public-surfaces",
        ):
            scripts = "\n".join(
                str(step.get("run", "")) for step in jobs[job_name]["steps"]
            )
            self.assertIn(
                ".release-control/scripts/verify_release_surfaces.py",
                scripts,
            )
            self.assertIn(
                ".release-control/scripts/release_changelog.py",
                scripts,
            )

    def test_publish_recovery_fails_closed_on_archive_or_payload_mismatch(self):
        import yaml

        steps = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish.yml").read_text(
                encoding="utf-8"
            )
        )["jobs"]["verify-release"]["steps"]
        recovery_downloads = [
            step
            for step in steps
            if str(step.get("uses", "")).startswith("actions/download-artifact@")
        ]
        self.assertEqual(len(recovery_downloads), 3)
        for download in recovery_downloads:
            if download["with"]["path"] == "recovered-container":
                self.assertEqual(
                    download["if"],
                    "inputs.resume_run_id != '' && steps.select-artifacts.outputs.container-artifact-id != ''",
                )
                expected_run_id = (
                    "${{ steps.select-artifacts.outputs.container-source-run-id }}"
                )
            else:
                self.assertEqual(download["if"], "inputs.resume_run_id != ''")
                expected_run_id = "${{ steps.select-artifacts.outputs.source-run-id }}"
            self.assertEqual(
                download["with"]["github-token"], "${{ github.token }}"
            )
            self.assertEqual(
                download["with"]["repository"], "${{ github.repository }}"
            )
            self.assertEqual(
                download["with"]["run-id"],
                expected_run_id,
            )
            self.assertIs(download["with"]["merge-multiple"], True)
            self.assertIn(
                download["with"]["path"],
                {
                    "recovered-python-dist",
                    "recovered-release-assets",
                    "recovered-container",
                },
            )

        control_checkout = next(
            step
            for step in steps
            if step["name"] == "Checkout the recovery control commit"
        )
        self.assertEqual(control_checkout["with"]["path"], ".release-control")
        self.assertIs(control_checkout["with"]["persist-credentials"], False)
        control_review = next(
            step
            for step in steps
            if step["name"]
            == "Require current reviews for the recovery control commit"
        )
        self.assertEqual(control_review["working-directory"], ".release-control")
        self.assertIn(
            "bash scripts/audit_release_reviews.sh", control_review["run"]
        )
        self.assertNotIn(
            ".release-control/scripts/audit_release_reviews.sh",
            control_review["run"],
        )
        control_rebind = next(
            step
            for step in steps
            if step["name"] == "Rebind recovery to current main after its control audit"
        )["run"]
        self.assertIn("git -C .release-control fetch", control_rebind)
        self.assertIn(
            'cp "$helper" "$RUNNER_TEMP/release_workflow.py"', control_rebind
        )

        recovery_lookup = next(
            step
            for step in steps
            if step["name"] == "Locate the exact source-run artifacts for recovery"
        )["run"]
        for check in (
            '"$RUNNER_TEMP/release_workflow.py"',
            "recover-artifacts",
            '--repository "$GITHUB_REPOSITORY"',
            '--run-id "$RESUME_RUN_ID"',
        ):
            self.assertIn(check, recovery_lookup)

        container_lookup = next(
            step
            for step in steps
            if step["name"]
            == "Locate the exact later-run container artifact for recovery"
        )
        self.assertEqual(container_lookup["if"], "inputs.container_run_id != ''")
        for check in (
            "recover-container",
            '--run-id "$CONTAINER_RUN_ID"',
            '--original-run-id "$RESUME_RUN_ID"',
            '--alias "$COMPATIBILITY_ALIAS"',
        ):
            self.assertIn(check, container_lookup["run"])
        restored_control_checkout = next(
            step
            for step in steps
            if step["name"] == "Restore the reviewed recovery control checkout"
        )
        self.assertEqual(
            restored_control_checkout["if"], "inputs.container_run_id != ''"
        )
        self.assertEqual(
            restored_control_checkout["uses"], control_checkout["uses"]
        )
        self.assertEqual(
            restored_control_checkout["with"],
            {
                "persist-credentials": False,
                "fetch-depth": 0,
                "ref": "${{ github.sha }}",
                "path": ".release-control",
            },
        )
        step_names = [step["name"] for step in steps]
        self.assertLess(
            step_names.index("Checkout the released commit"),
            step_names.index("Restore the reviewed recovery control checkout"),
        )
        self.assertLess(
            step_names.index(
                "Locate the exact later-run container artifact for recovery"
            ),
            step_names.index("Restore the reviewed recovery control checkout"),
        )
        self.assertLess(
            step_names.index("Restore the reviewed recovery control checkout"),
            step_names.index(
                "Require the later container source control to be reviewed main history"
            ),
        )
        ancestry = next(
            step
            for step in steps
            if step["name"]
            == "Require the later container source control to be reviewed main history"
        )["run"]
        self.assertIn("merge-base --is-ancestor", ancestry)

        log_lookup = next(
            step
            for step in steps
            if step["name"] == "Bind recovery policy to the source verification log"
        )["run"]
        for check in (
            '"$RUNNER_TEMP/release_workflow.py"',
            "verify-input-log",
            '--job-id "$VERIFICATION_JOB_ID"',
            '--alias "$COMPATIBILITY_ALIAS"',
        ):
            self.assertIn(check, log_lookup)

        helper = (REPO_ROOT / "scripts/release_workflow.py").read_text(
            encoding="utf-8"
        )
        for check in (
            "MAX_GITHUB_RESPONSE_BYTES = 8 * 1024 * 1024",
            "MAX_GITHUB_TOTAL_BYTES = 16 * 1024 * 1024",
            "MAX_JOB_LOG_BYTES = 32 * 1024 * 1024",
            "MAX_JOB_LOG_LINES = 500_000",
            "MAX_POLICY_TRIPLES = 10_000",
            "subprocess.Popen(",
            "remaining_with_sentinel",
            "_kill_process(process)",
            "len(jobs) > 100",
            "release_notes_re = re.compile(",
            "retained_attempts = set.union(*artifact_attempts.values())",
            'job.get("run_attempt") == artifact_attempt',
            "retained artifact attempt",
        ):
            self.assertIn(check, helper)

        archive_gate = next(
            step
            for step in steps
            if step["name"]
            == "Fail on any recovered artifact archive digest mismatch"
        )["run"]
        for check in (
            "actions/artifacts/$artifact_id/zip",
            "https://api.github.com/repos/yzm1/boundver/",
            '--oauth2-bearer "$GH_TOKEN"',
            "--max-redirs 5",
            "verify-archive",
            '--digest "$expected_digest"',
            '"$RUNNER_TEMP/release_workflow.py"',
        ):
            self.assertIn(check, archive_gate)
        self.assertNotIn('Authorization: Bearer $GH_TOKEN', archive_gate)
        self.assertNotIn("$GITHUB_API_URL", archive_gate)
        self.assertNotIn("$GITHUB_REPOSITORY", archive_gate)
        for check in (
            "artifact archive is not a unique flat file set",
            "MAX_ARCHIVE_METADATA_BYTES = 1024 * 1024",
            "MAX_ARCHIVE_MEMBERS = 16",
            "MAX_ARCHIVE_PATH_BYTES = 1024",
            "MAX_ARCHIVE_MEMBER_BYTES = 256 * 1024 * 1024",
            "MAX_ARCHIVE_TOTAL_BYTES = 256 * 1024 * 1024",
            "download action output disagrees with artifact archive",
            "download action changed artifact bytes",
        ):
            self.assertIn(check, helper)

        payload_gate = next(
            step
            for step in steps
            if step["name"] == "Validate the exact recovered release payload"
        )["run"]
        for check in (
            "validate-payload",
            '--python-dist "$GITHUB_WORKSPACE/recovered-python-dist"',
            '--release-assets "$GITHUB_WORKSPACE/recovered-release-assets"',
            "python3 -I -m twine check",
        ):
            self.assertIn(check, payload_gate)
        self.assertIn("SHA256SUMS does not cover the exact release payload", helper)

    def test_recovered_archive_preflight_rejects_count_path_and_size_bombs(self):
        helpers = _recovered_archive_helpers()
        preflight_zip = helpers["_preflight_zip"]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            too_many = root / "too-many.zip"
            with ZipFile(too_many, "w") as archive:
                archive.writestr("one", b"1")
                archive.writestr("two", b"2")
            helpers["MAX_ARCHIVE_MEMBERS"] = 1
            with self.assertRaisesRegex(
                helpers["ReleaseWorkflowError"], "member-count limit"
            ):
                preflight_zip(too_many)

            helpers["MAX_ARCHIVE_MEMBERS"] = 16
            helpers["MAX_ARCHIVE_PATH_BYTES"] = 8
            long_path = root / "long-path.zip"
            with ZipFile(long_path, "w") as archive:
                archive.writestr("ninebytes", b"1")
            with self.assertRaisesRegex(
                helpers["ReleaseWorkflowError"], "metadata is unsupported"
            ):
                preflight_zip(long_path)

            helpers["MAX_ARCHIVE_PATH_BYTES"] = 1024
            helpers["MAX_ARCHIVE_MEMBER_BYTES"] = 8
            size_bomb = root / "size-bomb.zip"
            with ZipFile(size_bomb, "w") as archive:
                archive.writestr("payload", b"x" * 9)
            with self.assertRaisesRegex(
                helpers["ReleaseWorkflowError"], "member exceeds the size limit"
            ):
                preflight_zip(size_bomb)

        with self.assertRaisesRegex(
            helpers["ReleaseWorkflowError"], "exceeds its advertised size"
        ):
            helpers["_hash_exact"](io.BytesIO(b"xy"), 1, "test member")

    def test_release_candidate_is_tested_before_tag_job(self):
        import yaml

        workflow = (
            REPO_ROOT / ".github/workflows/create-release-tag.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("verify-candidate:", workflow)
        self.assertIn("needs: verify-candidate", workflow)
        self.assertIn("scripts/verify_release_candidate.py", workflow)
        self.assertIn('--release-sha "$RELEASE_SHA"', workflow)
        self.assertNotIn("pytest -q", workflow)
        self.assertNotIn("bash scripts/packaging_smoke.sh", workflow)
        self.assertIn("uses: ./", workflow)
        self.assertIn("No successful CI push run found", workflow)
        self.assertIn("Require completed reviews since the previous release", workflow)
        self.assertGreaterEqual(
            workflow.count("scripts/audit_release_reviews.sh"), 2
        )
        self.assertIn("Main advanced before the final review audit", workflow)
        self.assertGreaterEqual(
            workflow.count("scripts/release_changelog.py"), 2
        )
        self.assertIn('--ref "$RELEASE_TAG"', workflow)
        self.assertLess(workflow.index("verify-candidate:"), workflow.index("\n  tag:"))
        jobs = yaml.safe_load(workflow)["jobs"]
        for job_name in ("verify-candidate", "revalidate-release-state"):
            self.assertEqual(jobs[job_name]["permissions"]["issues"], "read")
            self.assertEqual(
                jobs[job_name]["permissions"]["pull-requests"], "read"
            )
        self.assertEqual(
            jobs["tag"]["permissions"],
            {
                "actions": "read",
                "contents": "write",
                "issues": "read",
                "pull-requests": "read",
            },
        )
        self.assertEqual(
            jobs["dispatch-publication"]["permissions"],
            {"actions": "write", "contents": "read"},
        )
        tag_script = "\n".join(
            str(step.get("run", "")) for step in jobs["tag"]["steps"]
        )
        snapshot_program = yaml.safe_load(workflow)["env"]["REVIEW_STATE_PROGRAM"]
        compile(snapshot_program, "<review-state-program>", "exec")
        self.assertIn("reviewThreads(first:100,after:$endCursor)", snapshot_program)
        self.assertIn("fullDatabaseId lastEditedAt", snapshot_program)
        self.assertIn('"repository_id": repository_id', snapshot_program)
        self.assertIn("SEMANTIC_REVIEW_ROSTER_GIST_ID", snapshot_program)
        self.assertIn(
            "G_kwDOAVZrFNoAIDBjYWVkYjc5OGQxNjhiOTc0ZjlkOWZiNjNjMzc3Zjcz",
            snapshot_program,
        )
        self.assertIn("parse_semantic_review_roster", snapshot_program)
        self.assertIn("def public_gist_json(endpoint):", snapshot_program)
        self.assertIn("http.client.HTTPSConnection", snapshot_program)
        self.assertNotIn('"Authorization"', snapshot_program)
        self.assertIn(
            'GITHUB_REST_API_VERSION = "2022-11-28"', snapshot_program
        )
        self.assertIn(
            "Independent-beneficial-owners-attested: true", snapshot_program
        )
        self.assertIn(
            "Owner-exclusive-mutation-authority-attested: true",
            snapshot_program,
        )
        self.assertIn(
            "normalize_semantic_roster_gist",
            snapshot_program,
        )
        self.assertIn(
            "Semantic review roster gist changed during collection",
            snapshot_program,
        )
        self.assertIn(
            'permission_record.get("permission") != "read"',
            snapshot_program,
        )
        self.assertIn(
            "Semantic roster reviewer is not read-only",
            snapshot_program,
        )
        self.assertIn(
            'f"repos/{repository}/collaborators?per_page=100"', snapshot_program
        )
        self.assertIn(
            "Repository mutation authority is not owner-exclusive",
            snapshot_program,
        )
        self.assertIn(
            '"repository_mutation_authority": repository_mutation_authority',
            snapshot_program,
        )
        self.assertIn(
            '"semantic_review_authority": semantic_review_authority',
            snapshot_program,
        )
        self.assertIn(
            'review["last_edited_at"] = review_edit_times[review["id"]]',
            snapshot_program,
        )
        self.assertIn("collaborators/{encoded_login}/permission", snapshot_program)
        self.assertIn('submitted_at = review.get("submitted_at")', snapshot_program)
        self.assertIn('created_at = comment.get("created_at")', snapshot_program)
        self.assertEqual(
            jobs["revalidate-release-state"]["outputs"]["review-state-digest"],
            "${{ steps.mutable-state.outputs.review-state-digest }}",
        )
        self.assertEqual(
            jobs["revalidate-release-state"]["outputs"][
                "semantic-review-valid-until"
            ],
            "${{ steps.mutable-state.outputs.semantic-review-valid-until }}",
        )
        mutable_state = next(
            step
            for step in jobs["revalidate-release-state"]["steps"]
            if step.get("id") == "mutable-state"
        )["run"]
        snapshot_before = mutable_state.index("review_state_before=")
        semantic_audit = mutable_state.index("bash scripts/audit_release_reviews.sh")
        snapshot_after = mutable_state.index("review_state_digest=")
        idempotent_branch = mutable_state.index('if [[ -z "$existing_tag" ]]')
        self.assertLess(snapshot_before, semantic_audit)
        self.assertLess(semantic_audit, snapshot_after)
        self.assertLess(snapshot_after, idempotent_branch)
        self.assertIn("changed during the semantic audit", mutable_state)
        self.assertIn("--format expiry", mutable_state)
        self.assertIn("semantic-review-valid-until=", mutable_state)
        self.assertNotIn("scripts/", tag_script)
        self.assertNotIn("python3 scripts/", tag_script)
        self.assertGreaterEqual(tag_script.count('"$REVIEW_STATE_PROGRAM"'), 3)
        self.assertGreaterEqual(tag_script.count("require_semantic_review_fresh"), 4)
        self.assertIn("now_epoch + 300 >= expiry_epoch", tag_script)
        self.assertIn("timeout --signal=KILL 60s", tag_script)
        self.assertGreaterEqual(
            tag_script.count('cd "$clean_python_cwd" && python3 -I -c'),
            3,
        )
        first_snapshot = tag_script.index("current_review_state_digest=")
        idempotent_return = tag_script.index('if [[ -n "$existing_tag" ]]')
        final_snapshot = tag_script.rindex("current_review_state_digest=")
        tag_mutation = tag_script.index('git tag "$RELEASE_TAG" "$RELEASE_SHA"')
        self.assertLess(first_snapshot, idempotent_return)
        self.assertLess(idempotent_return, final_snapshot)
        self.assertLess(final_snapshot, tag_mutation)
        self.assertIn("gh auth setup-git", tag_script)
        self.assertIn("credential.https://github.com.helper", tag_script)

    @unittest.skipIf(os.name == "nt", "workflow snapshot harness is POSIX-only")
    def test_release_review_snapshot_is_stable_and_sensitive_to_review_state(self):
        import yaml

        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/create-release-tag.yml").read_text(
                encoding="utf-8"
            )
        )
        program = workflow["env"]["REVIEW_STATE_PROGRAM"]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repository = root / "repository"
            repository.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=repository,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Review Snapshot Test"],
                cwd=repository,
                check=True,
            )
            tracked = repository / "tracked.txt"
            tracked.write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.txt"], cwd=repository, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=repository, check=True)
            subprocess.run(["git", "tag", "v0.10.0"], cwd=repository, check=True)
            previous_sha = subprocess.check_output(
                ["git", "rev-parse", "v0.10.0^{commit}"],
                cwd=repository,
                text=True,
            ).strip()
            tracked.write_text("release\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "release"], cwd=repository, check=True)
            release_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=repository, text=True
            ).strip()

            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake_gh = bin_dir / "gh"
            fake_gh.write_text(
                """#!/usr/bin/env python3
import json
import os
import sys

endpoint = sys.argv[2]
sha = os.environ["FAKE_RELEASE_SHA"]
previous_sha = os.environ["FAKE_PREVIOUS_SHA"]
actor = {"id": 199175422, "login": "codex[bot]", "type": "Bot"}
if endpoint == "graphql" and any("fullDatabaseId" in item for item in sys.argv):
    edited = os.environ["FAKE_REVIEW_EDIT"] or None
    payload = {"data": {"repository": {"pullRequest": {
        "reviews": {"nodes": [{
            "fullDatabaseId": "301", "lastEditedAt": edited,
        }], "pageInfo": {
            "hasNextPage": False, "endCursor": None,
        }},
    }}}}
elif endpoint == "graphql":
    payload = {"data": {"repository": {"pullRequest": {
        "reviewDecision": "REVIEW_REQUIRED",
        "reviewThreads": {"nodes": [], "pageInfo": {
            "hasNextPage": False, "endCursor": None,
        }},
    }}}}
elif endpoint.startswith("repos/owner/repository/releases?per_page=100"):
    payload = [{
        "id": 10,
        "tag_name": "v0.10.0",
        "draft": False,
        "prerelease": False,
        "immutable": True,
        "published_at": "2026-08-17T00:00:00Z",
    }]
elif endpoint.startswith("repos/owner/repository/actions/workflows/publish.yml/runs"):
    title = f"publish:v0.10.0@{previous_sha}:alias=v0.10:resume="
    payload = {"total_count": 1, "workflow_runs": [{
        "id": 25274602544,
        "name": title,
        "path": ".github/workflows/publish.yml",
        "display_title": title,
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
        "head_sha": previous_sha,
        "head_branch": "v0.10.0",
        "run_attempt": 1,
        "workflow_id": 270075259,
        "repository": {"full_name": "owner/repository"},
        "head_repository": {"full_name": "owner/repository"},
        "created_at": "2026-08-17T00:00:00Z",
        "updated_at": "2026-08-17T01:00:00Z",
        "html_url": (
            "https://github.com/owner/repository/actions/runs/25274602544"
        ),
    }]}
elif endpoint == "repos/owner/repository/actions/workflows/publish.yml":
    payload = {
        "id": 270075259,
        "name": "Promote verified release",
        "path": ".github/workflows/publish.yml",
        "state": "active",
    }
elif endpoint.startswith("repos/owner/repository/commits/") and "/pulls?per_page=100" in endpoint:
    payload = [{"number": 17}]
elif endpoint.startswith("repos/owner/repository/commits/"):
    payload = {"sha": sha}
elif endpoint == "repos/owner/repository":
    payload = {
        "id": 501,
        "owner": {"id": 101, "login": "owner", "type": "User"},
    }
elif endpoint == "repos/owner/repository/pulls/17":
    payload = {
        "number": 17,
        "state": "closed",
        "merged_at": "2026-08-18T00:00:00Z",
        "user": {"id": 101, "login": "owner", "type": "User"},
        "head": {"sha": sha},
        "base": {
            "ref": "main",
            "repo": {"full_name": "owner/repository"},
        },
        "merge_commit_sha": sha,
        "requested_reviewers": [],
        "requested_teams": [],
    }
elif endpoint.startswith("repos/owner/repository/pulls/17/reviews"):
    payload = [{
        "id": 301,
        "state": "COMMENTED",
        "submitted_at": os.environ["FAKE_REVIEW_TIME"],
        "commit_id": sha,
        "body": os.environ["FAKE_REVIEW_BODY"],
        "user": actor,
    }]
elif endpoint.startswith("repos/owner/repository/issues/17/comments"):
    payload = []
else:
    raise SystemExit(f"unexpected endpoint: {endpoint}")
print(json.dumps(payload, separators=(",", ":")))
""",
                encoding="utf-8",
            )
            fake_gh.chmod(0o700)
            environment = dict(os.environ)
            environment.update(
                {
                    "PATH": f"{bin_dir}{os.pathsep}{environment['PATH']}",
                    "GITHUB_WORKSPACE": str(repository),
                    "RUNNER_TEMP": str(root),
                    "FAKE_RELEASE_SHA": release_sha,
                    "FAKE_PREVIOUS_SHA": previous_sha,
                    "FAKE_REVIEW_BODY": "Codex Review: Didn't find any major issues.",
                    "FAKE_REVIEW_EDIT": "",
                    "FAKE_REVIEW_TIME": "2026-08-18T12:00:00Z",
                }
            )

            command = [
                sys.executable,
                "-I",
                "-c",
                program,
                release_sha,
                CURRENT_TAG,
                "owner/repository",
            ]
            first = subprocess.run(
                command,
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            second = subprocess.run(
                command,
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertRegex(first, r"^[0-9a-f]{64}$")
            self.assertEqual(first, second)

            environment["FAKE_REVIEW_BODY"] = "Codex Review: blocking issue."
            changed = subprocess.run(
                command,
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertNotEqual(changed, first)

            environment["FAKE_REVIEW_BODY"] = (
                "Codex Review: Didn't find any major issues."
            )
            environment["FAKE_REVIEW_TIME"] = "2026-08-18T12:00:01Z"
            retimed = subprocess.run(
                command,
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertNotEqual(retimed, first)

            environment["FAKE_REVIEW_TIME"] = "2026-08-18T12:00:00Z"
            environment["FAKE_REVIEW_EDIT"] = "2026-08-18T12:00:01.1Z"
            edited = subprocess.run(
                command,
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertNotEqual(edited, first)

    def test_action_and_container_install_complete_public_extras(self):
        action = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("[schema,yaml]", action)
        self.assertNotIn(".[schema,yaml]", dockerfile)
        self.assertIn("COPY scripts/requirements/action.lock", dockerfile)
        self.assertNotIn("python -m pip", dockerfile)
        self.assertEqual(dockerfile.count("python -I -m pip"), 6)
        self.assertIn("python -I -m pip download", dockerfile)
        self.assertIn("--index-url https://pypi.org/simple", dockerfile)
        self.assertGreaterEqual(dockerfile.count("--isolated"), 5)
        self.assertGreaterEqual(dockerfile.count("--require-hashes"), 2)
        self.assertGreaterEqual(dockerfile.count("--only-binary=:all:"), 2)
        self.assertIn("--requirement /locks/action.lock", dockerfile)
        self.assertIn("--no-index", dockerfile)
        self.assertIn("--no-deps", dockerfile)
        self.assertIn("--no-build-isolation", dockerfile)
        self.assertEqual(dockerfile.count("ENV SOURCE_DATE_EPOCH=1795737599"), 3)
        for volatile_path in (
            "/var/cache/ldconfig/aux-cache",
            "/var/log/apt/history.log",
            "/var/log/apt/term.log",
            "/var/log/dpkg.log",
        ):
            self.assertIn(volatile_path, dockerfile)
        self.assertIn("git config --system --add safe.directory /repo", dockerfile)
        self.assertRegex(dockerfile, r"(?m)^USER\s+boundver\s*$")
        self.assertIn("scripts/install_locked_tools.py\" action", action)
        self.assertIn("--no-index --no-deps", action)
        self.assertIn("--no-build-isolation", action)
        lock = (REPO_ROOT / "scripts/requirements/action.lock").read_text(
            encoding="utf-8"
        )
        for dependency in (
            "attrs",
            "jsonschema",
            "jsonschema-specifications",
            "PyYAML",
            "referencing",
            "rpds-py",
            "tomli",
            "typing-extensions",
            "pip",
            "setuptools",
            "wheel",
        ):
            self.assertRegex(lock, rf"(?mi)^{dependency}==")
        self.assertIn("--require-hashes", lock)
        self.assertIn("--only-binary :all:", lock)
        self.assertRegex(lock, r"--hash=sha256:[0-9a-f]{64}")

        releasing = (REPO_ROOT / "docs/RELEASING.md").read_text(encoding="utf-8")
        self.assertIn("pip's secure-install model", releasing)
        self.assertIn("checked-in SHA-256", releasing)
        self.assertIn("immutable Debian snapshot", releasing)

    def test_public_brand_assets_and_native_marketplace_badge_are_consistent(self):
        import xml.etree.ElementTree as ET

        action = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
        self.assertEqual(action["branding"], {"icon": "layers", "color": "purple"})

        brand = REPO_ROOT / "assets" / "brand"
        logo_svg = (brand / "logo.svg").read_text(encoding="utf-8")
        self.assertIn('viewBox="0 -3 72 72"', logo_svg)
        self.assertIn("#6674f8", logo_svg)
        self.assertIn("#08b8d1", logo_svg)
        self.assertIn(
            "C54 25.5 46 29.5 46 32c0 2.5 9 6.5 9 15.5",
            logo_svg,
        )
        for forbidden in ("gradient", "<filter", "<image", "stroke=", "data:"):
            self.assertNotIn(forbidden, logo_svg.lower())

        namespace = {"svg": "http://www.w3.org/2000/svg"}
        canonical_paths = [
            path.attrib["d"]
            for path in ET.fromstring(logo_svg).findall("svg:path", namespace)
        ]
        self.assertEqual(len(canonical_paths), 2)
        for name in ("logo-light.svg", "logo-dark.svg"):
            with self.subTest(asset=name):
                text = (brand / name).read_text(encoding="utf-8")
                paths = ET.fromstring(text).findall("svg:path", namespace)
                self.assertEqual([path.attrib["d"] for path in paths], canonical_paths)
                self.assertEqual(
                    [path.attrib["fill"] for path in paths],
                    ["#6674f8", "#08b8d1"],
                )

        for name, fill in (
            ("logo-mono-dark.svg", "#111936"),
            ("logo-mono-light.svg", "#ffffff"),
        ):
            with self.subTest(asset=name):
                text = (brand / name).read_text(encoding="utf-8")
                paths = ET.fromstring(text).findall("svg:path", namespace)
                self.assertEqual([path.attrib["d"] for path in paths], canonical_paths)
                self.assertEqual([path.attrib["fill"] for path in paths], [fill, fill])

        for name in ("boundver-lockup.svg", "boundver-lockup-dark.svg"):
            with self.subTest(asset=name):
                text = (brand / name).read_text(encoding="utf-8")
                self.assertIn(">Boundver</text>", text)
                self.assertIn("#6674f8", text)
                self.assertIn("#08b8d1", text)
                for forbidden in ("gradient", "<filter", "data:"):
                    self.assertNotIn(forbidden, text.lower())

        small_svg = (brand / "logo-small.svg").read_bytes()
        self.assertIn(
            b"C25 12.5 21.5 14.7 21.5 16s4.5 3.5 4.5 6.7",
            small_svg,
        )
        favicon_svg = (brand / "favicon.svg").read_text(encoding="utf-8")
        self.assertIn('viewBox="0 0 34 32"', favicon_svg)
        self.assertIn("#6674f8", favicon_svg)
        self.assertIn("#08b8d1", favicon_svg)
        small_paths = ET.fromstring(small_svg).findall("svg:path", namespace)
        favicon_paths = ET.fromstring(favicon_svg).findall("svg:path", namespace)
        self.assertEqual(
            [path.attrib["d"] for path in favicon_paths],
            [path.attrib["d"] for path in small_paths],
        )

        self.assertEqual(
            (REPO_ROOT / "docs/assets/logo.svg").read_bytes(),
            (brand / "logo.svg").read_bytes(),
        )
        self.assertEqual(
            (REPO_ROOT / "docs/assets/logo-small.svg").read_bytes(),
            small_svg,
        )
        self.assertEqual(
            (REPO_ROOT / "docs/assets/favicon.svg").read_bytes(),
            (brand / "favicon.svg").read_bytes(),
        )

        for svg_path in (
            *brand.rglob("*.svg"),
            *(REPO_ROOT / "docs/assets").glob("*.svg"),
        ):
            with self.subTest(asset=svg_path.relative_to(REPO_ROOT).as_posix()):
                self.assertNotIn("\ufffd", svg_path.read_text(encoding="utf-8"))

        for relative, dimensions, max_bytes in (
            ("assets/brand/logo-64.png", (64, 64), 50_000),
            ("assets/brand/logo-128.png", (128, 128), 100_000),
            ("assets/brand/logo-256.png", (256, 256), 150_000),
            ("assets/brand/logo-512.png", (512, 512), 200_000),
            ("assets/brand/logo-1024.png", (1024, 1024), 500_000),
            ("assets/brand/favicon-16x16.png", (16, 16), 20_000),
            ("assets/brand/favicon-32x32.png", (32, 32), 20_000),
            ("assets/brand/favicon-48x48.png", (48, 48), 20_000),
            ("assets/brand/legacy/logo-pre-boundary-notch.png", (512, 512), 200_000),
            ("assets/brand/previews/backgrounds.png", (1200, 640), 1_000_000),
            ("assets/brand/previews/grayscale.png", (1000, 500), 1_000_000),
            ("assets/brand/previews/lockups.png", (1200, 640), 1_000_000),
            ("assets/brand/previews/monochrome.png", (1000, 500), 1_000_000),
            ("assets/brand/previews/sizes.png", (1200, 320), 1_000_000),
            ("docs/assets/logo.png", (512, 512), 200_000),
            ("docs/assets/favicon-16x16.png", (16, 16), 20_000),
            ("docs/assets/favicon-32x32.png", (32, 32), 20_000),
            ("docs/assets/favicon-48x48.png", (48, 48), 20_000),
            ("docs/assets/social-preview.png", (1280, 640), 1_000_000),
        ):
            with self.subTest(asset=relative):
                payload = (REPO_ROOT / relative).read_bytes()
                self.assertLess(len(payload), max_bytes)
                self.assertEqual(payload[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(payload[12:16], b"IHDR")
                actual = (
                    int.from_bytes(payload[16:20], "big"),
                    int.from_bytes(payload[20:24], "big"),
                )
                self.assertEqual(actual, dimensions)
                self.assertEqual(payload[24], 8)
                self.assertIn(payload[25], {2, 6})
                self.assertEqual(payload[28], 0)
                if "previews/" not in relative and "social-preview" not in relative:
                    self.assertEqual(payload[25], 6)

        self.assertEqual(
            (REPO_ROOT / "docs/assets/logo.png").read_bytes(),
            (brand / "logo-512.png").read_bytes(),
        )
        for size in (16, 32, 48):
            self.assertEqual(
                (REPO_ROOT / f"docs/assets/favicon-{size}x{size}.png").read_bytes(),
                (brand / f"favicon-{size}x{size}.png").read_bytes(),
            )

        mkdocs = yaml.safe_load((REPO_ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
        self.assertEqual(mkdocs["theme"]["logo"], "assets/logo-small.svg")
        self.assertEqual(mkdocs["theme"]["favicon"], "assets/favicon.svg")
        override = (REPO_ROOT / "docs/overrides/main.html").read_text(encoding="utf-8")
        for favicon in (
            "assets/favicon-48x48.png",
            "assets/favicon-32x32.png",
            "assets/favicon-16x16.png",
        ):
            self.assertIn(favicon, override)

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("https://yzm1.github.io/boundver/assets/logo.png", readme)
        self.assertIn("https://gitlab.com/boundver-project/boundver", readme)
        brand_readme = (brand / "README.md").read_text(encoding="utf-8")
        for contract in (
            "#6674F8",
            "#08B8D1",
            "32px",
            "logo-small.svg",
            "2.5 viewBox units",
        ):
            self.assertIn(contract, brand_readme)

    def test_container_and_sdist_exclude_repository_only_material(self):
        import datetime
        import re

        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
        manifest = (REPO_ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        smoke = (REPO_ROOT / "scripts/packaging_smoke.sh").read_text(
            encoding="utf-8"
        )
        base = (
            "python:3.12.16-slim-trixie@"
            "sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b"
        )
        self.assertEqual(dockerfile.count(f"FROM {base}"), 3)
        snapshot = (REPO_ROOT / "scripts/minimal_git/snapshot.sh").read_text(encoding="utf-8")
        self.assertIn(
            "# http://snapshot.debian.org/archive/debian/20261123T000000Z",
            snapshot,
        )
        self.assertIn(
            "# http://snapshot.debian.org/archive/debian-security/20261123T000000Z",
            snapshot,
        )
        snapshot_stamps = re.findall(
            r"https://snapshot\.debian\.org/archive/(debian|debian-security)/"
            r"(\d{8}T\d{6}Z)",
            snapshot,
        )
        self.assertCountEqual(
            snapshot_stamps,
            [
                ("debian", "20261126T235959Z"),
                ("debian-security", "20261204T051318Z"),
            ],
        )
        # Keep the reproducible build epoch anchored to the main archive.
        snapshot_time = datetime.datetime.strptime(
            dict(snapshot_stamps)["debian"], "%Y%m%dT%H%M%SZ"
        ).replace(tzinfo=datetime.timezone.utc)
        epoch = re.search(r"(?m)^ENV SOURCE_DATE_EPOCH=(\d+)$", dockerfile)
        self.assertIsNotNone(epoch)
        self.assertEqual(int(epoch.group(1)), int(snapshot_time.timestamp()))
        self.assertGreaterEqual(snapshot.count("grep -Fqx"), 2)
        self.assertIn('Acquire::Check-Valid-Until "false"', snapshot)
        self.assertIn("apt-get upgrade -y", dockerfile)
        self.assertIn("ARG GIT_SOURCE_VERSION=1:2.50.2", dockerfile)
        self.assertIn("/packages/git-minimal.deb", dockerfile)
        self.assertIn("sha256sum -c SHA256SUMS", dockerfile)
        self.assertIn("/usr/share/licenses/git/COPYING", dockerfile)
        self.assertIn(
            "python -I -m pip uninstall --yes pip setuptools wheel",
            dockerfile,
        )
        self.assertIn("find / -xdev -type f -perm /6000 -exec chmod a-s {} +", dockerfile)
        self.assertNotIn("COPY . .", dockerfile)
        self.assertIn("COPY src ./src", dockerfile)
        for ignored in ("tests/", "scripts/*", ".github/"):
            self.assertIn(ignored, dockerignore)
        for credential in (
            ".netrc",
            "_netrc",
            ".git-credentials",
            ".ssh/",
            ".aws/",
            ".azure/",
            ".config/gcloud/",
            ".kube/",
            "id_rsa",
            "id_ed25519",
            "*.p12",
            "*.pfx",
            "*.jks",
            "*.keystore",
            "*.kdbx",
            "terraform.tfstate",
            "*.tfvars",
        ):
            self.assertIn(credential, dockerignore)
        self.assertIn("!scripts/requirements/action.lock", dockerignore)
        for source_input in ("audit.py", "build.sh", "snapshot.sh", "README.md", "git-release-key.gpg"):
            self.assertIn(f"!scripts/minimal_git/{source_input}", dockerignore)
        self.assertNotIn("recursive-include tests", manifest)
        self.assertIn("exclude docs/RELEASING.md", manifest)
        for site_only_doc in (
            "documentation-style.md",
            "hashing-contract.md",
            "specification.md",
            "support.md",
        ):
            self.assertIn(f"exclude docs/{site_only_doc}", manifest)
            self.assertIn(f'docs/{site_only_doc}"', smoke)
        for internal_assurance_path in (
            "docs/design/obligation-survey-method.md",
            "docs/design/obligation-survey-reply.md",
            "docs/design/obligation-survey-reply-2.md",
            "docs/design/testing-obligations.md",
            "spec/mutants.json",
            "spec/release-mutations.json",
            "spec/testing-obligations.json",
            "spec/test-tiers.json",
        ):
            self.assertIn(f"exclude {internal_assurance_path}", manifest)
            self.assertIn(f'{internal_assurance_path}"', smoke)
        contributing = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        homepage = (REPO_ROOT / "docs" / "index.md").read_text(encoding="utf-8")
        self.assertIn(
            "https://yzm1.github.io/boundver/documentation-style/",
            contributing,
        )
        self.assertIn(
            "https://yzm1.github.io/boundver/specification/",
            homepage,
        )
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(
            "https://github.com/yzm1/boundver/blob/main/docs/RELEASING.md",
            readme,
        )
        self.assertIn(
            "https://github.com/yzm1/boundver/blob/main/CONTRIBUTING.md",
            readme,
        )
        self.assertIn(
            "https://github.com/yzm1/boundver/blob/main/CHANGELOG.md",
            readme,
        )
        self.assertNotIn("(docs/RELEASING.md)", readme)
        self.assertNotIn("(CONTRIBUTING.md)", readme)
        self.assertNotIn("(CHANGELOG.md)", readme)
        self.assertIn("sdist contains repository-only material", smoke)
        for excluded in ("tests", "scripts", ".github", "Dockerfile", "action.yml"):
            self.assertIn(excluded, smoke)

    def test_ci_executes_docker_and_all_published_pre_commit_hooks(self):
        import yaml

        jobs = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        )["jobs"]
        action_review = next(
            step
            for step in jobs["action"]["steps"]
            if step.get("id") == "boundver-review"
        )
        self.assertEqual(action_review["with"]["base"], "HEAD")
        self.assertEqual(action_review["with"]["target"], "HEAD")
        public = jobs["public-installations"]
        self.assertEqual(
            public["strategy"]["matrix"]["os"],
            ["ubuntu-latest"],
        )
        script = "\n".join(
            str(step.get("run", "")) for step in public["steps"]
        )
        self.assertIn(
            "python -I -m pre_commit try-repo . boundver-verify --all-files",
            script,
        )
        self.assertIn("boundver-verify-push", script)
        self.assertIn("--hook-stage pre-push", script)
        self.assertIn(
            "python -I -m pre_commit try-repo . boundver-generate --all-files",
            script,
        )
        self.assertIn("git diff --exit-code -- boundary.lock.json", script)
        self.assertIn("docker build", script)
        self.assertIn("verify --source head --facets exact", script)

    def test_ci_uses_an_orthogonal_supported_runtime_matrix(self):
        import yaml

        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        )
        matrix = workflow["jobs"]["test"]["strategy"]["matrix"]
        self.assertEqual(
            matrix["include"],
            [
                {"os": "ubuntu-latest", "python-version": "3.10"},
                {"os": "ubuntu-latest", "python-version": "3.11"},
                {"os": "ubuntu-latest", "python-version": "3.12"},
                {"os": "ubuntu-latest", "python-version": "3.13"},
                {"os": "ubuntu-latest", "python-version": "3.14"},
                {"os": "windows-latest", "python-version": "3.12"},
                {"os": "macos-15", "python-version": "3.12"},
            ],
        )
        self.assertEqual(
            workflow["jobs"]["action"]["strategy"]["matrix"]["include"],
            [
                {"os": "ubuntu-latest", "python-version": "3.12"},
            ],
        )

    def test_ci_paid_runner_budget_is_bounded(self):
        import itertools
        import yaml

        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        )
        paid_minutes = {"windows-latest": 0, "macos-15": 0, "macos-15-intel": 0}
        paid_jobs = {name: 0 for name in paid_minutes}
        self.assertEqual(workflow["jobs"]["test"]["needs"], "preflight")
        self.assertIn("ready_for_review", workflow[True]["pull_request"]["types"])
        self.assertIn("converted_to_draft", workflow[True]["pull_request"]["types"])
        self.assertTrue(workflow["concurrency"]["cancel-in-progress"])
        self.assertEqual(workflow["concurrency"]["group"], "ci-${{ github.ref }}")
        self.assertEqual(
            " ".join(workflow["jobs"]["test"]["if"].split()),
            "github.event_name != 'schedule' && "
            "(github.event_name != 'pull_request' || github.event.pull_request.draft == false)",
        )
        for job_name in ("exhaustive", "mutation"):
            job = workflow["jobs"][job_name]
            self.assertEqual(set(job["needs"]), {"preflight", "test"})
            self.assertEqual(
                " ".join(job["if"].split()),
                "always() && needs.preflight.result == 'success' && "
                "github.event_name != 'pull_request' && "
                "(github.event_name == 'schedule' || needs.test.result == 'success')",
            )
        preflight = workflow["jobs"]["preflight"]
        self.assertEqual(preflight["runs-on"], "ubuntu-latest")
        self.assertLessEqual(preflight["timeout-minutes"], 20)
        self.assertTrue(any(
            step.get("run") == "python -I scripts/lock_release_tools.py check"
            for step in preflight["steps"]
        ))
        self.assertTrue(any(
            step.get("run") == "python -I scripts/check_security_policy_expiry.py"
            for step in preflight["steps"]
        ))
        for job in workflow["jobs"].values():
            runner = job.get("runs-on")
            timeout = job.get("timeout-minutes")
            self.assertIs(type(timeout), int)
            matrix = job.get("strategy", {}).get("matrix", {})
            runners: list[str]
            if runner == "${{ matrix.os }}":
                runners = [row["os"] for row in matrix.get("include", [])]
                axes = {
                    key: value
                    for key, value in matrix.items()
                    if key != "include"
                }
                if axes:
                    names = list(axes)
                    runners.extend(
                        row[names.index("os")]
                        for row in itertools.product(*(axes[name] for name in names))
                    )
            else:
                self.assertFalse(matrix, "Static runners must not hide matrix fan-out")
                runners = [runner]
            for selected in runners:
                self.assertIn(
                    selected,
                    {"ubuntu-latest", "windows-latest", "macos-15"},
                    "New runner labels require an explicit budget review",
                )
                if selected in paid_jobs:
                    paid_jobs[selected] += 1
                    paid_minutes[selected] += timeout

        self.assertEqual(paid_jobs["windows-latest"], 1)
        self.assertEqual(paid_jobs["macos-15"], 1)
        self.assertEqual(paid_jobs["macos-15-intel"], 0)
        self.assertLessEqual(paid_minutes["windows-latest"], 45)
        self.assertLessEqual(paid_minutes["macos-15"], 45)

    def test_ci_lints_undefined_names_and_unused_code_without_auto_fixing(self):
        workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("python -I -m ruff check src tests scripts", workflow)
        self.assertNotIn("ruff check --fix", workflow)
        project = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('ruff==0.16.5', project)
        self.assertIn('select = ["F"]', project)

    def test_workflows_do_not_persist_checkout_credentials(self):
        import yaml

        for relative in (
            ".github/workflows/ci.yml",
            ".github/workflows/codeql.yml",
            ".github/workflows/create-release-tag.yml",
            ".github/workflows/publish.yml",
            ".github/workflows/advance-release-alias.yml",
            ".github/workflows/publish-container.yml",
        ):
            with self.subTest(workflow=relative):
                workflow = yaml.safe_load(
                    (REPO_ROOT / relative).read_text(encoding="utf-8")
                )
                if relative.endswith("ci.yml"):
                    self.assertEqual(workflow["permissions"], {"contents": "read"})
                checkout_count = 0
                for job in workflow["jobs"].values():
                    for step in job.get("steps", []):
                        if str(step.get("uses", "")).startswith("actions/checkout@"):
                            checkout_count += 1
                            self.assertIs(
                                step.get("with", {}).get("persist-credentials"),
                                False,
                            )
                self.assertGreater(checkout_count, 0)

    def test_codeql_preserves_exact_commit_analysis(self):
        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/codeql.yml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(
            workflow["concurrency"]["group"],
            "codeql-${{ github.event_name }}-${{ github.sha }}",
        )
        self.assertIs(workflow["concurrency"]["cancel-in-progress"], False)
        analyze = workflow["jobs"]["analyze"]
        self.assertEqual(
            analyze["permissions"],
            {"contents": "read", "security-events": "write"},
        )
        self.assertEqual(analyze["timeout-minutes"], 45)
        init = next(
            step
            for step in analyze["steps"]
            if str(step.get("uses", "")).startswith("github/codeql-action/init@")
        )
        self.assertEqual(init["with"]["languages"], "python")
        self.assertEqual(init["with"]["queries"], "security-extended")

    def test_every_executing_github_job_has_an_explicit_wall_clock_limit(self):
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
            workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
            for job_name, job in workflow.get("jobs", {}).items():
                if "uses" in job:
                    # Reusable-workflow callers inherit limits from their jobs.
                    continue
                with self.subTest(workflow=path.name, job=job_name):
                    timeout = job.get("timeout-minutes")
                    self.assertIs(type(timeout), int)
                    self.assertGreater(timeout, 0)
                    extended_candidate = (path.name, job_name) in {
                        ("create-release-tag.yml", "verify-candidate"),
                        ("publish.yml", "verify-release"),
                    }
                    self.assertLessEqual(timeout, 360 if extended_candidate else 120)
                    if extended_candidate:
                        self.assertEqual(job["runs-on"], "ubuntu-latest")

    def test_privileged_release_workflows_pin_git_and_github_transport(self):
        import yaml

        expected = {
            "BASH_ENV": "",
            "CDPATH": "",
            "ENV": "",
            "GCM_INTERACTIVE": "never",
            "GLOBIGNORE": "",
            "GH_HOST": "github.com",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
        }
        for relative in (
            ".github/workflows/create-release-tag.yml",
            ".github/workflows/publish.yml",
            ".github/workflows/advance-release-alias.yml",
            ".github/workflows/publish-container.yml",
        ):
            with self.subTest(workflow=relative):
                workflow = yaml.safe_load(
                    (REPO_ROOT / relative).read_text(encoding="utf-8")
                )
                for name, value in expected.items():
                    self.assertEqual(workflow["env"][name], value)

    def test_container_publication_is_serialized_per_exact_tag(self):
        import yaml

        workflow = yaml.safe_load(
            (REPO_ROOT / ".github/workflows/publish-container.yml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            workflow["concurrency"]["group"],
            "boundver-release-container-${{ inputs.release_tag }}",
        )
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])

    def test_container_vulnerability_policy_is_pinned_expiring_and_fail_closed(self):
        import datetime
        import yaml

        scanner = (
            "ghcr.io/aquasecurity/trivy@"
            "sha256:7cced7cae583819fc7806d4cbc0dbbc7cad18b99f7d3e235192e6da8c091045c"
        )
        for relative in (
            ".github/workflows/ci.yml",
            ".github/workflows/publish-container.yml",
        ):
            workflow = (REPO_ROOT / relative).read_text(encoding="utf-8")
            run_blocks = [
                step["run"]
                for job in yaml.safe_load(workflow)["jobs"].values()
                for step in job.get("steps", [])
                if "scan=(" in step.get("run", "")
            ]
            self.assertEqual(len(run_blocks), 1, relative)
            scan_script = run_blocks[0]
            # Pin the three permitted references in these trusted scripts:
            # one definition and three calls. Extra direct/alias array writes
            # require explicit review; this is not a general Bash analyser.
            without_comments = "\n".join(
                line for line in scan_script.splitlines()
                if not line.lstrip().startswith("#")
            )
            self.assertEqual(
                re.findall(r"(?<![A-Za-z0-9_./-])scan(?![A-Za-z0-9_./-])", without_comments),
                ["scan"] * 4,
                relative,
            )
            logical_lines = scan_script.replace("\\\n", " ").splitlines()
            invocations = [
                shlex.split(line)
                for line in logical_lines
                if line.strip().startswith('"${scan[@]}"')
            ]
            prefix = "/reports/$report_name" if "publish-container" in relative else "/reports"
            self.assertEqual(invocations, [
                ["${scan[@]}", "--format", "json", "--output", prefix + "/raw.json", "--show-suppressed", "--exit-code", "0"],
                ["${scan[@]}", "--ignore-unfixed", "--exit-code", "1", "--format", "json", "--output", prefix + "/fixable.json"],
                ["${scan[@]}", "--ignorefile", "/policy/.trivyignore.yaml", "--exit-code", "1",
                 "--vex", prefix + "/git-vex.json", "--show-suppressed", "--format", "json", "--output", prefix + "/scoped.json"],
            ], relative)
            self.assertEqual(scan_script.count("scan=("), 1, relative)
            shared_lines = []
            for line in scan_script.split("scan=(", 1)[1].splitlines():
                if line.strip() == ")":
                    break
                shared_lines.append(line)
            else:
                self.fail(f"{relative}: unterminated shared scan arguments")
            shared_arguments = shlex.split("\n".join(shared_lines))
            self.assertFalse(any(
                argument == flag or argument.startswith(flag + "=")
                for argument in shared_arguments
                for flag in ("--ignorefile", "--ignore-unfixed", "--vex")
            ), relative)
            with self.subTest(workflow=relative):
                self.assertIn(scanner, workflow)
                self.assertIn(
                    "--ignorefile /policy/.trivyignore.yaml --exit-code 1",
                    workflow,
                )
                self.assertIn("--ignore-unfixed --exit-code 1", workflow)
                self.assertIn("--severity HIGH,CRITICAL", workflow)

        ci_workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("--scanners misconfig,secret", ci_workflow)
        self.assertIn("--skip-dirs /workspace/.git", ci_workflow)
        for runtime_control in (
            "--network none",
            "--read-only",
            "--cap-drop ALL",
            "--security-opt no-new-privileges",
        ):
            self.assertGreaterEqual(ci_workflow.count(runtime_control), 2)

        container = (
            REPO_ROOT / ".github/workflows/publish-container.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("for platform in linux/amd64 linux/arm64", container)
        self.assertIn("Checkout the reviewed release-control commit", container)
        self.assertIn(
            '--volume "$GITHUB_WORKSPACE/.release-control:/policy:ro"',
            container,
        )
        self.assertNotIn('--volume "$GITHUB_WORKSPACE:/policy:ro"', container)
        self.assertIn(
            "python3 -I .release-control/scripts/check_security_policy_expiry.py",
            container,
        )
        self.assertEqual(yaml.safe_load(container)["env"]["RELEASE_TAG"], "${{ inputs.release_tag }}")
        self.assertIn(
            "python3 -I .release-control/scripts/prepare_oci_scan_layout.py",
            container,
        )
        self.assertIn(
            '--output "$RUNNER_TEMP/trivy-oci-scan"',
            container,
        )
        self.assertIn(
            "--input /scan/trivy-oci-scan/layout",
            container,
        )
        self.assertIn("selector=${platform//\\//-}.json", container)
        self.assertNotIn('--input "$archive"', container)
        self.assertNotIn('"${scan[@]}" --platform "$platform"', container)

        policy = yaml.safe_load(
            (REPO_ROOT / ".trivyignore.yaml").read_text(encoding="utf-8")
        )
        exceptions = policy["vulnerabilities"]
        identifiers = [entry["id"] for entry in exceptions]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertGreaterEqual(len(identifiers), 1)
        assessed_ids = {
            "CVE-2025-69720", "CVE-2026-16742", "CVE-2026-54369",
            "CVE-2026-76642", "CVE-2026-78408", "CVE-2026-78409",
            "CVE-2026-78410", "CVE-2026-9538", "CVE-2026-119373",
            "CVE-2026-119374", "CVE-2026-119379",
            "CVE-2026-107494", "CVE-2026-124709",
        }
        by_id = {entry["id"]: entry for entry in exceptions}
        # The development snapshot installs Debian's fixed Expat package;
        # the historical v0.16 recovery exception must not survive that update.
        self.assertNotIn("CVE-2026-77214", by_id)
        self.assertEqual(set(by_id), assessed_ids)
        self.assertEqual(sum(len(entry["purls"]) for entry in exceptions), 53)
        assessed_packages = {
            "CVE-2025-69720": [
                "pkg:deb/debian/libncursesw6",
                "pkg:deb/debian/libtinfo6",
                "pkg:deb/debian/ncurses-base",
                "pkg:deb/debian/ncurses-bin"
            ],
            "CVE-2026-119373": [
                "pkg:deb/debian/libsqlite3-0"
            ],
            "CVE-2026-119374": [
                "pkg:deb/debian/libsqlite3-0"
            ],
            "CVE-2026-119379": [
                "pkg:deb/debian/libsqlite3-0"
            ],
            "CVE-2026-16742": [
                "pkg:deb/debian/libsystemd0",
                "pkg:deb/debian/libudev1"
            ],
            "CVE-2026-54369": [
                "pkg:deb/debian/libacl1"
            ],
            "CVE-2026-76642": [
                "pkg:deb/debian/bsdutils",
                "pkg:deb/debian/libblkid1",
                "pkg:deb/debian/liblastlog2-2",
                "pkg:deb/debian/libmount1",
                "pkg:deb/debian/libsmartcols1",
                "pkg:deb/debian/libuuid1",
                "pkg:deb/debian/login",
                "pkg:deb/debian/mount",
                "pkg:deb/debian/util-linux"
            ],
            "CVE-2026-78408": [
                "pkg:deb/debian/bsdutils",
                "pkg:deb/debian/libblkid1",
                "pkg:deb/debian/liblastlog2-2",
                "pkg:deb/debian/libmount1",
                "pkg:deb/debian/libsmartcols1",
                "pkg:deb/debian/libuuid1",
                "pkg:deb/debian/login",
                "pkg:deb/debian/mount",
                "pkg:deb/debian/util-linux"
            ],
            "CVE-2026-78409": [
                "pkg:deb/debian/bsdutils",
                "pkg:deb/debian/libblkid1",
                "pkg:deb/debian/liblastlog2-2",
                "pkg:deb/debian/libmount1",
                "pkg:deb/debian/libsmartcols1",
                "pkg:deb/debian/libuuid1",
                "pkg:deb/debian/login",
                "pkg:deb/debian/mount",
                "pkg:deb/debian/util-linux"
            ],
            "CVE-2026-78410": [
                "pkg:deb/debian/bsdutils",
                "pkg:deb/debian/libblkid1",
                "pkg:deb/debian/liblastlog2-2",
                "pkg:deb/debian/libmount1",
                "pkg:deb/debian/libsmartcols1",
                "pkg:deb/debian/libuuid1",
                "pkg:deb/debian/login",
                "pkg:deb/debian/mount",
                "pkg:deb/debian/util-linux"
            ],
            "CVE-2026-9538": [
                "pkg:deb/debian/perl-base",
            ]
        }
        for identifier in ("CVE-2026-107494", "CVE-2026-124709"):
            assessed_packages[identifier] = [
                "pkg:deb/debian/libssl3t64",
                "pkg:deb/debian/openssl",
                "pkg:deb/debian/openssl-provider-legacy",
            ]
        self.assertEqual(
            {identifier: sorted(entry["purls"]) for identifier, entry in by_id.items()},
            assessed_packages,
        )
        for entry in exceptions:
            self.assertEqual(set(entry), {"id", "purls", "expired_at", "statement"})
            for limitation in (
                "libraries remain vulnerable", "independent review",
                "exact-image scans", "entrypoints",
            ):
                self.assertIn(limitation, entry["statement"])
            self.assertRegex(entry["id"], r"^CVE-[0-9]{4}-[0-9]+$")
            self.assertIs(type(entry["expired_at"]), datetime.date)
            self.assertEqual(entry["expired_at"], datetime.date(2026, 12, 9))
            self.assertTrue(entry["statement"].strip())
            self.assertGreaterEqual(len(entry["purls"]), 1)
            self.assertEqual(len(entry["purls"]), len(set(entry["purls"])))
            for purl in entry["purls"]:
                self.assertRegex(purl, r"^pkg:deb/debian/[A-Za-z0-9.+-]+$")

    def test_fixable_only_container_scan_rejects_allowlist_injection(self):
        original_read_text = Path.read_text
        for relative in (
            ".github/workflows/ci.yml",
            ".github/workflows/publish-container.yml",
        ):
            target = REPO_ROOT / relative
            original = original_read_text(target, encoding="utf-8")
            mutations = {
                "appended": original.replace(
                    "--ignore-unfixed --exit-code 1",
                    "--ignore-unfixed --exit-code 1 --ignorefile /policy/.trivyignore.yaml",
                ),
                "equals": original.replace(
                    "--ignore-unfixed --exit-code 1",
                    "--ignore-unfixed --exit-code 1 --ignorefile=/policy/.trivyignore.yaml",
                ),
                "fixable-vex": original.replace(
                    "--ignore-unfixed --exit-code 1",
                    "--ignore-unfixed --exit-code 1 --vex /reports/git-vex.json",
                ),
                "raw-vex": original.replace(
                    '"${scan[@]}" --format json',
                    '"${scan[@]}" --vex /reports/git-vex.json --format json',
                ),
                "shared-array": original.replace(
                    "--config /dev/null\n          )",
                    "--config /dev/null\n"
                    "            --ignorefile /policy/.trivyignore.yaml\n          )",
                ),
                "later-append": original.replace(
                    "--config /dev/null\n          )",
                    "--config /dev/null\n          )\n"
                    "          scan+=(--ignorefile /policy/.trivyignore.yaml)",
                ),
                "later-indexed-write": original.replace(
                    "--config /dev/null\n          )",
                    "--config /dev/null\n          )\n"
                    "          scan[${#scan[@]}]=--ignorefile\n"
                    "          scan[${#scan[@]}]=/policy/.trivyignore.yaml",
                ),
                "later-alias-write": original.replace(
                    "--config /dev/null\n          )",
                    "--config /dev/null\n          )\n"
                    "          declare -n scan_alias=scan\n"
                    "          scan_alias+=(--ignorefile /policy/.trivyignore.yaml)",
                ),
            }
            for mutation, changed in mutations.items():
                with self.subTest(workflow=relative, mutation=mutation):
                    self.assertNotEqual(original, changed)

                    def read_text(path, *args, **kwargs):
                        if path == target:
                            return changed
                        return original_read_text(path, *args, **kwargs)

                    with mock.patch.object(
                        Path, "read_text", autospec=True, side_effect=read_text
                    ), self.assertRaises(AssertionError):
                        self.test_container_vulnerability_policy_is_pinned_expiring_and_fail_closed()

    def test_packaging_smoke_resolves_posix_and_windows_venv_layouts(self):
        smoke = (REPO_ROOT / "scripts/packaging_smoke.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn('"$environment/bin/python"', smoke)
        self.assertIn('"$environment/Scripts/python.exe"', smoke)

    def test_gitlab_slim_recipe_installs_git(self):
        cookbook = (REPO_ROOT / "docs/ci-cookbook.md").read_text(encoding="utf-8")
        gitlab = cookbook[cookbook.index("## GitLab CI") :]
        self.assertIn("apt-get install", gitlab)
        self.assertIn("git", gitlab)

    def test_compatibility_alias_update_is_monotonic_ancestral_and_leased(self):
        script = (REPO_ROOT / "scripts/release_alias.py").read_text(
            encoding="utf-8"
        )
        ancestry = script.index('"merge-base", "--is-ancestor"')
        monotonic = script.index("refusing compatibility alias rollback")
        mutation = script.index(
            '_git(repo, "push", lease, remote, f"{sha}:{alias_ref}")'
        )
        self.assertLess(ancestry, mutation)
        self.assertLess(monotonic, mutation)
        self.assertIn('f"--force-with-lease={alias_ref}:{expected_current}"', script)
        self.assertIn('f"--force-with-lease={alias_ref}:"', script)
        self.assertIn('_remote_ref(repo, remote, alias_ref)', script)
        self.assertNotIn('_git(repo, "tag", "--force", alias, sha)', script)
        self.assertNotRegex(script, r'"push"[^\n]*"--force"(?:\s|,)')

    def test_action_honors_configured_facet_policy_by_default(self):
        import yaml

        action = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
        component_description = action["inputs"]["components"]["description"]
        self.assertIn("cannot contain commas", component_description)
        self.assertIn("surrounding whitespace", component_description)
        self.assertEqual(action["inputs"]["facets"]["default"], "")
        self.assertEqual(action["inputs"]["transitive"]["default"], "false")
        self.assertEqual(
            action["outputs"]["consumer-impact"]["value"],
            "${{ steps.verify.outputs.consumer-impact }}",
        )
        self.assertEqual(
            action["outputs"]["truncated-outputs"]["value"],
            "${{ steps.verify.outputs.truncated-outputs }}",
        )
        self.assertEqual(
            action["outputs"]["result-file"]["value"],
            "${{ steps.verify.outputs.result-file }}",
        )
        verify_step = next(
            step for step in action["runs"]["steps"] if step.get("id") == "verify"
        )
        script = verify_step["run"]
        self.assertIn('if [[ -n "$BOUNDVER_FACETS" ]]', script)
        self.assertIn('command+=(--facets "$BOUNDVER_FACETS")', script)
        self.assertIn('command+=(--transitive)', script)
        self.assertIn("scripts/export_action_outputs.py", script)
        self.assertIn('--result "$result_file"', script)
        self.assertIn('--github-output "$GITHUB_OUTPUT"', script)
        self.assertIn(
            'mktemp "${RUNNER_TEMP:-/tmp}/boundver-result.XXXXXX"', script
        )
        self.assertNotIn("boundver-result.XXXXXX.json", script)
        self.assertNotIn('echo "consumer-impact=', script)

    def test_gitlab_component_filter_documents_addressable_names(self):
        template = yaml.safe_load(
            (REPO_ROOT / "templates" / "boundver.yml").read_text(
                encoding="utf-8"
            ).split("---", 1)[0]
        )
        description = template["spec"]["inputs"]["components"]["description"]
        self.assertIn("cannot contain commas", description)
        self.assertIn("surrounding whitespace", description)

    def test_action_baseline_input_is_read_only_and_opt_in(self):
        import yaml

        action = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
        self.assertNotIn("write-baseline", action["inputs"])
        self.assertNotIn("update-baseline", action["inputs"])
        self.assertEqual(
            action["inputs"]["baseline"],
            {
                "description": "Optional read-only verification baseline path.",
                "required": False,
                "default": "",
            },
        )
        verify_step = next(
            step for step in action["runs"]["steps"] if step.get("id") == "verify"
        )
        self.assertEqual(
            verify_step["env"]["BOUNDVER_BASELINE"], "${{ inputs.baseline }}"
        )
        script = verify_step["run"]
        baseline_block = """  if [[ -n "$BOUNDVER_BASELINE" ]]; then
    command+=(--baseline "$BOUNDVER_BASELINE")
  fi"""
        self.assertEqual(script.count(baseline_block), 1)
        self.assertNotIn("--write-baseline", script)
        self.assertNotIn("--update-baseline", script)
        self.assertIn("result_file=$(mktemp", script)

        bash = shutil.which("bash")
        if os.name == "nt":
            git = shutil.which("git")
            git_bash = (
                Path(git).resolve().parent.parent / "bin" / "bash.exe"
                if git is not None
                else None
            )
            if git_bash is not None and git_bash.is_file():
                bash = str(git_bash)
        if bash is None:  # pragma: no cover - every published Action runner has Bash
            self.skipTest("Bash is required to exercise the composite Action script")
        assembly = script.split("result_file=$(mktemp", 1)[0]
        probe = assembly + '\nprintf "%s\\n" "${command[@]}"\n'
        base_environment = {
            **os.environ,
            "BOUNDVER_OPERATION": "verify",
            "BOUNDVER_CONFIG": "boundary.config.json",
            "BOUNDVER_LOCK": "boundary.lock.json",
            "BOUNDVER_SOURCE": "head",
            "BOUNDVER_FACETS": "",
            "BOUNDVER_COMPONENTS": "",
            "BOUNDVER_CHANGED_FROM": "",
            "BOUNDVER_BASE": "",
            "BOUNDVER_TARGET": "",
            "BOUNDVER_MERGE_BASE": "false",
            "BOUNDVER_TRANSITIVE": "false",
            "BOUNDVER_FAIL_FAST": "false",
            "BOUNDVER_UPDATE": "false",
            "BOUNDVER_STRICT_CONFIG_SOURCE": "false",
            "BOUNDVER_UPLOAD_ARTIFACT": "false",
            "BOUNDVER_ARTIFACT_NAME": "boundver-review-plan",
        }
        expected = [
            "python",
            "-I",
            "-m",
            "boundver",
            "verify",
            "--config",
            "boundary.config.json",
            "--lock",
            "boundary.lock.json",
            "--source",
            "head",
            "--format",
            "json",
        ]
        for baseline, suffix in (
            ("", []),
            ("ci/known-debt.json", ["--baseline", "ci/known-debt.json"]),
        ):
            with self.subTest(baseline=baseline):
                environment = {**base_environment, "BOUNDVER_BASELINE": baseline}
                result = subprocess.run(
                    [bash, "-c", probe],
                    cwd=REPO_ROOT,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.stdout.splitlines(), expected + suffix)

        strict_environment = {
            **base_environment,
            "BOUNDVER_BASELINE": "",
            "BOUNDVER_UPDATE": "true",
            "BOUNDVER_STRICT_CONFIG_SOURCE": "true",
        }
        strict_result = subprocess.run(
            [bash, "-c", probe],
            cwd=REPO_ROOT,
            env=strict_environment,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            strict_result.stdout.splitlines(),
            expected + ["--update", "--strict-config-source"],
        )

    def test_action_review_operation_is_explicit_source_bound_and_artifact_ready(self):
        import yaml

        action = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
        self.assertEqual(action["inputs"]["operation"]["default"], "verify")
        self.assertEqual(action["inputs"]["base"]["default"], "")
        self.assertEqual(action["inputs"]["target"]["default"], "")
        self.assertEqual(action["inputs"]["merge-base"]["default"], "false")
        self.assertEqual(action["inputs"]["upload-artifact"]["default"], "false")
        for output in (
            "result-schema",
            "transport-complete",
            "selection-complete",
            "changed-components",
            "impacted-components",
            "external-consumers",
            "test-components",
            "changed-slices",
            "impacted-slices",
            "test-slices",
            "summary-file",
            "artifact-id",
            "artifact-url",
        ):
            self.assertIn(output, action["outputs"])

        verify_step = next(
            step for step in action["runs"]["steps"] if step.get("id") == "verify"
        )
        script = verify_step["run"]
        self.assertIn('command+=(--summary-file "$summary_file")', script)
        self.assertIn('cat "$summary_file" >> "$GITHUB_STEP_SUMMARY"', script)
        self.assertIn("actions/checkout with fetch-depth: 0", script)
        self.assertIn("GitLab GIT_DEPTH: 0", script)
        self.assertNotIn('echo "$BOUNDVER_BASE"', script)
        self.assertNotIn('echo "$BOUNDVER_TARGET"', script)

        upload = next(
            step
            for step in action["runs"]["steps"]
            if step.get("id") == "upload-review"
        )
        self.assertEqual(
            upload["uses"],
            "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
        )
        self.assertEqual(
            upload["if"],
            "${{ always() && inputs.operation == 'review' && inputs.upload-artifact == 'true' }}",
        )
        self.assertEqual(upload["with"]["if-no-files-found"], "error")

        bash = shutil.which("bash")
        if os.name == "nt":
            git = shutil.which("git")
            git_bash = (
                Path(git).resolve().parent.parent / "bin" / "bash.exe"
                if git is not None
                else None
            )
            if git_bash is not None and git_bash.is_file():
                bash = str(git_bash)
        if bash is None:  # pragma: no cover
            self.skipTest("Bash is required to exercise the composite Action script")
        assembly = script.split("result_file=$(mktemp", 1)[0]
        probe = assembly + '\nprintf "%s\\n" "${command[@]}"\n'
        environment = {
            **os.environ,
            "BOUNDVER_OPERATION": "review",
            "BOUNDVER_CONFIG": "boundary.config.json",
            "BOUNDVER_LOCK": "boundary.lock.json",
            "BOUNDVER_BASELINE": "",
            "BOUNDVER_SOURCE": "head",
            "BOUNDVER_FACETS": "boundary",
            "BOUNDVER_COMPONENTS": "",
            "BOUNDVER_CHANGED_FROM": "",
            "BOUNDVER_BASE": "refs/remotes/origin/main",
            "BOUNDVER_TARGET": "HEAD",
            "BOUNDVER_MERGE_BASE": "true",
            "BOUNDVER_TRANSITIVE": "true",
            "BOUNDVER_FAIL_FAST": "false",
            "BOUNDVER_UPDATE": "false",
            "BOUNDVER_STRICT_CONFIG_SOURCE": "false",
            "BOUNDVER_UPLOAD_ARTIFACT": "true",
            "BOUNDVER_ARTIFACT_NAME": "review-plan",
        }
        result = subprocess.run(
            [bash, "-c", probe],
            cwd=REPO_ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "python",
                "-I",
                "-m",
                "boundver",
                "review",
                "--base",
                "refs/remotes/origin/main",
                "--target",
                "HEAD",
                "--config",
                "boundary.config.json",
                "--lock",
                "boundary.lock.json",
                "--format",
                "plan",
                "--merge-base",
                "--facets",
                "boundary",
                "--transitive",
            ],
        )

    def test_pre_commit_and_pre_push_use_matching_snapshots_and_portable_exact_gate(self):
        import yaml

        hooks = yaml.safe_load(
            (REPO_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
        )
        by_id = {hook["id"]: hook for hook in hooks}
        pre_commit = by_id["boundver-verify"]
        pre_push = by_id["boundver-verify-push"]
        self.assertEqual(pre_commit["stages"], ["pre-commit"])
        self.assertEqual(pre_push["stages"], ["pre-push"])
        self.assertIn(
            "boundver generate --source index", pre_commit["description"]
        )
        self.assertEqual(pre_commit["args"][:3], ["verify", "--source", "index"])
        self.assertEqual(pre_push["args"][:3], ["verify", "--source", "head"])
        for hook in (pre_commit, pre_push):
            self.assertIn("exact", hook["args"])
            self.assertNotIn("exact,behavior,boundary,compat", hook["args"])
            self.assertIn("jsonschema==4.25.1", hook["additional_dependencies"])
            self.assertIn("PyYAML==6.0.3", hook["additional_dependencies"])


class TestPyPIReleaseVerificationTests(unittest.TestCase):
    def setUp(self):
        self.verifier = _load_testpypi_verifier()

    def _candidate(self, root: Path):
        dist = root / "dist"
        _write_fake_distributions(dist)
        return dist, self.verifier._load_candidate(
            dist, "boundver", CURRENT_VERSION
        )

    def _remote(self, candidate):
        return {
            filename: self.verifier.DistributionFile(
                filename=filename,
                sha256=item.sha256,
                size=item.size,
                url=f"https://test-files.pythonhosted.org/packages/{filename}",
            )
            for filename, item in candidate.items()
        }

    def test_candidate_requires_exact_wheel_and_sdist_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            dist, candidate = self._candidate(Path(td))
            self.assertEqual(len(candidate), 2)
            (dist / "unexpected.txt").write_text("not publishable", encoding="utf-8")
            with self.assertRaisesRegex(
                self.verifier.ReleaseVerificationError,
                "exactly one wheel and one",
            ):
                self.verifier._load_candidate(dist, "boundver", CURRENT_VERSION)

    def test_remote_release_must_be_exact_or_an_exact_subset(self):
        with tempfile.TemporaryDirectory() as td:
            _, candidate = self._candidate(Path(td))
            remote = self._remote(candidate)
            self.assertTrue(self.verifier._compare_release(candidate, remote))
            partial = {next(iter(remote)): next(iter(remote.values()))}
            self.assertFalse(self.verifier._compare_release(candidate, partial))

            first_name = next(iter(remote))
            first = remote[first_name]
            conflicting = dict(remote)
            conflicting[first_name] = self.verifier.DistributionFile(
                first.filename,
                "0" * 64,
                first.size,
                first.url,
            )
            with self.assertRaisesRegex(
                self.verifier.ReleaseVerificationError,
                "does not match the candidate",
            ):
                self.verifier._compare_release(candidate, conflicting)

            unexpected = dict(remote)
            unexpected["extra.whl"] = self.verifier.DistributionFile(
                "extra.whl", "0" * 64, 0, "https://example.invalid/extra.whl"
            )
            with self.assertRaisesRegex(
                self.verifier.ReleaseVerificationError, "unexpected files"
            ):
                self.verifier._compare_release(candidate, unexpected)

    def test_preflight_is_idempotent_only_for_identical_existing_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dist, candidate = self._candidate(root)
            remote = self._remote(candidate)
            output = root / "github-output"
            args = Namespace(
                dist=dist,
                project="boundver",
                version=CURRENT_VERSION,
                api_base=self.verifier.DEFAULT_API_BASE,
                download_origin=self.verifier.DEFAULT_DOWNLOAD_ORIGIN,
                github_output=output,
            )
            with mock.patch.object(
                self.verifier, "_query_release", return_value=remote
            ), mock.patch.object(self.verifier, "_download_and_verify"):
                self.verifier._preflight(args)
            self.assertEqual(
                output.read_text(encoding="utf-8"),
                "upload-required=false\n",
            )

            output.write_text("", encoding="utf-8")
            partial = {next(iter(remote)): next(iter(remote.values()))}
            with mock.patch.object(
                self.verifier, "_query_release", return_value=partial
            ), mock.patch.object(self.verifier, "_download_and_verify"):
                self.verifier._preflight(args)
            self.assertRegex(
                output.read_text(encoding="utf-8"),
                r"^upload-required=true\n$",
            )

    def test_verifier_emits_only_hash_pinned_testpypi_wheel_url(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dist, candidate = self._candidate(root)
            remote = self._remote(candidate)
            output = root / "github-output"
            args = Namespace(
                dist=dist,
                project="boundver",
                version=CURRENT_VERSION,
                api_base=self.verifier.DEFAULT_API_BASE,
                download_origin=self.verifier.DEFAULT_DOWNLOAD_ORIGIN,
                github_output=output,
                attempts=1,
                delay_seconds=0,
            )
            with mock.patch.object(
                self.verifier, "_query_release", return_value=remote
            ), mock.patch.object(self.verifier, "_download_and_verify"):
                self.verifier._verify(args)
            value = output.read_text(encoding="utf-8")
            self.assertRegex(
                value,
                r"(?m)^wheel-url=https://test-files\.pythonhosted\.org/.+"
                r"#sha256=[0-9a-f]{64}$",
            )
            self.assertRegex(
                value,
                r"(?m)^sdist-url=https://test-files\.pythonhosted\.org/.+"
                r"#sha256=[0-9a-f]{64}$",
            )
            with self.assertRaisesRegex(
                self.verifier.ReleaseVerificationError,
                "outside https://test-files.pythonhosted.org",
            ):
                self.verifier._validate_download_url(
                    "https://files.pythonhosted.org/boundver.whl",
                    self.verifier.DEFAULT_DOWNLOAD_ORIGIN,
                )

    def test_provenance_download_is_bounded_exact_and_exclusive(self):
        filename = f"boundver-{CURRENT_VERSION}-py3-none-any.whl"
        url = self.verifier._provenance_url(
            "boundver", CURRENT_VERSION, filename
        )
        payload = b'{"version":1}'
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "statement.json"
            response = _FakeHTTPResponse(
                payload, url, [str(len(payload))]
            )
            with mock.patch.object(
                self.verifier,
                "_open_public_url",
                return_value=response,
            ) as urlopen:
                self.verifier._fetch_provenance(
                    "boundver", CURRENT_VERSION, filename, output
                )
            self.assertEqual(output.read_bytes(), payload)
            request = urlopen.call_args.args[0]
            self.assertEqual(request.full_url, url)
            self.assertEqual(
                request.get_header("Accept"),
                "application/vnd.pypi.integrity.v1+json",
            )

            with self.assertRaisesRegex(
                self.verifier.ReleaseVerificationError, "already exists"
            ):
                self.verifier._fetch_provenance(
                    "boundver", CURRENT_VERSION, filename, output
                )

    def test_provenance_download_rejects_unsafe_responses(self):
        filename = f"boundver-{CURRENT_VERSION}.tar.gz"
        url = self.verifier._provenance_url(
            "boundver", CURRENT_VERSION, filename
        )
        cases = (
            (
                _FakeHTTPResponse(
                    b"",
                    url,
                    [str(self.verifier.MAX_PROVENANCE_BYTES + 1)],
                ),
                "exceeds",
            ),
            (
                _FakeHTTPResponse(
                    self.verifier.MAX_PROVENANCE_BYTES + 1, url
                ),
                "exceeds",
            ),
            (_FakeHTTPResponse(b"{}", url, ["3"]), "Content-Length"),
            (
                _FakeHTTPResponse(b"{}", url + "?redirected", ["2"]),
                "redirected",
            ),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for index, (response, message) in enumerate(cases):
                output = root / f"statement-{index}.json"
                with mock.patch.object(
                    self.verifier,
                    "_open_public_url",
                    return_value=response,
                ), self.assertRaises(
                    (
                        self.verifier.ReleaseVerificationError,
                        self.verifier.ReleaseNetworkError,
                    )
                ) as raised:
                    self.verifier._fetch_provenance(
                        "boundver", CURRENT_VERSION, filename, output
                    )
                self.assertRegex(str(raised.exception), message)
                self.assertFalse(output.exists())

        with self.assertRaisesRegex(
            self.verifier.ReleaseVerificationError, "provenance filename"
        ):
            self.verifier._provenance_url(
                "boundver", CURRENT_VERSION, "../boundver.whl"
            )


class ReleaseChangelogTests(unittest.TestCase):
    def _run(self, changelog: str, tag: str):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "CHANGELOG.md"
            output = Path(td) / "notes.md"
            path.write_text(changelog, encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "release_changelog.py"),
                    "--tag",
                    tag,
                    "--changelog",
                    str(path),
                    "--output",
                    str(output),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            return result, output.read_text(encoding="utf-8") if output.exists() else None

    def test_extracts_exact_newest_release_section(self):
        result, notes = self._run(
            _release_changelog(CURRENT_VERSION), CURRENT_TAG
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            notes,
            "### Upgrade contract\n\n"
            "- Semantic config: `boundver-semantic-config/v3`\n"
            "- Lock schema: `boundary-lock/v4`\n"
            "- Fingerprint compatibility: `digest-changing`\n"
            "- Lock regeneration: `required`\n\n"
            "- Shipped safely.\n",
        )

    def test_unreleased_only_version_intent_cannot_be_tagged(self):
        changelog = (
            "# Changelog\n\n## [Unreleased]\n\n"
            f"These changes target {CURRENT_VERSION}.\n\n"
            "## [0.10.0] - 2026-08-11\n\n- Old.\n\n"
            "[0.10.0]: https://example.invalid/v0.10.0\n"
        )
        result, notes = self._run(changelog, CURRENT_TAG)
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(notes)
        self.assertIn(
            f"release section for {CURRENT_VERSION}", result.stderr
        )

    def test_version_section_must_be_newest_and_nonempty(self):
        stale = _release_changelog("0.10.1").replace(
            "## [0.10.1] - 2026-08-12\n\n- Shipped safely.\n\n",
            f"## [{CURRENT_VERSION}] - 2026-08-12\n\n- Newer.\n\n"
            "## [0.10.1] - 2026-08-11\n\n- Shipped safely.\n\n",
        )
        result, _ = self._run(stale, "v0.10.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            f"newest release is {CURRENT_VERSION}", result.stderr
        )

        result, _ = self._run(
            _release_changelog(CURRENT_VERSION, notes="No changes yet.\n"),
            CURRENT_TAG,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is empty", result.stderr)

    def test_release_heading_and_date_must_be_exact(self):
        malformed = _release_changelog(CURRENT_VERSION).replace(
            f"## [{CURRENT_VERSION}] - 2026-08-12",
            f"## [{CURRENT_VERSION}] upcoming",
        )
        result, _ = self._run(malformed, CURRENT_TAG)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must include an ISO date", result.stderr)

        impossible_date = _release_changelog(CURRENT_VERSION).replace(
            "2026-08-12", "2026-99-99", 1
        )
        result, _ = self._run(impossible_date, CURRENT_TAG)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid ISO date", result.stderr)

    def test_release_and_unreleased_compare_links_are_exact(self):
        changelog = _release_changelog(CURRENT_VERSION).replace(
            f"https://github.com/yzm1/boundver/compare/v0.10.0...{CURRENT_TAG}",
            f"https://example.invalid/{CURRENT_TAG}",
        )
        result, _ = self._run(changelog, CURRENT_TAG)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("previous release", result.stderr)

        changelog = _release_changelog(CURRENT_VERSION).replace(
            f"https://github.com/yzm1/boundver/compare/{CURRENT_TAG}...HEAD",
            "https://example.invalid/HEAD",
        )
        result, _ = self._run(changelog, CURRENT_TAG)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unreleased link", result.stderr)


class ReleaseReviewAuditTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_receipt_envelope_accepts_exact_code_and_security_only(self):
        head = "a" * 40
        header = "<!-- codex-review-receipt:v1 -->\n\n"
        clean = self._codex_comment(head[:10])
        security = self._codex_security_comment(head[:10])
        for prefix in ("", header, header.replace("\n", "\r\n")):
            result = self._run_audit(FAKE_HEAD_SHA=head, FAKE_REVIEWS="", FAKE_COMMENTS=(
                self._comment_record(prefix + clean) + "\n" +
                self._comment_record(prefix + security, record_id="202")))
            self.assertEqual(result.returncode, 0, result.stderr)
        for body in (header + header + clean, header.replace(":v1", ":v2") + clean,
                     clean + "\n" + header, header + clean + "\nFinding remains.",
                     header + self._codex_comment("b" * 40),
                     header + security.replace("No security issues were found", "Security issues were found")):
            result = self._run_audit(FAKE_HEAD_SHA=head, FAKE_REVIEWS="",
                                     FAKE_COMMENTS=self._comment_record(body))
            self.assertNotEqual(result.returncode, 0, body)
        for overrides in (
            {"FAKE_COMMENTS": self._comment_record(header + clean, actor_id="999")},
            {"FAKE_COMMENTS": self._comment_record(header + clean, actor_type="User")},
        ):
            result = self._run_audit(FAKE_HEAD_SHA=head, FAKE_REVIEWS="", **overrides)
            self.assertNotEqual(result.returncode, 0)
        for malformed in (
            header + security.replace("No security issues were found", "Security issues were found"),
            header + header + security,
            " " + header + security,
            header + self._codex_security_comment("b" * 40),
        ):
            result = self._run_audit(
                FAKE_HEAD_SHA=head, FAKE_REVIEWS="",
                FAKE_COMMENTS=self._comment_record(header + clean) + "\n" +
                self._comment_record(malformed, record_id="202"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("security-review evidence", result.stderr)
        result = self._run_audit(
            FAKE_HEAD_SHA=head, FAKE_REVIEWS="",
            FAKE_COMMENTS=self._comment_record(header + security))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no current exact-commit review evidence", result.stderr)
        for security_marker in (head[:10], "b" * 40):
            result = self._run_audit(
                FAKE_HEAD_SHA=head,
                FAKE_REVIEWS=self._review_record(head, header + self._codex_security_comment(security_marker)),
                FAKE_COMMENTS=self._comment_record(header + clean))
            self.assertEqual(result.returncode == 0, security_marker == head[:10], result.stderr)
        for body in (header + self._suggestions_review(head[:10]),):
            result = self._run_audit(FAKE_HEAD_SHA=head,
                                     FAKE_REVIEWS=self._review_record(head, body))
            self.assertEqual(result.returncode, 0, result.stderr)
            result = self._run_audit(FAKE_HEAD_SHA=head, FAKE_UNRESOLVED="1",
                                     FAKE_REVIEWS=self._review_record(head, body))
            self.assertNotEqual(result.returncode, 0)

    def _codex_comment(
        self,
        commit: str,
        *,
        duplicate: bool = False,
        verdict: str = "Codex Review: Didn't find any major issues. Breezy!",
    ) -> str:
        marker = f"**Reviewed commit:** `{commit}`"
        lines = [
            verdict,
            "",
            marker,
            "    ",
        ]
        if duplicate:
            lines.extend(("", marker))
        lines.extend(
            (
                "",
                "<details> <summary>ℹ️ About Codex in GitHub</summary>",
                "<br/>",
                "",
                "Codex review guidance belongs inside this recognized footer.",
                "</details>",
            )
        )
        return "\n".join(lines)

    def _comment_record(
        self,
        body: str,
        *,
        record_id: str = "201",
        timestamp: str = "2026-08-18T12:01:00Z",
        actor_id: str = "199175422",
        login: str = "chatgpt-codex-connector[bot]",
        actor_type: str = "Bot",
    ) -> str:
        encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
        return (
            f"{record_id}|{timestamp}|{actor_id}|{login}|{actor_type}|{encoded}"
        )

    def _codex_security_comment(self, commit: str) -> str:
        return "\n".join(
            (
                "### 🛡️ Codex Security Review",
                "",
                "Security review completed. No security issues were found in "
                "this pull request.",
                "",
                f"**Reviewed commit:** `{commit}`",
                "",
                "[View security finding report](https://chatgpt.com/codex/"
                "cloud/tasks/task_e_0123456789abcdef)",
                "",
                "_Only the user who started this review can view the report "
                "in Codex._",
                "",
                "<details> <summary>â„¹ï¸ About Codex security reviews in "
                "GitHub</summary>",
                "<br/>",
                "",
                "Security review guidance belongs inside this recognized footer.",
                "</details>",
            )
        )

    def _review_record(
        self,
        commit: str,
        body: str | None = None,
        *,
        record_id: str = "101",
        timestamp: str = "2026-08-18T12:00:00Z",
        state: str = "COMMENTED",
        actor_id: str = "199175422",
        login: str = "chatgpt-codex-connector[bot]",
        actor_type: str = "Bot",
    ) -> str:
        if body is None:
            body = (
                "Codex Review: Didn't find any major issues. Hooray!\n\n"
                "<details> <summary>ℹ️ About Codex in GitHub</summary>\n"
                "review guidance\n</details>"
            )
        encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
        return (
            f"{state}|{record_id}|{timestamp}|{actor_id}|{login}|{actor_type}|"
            f"{commit}|{encoded}"
        )

    def _suggestions_review(self, commit: str) -> str:
        return "\n".join(
            (
                "",
                "### 💡 Codex Review",
                "",
                "Here are some automated review suggestions for this pull request.",
                "",
                f"**Reviewed commit:** `{commit}`",
                "    ",
                "",
                "<details> <summary>ℹ️ About Codex in GitHub</summary>",
                "review guidance",
                "</details>",
            )
        )

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def _run_audit(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        script = (REPO_ROOT / "scripts" / "audit_release_reviews.sh").read_text(
            encoding="utf-8"
        )
        publication_alias = overrides.pop("FAKE_PUBLICATION_ALIAS", "v0.14")
        publication_resume = overrides.pop("FAKE_PUBLICATION_RESUME", "")
        fixture_repository = overrides.pop("AUDIT_FIXTURE_REPOSITORY", "owner/repository")
        fixture_tag = overrides.pop("AUDIT_FIXTURE_RELEASE_TAG", CURRENT_TAG)
        publication_branch = "main" if publication_resume else "v0.14.1"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "audit_release_reviews.sh").write_bytes(
                script.encode("utf-8")
            )
            shutil.copyfile(
                REPO_ROOT / "scripts" / "github_api_read.py",
                root / "github_api_read.py",
            )
            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake_gh = bin_dir / "gh"
            fake_gh.write_bytes(
                """#!/usr/bin/env bash
set -euo pipefail
args=" $* "
endpoint=
for argument in "$@"; do
  if [[ "$argument" == repos/* ]]; then endpoint=$argument; fi
done
if [[ "$endpoint" == "repos/$GITHUB_REPOSITORY/releases?per_page=100" ]]; then
  if [[ "$FAKE_FAILURE" == releases ]]; then exit 73; fi
  printf '%s' "$FAKE_RELEASES"
  exit 0
fi
if [[ "$endpoint" == "repos/$GITHUB_REPOSITORY/actions/workflows/publish.yml/runs?event=workflow_dispatch&status=completed&per_page=100" ]]; then
  if [[ "$FAKE_FAILURE" == publication-runs ]]; then exit 73; fi
  printf '%s' "$FAKE_PUBLICATION_RUNS"
  exit 0
fi
if [[ "$endpoint" == "repos/$GITHUB_REPOSITORY/actions/workflows/publish.yml" ]]; then
  if [[ "$FAKE_FAILURE" == publication-workflow ]]; then exit 73; fi
  printf '%s\n' '270075259\tPromote verified release\t.github/workflows/publish.yml\tactive'
  exit 0
fi
if [[ "$endpoint" == */commits/*/pulls ]]; then
  if [[ "$FAKE_FAILURE" == associated ]]; then exit 73; fi
  echo "$FAKE_PR_NUMBER"
  exit 0
fi
if [[ "$endpoint" == "repos/$GITHUB_REPOSITORY" ]]; then
  if [[ "$FAKE_FAILURE" == owner ]]; then exit 73; fi
  if [[ "$args" == *" --jq .id "* ]]; then
    printf '%s' "$FAKE_REPOSITORY_ID"
    exit 0
  fi
  echo "$FAKE_OWNER_ID|$FAKE_OWNER_LOGIN|$FAKE_OWNER_TYPE"
  exit 0
fi
if [[ "$endpoint" == */pulls/$FAKE_PR_NUMBER ]]; then
  if [[ "$FAKE_FAILURE" == metadata ]]; then exit 73; fi
  if [[ "$args" == *" --jq .changed_files "* ]]; then
    if [[ "$FAKE_FAILURE" == scope-count ]]; then exit 73; fi
    printf '%s' "$FAKE_CHANGED_FILES"
    exit 0
  fi
  echo "$FAKE_AUTHOR_ID|$FAKE_AUTHOR_LOGIN|$FAKE_AUTHOR_TYPE|$FAKE_HEAD_SHA|$FAKE_MERGE_SHA|$FAKE_PENDING_REVIEWERS|$FAKE_PENDING_TEAMS|$FAKE_PR_STATE|$FAKE_MERGED_AT|$FAKE_BASE_REPOSITORY|$FAKE_BASE_REF"
  exit 0
fi
if [[ "$args" == *" graphql "* && "$args" != *" --paginate "* ]]; then
  if [[ "$FAKE_FAILURE" == decision ]]; then exit 73; fi
  printf '%s' "$FAKE_DECISION"
  exit 0
fi
if [[ "$args" == *" graphql "* && "$args" == *" --paginate "* ]]; then
  if [[ "$FAKE_FAILURE" == threads ]]; then exit 73; fi
  printf '%s' "$FAKE_UNRESOLVED"
  exit 0
fi
if [[ "$endpoint" == */pulls/$FAKE_PR_NUMBER/files* ]]; then
  if [[ "$FAKE_FAILURE" == files ]]; then exit 73; fi
  printf '%s' "$FAKE_FILES"
  exit 0
fi
if [[ "$endpoint" == */pulls/$FAKE_PR_NUMBER/reviews* ]]; then
  if [[ "$FAKE_FAILURE" == reviews ]]; then exit 73; fi
  printf '%s' "$FAKE_REVIEWS"
  exit 0
fi
if [[ "$endpoint" == */issues/$FAKE_PR_NUMBER/comments* ]]; then
  if [[ "$FAKE_FAILURE" == comments ]]; then exit 73; fi
  printf '%s' "$FAKE_COMMENTS"
  exit 0
fi
if [[ "$endpoint" == */collaborators/*/permission ]]; then
  if [[ "$FAKE_FAILURE" == permission ]]; then exit 73; fi
  printf '%s' "$FAKE_PERMISSION"
  exit 0
fi
if [[ "$endpoint" == */commits/* ]]; then
  if [[ "$FAKE_FAILURE" == resolve ]]; then exit 73; fi
  candidate=${endpoint##*/commits/}
  if [[ "$FAKE_HEAD_SHA" == "$candidate"* ]]; then
    echo "$FAKE_HEAD_SHA"
  elif [[ -n "$FAKE_MERGE_SHA" && "$FAKE_MERGE_SHA" == "$candidate"* ]]; then
    echo "$FAKE_MERGE_SHA"
  elif [[ "$candidate" =~ ^[0-9a-f]{40}$ ]]; then
    echo "$candidate"
  else
    exit 75
  fi
  exit 0
fi
exit 74
""".encode("utf-8")
            )
            fake_gh.chmod(0o700)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=root,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Release Test"],
                cwd=root,
                check=True,
            )
            (root / "file.txt").write_text("previous\n", encoding="utf-8")
            subprocess.run(["git", "add", "file.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "previous"], cwd=root, check=True)
            subprocess.run(["git", "tag", "v0.14.1"], cwd=root, check=True)
            previous_sha = subprocess.check_output(
                ["git", "rev-parse", "v0.14.1^{commit}"], cwd=root, text=True
            ).strip()
            (root / "file.txt").write_text("release\n", encoding="utf-8")
            subprocess.run(["git", "add", "file.txt"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "release"], cwd=root, check=True)
            subprocess.run(["git", "tag", "v0.14.999"], cwd=root, check=True)
            release_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, text=True
            ).strip()
            subprocess.run(
                ["git", "remote", "add", "origin", str(root)],
                cwd=root,
                check=True,
            )
            environment = dict(os.environ)
            for name in tuple(environment):
                if name.startswith("FAKE_"):
                    del environment[name]
            environment.update(
                {
                    "PATH": f"{bin_dir}{os.pathsep}{environment['PATH']}",
                    "GH_TOKEN": "test-token",
                    "GITHUB_REPOSITORY": fixture_repository,
                    "FAKE_PR_NUMBER": "17",
                    "FAKE_REPOSITORY_ID": "1226008327",
                    "FAKE_FILES": "",
                    "FAKE_CHANGED_FILES": "8",
                    "FAKE_FAILURE": "none",
                    "FAKE_RELEASES": (
                        "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                        "2026-08-27T15:05:36Z\n"
                    ),
                    "FAKE_PUBLICATION_RUNS": (
                        "33112740009\t"
                        "publish:v0.14.1@"
                        f"{previous_sha}:alias={publication_alias}:resume="
                        f"{publication_resume}\t"
                        ".github/workflows/publish.yml\t"
                        "publish:v0.14.1@"
                        f"{previous_sha}:alias={publication_alias}:resume="
                        f"{publication_resume}\t"
                        "workflow_dispatch\tcompleted\tsuccess\t"
                        f"{previous_sha}\t{publication_branch}\t1\t270075259\t"
                        f"{fixture_repository}\t{fixture_repository}\t"
                        "2026-08-27T14:05:36Z\t"
                        "2026-08-27T16:05:36Z\t"
                        f"https://github.com/{fixture_repository}/actions/runs/"
                        "33112740009\n"
                    ),
                    "FAKE_OWNER_ID": "101",
                    "FAKE_OWNER_LOGIN": "owner",
                    "FAKE_OWNER_TYPE": "User",
                    "FAKE_AUTHOR_ID": "101",
                    "FAKE_AUTHOR_LOGIN": "owner",
                    "FAKE_AUTHOR_TYPE": "User",
                    "FAKE_HEAD_SHA": release_sha,
                    "FAKE_MERGE_SHA": "",
                    "FAKE_PENDING_REVIEWERS": "0",
                    "FAKE_PENDING_TEAMS": "0",
                    "FAKE_PR_STATE": "closed",
                    "FAKE_MERGED_AT": "2026-08-18T12:00:00Z",
                    "FAKE_BASE_REPOSITORY": fixture_repository,
                    "FAKE_BASE_REF": "main",
                    "FAKE_DECISION": "REVIEW_REQUIRED",
                    "FAKE_UNRESOLVED": "0",
                    "FAKE_REVIEWS": (
                        self._review_record(release_sha)
                    ),
                    "FAKE_COMMENTS": "",
                    "FAKE_PERMISSION": "write",
                }
            )
            environment.update(overrides)
            return subprocess.run(
                ["bash", "./audit_release_reviews.sh", release_sha, fixture_tag],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
                input="",
            )

    def _run_exception_audit(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        from tests.test_release_review_exception import exception_body, exception_files

        values = {
            "AUDIT_FIXTURE_REPOSITORY": "yzm1/boundver",
            "AUDIT_FIXTURE_RELEASE_TAG": "v0.17.0",
            "FAKE_PR_NUMBER": "181",
            "FAKE_OWNER_ID": "22440724",
            "FAKE_OWNER_LOGIN": "yzm1",
            "FAKE_AUTHOR_ID": "22440724",
            "FAKE_AUTHOR_LOGIN": "yzm1",
            "FAKE_HEAD_SHA": "1" * 40,
            "FAKE_REVIEWS": "",
            "FAKE_FILES": exception_files(),
            "FAKE_COMMENTS": self._comment_record(
                exception_body("1" * 40), record_id="501", actor_id="22440724",
                login="yzm1", actor_type="User",
            ),
        }
        values.update(overrides)
        return self._run_audit(**values)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_one_time_exception_reports_missing_independent_review(self):
        result = self._run_exception_audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("owner-accepted one-time v0.17.0 exception", result.stdout)
        self.assertIn("independent review NOT obtained", result.stdout)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exception_cannot_apply_to_another_release_pr_owner_or_head(self):
        cases = (
            {"AUDIT_FIXTURE_RELEASE_TAG": "v0.17.1"},
            {"FAKE_PR_NUMBER": "182"},
            {"FAKE_OWNER_ID": "999"},
            {"FAKE_REPOSITORY_ID": "999"},
            {"FAKE_AUTHOR_ID": "999"},
            {"FAKE_HEAD_SHA": "2" * 40},
            {"FAKE_COMMENTS": "", "BOUNDVER_SKIP_REVIEWS": "1",
             "ALLOW_MAINTAINER_EXCEPTION": "1"},
        )
        for values in cases:
            with self.subTest(overrides=values):
                result = self._run_exception_audit(**values)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exception_rejects_spoofed_malformed_or_duplicate_authorization(self):
        from tests.test_release_review_exception import exception_body

        body = exception_body("1" * 40)
        comments = [
            self._comment_record(body, actor_id="999", login="yzm1", actor_type="User"),
            self._comment_record(body, actor_id="22440724", login="other", actor_type="User"),
            self._comment_record(body, actor_id="22440724", login="yzm1", actor_type="Bot"),
        ]
        for invalid in (
            body.replace("not-obtained", "obtained"),
            body.replace("Head-sha: " + "1" * 40, "Head-sha: " + "1" * 10),
            body + "\n",
            body + "\0",
            body.replace("no test, scan, finding, or publication waiver", "skip everything"),
        ):
            comments.append(self._comment_record(
                invalid, actor_id="22440724", login="yzm1", actor_type="User",
            ))
        comments.append("\n".join(
            self._comment_record(body, record_id=str(identifier), actor_id="22440724",
                                 login="yzm1", actor_type="User")
            for identifier in (501, 502)
        ))
        for index, records in enumerate(comments):
            with self.subTest(case=index):
                result = self._run_exception_audit(FAKE_COMMENTS=records)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exception_refuses_modified_fix_extra_files_and_scope_api_failure(self):
        from tests.test_release_review_exception import exception_files, FIX_BLOBS

        files = exception_files()
        cases = (
            {"FAKE_FILES": files.replace(FIX_BLOBS["scripts/publish_release.py"], "c" * 40)},
            {"FAKE_FILES": files + f"\nsrc/boundver/core.py|modified|{'c' * 40}|"},
            {"FAKE_FILES": "\n".join(files.splitlines()[:-1])},
            {"FAKE_FAILURE": "files"},
            {"FAKE_CHANGED_FILES": "9"},
            {"FAKE_CHANGED_FILES": "8\n8"},
            {"FAKE_FAILURE": "scope-count"},
        )
        for values in cases:
            with self.subTest(overrides=values):
                result = self._run_exception_audit(**values)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("exception", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exception_does_not_waive_pending_blocking_or_unresolved_reviews(self):
        cases = (
            {"FAKE_DECISION": "CHANGES_REQUESTED"},
            {"FAKE_UNRESOLVED": "1"},
            {"FAKE_PENDING_REVIEWERS": "1"},
            {"FAKE_PENDING_TEAMS": "1"},
            {"FAKE_REVIEWS": self._review_record("1" * 40, state="PENDING")},
            {"FAKE_REVIEWS": self._review_record("1" * 40, state="CHANGES_REQUESTED")},
            {"FAKE_REVIEWS": self._review_record(
                "1" * 40, state="PENDING", actor_id="999",
                login="reviewer", actor_type="User",
            )},
            {"FAKE_REVIEWS": self._review_record(
                "1" * 40, state="CHANGES_REQUESTED", actor_id="999",
                login="reviewer", actor_type="User",
            )},
        )
        for values in cases:
            with self.subTest(overrides=values):
                result = self._run_exception_audit(**values)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("not release-ready", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exception_does_not_clear_adverse_codex_or_security_evidence(self):
        from tests.test_release_review_exception import exception_body

        authorization = self._comment_record(
            exception_body("1" * 40), record_id="501", actor_id="22440724",
            login="yzm1", actor_type="User",
        )
        for adverse in (
            self._codex_comment("1" * 40, verdict="Codex Review: This is unsafe."),
            self._codex_security_comment("1" * 40).replace(
                "No security issues were found", "Security issues were found",
            ),
        ):
            with self.subTest(body=adverse.splitlines()[0]):
                records = authorization + "\n" + self._comment_record(adverse)
                result = self._run_exception_audit(FAKE_COMMENTS=records)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("not release-ready", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_owner_authored_pr_accepts_exact_codex_review_or_clean_comment(self):
        result = self._run_audit()
        self.assertEqual(result.returncode, 0, result.stderr)

        head = "1" * 40
        comment = self._comment_record(self._codex_comment(head[:10]))
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=comment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        merge = "7" * 40
        comment = self._comment_record(self._codex_comment(merge[:10]))
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_MERGE_SHA=merge,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=comment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_unpublished_semver_tag_cannot_narrow_the_review_range(self):
        result = self._run_audit(
            FAKE_RELEASES=(
                "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-08-27T15:05:36Z\n"
                "102\tv0.14.999\tfalse\tfalse\ttrue\t"
                "2026-08-28T15:05:36Z\n"
            )
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_release_anchor_ignores_same_tag_draft_but_rejects_public_duplicate(self):
        draft_and_public = self._run_audit(
            FAKE_RELEASES=(
                "100\tv0.14.1\ttrue\tfalse\tfalse\t\n"
                "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-08-27T15:05:36Z\n"
            )
        )
        self.assertEqual(draft_and_public.returncode, 0, draft_and_public.stderr)

        duplicate_public = self._run_audit(
            FAKE_RELEASES=(
                "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-08-27T15:05:36Z\n"
                "102\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-08-27T15:05:37Z\n"
            )
        )
        self.assertNotEqual(duplicate_public.returncode, 0)
        self.assertIn("duplicate semantic release metadata", duplicate_public.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_release_anchor_rejects_duplicate_release_identity_even_for_draft(self):
        result = self._run_audit(
            FAKE_RELEASES=(
                "101\tv0.14.0\ttrue\tfalse\tfalse\t\n"
                "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-08-27T15:05:36Z\n"
            )
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate semantic release metadata", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_release_anchor_accepts_explicit_no_alias_publication(self):
        result = self._run_audit(FAKE_PUBLICATION_ALIAS="none")

        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_release_anchor_accepts_bound_split_run_recovery(self):
        result = self._run_audit(
            FAKE_PUBLICATION_RESUME="33058238333:container=33058239999"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        conflicting = self._run_audit(
            FAKE_PUBLICATION_RESUME="33058238333:container=33058238333"
        )
        self.assertNotEqual(conflicting.returncode, 0)
        self.assertIn("untrusted publication-run", conflicting.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_release_anchor_rejects_calendar_invalid_timestamps(self):
        result = self._run_audit(
            FAKE_RELEASES=(
                "101\tv0.14.1\tfalse\tfalse\ttrue\t"
                "2026-02-31T25:05:36Z\n"
            )
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("malformed timestamp", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_codex_evidence_accepts_observed_clean_verdict_flourishes(self):
        head = "a" * 40
        verdicts = (
            "Codex Review: Didn't find any major issues. "
            "Another round soon, please!",
            "Codex Review: Didn't find any major issues. Bravo.",
            "Codex Review: Didn't find any major issues. Can't wait for the next one!",
            "Codex Review: Didn't find any major issues. Chef's kiss.",
            "Codex Review: Didn't find any major issues. Delightful!",
            "Codex Review: Didn't find any major issues. Nice work!",
            "Codex Review: Didn't find any major issues. Swish!",
            "Codex Review: Didn't find any major issues. Keep it up!",
            "Codex Review: Didn't find any major issues. Keep them coming!",
            "Codex Review: Didn't find any major issues. "
            "Already looking forward to the next diff.",
            "Codex Review: Didn't find any major issues. "
            "More of your lovely PRs please.",
            "Codex Review: Didn't find any major issues. You're on a roll.",
            "Codex Review: Didn't find any major issues. What shall we delve into next?",
            "Codex Review: Didn't find any major issues. :rocket:",
            "Codex Review: Didn't find any major issues. :tada:",
        )
        for verdict in verdicts:
            with self.subTest(verdict=verdict):
                comment = self._comment_record(
                    self._codex_comment(head[:10], verdict=verdict)
                )
                result = self._run_audit(
                    FAKE_HEAD_SHA=head,
                    FAKE_REVIEWS="",
                    FAKE_COMMENTS=comment,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_human_approval_requires_non_author_push_access_and_current_commit(self):
        head = "2" * 40
        approval = self._review_record(
            head[:12], "", state="APPROVED", actor_id="202", login="reviewer",
            actor_type="User",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=approval,
            FAKE_DECISION="APPROVED",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        result = self._run_audit(
            FAKE_AUTHOR_ID="303",
            FAKE_AUTHOR_LOGIN="dependabot[bot]",
            FAKE_AUTHOR_TYPE="Bot",
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=approval,
            FAKE_DECISION="APPROVED",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        for overrides in (
            {
                "FAKE_REVIEWS": self._review_record(
                    head, "", state="APPROVED", actor_id="101", login="owner",
                    actor_type="User",
                )
            },
            {"FAKE_REVIEWS": approval, "FAKE_PERMISSION": "read"},
            {
                "FAKE_REVIEWS": self._review_record(
                    "3" * 40, "", state="APPROVED", actor_id="202",
                    login="reviewer", actor_type="User",
                ),
            },
        ):
            with self.subTest(overrides=overrides):
                result = self._run_audit(
                    FAKE_HEAD_SHA=head,
                    FAKE_DECISION="APPROVED",
                    **overrides,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no current exact-commit review evidence", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_codex_evidence_rejects_spoofed_stale_or_ambiguous_markers(self):
        head = "4" * 40
        stale = "5" * 40
        cases = (
            {
                "FAKE_REVIEWS": self._review_record(head, actor_id="999")
            },
            {
                "FAKE_REVIEWS": self._review_record(stale),
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head, "Codex Review: found a release-blocking issue."
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any major issues. "
                    "Found a release-blocking issue.",
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any major issues. "
                    "However, one risk remains.",
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any major issues. Needs changes!",
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any major issues. "
                    "A regression remains.",
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any major issues. "
                    + ("A" * 160)
                    + "!",
                )
            },
            {
                "FAKE_REVIEWS": self._review_record(
                    head,
                    "Codex Review: Didn't find any issues.\n\n"
                    "Found a release-blocking issue.",
                )
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    self._codex_comment(head), actor_id="999"
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    self._codex_comment(head[:9])
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    self._codex_comment(head)
                    + "\n\nFound a release-blocking issue."
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    "Codex Review: Didn't find any major issues. "
                    "Found a release-blocking issue.\n\n"
                    f"**Reviewed commit:** `{head[:10]}`"
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    "Codex Review: found a release-blocking issue.\n\n"
                    f"**Reviewed commit:** `{head[:10]}`"
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    self._codex_comment(stale)
                ),
            },
            {
                "FAKE_REVIEWS": "",
                "FAKE_COMMENTS": self._comment_record(
                    self._codex_comment(head, duplicate=True)
                ),
            },
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                result = self._run_audit(FAKE_HEAD_SHA=head, **overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no current exact-commit review evidence", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_codex_evidence_uses_latest_current_record_and_rejects_ties(self):
        head = "6" * 40
        clean = self._review_record(
            head, timestamp="2026-08-18T12:01:00Z"
        )
        adverse = self._review_record(
            head,
            "Codex Review: found a release-blocking issue.",
            timestamp="2026-08-18T12:02:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{clean}\n{adverse}",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting or ambiguous", result.stderr)

        earlier_adverse = self._review_record(
            head,
            "Codex Review: found a release-blocking issue.",
            timestamp="2026-08-18T12:00:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{earlier_adverse}\n{clean}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        clean_comment = self._comment_record(self._codex_comment(head[:10]))
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=earlier_adverse,
            FAKE_COMMENTS=clean_comment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        tied_adverse = self._review_record(
            head,
            "Codex Review: found a release-blocking issue.",
            timestamp="2026-08-18T12:01:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{clean}\n{tied_adverse}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting or ambiguous", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_clean_security_review_is_neutral_to_required_code_review(self):
        head = "b" * 40
        clean = self._comment_record(
            self._codex_comment(head[:10]),
            timestamp="2026-08-18T12:01:00Z",
        )
        security = self._comment_record(
            self._codex_security_comment(head[:10]),
            record_id="202",
            timestamp="2026-08-18T12:02:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=f"{clean}\n{security}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=security,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no current exact-commit review evidence", result.stderr)

        adverse = self._comment_record(
            "Codex Review: found a release-blocking issue.\n\n"
            f"**Reviewed commit:** `{head[:10]}`",
            timestamp="2026-08-18T12:01:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=f"{adverse}\n{security}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting or ambiguous", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_legacy_unheaded_security_review_remains_accepted(self):
        head = "b" * 40
        clean = self._comment_record(
            self._codex_comment(head[:10]),
            timestamp="2026-08-18T12:01:00Z",
        )
        current = self._codex_security_comment(head[:10])
        legacy = current.split("\n", 2)[2]
        security = self._comment_record(
            legacy,
            record_id="202",
            timestamp="2026-08-18T12:02:00Z",
        )

        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=f"{clean}\n{security}",
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_security_evidence_is_independent_and_fails_closed(self):
        head = "c" * 40
        clean = self._comment_record(
            self._codex_comment(head[:10]),
            timestamp="2026-08-18T12:02:00Z",
        )
        valid_security = self._comment_record(
            self._codex_security_comment(head[:10]),
            record_id="203",
            timestamp="2026-08-18T12:03:00Z",
        )
        canonical = self._codex_security_comment(head[:10])
        malformed_bodies = (
            canonical.splitlines()[0],
            canonical.replace(
                "No security issues were found",
                "No important security issues were found",
            ),
            canonical.replace(
                f"**Reviewed commit:** `{head[:10]}`\n\n",
                "",
            ),
            canonical.replace(
                f"**Reviewed commit:** `{head[:10]}`",
                "**Reviewed commit:** `not-a-commit`",
            ),
            self._codex_security_comment("e" * 40),
        )
        for index, malformed in enumerate(malformed_bodies, start=1):
            with self.subTest(index=index):
                adverse_security = self._comment_record(
                    malformed,
                    record_id="202",
                    timestamp="2026-08-18T12:01:00Z",
                )
                result = self._run_audit(
                    FAKE_HEAD_SHA=head,
                    FAKE_REVIEWS="",
                    FAKE_COMMENTS=f"{adverse_security}\n{clean}",
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("security-review evidence", result.stderr)

                result = self._run_audit(
                    FAKE_HEAD_SHA=head,
                    FAKE_REVIEWS="",
                    FAKE_COMMENTS=(
                        f"{adverse_security}\n{clean}\n{valid_security}"
                    ),
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_security_review_record_requires_matching_body_marker(self):
        head = "d" * 40
        clean = self._review_record(
            head,
            timestamp="2026-08-18T12:01:00Z",
        )
        security_body = self._codex_security_comment(head[:10])
        security = self._review_record(
            head,
            security_body,
            record_id="102",
            timestamp="2026-08-18T12:02:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{clean}\n{security}",
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        stale_marker = self._codex_security_comment("e" * 40)
        security = self._review_record(
            head,
            stale_marker,
            record_id="102",
            timestamp="2026-08-18T12:02:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{clean}\n{security}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("security-review evidence", result.stderr)

        stale_security = self._review_record(
            "e" * 40,
            self._codex_security_comment("e" * 40),
            record_id="102",
            timestamp="2026-08-18T12:02:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=f"{clean}\n{stale_security}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("security-review evidence", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_exact_codex_suggestions_count_after_every_thread_is_resolved(self):
        head = "a" * 40
        review = self._review_record(
            head,
            self._suggestions_review(head[:10]),
        )
        result = self._run_audit(FAKE_HEAD_SHA=head, FAKE_REVIEWS=review)
        self.assertEqual(result.returncode, 0, result.stderr)

        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS=review,
            FAKE_UNRESOLVED="1",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unresolvedThreads=1", result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_stale_evidence_cannot_consume_later_current_comment(self):
        head = "8" * 40
        stale = "9" * 40
        comments = "\n".join(
            (
                self._comment_record(self._codex_comment(stale)),
                self._comment_record(self._codex_comment(head)),
            )
        )
        result = self._run_audit(
            FAKE_HEAD_SHA=head,
            FAKE_REVIEWS="",
            FAKE_COMMENTS=comments,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "release audit runs on Linux")
    def test_review_gate_fails_closed_on_api_pagination_and_blocking_state(self):
        script = (REPO_ROOT / "scripts" / "audit_release_reviews.sh").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("< <(\n    gh api", script)
        self.assertIn("capture_github_api_bounded reviews_output", script)
        self.assertIn("capture_github_api_bounded comments_output", script)
        self.assertIn("capture_github_api_bounded unresolved_output", script)
        self.assertIn("gh api --paginate", script)
        self.assertIn("gh api graphql --paginate", script)
        self.assertNotRegex(script, r"\w+_output=\$\(gh api")
        self.assertIn("trusted_codex_bot_id=199175422", script)

        for failure in (
            "releases",
            "publication-workflow",
            "publication-runs",
            "associated",
            "owner",
            "metadata",
            "decision",
            "threads",
            "reviews",
            "comments",
            "resolve",
        ):
            with self.subTest(failure=failure):
                result = self._run_audit(FAKE_FAILURE=failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("GitHub API failed", result.stderr)

        malformed_review = self._review_record(
            "6" * 40,
            timestamp="not-a-timestamp",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA="6" * 40,
            FAKE_REVIEWS=malformed_review,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("malformed review data", result.stderr)

        impossible_review = self._review_record(
            "6" * 40,
            timestamp="2026-02-31T25:00:00Z",
        )
        result = self._run_audit(
            FAKE_HEAD_SHA="6" * 40,
            FAKE_REVIEWS=impossible_review,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("malformed review data", result.stderr)

        human = self._review_record(
            "6" * 40, "", state="APPROVED", actor_id="202", login="reviewer",
            actor_type="User",
        )
        result = self._run_audit(
            FAKE_FAILURE="permission",
            FAKE_HEAD_SHA="6" * 40,
            FAKE_REVIEWS=human,
            FAKE_DECISION="APPROVED",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GitHub API failed", result.stderr)

        for overrides, message in (
            ({"FAKE_DECISION": "CHANGES_REQUESTED"}, "CHANGES_REQUESTED"),
            ({"FAKE_UNRESOLVED": "1"}, "unresolvedThreads=1"),
            ({"FAKE_PENDING_REVIEWERS": "1"}, "pending human review"),
            ({"FAKE_UNRESOLVED": ""}, "no review-thread page"),
        ):
            with self.subTest(overrides=overrides):
                result = self._run_audit(**overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
