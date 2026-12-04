"""Behavioral contracts for the maintainer release entry point.

The local command gates and dispatches publication, then owns only the explicit
compatibility-alias handoff. Irreversible registry and immutable GitHub writes
belong to protected workflows.
"""

from __future__ import annotations

import copy
import io
import json
import importlib.util
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

from tests._project_metadata import (
    CURRENT_MINOR_TAG,
    CURRENT_TAG,
    CURRENT_VERSION,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "publish_release.py"
TAG = CURRENT_TAG
SHA = "1" * 40
CONTROL_SHA = "2" * 40
RUN_ID = 7654321
RUN_ATTEMPT = 3
ALIAS = CURRENT_MINOR_TAG
_MAJOR, _MINOR, _PATCH = (int(part) for part in CURRENT_VERSION.split("."))
OTHER_TAG = f"v{_MAJOR}.{_MINOR}.{_PATCH + 1}"


def _main_ruleset_contract() -> dict:
    return json.loads(
        (REPO_ROOT / ".github" / "rulesets" / "protect-main.json").read_text(
            encoding="utf-8"
        )
    )


def _main_ruleset_detail() -> dict:
    contract = _main_ruleset_contract()
    rules = []
    for rule in contract["rules"]:
        if rule["type"] != "pull_request":
            rules.append(rule)
            continue
        rules.append(
            {
                **rule,
                "parameters": {
                    **rule["parameters"],
                    "required_reviewers": [],
                    "require_extra_approval_for_unattributed_changes": True,
                },
            }
        )
    return {
        **contract,
        "id": 8,
        "rules": rules,
        "source_type": "Repository",
        "source": "yzm1/boundver",
        "current_user_can_bypass": "never",
    }


def _main_branch_detail(sha: str = SHA) -> dict:
    return {
        "name": "main",
        "commit": {"sha": sha},
        "protected": True,
        "protection": {
            "enabled": False,
            "required_status_checks": {
                "enforcement_level": "off",
                "contexts": [],
                "checks": [],
            },
        },
        "protection_url": (
            "https://api.github.com/repos/yzm1/boundver/branches/main/protection"
        ),
    }


def _load_script():
    spec = importlib.util.spec_from_file_location("publish_release", SCRIPT)
    if spec is None or spec.loader is None:  # pragma: no cover - import invariant
        raise AssertionError(f"cannot import {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _run(*arguments: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def _init_repo(root: Path) -> str:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "release-test@example.invalid"],
        cwd=root,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Release Test"], cwd=root, check=True
    )
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "boundver"\nversion = "{CURRENT_VERSION}"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "pyproject.toml"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "release candidate"], cwd=root, check=True)
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()


def _refs(root: Path) -> str:
    return subprocess.run(
        ["git", "show-ref"], cwd=root, capture_output=True, text=True
    ).stdout


def _resume_api_payloads(
    *,
    run_attempt: int = RUN_ATTEMPT,
    artifact_attempt: int | None = None,
    release_note_attempts: tuple[int, ...] = (),
    extra_verify_attempts: tuple[int, ...] = (),
    downstream_artifact_names: tuple[str, ...] = (),
) -> dict[str, object]:
    if artifact_attempt is None:
        artifact_attempt = run_attempt
    run_endpoint = f"repos/yzm1/boundver/actions/runs/{RUN_ID}"
    association = {
        "id": RUN_ID,
        "head_branch": TAG,
        "head_sha": SHA,
    }
    artifacts = [
        {
            "id": 41,
            "size_in_bytes": 100,
            "name": f"python-dist-{TAG}-{RUN_ID}-{artifact_attempt}",
            "expired": False,
            "expires_at": "2999-01-01T00:00:00Z",
            "digest": f"sha256:{'a' * 64}",
            "workflow_run": dict(association),
        },
        {
            "id": 42,
            "size_in_bytes": 200,
            "name": f"release-assets-{TAG}-{RUN_ID}-{artifact_attempt}",
            "expired": False,
            "expires_at": "2999-01-01T00:00:00Z",
            "digest": f"sha256:{'b' * 64}",
            "workflow_run": dict(association),
        },
    ]
    for index, note_attempt in enumerate(release_note_attempts, start=43):
        artifacts.append(
            {
                "id": index,
                "size_in_bytes": 50,
                "name": f"release-notes-{SHA}-{RUN_ID}-{note_attempt}",
                "expired": False,
                "expires_at": "2999-01-01T00:00:00Z",
                "digest": f"sha256:{'c' * 64}",
                "workflow_run": dict(association),
            }
        )
    for index, name in enumerate(
        downstream_artifact_names, start=43 + len(release_note_attempts)
    ):
        artifacts.append(
            {
                "id": index,
                "size_in_bytes": 50,
                "name": name,
                "expired": False,
                "expires_at": "2999-01-01T00:00:00Z",
                "digest": f"sha256:{'d' * 64}",
                "workflow_run": dict(association),
            }
        )
    jobs = [
        {
            "id": 31,
            "name": "verify-release",
            "run_id": RUN_ID,
            "run_attempt": artifact_attempt,
            "head_sha": SHA,
            "status": "completed",
            "conclusion": "success",
        }
    ]
    for job_id, verify_attempt in enumerate(extra_verify_attempts, start=32):
        jobs.append(
            {
                "id": job_id,
                "name": "verify-release",
                "run_id": RUN_ID,
                "run_attempt": verify_attempt,
                "head_sha": SHA,
                "status": "completed",
                "conclusion": "success",
            }
        )
    return {
        run_endpoint: {
            "id": RUN_ID,
            "repository": {"full_name": "yzm1/boundver"},
            "path": ".github/workflows/publish.yml",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "failure",
            "head_branch": TAG,
            "head_sha": SHA,
            "run_attempt": run_attempt,
        },
        f"{run_endpoint}/jobs?filter=all&per_page=100": {
            "total_count": len(jobs),
            "jobs": jobs,
        },
        f"{run_endpoint}/artifacts?per_page=100": {
            "total_count": len(artifacts),
            "artifacts": artifacts,
        },
    }


def _container_recovery_api_payloads(container_run_id: int) -> dict[str, object]:
    container_control_sha = "3" * 40
    endpoint = f"repos/yzm1/boundver/actions/runs/{container_run_id}"
    association = {
        "id": container_run_id,
        "head_branch": "main",
        "head_sha": container_control_sha,
    }
    return {
        endpoint: {
            "id": container_run_id,
            "repository": {"full_name": "yzm1/boundver"},
            "path": ".github/workflows/publish.yml",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "failure",
            "head_branch": "main",
            "head_sha": container_control_sha,
            "run_attempt": 3,
            "display_title": (
                f"publish:{TAG}@{SHA}:alias={ALIAS}:resume={RUN_ID}"
            ),
        },
        f"{endpoint}/jobs?filter=all&per_page=100": {
            "total_count": 2,
            "jobs": [
                {
                    "id": 51,
                    "name": "verify-release",
                    "run_id": container_run_id,
                    "run_attempt": 3,
                    "head_sha": container_control_sha,
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "id": 52,
                    "name": "Publish and verify the release container / build",
                    "run_id": container_run_id,
                    "run_attempt": 3,
                    "head_sha": container_control_sha,
                    "status": "completed",
                    "conclusion": "failure",
                },
            ],
        },
        f"{endpoint}/artifacts?per_page=100": {
            "total_count": 2,
            "artifacts": [
                {
                    "id": 61,
                    "size_in_bytes": 100,
                    "name": f"release-notes-{SHA}-{container_run_id}-2",
                    "expired": False,
                    "expires_at": "2999-01-01T00:00:00Z",
                    "digest": "sha256:" + "c" * 64,
                    "workflow_run": dict(association),
                },
                {
                    "id": 62,
                    "size_in_bytes": 200,
                    "name": f"boundver-container-{container_run_id}-3",
                    "expired": False,
                    "expires_at": "2999-01-01T00:00:00Z",
                    "digest": "sha256:" + "d" * 64,
                    "workflow_run": dict(association),
                },
            ],
        },
    }


def _verify_release_job_log(
    *,
    tag: str = TAG,
    sha: str = SHA,
    alias: str = ALIAS,
    repetitions: int = 2,
) -> str:
    lines: list[str] = []
    for index in range(repetitions):
        timestamp = f"2026-08-14T09:20:{21 + index:02d}.1234567Z"
        lines.extend(
            (
                f"{timestamp}   RELEASE_TAG: {tag}",
                f"{timestamp}   RELEASE_SHA: {sha}",
                f"{timestamp}   COMPATIBILITY_ALIAS: {alias}",
            )
        )
    return "\n".join(lines) + "\n"


class PublishReleaseInterfaceTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "native Windows process exit status")
    def test_native_windows_cancellation_retains_checkout_after_pipe_eof(self):
        publisher = _load_script()
        native_exit = (
            "import ctypes; terminate=ctypes.windll.kernel32.ExitProcess; "
            "terminate.argtypes=[ctypes.c_uint]; terminate(0xC000013A)"
        )
        retained = None
        try:
            with self.assertRaisesRegex(publisher.UnsafeSubprocessCleanupError, "workspace retained"):
                with publisher._release_temporary_directory() as temporary:
                    retained = Path(temporary)
                    publisher._run([sys.executable, "-I", "-c", native_exit], cwd=REPO_ROOT)
            self.assertTrue(retained.is_dir())
        finally:
            # This fixture exits immediately and starts no descendants.
            if retained is not None and retained.exists():
                self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                self.assertTrue(retained.name.startswith("bv-rel-"))
                shutil.rmtree(retained)

    def test_signal_and_cancellation_exits_are_unsafe_even_after_pipe_eof(self):
        publisher = _load_script()
        for returncode in (-9, -15, -2, 125, *range(129, 256), 256, 0xC000013A, -1073741510, 0xC0000005):
            with self.subTest(returncode=returncode):
                process = mock.Mock(returncode=returncode)
                process.wait.return_value = returncode
                process.stdout = io.BytesIO(b"")
                process.stderr = io.BytesIO(b"")
                with mock.patch.object(publisher.subprocess, "Popen", return_value=process):
                    with self.assertRaises(publisher.UnsafeSubprocessCleanupError):
                        publisher._run([sys.executable], cwd=REPO_ROOT)

    @unittest.skipUnless(os.name == "posix", "POSIX wrapped signal statuses")
    def test_python_wrapper_signal_exit_retains_checkout_after_pipe_eof(self):
        publisher = _load_script()
        for signum in (signal.SIGKILL, signal.SIGTERM):
            child = f"import os; os.kill(os.getpid(), {int(signum)})"
            wrapper = (
                "import subprocess, sys; "
                f"result=subprocess.run([sys.executable, '-I', '-c', {child!r}]); "
                "raise SystemExit(result.returncode)"
            )
            retained = None
            try:
                with self.subTest(signum=signum), self.assertRaisesRegex(
                    publisher.UnsafeSubprocessCleanupError, "workspace retained"
                ):
                    with publisher._release_temporary_directory() as temporary:
                        retained = Path(temporary)
                        publisher._run([sys.executable, "-I", "-c", wrapper], cwd=REPO_ROOT)
                self.assertTrue(retained.is_dir())
            finally:
                # subprocess.run has reaped the self-signalling child; the
                # wrapper starts no other descendants or delayed operations.
                if retained is not None and retained.exists():
                    self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                    self.assertTrue(retained.name.startswith("bv-rel-"))
                    shutil.rmtree(retained)

    @unittest.skipUnless(os.name == "posix", "POSIX helper timeout")
    def test_posix_helper_timeout_retains_checkout_with_closed_child_pipes(self):
        publisher = _load_script()
        retained = None
        marker = None
        try:
            with self.assertRaisesRegex(
                publisher.UnsafeSubprocessCleanupError, "command timed out.*workspace retained"
            ):
                with publisher._release_temporary_directory() as temporary:
                    retained = Path(temporary)
                    marker = retained / "child-finished"
                    ready = retained / "child-started"
                    child = (
                        "import time; from pathlib import Path; "
                        f"Path({str(ready)!r}).touch(); time.sleep(3); "
                        f"Path({str(marker)!r}).touch()"
                    )
                    parent = (
                        "import subprocess, sys, time; "
                        f"subprocess.Popen([sys.executable, '-I', '-c', {child!r}], "
                        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(30)"
                    )
                    original_popen = publisher.subprocess.Popen

                    def spawn_ready(*args, **kwargs):
                        process = original_popen(*args, **kwargs)
                        deadline = time.monotonic() + 15
                        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                            time.sleep(0.01)
                        return process

                    with mock.patch.object(publisher.subprocess, "Popen", side_effect=spawn_ready):
                        publisher._run(
                            [sys.executable, "-I", "-c", parent],
                            cwd=REPO_ROOT, timeout_seconds=1,
                        )
            self.assertTrue(ready.exists(), "regression child never started")
            self.assertTrue(retained.is_dir())
            deadline = time.monotonic() + 10
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(marker.exists(), "helper child never finished its delayed write")
        finally:
            # Only delete this fixture's retained checkout after the child
            # completed its final operation, including on assertion failures.
            if retained is not None and marker is not None and marker.exists():
                self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                self.assertTrue(retained.name.startswith("bv-rel-"))
                shutil.rmtree(retained)

    def test_outer_timeout_preserves_child_unsafe_status(self):
        publisher = _load_script()
        process = mock.Mock(returncode=125)
        process.stdout = io.BytesIO(b"")
        process.stderr = io.BytesIO(b"")
        process.wait.side_effect = [subprocess.TimeoutExpired(["verifier"], 1), 0]
        with mock.patch.object(publisher.subprocess, "Popen", return_value=process), mock.patch.object(
            publisher, "os", SimpleNamespace(name="nt", environ=os.environ)
        ), mock.patch.object(publisher._release_platform, "terminate_windows_process_tree"):
            with self.assertRaisesRegex(
                publisher.UnsafeSubprocessCleanupError, "uncertain containment"
            ):
                publisher._run(["verifier"], cwd=REPO_ROOT, timeout_seconds=1)

    @unittest.skipUnless(os.name == "posix", "POSIX session-separated descendants")
    def test_session_separated_descendant_cannot_trigger_checkout_deletion(self):
        publisher = _load_script()
        verifier_path = REPO_ROOT / "scripts" / "verify_release_candidate.py"
        retained = None
        started = time.monotonic()
        try:
            with self.assertRaisesRegex(
                publisher.UnsafeSubprocessCleanupError, "workspace retained"
            ):
                with publisher._release_temporary_directory() as temporary:
                    retained = Path(temporary)
                    marker = retained / "escaped-child-finished"
                    child = (
                        "import time; from pathlib import Path; time.sleep(3); "
                        f"Path({str(marker)!r}).touch()"
                    )
                    phase = (
                        "import subprocess, sys, time; "
                        f"subprocess.Popen([sys.executable, '-I', '-c', {child!r}], "
                        "start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                        "time.sleep(30)"
                    )
                    code = (
                        "import importlib.util, os, sys; from pathlib import Path; "
                        f"spec=importlib.util.spec_from_file_location('verifier', {str(verifier_path)!r}); "
                        "verifier=importlib.util.module_from_spec(spec); spec.loader.exec_module(verifier)\n"
                        "def verify(*args, **kwargs):\n"
                        f" verifier._run([sys.executable, '-I', '-c', {phase!r}], "
                        f"cwd=Path({temporary!r}), env=os.environ, timeout_seconds=1, capture_output=True)\n"
                        "verifier.verify_candidate=verify\n"
                        f"sys.exit(verifier.main(['--tag', {TAG!r}, '--release-sha', {SHA!r}]))\n"
                    )
                    publisher._run([sys.executable, "-I", "-c", code], cwd=REPO_ROOT)
            self.assertTrue(retained.is_dir())
            deadline = time.monotonic() + 10
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "session-separated child never finished")
        finally:
            # The fixture child exits naturally after its one write. Never
            # remove its checkout while that delayed operation can still run.
            time.sleep(max(0, 5 - (time.monotonic() - started)))
            if retained is not None and retained.exists():
                self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                self.assertTrue(retained.name.startswith("bv-rel-"))
                shutil.rmtree(retained)

    def test_verifier_unsafe_exit_retains_workspace_even_with_pipe_eof(self):
        publisher = _load_script()
        verifier_path = REPO_ROOT / "scripts" / "verify_release_candidate.py"
        code = (
            "import importlib.util, sys; "
            f"spec=importlib.util.spec_from_file_location('verifier', {str(verifier_path)!r}); "
            "verifier=importlib.util.module_from_spec(spec); spec.loader.exec_module(verifier)\n"
            "def unsafe(*args, **kwargs):\n"
            " raise verifier.UnsafeCandidateCleanupError('tree termination failed')\n"
            "verifier.verify_candidate=unsafe\n"
            f"sys.exit(verifier.main(['--tag', {TAG!r}, '--release-sha', {SHA!r}]))\n"
        )
        retained = None
        try:
            with self.assertRaisesRegex(
                publisher.UnsafeSubprocessCleanupError, "workspace retained"
            ):
                with publisher._release_temporary_directory() as temporary:
                    retained = Path(temporary)
                    publisher._run([sys.executable, "-I", "-c", code], cwd=REPO_ROOT)
            self.assertTrue(retained.is_dir())
        finally:
            if retained is not None and retained.exists():
                self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                self.assertTrue(retained.name.startswith("bv-rel-"))
                shutil.rmtree(retained)

    def test_parent_cancellation_grace_escalates_with_bounded_waits(self):
        publisher = _load_script()
        process = mock.Mock(stdout=io.BytesIO(), stderr=io.BytesIO())
        process.wait.side_effect = [
            KeyboardInterrupt(), subprocess.TimeoutExpired("fixture", 10), 0
        ]
        with mock.patch.object(publisher, "os", SimpleNamespace(name="posix", environ=os.environ)), mock.patch.object(
            publisher.subprocess, "Popen", return_value=process
        ):
            with self.assertRaises(publisher.UnsafeSubprocessCleanupError):
                publisher._run_bytes([sys.executable], cwd=REPO_ROOT, timeout_seconds=1)
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_args_list, [
            mock.call(timeout=1), mock.call(timeout=10), mock.call(timeout=5)
        ])

    def test_failed_windows_termination_retains_workspace_and_reaps_owned_root(self):
        publisher = _load_script()
        for failure in (
            RuntimeError("system lookup failed"), subprocess.TimeoutExpired("taskkill", 15),
            KeyboardInterrupt(), SystemExit(143), None,
        ):
            with self.subTest(failure=type(failure).__name__):
                process = mock.Mock(stdout=io.BytesIO(), stderr=io.BytesIO())
                process.wait.side_effect = [
                    KeyboardInterrupt(), subprocess.TimeoutExpired("root", 5) if failure is None else 0
                ]
                retained = None
                try:
                    with self.assertRaisesRegex(publisher.UnsafeSubprocessCleanupError, "workspace retained"):
                        with publisher._release_temporary_directory() as directory:
                            retained = Path(directory)
                            with mock.patch.object(publisher, "os", SimpleNamespace(name="nt", environ=os.environ)), mock.patch.object(
                                publisher.subprocess, "Popen", return_value=process
                            ), mock.patch.object(
                                publisher._release_platform, "terminate_windows_process_tree", side_effect=failure
                            ):
                                publisher._run_bytes([sys.executable], cwd=REPO_ROOT, timeout_seconds=1)
                    self.assertTrue(retained.is_dir(), "unsafe workspace was deleted")
                    if failure is not None:
                        process.kill.assert_called_once_with()
                    self.assertEqual(process.wait.call_args_list, [mock.call(timeout=1), mock.call(timeout=5)])
                finally:
                    if retained is not None and retained.exists():
                        self.assertEqual(retained.resolve().parent, Path(tempfile.gettempdir()).resolve())
                        self.assertTrue(retained.name.startswith("bv-rel-"))
                        shutil.rmtree(retained)

    @unittest.skipUnless(os.name == "posix", "POSIX parent cancellation")
    def test_publisher_cancellation_waits_for_verifier_group_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ready, marker = root / "ready", root / "survived"
            child = (
                "import time; from pathlib import Path; "
                f"Path({str(ready)!r}).touch(); time.sleep(3); "
                f"Path({str(marker)!r}).touch()"
            )
            verifier_path = SCRIPT.with_name("verify_release_candidate.py")
            verifier_code = (
                "import importlib.util, os, sys, time; from pathlib import Path; "
                f"spec=importlib.util.spec_from_file_location('verifier', {str(verifier_path)!r}); "
                "verifier=importlib.util.module_from_spec(spec); spec.loader.exec_module(verifier); "
                "original=verifier._terminate_command_tree; "
                "verifier._terminate_command_tree=lambda process: (time.sleep(0.5), original(process)); "
                f"verifier._run([sys.executable, '-I', '-c', {child!r}], "
                f"cwd=Path({str(root)!r}), env=os.environ, timeout_seconds=30)"
            )
            worker_code = (
                "import importlib.util, os, sys; from pathlib import Path; "
                f"spec=importlib.util.spec_from_file_location('publisher', {str(SCRIPT)!r}); "
                "publisher=importlib.util.module_from_spec(spec); sys.modules[spec.name]=publisher; "
                "spec.loader.exec_module(publisher)\n"
                "try:\n"
                f" publisher._run([sys.executable, '-I', '-c', {verifier_code!r}], "
                f"cwd=Path({str(root)!r}), env=dict(os.environ), timeout_seconds=30)\n"
                "except (KeyboardInterrupt, publisher.UnsafeSubprocessCleanupError):\n raise SystemExit(0)\n"
                "raise SystemExit('parent cancellation was not propagated')\n"
            )
            worker = subprocess.Popen(
                [sys.executable, "-I", "-c", worker_code],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "detached phase never started")
                os.killpg(worker.pid, signal.SIGINT)
                _, stderr = worker.communicate(timeout=20)
                self.assertEqual(worker.returncode, 0, stderr)
                time.sleep(3)
                self.assertFalse(marker.exists(), "publisher killed the verifier before cleanup")
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait(timeout=5)

    def test_isolated_direct_startup_loads_adjacent_platform_helper(self):
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gated boundver release", result.stdout.lower())

    def test_subprocess_capture_enforces_independent_stream_limits(self):
        publisher = _load_script()
        completed = publisher._run(
            (sys.executable, "-c", "print('ok', end='')"),
            cwd=REPO_ROOT,
            max_stdout_bytes=2,
            max_stderr_bytes=2,
        )
        self.assertEqual(completed.stdout, "ok")

        cases = (
            ("stdout", "import sys; sys.stdout.write('x' * 64)"),
            ("stderr", "import sys; sys.stderr.write('x' * 64)"),
        )
        for stream, program in cases:
            with self.subTest(stream=stream), self.assertRaisesRegex(
                publisher.GateError,
                rf"{stream} exceeds the 8-byte limit",
            ):
                publisher._run(
                    (sys.executable, "-c", program),
                    cwd=REPO_ROOT,
                    max_stdout_bytes=8,
                    max_stderr_bytes=8,
                )

    def test_github_json_uses_utf8_instead_of_windows_ansi(self):
        publisher = _load_script()
        payload = {"name": "release \u201d caf\u00e9 \u4e2d\u6587"}
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.assertIn(b"\x9d", encoded)
        raw = subprocess.CompletedProcess(["gh", "api"], 0, encoded, b"")
        with mock.patch.object(
            publisher.locale, "getpreferredencoding", return_value="cp1252"
        ), mock.patch.object(publisher, "_run_bytes", return_value=raw):
            self.assertEqual(
                publisher._gh_json(Path("."), "yzm1/boundver", "repos/x/y"),
                payload,
            )

    def test_paginated_github_json_uses_utf8_instead_of_windows_ansi(self):
        publisher = _load_script()
        item = {"name": "release \u201d \u4e2d\u6587"}
        for collection in (None, "workflow_runs"):
            with self.subTest(collection=collection):
                page = {collection: [item]} if collection else [item]
                raw = subprocess.CompletedProcess(
                    ["gh", "api"], 0,
                    json.dumps([page], ensure_ascii=False).encode("utf-8"), b"",
                )
                with mock.patch.object(
                    publisher.locale, "getpreferredencoding", return_value="cp1252"
                ), mock.patch.object(publisher, "_run_bytes", return_value=raw):
                    self.assertEqual(
                        publisher._gh_paginated_list(
                            Path("."), "repos/x/y/releases", collection=collection,
                        ),
                        [item],
                    )

    def test_github_command_errors_decode_utf8_without_masking_failure(self):
        publisher = _load_script()
        detail = "API refused release \u201d \u4e2d\u6587"
        raw = subprocess.CompletedProcess(
            ["gh", "workflow", "run"], 1, b"", detail.encode("utf-8"),
        )
        with mock.patch.object(
            publisher.locale, "getpreferredencoding", return_value="cp1252"
        ), mock.patch.object(publisher, "_run_bytes", return_value=raw):
            with self.assertRaises(publisher.GateError) as raised:
                publisher._run(("gh", "workflow", "run"), cwd=Path("."))
        self.assertIn(detail, str(raised.exception))

    def test_github_json_rejects_non_utf8_instead_of_reinterpreting_bytes(self):
        publisher = _load_script()
        raw = subprocess.CompletedProcess(
            ["gh", "api"], 0, b'{"name":"\xff"}', b"",
        )
        with mock.patch.object(
            publisher.locale, "getpreferredencoding", return_value="cp1252"
        ), mock.patch.object(publisher, "_run_bytes", return_value=raw):
            with self.assertRaises((publisher.GateError, UnicodeDecodeError)):
                publisher._gh_json(Path("."), "yzm1/boundver", "repos/x/y")

    def test_native_command_preserves_locale_decoding(self):
        publisher = _load_script()
        raw = subprocess.CompletedProcess(["git", "status"], 0, b"caf\xe9\r\n", b"")
        with mock.patch.object(
            publisher.locale, "getpreferredencoding", return_value="cp1252"
        ), mock.patch.object(publisher, "_run_bytes", return_value=raw):
            result = publisher._run(("git", "status"), cwd=Path("."))
        self.assertEqual(result.stdout, "caf\u00e9\n")

    def test_failed_command_reports_both_bounded_output_streams(self):
        publisher = _load_script()
        program = (
            "import sys; "
            "sys.stdout.write('useful pytest failure\\n' + 'o' * 5000); "
            "sys.stderr.write('wrapper error'); "
            "raise SystemExit(1)"
        )
        with self.assertRaises(publisher.GateError) as raised:
            publisher._run(
                (sys.executable, "-c", program),
                cwd=REPO_ROOT,
                max_stdout_bytes=6000,
                max_stderr_bytes=100,
            )

        detail = str(raised.exception)
        self.assertIn("useful pytest failure", detail)
        self.assertIn("[diagnostic truncated]", detail)
        self.assertIn("wrapper error", detail)
        self.assertLessEqual(
            len(detail),
            publisher.MAX_COMMAND_DIAGNOSTIC_CHARS + 512,
        )

    def test_subprocess_capture_has_a_wall_clock_limit(self):
        publisher = _load_script()
        with self.assertRaisesRegex(publisher.GateError, "command timed out"):
            publisher._run(
                (sys.executable, "-I", "-c", "import time; time.sleep(2)"),
                cwd=REPO_ROOT,
                timeout_seconds=1,
            )

    def test_fixture_cli_declares_its_import_path_without_disabling_safe_path(self):
        from tests._parity import run_cli

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with mock.patch.dict(os.environ, {"PYTHONSAFEPATH": "1"}), mock.patch(
                "tests._parity.subprocess.run"
            ) as run:
                run_cli(root, "validate-config")
            environment = run.call_args.kwargs["env"]
            self.assertEqual(environment["PYTHONSAFEPATH"], "1")
            self.assertIn(str(root), environment["PYTHONPATH"].split(os.pathsep))

    def test_leaked_descendant_pipe_retains_bounded_failure_diagnostics(self):
        publisher = _load_script()
        program = "\n".join((
            "import pathlib, subprocess, sys",
            "child = subprocess.Popen([sys.executable, '-I', '-c', "
            "'import time; time.sleep(30)'])",
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid))",
            "print('underlying test failure: ' + 'x' * 6000, flush=True)",
            "print('failure summary at tail', flush=True)",
            "print('stderr opening context: ' + 'y' * 6000, file=sys.stderr, flush=True)",
            "print('stderr final summary', file=sys.stderr, flush=True)",
            "raise SystemExit(7)",
        ))
        with tempfile.TemporaryDirectory() as temporary:
            pid_file = Path(temporary) / "owned-child.pid"
            try:
                with self.assertRaises(publisher.GateError) as raised:
                    publisher._run(
                        (sys.executable, "-I", "-c", program, str(pid_file)),
                        cwd=REPO_ROOT,
                    )
                message = str(raised.exception)
                self.assertIn("output pipes did not close", message)
                self.assertIn("parent exit 7", message)
                # Marker literals also appear in the echoed -c argument;
                # only the captured payload proves they survived trimming.
                detail = message.split("(parent exit 7)\n", 1)[1]
                self.assertIn("underlying test failure", detail)
                self.assertIn("failure summary at tail", detail)
                self.assertIn("stderr opening context", detail)
                self.assertIn("stderr final summary", detail)
                self.assertIn("[diagnostic truncated]", detail)
                self.assertLessEqual(len(detail), publisher.MAX_COMMAND_DIAGNOSTIC_CHARS)
            finally:
                if pid_file.exists():
                    try:
                        os.kill(int(pid_file.read_text()), signal.SIGTERM)
                    except ProcessLookupError:
                        pass

    def test_release_json_shape_is_rejected_before_decoder_allocation(self):
        publisher = _load_script()
        with mock.patch.object(
            publisher, "MAX_JSON_TOKENS", 2
        ), mock.patch.object(
            publisher.json,
            "loads",
            side_effect=AssertionError("decoder must not run"),
        ), self.assertRaisesRegex(ValueError, "structural limit"):
            publisher._strict_json_loads("[0,0,0]")

    def test_release_tools_cannot_be_shadowed_by_repository_files(self):
        publisher = _load_script()
        with mock.patch.object(
            publisher.shutil, "which", return_value=str(SCRIPT)
        ), self.assertRaisesRegex(publisher.GateError, "inside the repository"):
            publisher._trusted_tool("gh", REPO_ROOT)

    def test_release_remote_is_validated_before_any_git_command(self):
        publisher = _load_script()
        for remote in ("--upload-pack=malicious", "../remote", "https://example.invalid"):
            with self.subTest(remote=remote), mock.patch.object(
                publisher, "_git"
            ) as git, self.assertRaisesRegex(
                publisher.GateError,
                "release remote name is malformed",
            ):
                publisher._repo_identity(REPO_ROOT, remote)
            git.assert_not_called()

    def test_release_git_commands_disable_replacements_hooks_and_prompts(self):
        publisher = _load_script()
        completed = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(publisher, "_run", return_value=completed) as run:
            publisher._git_result(
                REPO_ROOT,
                ("merge-base", "--is-ancestor", "a" * 40, "b" * 40),
                check=False,
            )
        environment = run.call_args.kwargs["env"]
        self.assertEqual(environment["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertEqual(environment["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(environment["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(environment["GIT_CONFIG_KEY_0"], "core.hooksPath")
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], os.devnull)

    def test_tool_environment_removes_release_credentials(self):
        publisher = _load_script()
        credential_path = "C:/maintainer/credentials"
        with tempfile.TemporaryDirectory() as temporary:
            sandbox = Path(temporary) / "environment"
            sanitized = publisher._sanitized_tool_environment(
                {
                    "PATH": "safe-tools",
                    "PATHEXT": ".EXE;.CMD",
                    "SYSTEMROOT": "C:/Windows",
                    "LANG": "C.UTF-8",
                    "GH_TOKEN": "secret",
                    "BOUNDVER_RELEASE_REVIEW_TOKEN": "read-secret",
                    "TWINE_PASSWORD": "secret",
                    "CUSTOM_API_KEY": "secret",
                    "PIP_EXTRA_INDEX_URL": "https://credentials.invalid/simple",
                    "PYTHONPATH": "C:/hostile-imports",
                    "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "core.hooksPath",
                    "GIT_CONFIG_VALUE_0": "C:/hostile-hooks",
                    "VIRTUAL_ENV": "C:/unrelated-environment",
                    "HOME": credential_path,
                    "USERPROFILE": credential_path,
                    "DOCKER_AUTH_CONFIG": "secret-json",
                    "DOCKER_CONFIG": credential_path,
                    "KUBECONFIG": f"{credential_path}/kube",
                    "CI_JOB_JWT": "secret-jwt",
                    "NETRC": f"{credential_path}/netrc",
                    "AWS_PROFILE": "production",
                    "HTTP_PROXY": "https://secret@proxy.invalid",
                    "UNRELATED": "must-not-survive",
                },
                sandbox_root=sandbox,
            )

            self.assertEqual(sanitized["PATH"], "safe-tools")
            self.assertEqual(sanitized["PATHEXT"], ".EXE;.CMD")
            self.assertEqual(sanitized["SYSTEMROOT"], "C:/Windows")
            self.assertEqual(sanitized["LANG"], "C.UTF-8")
            self.assertEqual(
                sanitized["PIP_INDEX_URL"], "https://pypi.org/simple"
            )
            self.assertEqual(sanitized["PIP_CONFIG_FILE"], os.devnull)
            self.assertEqual(Path(sanitized["HOME"]), sandbox.resolve() / "home")
            self.assertEqual(sanitized["HOME"], sanitized["USERPROFILE"])
            self.assertEqual(
                Path(sanitized["DOCKER_CONFIG"]),
                sandbox.resolve() / "config" / "docker",
            )
            self.assertEqual(
                Path(sanitized["KUBECONFIG"]),
                sandbox.resolve() / "config" / "kube" / "config",
            )
            for directory_name in (
                "HOME",
                "TMPDIR",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
                "XDG_DATA_HOME",
                "XDG_RUNTIME_DIR",
            ):
                self.assertTrue(Path(sanitized[directory_name]).is_dir())

        for secret in (
            "GH_TOKEN",
            "BOUNDVER_RELEASE_REVIEW_TOKEN",
            "TWINE_PASSWORD",
            "CUSTOM_API_KEY",
            "PIP_EXTRA_INDEX_URL",
            "PYTHONPATH",
            "GIT_CONFIG_COUNT",
            "GIT_CONFIG_KEY_0",
            "GIT_CONFIG_VALUE_0",
            "VIRTUAL_ENV",
            "DOCKER_AUTH_CONFIG",
            "CI_JOB_JWT",
            "NETRC",
            "AWS_PROFILE",
            "HTTP_PROXY",
            "UNRELATED",
        ):
            self.assertNotIn(secret, sanitized)
        self.assertNotIn(credential_path, "\n".join(sanitized.values()))
        self.assertEqual(sanitized["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(sanitized["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(sanitized["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(sanitized["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(sanitized["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertEqual(sanitized["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(sanitized["GCM_INTERACTIVE"], "never")
        self.assertEqual(sanitized["GH_HOST"], "github.com")

    def test_repository_hygiene_executes_without_maintainer_credentials(self):
        publisher = _load_script()
        safe_environment = {"PATH": "safe-tools", "GH_HOST": "github.com"}
        completed = subprocess.CompletedProcess(
            args=["check_repo_hygiene.py"],
            returncode=0,
            stdout="hygiene passed\n",
            stderr="",
        )
        repo = Path("candidate")
        with mock.patch.object(
            publisher,
            "_sanitized_tool_environment",
            return_value=safe_environment,
        ) as sanitize, mock.patch.object(
            publisher,
            "_run",
            return_value=completed,
        ) as run:
            self.assertEqual(
                publisher._repository_hygiene(repo),
                "hygiene passed",
            )

        sanitize.assert_called_once_with(sandbox_root=mock.ANY)
        run.assert_called_once_with(
            (
                sys.executable,
                "-I",
                "scripts/check_repo_hygiene.py",
                "--repo",
                ".",
            ),
            cwd=repo,
            env=safe_environment,
        )

    def test_check_start_resume_and_alias_are_explicit_subcommands(self):
        top = _run("--help")
        self.assertEqual(top.returncode, 0, top.stderr)
        self.assertRegex(top.stdout, r"\{check,start,resume,alias\}")

        check = _run("check", "--help")
        self.assertEqual(check.returncode, 0, check.stderr)
        for option in ("--tag", "--repo", "--remote", "--format"):
            self.assertIn(option, check.stdout)

        start = _run("start", "--help")
        self.assertEqual(start.returncode, 0, start.stderr)
        for option in (
            "--tag",
            "--confirm",
            "--alias",
            "--repo",
            "--remote",
            "--format",
        ):
            self.assertIn(option, start.stdout)

        resume = _run("resume", "--help")
        self.assertEqual(resume.returncode, 0, resume.stderr)
        for option in (
            "--tag",
            "--confirm",
            "--alias",
            "--run-id",
            "--repo",
            "--remote",
            "--format",
        ):
            self.assertIn(option, resume.stdout)

        alias = _run("alias", "--help")
        self.assertEqual(alias.returncode, 0, alias.stderr)
        for option in (
            "--tag",
            "--confirm",
            "--alias",
            "--run-id",
            "--repo",
            "--remote",
            "--format",
        ):
            self.assertIn(option, alias.stdout)

    def test_start_requires_an_explicit_compatibility_alias_policy(self):
        result = _run(
            "start",
            "--tag",
            TAG,
            "--confirm",
            f"{TAG}@{SHA}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--alias", result.stderr)

    def test_start_rejects_an_alias_outside_the_release_minor_line(self):
        result = _run(
            "start",
            "--tag",
            TAG,
            "--alias",
            "v0",
            "--confirm",
            f"{TAG}@{SHA}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("alias", result.stderr.lower())

    def test_alias_requires_exact_line_run_and_confirmation(self):
        for arguments in (
            (
                "alias",
                "--tag",
                TAG,
                "--alias",
                "none",
                "--run-id",
                str(RUN_ID),
                "--confirm",
                f"{TAG}@{SHA}#{RUN_ID}",
            ),
            (
                "alias",
                "--tag",
                TAG,
                "--alias",
                ALIAS,
                "--run-id",
                str(RUN_ID),
                "--confirm",
                f"{TAG}@{SHA}#{RUN_ID + 1}",
            ),
        ):
            with self.subTest(arguments=arguments):
                result = _run(*arguments)
                self.assertNotEqual(result.returncode, 0)

    def test_active_alias_publication_is_exact_and_waiting(self):
        publisher = _load_script()
        payload = {
            "id": RUN_ID,
            "run_attempt": RUN_ATTEMPT,
            "event": "workflow_dispatch",
            "path": ".github/workflows/publish.yml",
            "status": "waiting",
            "conclusion": None,
            "head_branch": "main",
            "head_sha": CONTROL_SHA,
            "repository": {"full_name": "yzm1/boundver"},
        }
        with mock.patch.object(
            publisher, "_gh_json", return_value=payload
        ), mock.patch.object(publisher, "_require_reviewed_alias_control"):
            publication = publisher._active_alias_publication(
                Path("repo"), RUN_ID, TAG, SHA, CONTROL_SHA
            )
        self.assertEqual(publication["attempt"], RUN_ATTEMPT)
        self.assertEqual(publication["ref"], "main")
        self.assertEqual(publication["sha"], CONTROL_SHA)

        with mock.patch.object(
            publisher, "_gh_json", return_value=payload
        ), mock.patch.object(
            publisher,
            "_require_reviewed_alias_control",
            side_effect=publisher.GateError("control file changed"),
        ):
            with self.assertRaisesRegex(publisher.GateError, "control file changed"):
                publisher._active_alias_publication(
                    Path("repo"), RUN_ID, TAG, SHA, "3" * 40
                )

    def test_alias_evaluation_allows_only_its_active_publish_run(self):
        publisher = _load_script()
        publication = {
            "run_id": RUN_ID,
            "attempt": RUN_ATTEMPT,
            "ref": "main",
            "sha": CONTROL_SHA,
            "detail": "active publication",
        }
        dependency_names = (
            "_surface_inventory",
            "_repo_identity",
            "_clean",
            "_repository_hygiene",
            "_project_at_commit",
            "_main_identity",
            "_resume_release_state",
            "_release_is_on_main",
            "_github_controls",
            "_active_alias_publication",
        )
        replacements = {name: mock.DEFAULT for name in dependency_names}
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            publisher, "_head", return_value=CONTROL_SHA
        ), mock.patch.multiple(publisher, **replacements) as dependencies:
            for name in dependency_names[:-1]:
                dependencies[name].return_value = name
            dependencies["_active_alias_publication"].return_value = publication
            resolved = Path(td).resolve()
            control_sha, observed, checks = publisher._evaluate_alias(
                Path(td), "origin", TAG, ALIAS, RUN_ID, SHA
            )

        self.assertEqual(control_sha, CONTROL_SHA)
        self.assertEqual(observed, publication)
        self.assertTrue(all(check.status == "passed" for check in checks))
        dependencies["_github_controls"].assert_called_once_with(
            resolved,
            CONTROL_SHA,
            TAG,
            allow_resumable_release=True,
            expected_active_publication_run_id=RUN_ID,
        )
        dependencies["_active_alias_publication"].assert_called_once_with(
            resolved, RUN_ID, TAG, SHA, CONTROL_SHA
        )

    def test_alias_control_allows_only_ancestral_byte_identical_scripts(self):
        publisher = _load_script()
        self.assertEqual(
            publisher.ALIAS_CONTROL_PATHS,
            (
                "scripts/publish_release.py",
                "scripts/release_alias.py",
                "scripts/release_workflow.py",
                "scripts/_release_platform.py",
            ),
        )
        ancestor = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(
            publisher, "_run", return_value=ancestor
        ), mock.patch.object(
            publisher, "_git", return_value="a" * 40
        ) as git:
            detail = publisher._require_reviewed_alias_control(
                Path("repo"), SHA, CONTROL_SHA
            )
        self.assertIn("match", detail)
        self.assertEqual(git.call_count, 2 * len(publisher.ALIAS_CONTROL_PATHS))

        blobs = iter(("a" * 40, "b" * 40))
        with mock.patch.object(
            publisher, "_run", return_value=ancestor
        ), mock.patch.object(
            publisher, "_git", side_effect=lambda *_args, **_kwargs: next(blobs)
        ), self.assertRaisesRegex(publisher.GateError, "changed after publication"):
            publisher._require_reviewed_alias_control(Path("repo"), SHA, CONTROL_SHA)

    def test_local_alias_handoff_uses_owner_git_auth_and_hides_review_token(self):
        publisher = _load_script()
        publication = {
            "run_id": RUN_ID,
            "attempt": RUN_ATTEMPT,
            "ref": "main",
            "sha": CONTROL_SHA,
        }
        completed = [subprocess.CompletedProcess([], 0, "advanced\n", "")]
        with mock.patch.object(
            publisher, "_authenticated_alias_actor", return_value="owner"
        ) as actor, mock.patch.object(
            publisher, "_run", side_effect=completed
        ) as run, mock.patch.dict(
            os.environ, {publisher.REVIEW_TOKEN_ENV: "read-only-secret"}, clear=False
        ):
            detail = publisher._advance_alias_locally(
                Path("repo"), TAG, SHA, ALIAS, publication
            )
        self.assertEqual(detail, "advanced")
        actor.assert_called_once_with(Path("repo"))
        command = run.call_args_list[0].args[0]
        self.assertIn("release_alias.py", " ".join(map(str, command)))
        self.assertIn("advance", command)
        self.assertEqual(
            command[command.index("--remote") + 1],
            "https://github.com/yzm1/boundver.git",
        )
        self.assertNotIn("origin", command)
        self.assertNotIn(
            publisher.REVIEW_TOKEN_ENV, run.call_args_list[0].kwargs["env"]
        )

    def test_alias_command_advances_only_after_all_checks_pass(self):
        publisher = _load_script()
        publication = {
            "run_id": RUN_ID,
            "attempt": RUN_ATTEMPT,
            "ref": "main",
            "sha": CONTROL_SHA,
        }
        checks = [publisher.Check("gate", "passed", "exact")]
        with mock.patch.object(
            publisher,
            "_evaluate_alias",
            return_value=(CONTROL_SHA, publication, checks),
        ), mock.patch.object(publisher, "_main_identity"), mock.patch.object(
            publisher, "_advance_alias_locally", return_value="advanced"
        ) as advance, mock.patch("builtins.print") as output:
            result = publisher.main(
                [
                    "alias",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--run-id",
                    str(RUN_ID),
                    "--confirm",
                    f"{TAG}@{SHA}#{RUN_ID}",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(result, 0)
        advance.assert_called_once()
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["phase"], "alias")
        self.assertEqual(payload["status"], "advanced")

    def test_release_tag_and_alias_numeric_identifiers_are_ascii_only(self):
        invalid_tag = _run("check", "--tag", "v1.2.\u0663")
        self.assertNotEqual(invalid_tag.returncode, 0)
        self.assertIn("tag", invalid_tag.stderr.lower())

        invalid_alias = _run(
            "start",
            "--tag",
            TAG,
            "--alias",
            "v0.\u0661\u0661",
            "--confirm",
            f"{TAG}@{SHA}",
        )
        self.assertNotEqual(invalid_alias.returncode, 0)
        self.assertIn("alias", invalid_alias.stderr.lower())

    def test_confirmation_is_the_exact_tag_and_lowercase_commit(self):
        result = _run(
            "start",
            "--tag",
            TAG,
            "--alias",
            "none",
            "--confirm",
            f"{TAG}@{'A' * 40}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("confirm", result.stderr.lower())

    def test_confirmation_must_equal_head_before_any_dispatch(self):
        publisher = _load_script()
        checks = [publisher.Check("all release gates", "passed", "passed")]
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(publisher, "_evaluate", return_value=(SHA, checks)),
            mock.patch.object(publisher, "_main_identity") as revalidate,
            mock.patch.object(publisher, "_run") as runner,
            mock.patch("builtins.print"),
        ):
            result = publisher.main(
                [
                    "start",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--confirm",
                    f"{TAG}@{'2' * 40}",
                    "--repo",
                    td,
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(result, 1)
        revalidate.assert_not_called()
        runner.assert_not_called()

    def test_resume_rejects_malformed_run_ids_before_evaluation(self):
        for run_id in ("0", "-1", "+1", "01", "1.0", "abc"):
            with self.subTest(run_id=run_id):
                result = _run(
                    "resume",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--run-id",
                    run_id,
                    "--confirm",
                    f"{TAG}@{SHA}#{run_id}",
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("run-id", result.stderr.lower())

    def test_resume_confirmation_binds_tag_sha_and_run_id_before_evaluation(self):
        confirmations = (
            f"{TAG}@{'A' * 40}#{RUN_ID}",
            f"{TAG}@{SHA}",
            f"{TAG}@{SHA}#{RUN_ID + 1}",
            f"{OTHER_TAG}@{SHA}#{RUN_ID}",
        )
        for confirmation in confirmations:
            with self.subTest(confirmation=confirmation):
                result = _run(
                    "resume",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--run-id",
                    str(RUN_ID),
                    "--confirm",
                    confirmation,
                )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("confirm", result.stderr.lower())

    def test_successful_start_performs_only_the_one_workflow_dispatch(self):
        publisher = _load_script()
        checks = [publisher.Check("all release gates", "passed", "passed")]
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(publisher, "_evaluate", return_value=(SHA, checks)),
            mock.patch.object(publisher, "_main_identity", return_value=SHA),
            mock.patch.object(
                publisher,
                "_dispatch_workflow",
                return_value="workflow dispatch accepted at https://github.com/yzm1/boundver/actions/runs/1",
            ) as dispatch,
            mock.patch("builtins.print") as output,
        ):
            result = publisher.main(
                [
                    "start",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--confirm",
                    f"{TAG}@{SHA}",
                    "--repo",
                    td,
                    "--format",
                    "json",
                ]
            )

        self.assertEqual(result, 0)
        dispatch.assert_called_once()
        command = dispatch.call_args.args[1]
        self.assertEqual(
            command,
            (
                "gh",
                "workflow",
                "run",
                "create-release-tag.yml",
                "--repo",
                "yzm1/boundver",
                "--ref",
                "main",
                "--field",
                f"release_tag={TAG}",
                "--field",
                f"release_sha={SHA}",
                "--field",
                f"compatibility_alias={ALIAS}",
            ),
        )
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["status"], "dispatched")
        self.assertEqual(payload["dispatch"]["workflow"], "create-release-tag.yml")
        self.assertEqual(payload["dispatch"]["ref"], "main")
        self.assertEqual(payload["dispatch"]["control_sha"], SHA)
        self.assertEqual(
            payload["dispatch"]["title"], f"release-tag:{TAG}@{SHA}:alias={ALIAS}"
        )

    def test_successful_resume_performs_only_the_exact_publish_dispatch(self):
        publisher = _load_script()
        checks = [publisher.Check("resume release gates", "passed", "passed")]
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(
                publisher, "_evaluate_resume", return_value=(CONTROL_SHA, checks)
            ) as evaluate,
            mock.patch.object(publisher, "_evaluate") as start_evaluate,
            mock.patch.object(
                publisher, "_main_identity", return_value=CONTROL_SHA
            ) as revalidate,
            mock.patch.object(
                publisher,
                "_dispatch_workflow",
                return_value="workflow dispatch accepted at https://github.com/yzm1/boundver/actions/runs/2",
            ) as dispatch,
            mock.patch("builtins.print") as output,
        ):
            resolved_repo = Path(td).resolve()
            result = publisher.main(
                [
                    "resume",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--run-id",
                    str(RUN_ID),
                    "--confirm",
                    f"{TAG}@{SHA}#{RUN_ID}",
                    "--repo",
                    td,
                    "--format",
                    "json",
                ]
            )

        self.assertEqual(result, 0)
        evaluate.assert_called_once_with(
            Path(td), "origin", TAG, ALIAS, RUN_ID, SHA, None
        )
        start_evaluate.assert_not_called()
        revalidate.assert_called_once_with(resolved_repo, "origin", CONTROL_SHA)
        dispatch.assert_called_once()
        self.assertEqual(
            dispatch.call_args.args[1],
            (
                "gh",
                "workflow",
                "run",
                "publish.yml",
                "--repo",
                "yzm1/boundver",
                "--ref",
                "main",
                "--field",
                f"release_tag={TAG}",
                "--field",
                f"release_sha={SHA}",
                "--field",
                f"compatibility_alias={ALIAS}",
                "--field",
                f"resume_run_id={RUN_ID}",
            ),
        )
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["phase"], "resume")
        self.assertEqual(payload["sha"], SHA)
        self.assertEqual(payload["status"], "dispatched")
        self.assertEqual(payload["dispatch"]["workflow"], "publish.yml")
        self.assertEqual(payload["dispatch"]["ref"], "main")
        self.assertEqual(payload["dispatch"]["resume_run_id"], str(RUN_ID))
        self.assertEqual(payload["dispatch"]["control_sha"], CONTROL_SHA)
        self.assertEqual(
            payload["dispatch"]["title"],
            f"publish:{TAG}@{SHA}:alias={ALIAS}:resume={RUN_ID}",
        )

    def test_resume_binds_and_dispatches_a_distinct_container_source_run(self):
        publisher = _load_script()
        container_run_id = RUN_ID + 100
        checks = [publisher.Check("resume release gates", "passed", "passed")]
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(
                publisher, "_evaluate_resume", return_value=(CONTROL_SHA, checks)
            ) as evaluate,
            mock.patch.object(
                publisher, "_main_identity", return_value=CONTROL_SHA
            ),
            mock.patch.object(
                publisher,
                "_dispatch_workflow",
                return_value=(
                    "workflow dispatch accepted at "
                    "https://github.com/yzm1/boundver/actions/runs/2"
                ),
            ) as dispatch,
            mock.patch("builtins.print") as output,
        ):
            result = publisher.main(
                [
                    "resume",
                    "--tag",
                    TAG,
                    "--alias",
                    ALIAS,
                    "--run-id",
                    str(RUN_ID),
                    "--container-run-id",
                    str(container_run_id),
                    "--confirm",
                    f"{TAG}@{SHA}#{RUN_ID}+{container_run_id}",
                    "--repo",
                    td,
                    "--format",
                    "json",
                ]
            )

        self.assertEqual(result, 0)
        evaluate.assert_called_once_with(
            Path(td),
            "origin",
            TAG,
            ALIAS,
            RUN_ID,
            SHA,
            container_run_id,
        )
        command = dispatch.call_args.args[1]
        self.assertIn(f"container_run_id={container_run_id}", command)
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(
            payload["dispatch"]["container_run_id"], str(container_run_id)
        )
        self.assertEqual(
            payload["dispatch"]["title"],
            f"publish:{TAG}@{SHA}:alias={ALIAS}:resume={RUN_ID}"
            f":container={container_run_id}",
        )

    def test_resume_rejects_unbound_container_source_confirmation(self):
        container_run_id = RUN_ID + 100
        result = _run(
            "resume",
            "--tag",
            TAG,
            "--alias",
            ALIAS,
            "--run-id",
            str(RUN_ID),
            "--container-run-id",
            str(container_run_id),
            "--confirm",
            f"{TAG}@{SHA}#{RUN_ID}",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("every selected run ID", result.stderr)

    def test_dispatch_recovers_an_accepted_run_after_ambiguous_cli_failure(self):
        publisher = _load_script()
        accepted = {
            "id": 123,
            "html_url": "https://github.com/yzm1/boundver/actions/runs/123",
        }
        failed = subprocess.CompletedProcess(
            ["gh", "workflow", "run"], 1, "", "connection closed"
        )
        with mock.patch.object(
            publisher, "_find_dispatch_run", side_effect=(None, accepted)
        ) as find, mock.patch.object(
            publisher, "_run", return_value=failed
        ) as run, mock.patch.object(publisher.time, "sleep") as sleep:
            detail = publisher._dispatch_workflow(
                Path("."),
                ("gh", "workflow", "run", "publish.yml"),
                workflow="publish.yml",
                control_sha=CONTROL_SHA,
                title=f"publish:{TAG}@{SHA}:alias={ALIAS}:resume={RUN_ID}",
            )

        self.assertIn(accepted["html_url"], detail)
        self.assertEqual(find.call_count, 2)
        run.assert_called_once()
        sleep.assert_not_called()

    def test_dispatch_reuses_one_exact_existing_run_without_mutation(self):
        publisher = _load_script()
        accepted = {
            "id": 123,
            "html_url": "https://github.com/yzm1/boundver/actions/runs/123",
        }
        with mock.patch.object(
            publisher, "_find_dispatch_run", return_value=accepted
        ), mock.patch.object(publisher, "_run") as run:
            detail = publisher._dispatch_workflow(
                Path("."),
                ("gh", "workflow", "run", "create-release-tag.yml"),
                workflow="create-release-tag.yml",
                control_sha=SHA,
                title=f"release-tag:{TAG}@{SHA}:alias={ALIAS}",
            )
        self.assertIn("already exists", detail)
        run.assert_not_called()

    def test_resume_keeps_current_main_separate_from_the_tagged_release(self):
        publisher = _load_script()
        passing = {
            "_surface_inventory": "surfaces",
            "_repo_identity": "repository",
            "_clean": "clean",
            "_repository_hygiene": "hygiene",
            "_project_at_commit": "version",
            "_main_identity": CONTROL_SHA,
            "_resume_release_state": "tag",
            "_release_is_on_main": "ancestor",
            "_github_controls": "controls",
            "_source_release_artifacts": "artifacts",
            "_release_alias_workflow_at_commit": "alias workflow",
        }
        patches = [
            mock.patch.object(publisher, name, return_value=value)
            for name, value in passing.items()
        ]
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            publisher, "_head", return_value=CONTROL_SHA
        ), patches[0] as surfaces, patches[1] as identity, patches[2] as clean, patches[
            3
        ] as hygiene, patches[4] as project, patches[5] as main, patches[
            6
        ] as tag_state, patches[7] as ancestry, patches[8] as controls, patches[
            9
        ] as artifacts, patches[10] as alias_workflow:
            resolved_repo = Path(td).resolve()
            control_sha, checks = publisher._evaluate_resume(
                Path(td), "origin", TAG, ALIAS, RUN_ID, SHA
            )

        self.assertEqual(control_sha, CONTROL_SHA)
        self.assertTrue(all(check.status == "passed" for check in checks))
        main.assert_called_once_with(resolved_repo, "origin", CONTROL_SHA)
        tag_state.assert_called_once_with(resolved_repo, "origin", TAG, SHA)
        ancestry.assert_called_once_with(resolved_repo, SHA, CONTROL_SHA)
        controls.assert_called_once_with(
            resolved_repo, CONTROL_SHA, TAG, allow_resumable_release=True
        )
        artifacts.assert_called_once_with(
            resolved_repo, RUN_ID, TAG, SHA, ALIAS, None, CONTROL_SHA
        )
        alias_workflow.assert_called_once_with(
            resolved_repo, "origin", SHA, TAG, ALIAS
        )
        for called in (surfaces, identity, clean, hygiene, project):
            called.assert_called_once()
        project.assert_called_once_with(resolved_repo, SHA, TAG)

    def test_resume_reads_version_from_release_commit_not_current_main(self):
        publisher = _load_script()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release_sha = _init_repo(root)
            (root / "pyproject.toml").write_text(
                f'[project]\nname = "boundver"\nversion = "{OTHER_TAG[1:]}"\n',
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "pyproject.toml"], cwd=root, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "advance development version"],
                cwd=root,
                check=True,
            )

            detail = publisher._project_at_commit(root, release_sha, TAG)
            with self.assertRaisesRegex(publisher.GateError, "does not match"):
                publisher._project(root, TAG)

        self.assertIn(TAG[1:], detail)
        self.assertIn(release_sha, detail)

    def test_alias_recovery_requires_workflow_in_immutable_release_commit(self):
        publisher = _load_script()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_sha = _init_repo(root)
            workflow = root / ".github" / "workflows" / "advance-release-alias.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("name: alias\n", encoding="utf-8")
            subprocess.run(["git", "add", str(workflow)], cwd=root, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "add alias workflow"], cwd=root, check=True
            )
            current_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, text=True
            ).strip()

            with mock.patch.object(publisher, "_remote_ref", return_value=None):
                with self.assertRaisesRegex(
                    publisher.GateError, "predates the exact-tag alias verification"
                ):
                    publisher._release_alias_workflow_at_commit(
                        root, "origin", old_sha, TAG, ALIAS
                    )
            with mock.patch.object(
                publisher, "_remote_ref", return_value=old_sha
            ):
                exact_detail = publisher._release_alias_workflow_at_commit(
                    root, "origin", old_sha, TAG, ALIAS
                )
            detail = publisher._release_alias_workflow_at_commit(
                root, "origin", current_sha, TAG, ALIAS
            )

            symlink_blob = subprocess.check_output(
                ["git", "hash-object", "-w", "--stdin"],
                cwd=root,
                input="alias-target\n",
                text=True,
            ).strip()
            subprocess.run(
                [
                    "git",
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"120000,{symlink_blob},.github/workflows/advance-release-alias.yml",
                ],
                cwd=root,
                check=True,
            )
            subprocess.run(
                ["git", "commit", "-qm", "replace alias workflow with symlink"],
                cwd=root,
                check=True,
            )
            symlink_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=root, text=True
            ).strip()
            with self.assertRaisesRegex(publisher.GateError, "regular"):
                publisher._release_alias_workflow_at_commit(
                    root, "origin", symlink_sha, TAG, ALIAS
                )

        self.assertIn("already resolves", exact_detail)
        self.assertIn(current_sha, detail)
        self.assertIn("advance-release-alias.yml", detail)

    def test_no_alias_recovery_does_not_require_child_workflow(self):
        publisher = _load_script()
        detail = publisher._release_alias_workflow_at_commit(
            Path("missing"), "origin", SHA, TAG, "none"
        )

        self.assertEqual(detail, "no compatibility alias was requested")

    def test_release_control_reads_and_distribution_copies_are_bounded(self):
        publisher = _load_script()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            metadata = root / "pyproject.toml"
            metadata.write_text(
                f'[project]\nname = "boundver"\nversion = "{CURRENT_VERSION}"\n',
                encoding="utf-8",
            )
            with mock.patch.object(
                publisher, "MAX_RELEASE_METADATA_BYTES", 8
            ), self.assertRaisesRegex(publisher.GateError, "8-byte limit"):
                publisher._project(root, TAG)

            source = root / "candidate.whl"
            source.write_bytes(b"12345")
            with mock.patch.object(
                publisher, "MAX_DISTRIBUTION_FILE_BYTES", 4
            ), mock.patch.object(
                publisher, "MAX_DISTRIBUTION_TOTAL_BYTES", 8
            ), self.assertRaisesRegex(publisher.GateError, "file limit"):
                publisher._copy_bounded_distribution(
                    source,
                    root / "too-large.whl",
                    copied_bytes=0,
                )

            with mock.patch.object(
                publisher, "MAX_DISTRIBUTION_FILE_BYTES", 8
            ), mock.patch.object(
                publisher, "MAX_DISTRIBUTION_TOTAL_BYTES", 4
            ), self.assertRaisesRegex(publisher.GateError, "aggregate limit"):
                publisher._copy_bounded_distribution(
                    source,
                    root / "aggregate.whl",
                    copied_bytes=0,
                )

            destination = root / "bounded.whl"
            with mock.patch.object(
                publisher, "MAX_DISTRIBUTION_FILE_BYTES", 8
            ), mock.patch.object(
                publisher, "MAX_DISTRIBUTION_TOTAL_BYTES", 8
            ):
                copied = publisher._copy_bounded_distribution(
                    source,
                    destination,
                    copied_bytes=0,
                )
            self.assertEqual(copied, 5)
            self.assertEqual(destination.read_bytes(), b"12345")

    def test_candidate_git_metadata_and_workflow_reads_use_specific_caps(self):
        publisher = _load_script()
        metadata = f'[project]\nname = "boundver"\nversion = "{CURRENT_VERSION}"\n'
        with mock.patch.object(
            publisher, "_git", return_value=metadata
        ) as git:
            publisher._project_at_commit(Path("repo"), SHA, TAG)
        git.assert_called_once_with(
            Path("repo"),
            "show",
            f"{SHA}:pyproject.toml",
            max_stdout_bytes=publisher.MAX_RELEASE_METADATA_BYTES,
        )

        workflow = "\n".join(
            f"  {name}:"
            for name in (
                "testpypi-preflight",
                "publish-testpypi",
                "verify-testpypi",
                "prepare-release-notes",
                "prepare-release-draft",
                "verify-marketplace",
                "pypi-preflight",
                "publish-pypi",
                "verify-pypi",
                "publish-container",
                "advance-compatibility-alias",
                "verify-public-surfaces",
            )
        ) + "\n" + "\n".join(
            (
                "environment: action-alias",
                "Dispatch exact-tag alias handoff verification",
                "container_run_id:",
                "container-source-run-id:",
                "container-artifact-id:",
                "container-artifact-name:",
                "Locate the exact later-run container artifact for recovery",
                "Restore the reviewed recovery control checkout",
                "Require the later container source control to be reviewed main history",
                "Re-retain the exact recovered OCI image for the protected publisher",
                "reuse_retained_artifact: ${{ needs.verify-release.outputs.container-artifact-id != '' }}",
                "retained_artifact_name: ${{ needs.verify-release.outputs.container-artifact-name }}",
                "release-id: ${{ steps.release-draft.outputs.release-id }}",
                "release-url: ${{ steps.release-draft.outputs.release-url }}",
                "url: ${{ needs.prepare-release-draft.outputs.release-url }}",
                '--release-id "${{ needs.prepare-release-draft.outputs.release-id }}"',
                "Do not create another release",
            )
        )
        container_workflow = "\n".join(
            (
                "environment: container",
                "environment: container-public",
                "linux/amd64,linux/arm64",
                "tonistiigi/binfmt:qemu-v10.2.3@sha256:",
                "version: v0.36.1",
                "image=moby/buildkit:v0.32.2@sha256:",
                "push-to-registry: true",
                "oras cp --from-oci-layout",
                '"$archive@$ARCHIVE_DIGEST" "$IMAGE:$version"',
                'DOCKER_CONFIG="$anonymous_config" docker pull',
                'gh attestation verify "oci://$IMAGE@$DIGEST"',
                "reuse_retained_artifact:",
                "retained_artifact_name:",
                "Bind consumers to the artifact-producing attempt",
                "Require the prevalidated retained image in recovery mode",
            )
        )
        alias_workflow = "\n".join(
            (
                "  advance:",
                "Bind verification authority to the exact release tag",
                "Checkout the reviewed publication-control commit",
                "publication_ref:",
                '--publication-ref "$PUBLICATION_REF"',
                "Require the active originating publication and verified PyPI job",
                "--skip-alias",
                "Require the externally advanced leased compatibility alias",
                'scripts/release_alias.py" require',
                "Verify every public surface after alias handoff confirmation",
            )
        )
        with mock.patch.object(
            publisher.Path, "exists", return_value=True
        ), mock.patch.object(
            publisher,
            "_read_bounded_text",
            side_effect=[workflow, container_workflow, alias_workflow],
        ) as read:
            publisher._surface_inventory(Path("repo"))
        self.assertEqual(read.call_count, 3)
        read.assert_any_call(
            Path("repo/.github/workflows/publish.yml"),
            ".github/workflows/publish.yml",
            max_bytes=publisher.MAX_RELEASE_WORKFLOW_BYTES,
        )
        read.assert_any_call(
            Path("repo/.github/workflows/publish-container.yml"),
            ".github/workflows/publish-container.yml",
            max_bytes=publisher.MAX_RELEASE_WORKFLOW_BYTES,
        )
        read.assert_any_call(
            Path("repo/.github/workflows/advance-release-alias.yml"),
            ".github/workflows/advance-release-alias.yml",
            max_bytes=publisher.MAX_RELEASE_WORKFLOW_BYTES,
        )

    def test_json_failures_keep_stdout_machine_readable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sha = _init_repo(root)
            (root / "untracked.txt").write_text("not releasable\n", encoding="utf-8")
            result = _run(
                "check", "--tag", TAG, "--repo", str(root), "--format", "json"
            )

        self.assertNotEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(
            set(payload),
            {
                "schema_version",
                "phase",
                "tag",
                "sha",
                "status",
                "checks",
                "dispatch",
            },
        )
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["phase"], "check")
        self.assertEqual(payload["tag"], TAG)
        self.assertEqual(payload["sha"], sha)
        self.assertEqual(payload["status"], "failed")
        self.assertIsNone(payload["dispatch"])
        self.assertTrue(payload["checks"])
        for check in payload["checks"]:
            self.assertEqual(set(check), {"name", "status", "detail"})
            self.assertIn(check["status"], {"passed", "failed"})

    def test_json_success_states_distinguish_ready_from_dispatched(self):
        publisher = _load_script()
        checks = [publisher.Check("all release gates", "passed", "passed")]
        with mock.patch("builtins.print") as output:
            result = publisher._emit(
                publisher.argparse.Namespace(
                    command="check", tag=TAG, format="json"
                ),
                SHA,
                checks,
                None,
            )
        self.assertEqual(result, 0)
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["status"], "ready")
        self.assertIsNone(payload["dispatch"])

        dispatch = {
            "workflow": "create-release-tag.yml",
            "ref": "main",
            "tag": TAG,
            "sha": SHA,
            "alias": ALIAS,
            "detail": "dispatch accepted",
        }
        with mock.patch("builtins.print") as output:
            result = publisher._emit(
                publisher.argparse.Namespace(
                    command="start", tag=TAG, format="json"
                ),
                SHA,
                checks,
                dispatch,
            )
        self.assertEqual(result, 0)
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["status"], "dispatched")
        self.assertEqual(payload["dispatch"], dispatch)

    def test_successful_check_never_crosses_the_dispatch_boundary(self):
        publisher = _load_script()
        checks = [publisher.Check("all release gates", "passed", "passed")]
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.object(publisher, "_evaluate", return_value=(SHA, checks)),
            mock.patch.object(publisher, "_main_identity") as revalidate,
            mock.patch.object(publisher, "_run") as runner,
            mock.patch("builtins.print") as output,
        ):
            result = publisher.main(
                [
                    "check",
                    "--tag",
                    TAG,
                    "--repo",
                    td,
                    "--format",
                    "json",
                ]
            )

        self.assertEqual(result, 0)
        revalidate.assert_not_called()
        runner.assert_not_called()
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["status"], "ready")
        self.assertIsNone(payload["dispatch"])

    def test_check_rejects_each_kind_of_dirty_repository_without_mutation(self):
        dirty_states = {
            "tracked": lambda root: (root / "pyproject.toml").write_text(
                '[project]\nname = "boundver"\nversion = "9.9.9"\n',
                encoding="utf-8",
            ),
            "staged": lambda root: subprocess.run(
                ["git", "add", "pyproject.toml"], cwd=root, check=True
            ),
            "untracked": lambda root: (root / "untracked.txt").write_text(
                "not releasable\n", encoding="utf-8"
            ),
        }
        for kind, make_dirty in dirty_states.items():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                _init_repo(root)
                if kind == "staged":
                    (root / "pyproject.toml").write_text(
                        '[project]\nname = "boundver"\nversion = "9.9.9"\n',
                        encoding="utf-8",
                    )
                make_dirty(root)
                refs_before = _refs(root)
                status_before = subprocess.check_output(
                    ["git", "status", "--porcelain=v1", "--untracked-files=all"],
                    cwd=root,
                    text=True,
                )

                result = _run("check", "--tag", TAG, "--repo", str(root))

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("clean", (result.stdout + result.stderr).lower())
                self.assertEqual(_refs(root), refs_before)
                self.assertEqual(
                    subprocess.check_output(
                        [
                            "git",
                            "status",
                            "--porcelain=v1",
                            "--untracked-files=all",
                        ],
                        cwd=root,
                        text=True,
                    ),
                    status_before,
                )

    def test_script_is_a_gate_not_a_direct_publisher(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("create-release-tag.yml", source)
        self.assertIn("release_tag", source)
        self.assertIn("release_sha", source)
        self.assertIn("compatibility_alias", source)
        self.assertNotRegex(source, r"workflow\s+run\s+publish\.yml")
        self.assertNotRegex(source, r"(?s)[\"']git[\"']\s*,\s*[\"'](?:push|tag)[\"']")
        self.assertNotIn("twine upload", source)
        self.assertNotIn("gh release create", source)
        self.assertNotRegex(source, r"[\"']gh[\"']\s*,\s*[\"']api[\"']\s*,\s*[\"']--repo[\"']")

    def test_full_local_gate_builds_in_a_disposable_checkout(self):
        source = SCRIPT.read_text(encoding="utf-8")
        gate = source[source.index("def _disposable_gate") : source.index("def _surface_inventory")]
        self.assertIn("cleanup_warnings: list[str] = []", gate)
        self.assertIn(
            "with _release_temporary_directory(cleanup_warnings) as temporary:",
            gate,
        )
        self.assertIn('TemporaryDirectory(prefix="bv-rel-")', source)
        self.assertIn('checkout = Path(temporary) / "c"', gate)
        self.assertIn('sandbox_root=Path(temporary) / "e"', gate)
        self.assertIn('tooling = Path(temporary) / "t"', gate)
        self.assertIn('"clone"', gate)
        self.assertIn('source = f"https://github.com/{REPOSITORY}.git"', gate)
        self.assertIn('"checkout", "--quiet", "--detach", sha', gate)
        self.assertGreaterEqual(gate.count('"-I"'), 4)
        self.assertIn('audit_env["GITHUB_REPOSITORY"] = REPOSITORY', gate)
        self.assertIn('audit_env["PYTHON"]', gate)
        self.assertIn("bash = resolve_bash", gate)
        self.assertIn("cwd=repo", gate)
        self.assertNotIn('("bash", "scripts/audit_release_reviews.sh"', gate)
        self.assertNotIn('("gh", "auth", "token"', gate)
        self.assertIn("scripts/install_locked_tools.py", gate)
        self.assertIn("scripts/verify_release_candidate.py", gate)
        verifier_call = gate[
            gate.index('"scripts/verify_release_candidate.py"') :
            gate.index("distributions = _distribution_files")
        ]
        self.assertIn(
            "timeout_seconds=MAX_RELEASE_CANDIDATE_SECONDS",
            verifier_call,
        )
        publisher = _load_script()
        self.assertEqual(publisher.MAX_RELEASE_CANDIDATE_SECONDS, 19_800)
        self.assertIn('if tag == "v0.20.0":', gate)
        self.assertIn('"semantic-provider-release"', gate)
        self.assertNotIn('if tag == "v0.15.0":', gate)
        self.assertNotIn('"v0.15-release"', gate)
        self.assertNotIn("scripts/packaging_smoke.sh", gate)
        self.assertNotRegex(
            gate,
            r"packaging_smoke\.sh[^\n]*cwd=repo",
        )

    def test_review_audit_uses_explicit_python_override(self):
        script = (REPO_ROOT / "scripts" / "audit_release_reviews.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("python_command=${PYTHON:-python3}", script)
        self.assertIn("capture_bounded previous_tag", script)
        self.assertIn(
            '"$python_command" -I - "$release_tag" "$published_releases_file"',
            script,
        )
        self.assertIn(
            '"$merged_tags_file" "$merged_commits_file" '
            '"$publication_workflow_file"',
            script,
        )
        self.assertIn(
            '"$publication_runs_file" "$max_records" "$GITHUB_REPOSITORY"',
            script,
        )
        self.assertIn(
            '"repos/${GITHUB_REPOSITORY}/releases?per_page=100"',
            script,
        )

    def test_disposable_gate_requires_explicit_read_token(self):
        publisher = _load_script()
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(
            publisher.GateError,
            "BOUNDVER_RELEASE_REVIEW_TOKEN",
        ):
            publisher._disposable_gate(Path("candidate"), "origin", SHA, TAG)

    def test_release_temporary_directory_retries_windows_sharing_violation(self):
        publisher = _load_script()
        temporary = mock.Mock(name="temporary_directory")
        temporary.name = "release-workspace"
        sharing_violation = PermissionError("still closing")
        sharing_violation.winerror = 32
        temporary.cleanup.side_effect = [sharing_violation, None]

        with mock.patch.object(
            publisher.tempfile,
            "TemporaryDirectory",
            return_value=temporary,
        ), mock.patch.object(
            publisher,
            "_is_transient_windows_cleanup_error",
            return_value=True,
        ), mock.patch.object(publisher.time, "sleep") as sleep:
            with publisher._release_temporary_directory() as path:
                self.assertEqual(path, "release-workspace")

        self.assertEqual(temporary.cleanup.call_count, 2)
        sleep.assert_called_once_with(
            publisher.WINDOWS_TEMP_CLEANUP_DELAY_SECONDS
        )

    def test_release_temporary_directory_classifies_only_windows_teardown_races(self):
        publisher = _load_script()

        for winerror in (5, 32, 145):
            error = OSError("transient cleanup race")
            error.winerror = winerror
            with self.subTest(winerror=winerror), mock.patch.object(
                publisher.os, "name", "nt"
            ):
                self.assertTrue(
                    publisher._is_transient_windows_cleanup_error(error)
                )

        other = OSError("unrelated failure")
        other.winerror = 3
        with mock.patch.object(publisher.os, "name", "nt"):
            self.assertFalse(
                publisher._is_transient_windows_cleanup_error(other)
            )
        sharing_violation = OSError("wrong platform")
        sharing_violation.winerror = 32
        with mock.patch.object(publisher.os, "name", "posix"):
            self.assertFalse(
                publisher._is_transient_windows_cleanup_error(
                    sharing_violation
                )
            )

    def test_release_temporary_directory_retry_budget_is_bounded(self):
        publisher = _load_script()

        self.assertEqual(
            (publisher.WINDOWS_TEMP_CLEANUP_ATTEMPTS - 1)
            * publisher.WINDOWS_TEMP_CLEANUP_DELAY_SECONDS,
            30,
        )

    def test_release_temporary_directory_reports_exhausted_windows_cleanup(self):
        publisher = _load_script()
        temporary = mock.Mock(name="temporary_directory")
        temporary.name = "release-workspace"
        persistent = PermissionError("still locked")
        persistent.winerror = 32
        temporary.cleanup.side_effect = persistent
        warnings = []

        with mock.patch.object(
            publisher.tempfile,
            "TemporaryDirectory",
            return_value=temporary,
        ), mock.patch.object(
            publisher,
            "_is_transient_windows_cleanup_error",
            return_value=True,
        ), mock.patch.object(publisher.time, "sleep") as sleep:
            with publisher._release_temporary_directory(warnings):
                pass

        self.assertEqual(
            temporary.cleanup.call_count,
            publisher.WINDOWS_TEMP_CLEANUP_ATTEMPTS,
        )
        self.assertEqual(
            sleep.call_count,
            publisher.WINDOWS_TEMP_CLEANUP_ATTEMPTS - 1,
        )
        self.assertEqual(len(warnings), 1)
        self.assertIn("release-workspace", warnings[0])
        self.assertIn("30-second cleanup retry", warnings[0])

    def test_release_temporary_directory_rejects_unknown_cleanup_error(self):
        publisher = _load_script()
        temporary = mock.Mock(name="temporary_directory")
        temporary.name = "release-workspace"
        unexpected = OSError("unexpected cleanup failure")
        temporary.cleanup.side_effect = unexpected

        with mock.patch.object(
            publisher.tempfile,
            "TemporaryDirectory",
            return_value=temporary,
        ), mock.patch.object(
            publisher,
            "_is_transient_windows_cleanup_error",
            return_value=False,
        ), self.assertRaisesRegex(OSError, "unexpected cleanup failure"):
            with publisher._release_temporary_directory([]):
                pass

        temporary.cleanup.assert_called_once_with()

    def test_start_dispatch_contract_is_main_and_never_publish_workflow(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertRegex(source, r"[\"']--ref[\"']\s*,\s*[\"']main[\"']")
        self.assertRegex(
            source,
            r"[\"']--field[\"'].*release_tag",
        )
        self.assertRegex(
            source,
            r"[\"']--field[\"'].*release_sha",
        )
        self.assertRegex(
            source,
            r"[\"']--field[\"'].*compatibility_alias",
        )
        self.assertNotRegex(source, rf"[\"']--ref[\"']\s*,\s*{re.escape(SHA)}")

        workflow = (
            REPO_ROOT / ".github" / "workflows" / "create-release-tag.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", workflow)
        for release_input in (
            "release_tag:",
            "release_sha:",
            "compatibility_alias:",
        ):
            self.assertIn(release_input, workflow)
        self.assertIn("ref: ${{ inputs.release_sha }}", workflow)

    def test_full_gate_names_every_release_surface_and_local_contract(self):
        source = SCRIPT.read_text(encoding="utf-8").lower()
        for helper in (
            "check_repo_hygiene.py",
            "audit_release_reviews.sh",
            "verify_release_candidate.py",
        ):
            self.assertIn(helper, source)
        verifier = (
            REPO_ROOT / "scripts" / "verify_release_candidate.py"
        ).read_text(encoding="utf-8").lower()
        self.assertIn("verify_release_readiness.py", verifier)
        self.assertIn("packaging_smoke.sh", verifier)
        for surface in (
            "readme",
            "documentation",
            "hosted documentation",
            "changelog",
            "schema",
            "action",
            "ghcr",
            "homebrew",
            "gitlab",
            "pre-commit",
            "testpypi",
            "pypi",
            "github release",
            "marketplace",
        ):
            self.assertIn(surface, source)

    def test_github_controls_require_visibility_metadata_rules_and_absence(self):
        publisher = _load_script()

        def response(_repo, _repository, endpoint):
            if endpoint == "repos/yzm1/boundver":
                return {
                    "full_name": "yzm1/boundver",
                    "default_branch": "main",
                    "archived": False,
                    "visibility": "public",
                    "homepage": "https://github.com/marketplace/actions/boundver",
                    "description": "Contract change detection",
                    "topics": [
                        "api-compatibility",
                        "ci",
                        "openapi",
                        "semantic-versioning",
                    ],
                    "security_and_analysis": {
                        "dependabot_security_updates": {"status": "enabled"},
                        "secret_scanning": {"status": "enabled"},
                        "secret_scanning_push_protection": {"status": "enabled"},
                    },
                }
            if endpoint.endswith("/private-vulnerability-reporting"):
                return {"enabled": True}
            if endpoint.endswith("/actions/permissions/workflow"):
                return {
                    "default_workflow_permissions": "read",
                    "can_approve_pull_request_reviews": False,
                }
            if endpoint.endswith("/actions/permissions"):
                return {"enabled": True, "sha_pinning_required": True}
            if endpoint == "repos/yzm1/boundver/pages":
                return {
                    "build_type": "workflow",
                    "html_url": "https://yzm1.github.io/boundver/",
                    "https_enforced": True,
                    "public": True,
                }
            if endpoint == "repos/yzm1/homebrew-boundver":
                return {
                    "full_name": "yzm1/homebrew-boundver",
                    "default_branch": "main",
                    "archived": False,
                    "visibility": "public",
                }
            if "/homebrew-boundver/contents/" in endpoint:
                return {"type": "file", "sha": "a" * 40, "size": 100}
            if endpoint.endswith("/homebrew-boundver/environments/formula-update"):
                return {
                    "protection_rules": [
                        {
                            "type": "required_reviewers",
                            "reviewers": [{"type": "User", "reviewer": {"id": 1}}],
                        }
                    ]
                }
            if endpoint.endswith("/environments"):
                return {
                    "environments": [
                        {
                            "name": name,
                            "protection_rules": [
                                {
                                    "type": "required_reviewers",
                                    "reviewers": [{"type": "User", "reviewer": {"id": 1}}],
                                }
                            ],
                        }
                        for name in (
                            "testpypi",
                            "pypi",
                            "marketplace",
                            "container",
                            "container-public",
                            "action-alias",
                        )
                    ]
                }
            if endpoint.endswith("/immutable-releases"):
                return {"enabled": True}
            if endpoint.endswith("/branches/main"):
                return _main_branch_detail()
            if endpoint.endswith("/rulesets?includes_parents=true"):
                return [
                    {"id": 7, "target": "tag", "enforcement": "active"},
                    {"id": 8, "target": "branch", "enforcement": "active"},
                ]
            if endpoint.endswith("/rulesets/7"):
                return {
                    "id": 7,
                    "target": "tag",
                    "enforcement": "active",
                    "rules": [{"type": "update"}, {"type": "deletion"}],
                    "conditions": {"ref_name": {"include": ["refs/tags/v*.*.*"], "exclude": []}},
                }
            if endpoint.endswith("/rulesets/8"):
                return _main_ruleset_detail()
            if "actions/workflows/ci.yml/runs" in endpoint:
                return {
                    "workflow_runs": [
                        {
                            "head_sha": SHA,
                            "head_branch": "main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ]
                }
            if "actions/workflows/" in endpoint:
                return {"workflow_runs": []}
            raise AssertionError(endpoint)

        rulesets = [
            {"id": 7, "target": "tag", "enforcement": "active"},
            {"id": 8, "target": "branch", "enforcement": "active"},
        ]

        def paginated(_repo, endpoint, *, collection=None):
            if "/code-scanning/analyses?" in endpoint:
                self.assertIsNone(collection)
                return [
                    {
                        "commit_sha": SHA,
                        "ref": "refs/heads/main",
                        "analysis_key": ".github/workflows/codeql.yml:analyze",
                        "category": "/language:python",
                        "tool": {"name": "CodeQL"},
                        "error": "",
                    }
                ]
            if "/alerts?state=open" in endpoint:
                self.assertIsNone(collection)
                return []
            if endpoint.endswith("/environments?per_page=100"):
                self.assertEqual(collection, "environments")
                return response(None, None, "repos/yzm1/boundver/environments")[
                    "environments"
                ]
            if "/rulesets?" in endpoint:
                self.assertIsNone(collection)
                return rulesets
            if "actions/workflows/ci.yml/runs" in endpoint:
                self.assertEqual(collection, "workflow_runs")
                return response(None, None, endpoint)["workflow_runs"]
            if "actions/workflows/" in endpoint:
                self.assertEqual(collection, "workflow_runs")
                return []
            raise AssertionError(endpoint)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ):
            detail = publisher._github_controls(Path("."), SHA, TAG)
        self.assertIn("environments", detail)

        def security_metadata_hidden(repo, repository, endpoint):
            value = response(repo, repository, endpoint)
            if endpoint == "repos/yzm1/boundver":
                value = dict(value)
                del value["security_and_analysis"]
            return value

        with mock.patch.object(
            publisher, "_gh_json", side_effect=security_metadata_hidden
        ), self.assertRaisesRegex(publisher.GateError, "Check gh authentication"):
            publisher._github_controls(Path("."), SHA, TAG)

        def insecure_response(repo, repository, endpoint):
            value = response(repo, repository, endpoint)
            if endpoint == "repos/yzm1/boundver":
                value = copy.deepcopy(value)
                value["security_and_analysis"]["secret_scanning"][
                    "status"
                ] = "disabled"
            return value

        with mock.patch.object(
            publisher, "_gh_json", side_effect=insecure_response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ), self.assertRaisesRegex(publisher.GateError, "secret scanning"):
            publisher._github_controls(Path("."), SHA, TAG)

        def non_codeql_analysis(_repo, endpoint, *, collection=None):
            if "/code-scanning/analyses?" in endpoint:
                self.assertIsNone(collection)
                return [
                    {
                        "commit_sha": SHA,
                        "ref": "refs/heads/main",
                        "analysis_key": ".github/workflows/codeql.yml:analyze",
                        "category": "/language:python",
                        "tool": {"name": "another-scanner"},
                        "error": "",
                    }
                ]
            return paginated(_repo, endpoint, collection=collection)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=non_codeql_analysis
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ), self.assertRaisesRegex(publisher.GateError, "CodeQL security-extended"):
            publisher._github_controls(Path("."), SHA, TAG)

        def wrong_codeql_workflow(_repo, endpoint, *, collection=None):
            if "/code-scanning/analyses?" in endpoint:
                self.assertIsNone(collection)
                return [
                    {
                        "commit_sha": SHA,
                        "ref": "refs/heads/main",
                        "analysis_key": ".github/workflows/untrusted.yml:analyze",
                        "category": "/language:python",
                        "tool": {"name": "CodeQL"},
                        "error": "",
                    }
                ]
            return paginated(_repo, endpoint, collection=collection)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=wrong_codeql_workflow
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ), self.assertRaisesRegex(publisher.GateError, "CodeQL security-extended"):
            publisher._github_controls(Path("."), SHA, TAG)

        def alias_paginated(_repo, endpoint, *, collection=None):
            if "actions/workflows/publish.yml/runs" in endpoint:
                self.assertEqual(collection, "workflow_runs")
                return [{"id": RUN_ID, "status": "waiting"}]
            return paginated(_repo, endpoint, collection=collection)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=alias_paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ):
            detail = publisher._github_controls(
                Path("."),
                SHA,
                TAG,
                allow_resumable_release=True,
                expected_active_publication_run_id=RUN_ID,
            )
        self.assertIn("environments", detail)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=alias_paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=None
        ), self.assertRaisesRegex(publisher.GateError, "only active publish.yml"):
            publisher._github_controls(
                Path("."),
                SHA,
                TAG,
                allow_resumable_release=True,
                expected_active_publication_run_id=RUN_ID + 1,
            )

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=paginated
        ), mock.patch.object(
            publisher,
            "_github_release_for_tag",
            side_effect=publisher.GateError("GitHub API failed for releases"),
        ):
            with self.assertRaisesRegex(publisher.GateError, "GitHub API failed"):
                publisher._github_controls(Path("."), SHA, TAG)

    def test_paginated_github_list_flattens_all_pages_and_rejects_bad_shape(self):
        publisher = _load_script()
        complete = subprocess.CompletedProcess(
            ["gh", "api"],
            0,
            '[[{"id": 1}], [{"id": 2}]]',
            "",
        )
        with mock.patch.object(publisher, "_run", return_value=complete) as run:
            self.assertEqual(
                publisher._gh_paginated_list(Path("."), "repos/x/y/releases?per_page=100"),
                [{"id": 1}, {"id": 2}],
            )
        self.assertIn("--paginate", run.call_args.args[0])
        self.assertIn("--slurp", run.call_args.args[0])
        self.assertEqual(
            run.call_args.kwargs["max_stdout_bytes"],
            publisher.MAX_GITHUB_API_BYTES,
        )

        collection = subprocess.CompletedProcess(
            ["gh", "api"],
            0,
            '{"workflow_runs": []}',
            "",
        )
        collection.stdout = (
            ' [{"workflow_runs": [{"id": 1}]}, '
            '{"workflow_runs": [{"id": 2}]}] '
        )
        with mock.patch.object(publisher, "_run", return_value=collection):
            self.assertEqual(
                publisher._gh_paginated_list(
                    Path("."),
                    "repos/x/y/actions/workflows/z/runs?per_page=100",
                    collection="workflow_runs",
                ),
                [{"id": 1}, {"id": 2}],
            )

        malformed = subprocess.CompletedProcess(
            ["gh", "api"], 0, '{"id": 1}', ""
        )
        with mock.patch.object(
            publisher, "_run", return_value=malformed
        ), self.assertRaisesRegex(publisher.GateError, "pagination"):
            publisher._gh_paginated_list(Path("."), "repos/x/y/releases?per_page=100")

    def test_release_discovery_includes_drafts_and_binds_detail_to_numeric_id(self):
        publisher = _load_script()
        summary = {"id": 42, "tag_name": TAG, "draft": True}
        detail = dict(summary)
        with mock.patch.object(
            publisher, "_gh_paginated_list", return_value=[summary]
        ), mock.patch.object(
            publisher, "_gh_json", return_value=detail
        ) as api:
            self.assertEqual(publisher._github_release_for_tag(Path("."), TAG), detail)
        api.assert_called_once_with(
            Path("."), "yzm1/boundver", "repos/yzm1/boundver/releases/42"
        )

        with mock.patch.object(
            publisher, "_gh_paginated_list", return_value=[summary, dict(summary)]
        ), self.assertRaisesRegex(publisher.GateError, "multiple Releases"):
            publisher._github_release_for_tag(Path("."), TAG)

    def test_resume_source_run_and_artifacts_are_bound_to_exact_identity(self):
        publisher = _load_script()
        payloads = _resume_api_payloads()

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ) as api, mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ) as job_log:
            detail = publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

        self.assertIn(str(RUN_ID), detail)
        self.assertIn(str(RUN_ATTEMPT), detail)
        self.assertIn(ALIAS, detail)
        self.assertEqual(api.call_count, 3)
        job_log.assert_called_once_with(Path("."), 31)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ), self.assertRaisesRegex(publisher.GateError, "COMPATIBILITY_ALIAS"):
            publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, "none"
            )

    def test_resume_can_bind_one_distinct_later_container_run(self):
        publisher = _load_script()
        container_run_id = RUN_ID + 100
        payloads = {
            **_resume_api_payloads(),
            **_container_recovery_api_payloads(container_run_id),
        }

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ) as api, mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ) as job_log, mock.patch.object(
            publisher,
            "_release_is_on_main",
            return_value="container control is reviewed main history",
        ) as ancestry:
            detail = publisher._source_release_artifacts(
                Path("."),
                RUN_ID,
                TAG,
                SHA,
                ALIAS,
                container_run_id,
                CONTROL_SHA,
            )

        self.assertIn(f"later recovery run {container_run_id}", detail)
        self.assertIn("exact OCI artifact 62", detail)
        self.assertEqual(api.call_count, 6)
        self.assertEqual(
            job_log.call_args_list,
            [mock.call(Path("."), 31), mock.call(Path("."), 51)],
        )
        ancestry.assert_called_once_with(Path("."), "3" * 40, CONTROL_SHA)

    def test_resume_rejects_two_competing_container_sources(self):
        publisher = _load_script()
        container_run_id = RUN_ID + 100
        payloads = _resume_api_payloads(
            downstream_artifact_names=(f"boundver-container-{RUN_ID}-3",)
        )

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ), self.assertRaisesRegex(publisher.GateError, "ambiguous"):
            publisher._source_release_artifacts(
                Path("."),
                RUN_ID,
                TAG,
                SHA,
                ALIAS,
                container_run_id,
                CONTROL_SHA,
            )

    def test_resume_reuses_verified_artifact_attempt_after_failed_job_rerun(self):
        publisher = _load_script()
        payloads = _resume_api_payloads(
            run_attempt=2,
            artifact_attempt=1,
            extra_verify_attempts=(2,),
        )

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ):
            detail = publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

        self.assertIn("attempt 2", detail)
        self.assertIn("verify-release attempt 1", detail)

    def test_resume_rejects_duplicate_verification_for_retained_artifact_attempt(self):
        publisher = _load_script()
        payloads = _resume_api_payloads(extra_verify_attempts=(RUN_ATTEMPT,))

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ), self.assertRaisesRegex(publisher.GateError, "retained artifact attempt"):
            publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

    def test_resume_accepts_validated_late_stage_release_note_artifacts(self):
        publisher = _load_script()
        payloads = _resume_api_payloads(
            run_attempt=3,
            artifact_attempt=1,
            release_note_attempts=(1, 2),
            downstream_artifact_names=(
                f"boundver-container-{RUN_ID}-2",
                "yzm1~boundver~DCC2KJ.dockerbuild",
            ),
        )

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher,
            "_gh_job_log",
            return_value=_verify_release_job_log(),
        ):
            detail = publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

        self.assertIn("validated 2 retained release-note artifact(s)", detail)
        self.assertIn("2 downstream artifact(s)", detail)

    def test_resume_source_log_binds_the_exact_original_release_inputs(self):
        publisher = _load_script()
        detail = publisher._require_source_release_inputs(
            _verify_release_job_log(repetitions=3), TAG, SHA, ALIAS
        )
        self.assertIn("3 release input triple(s)", detail)
        self.assertIn(ALIAS, detail)
        none_detail = publisher._require_source_release_inputs(
            _verify_release_job_log(alias="none", repetitions=1),
            TAG,
            SHA,
            "none",
        )
        self.assertIn("alias none", none_detail)

        base = _verify_release_job_log(repetitions=1)
        missing_sha = "\n".join(
            line for line in base.splitlines() if "RELEASE_SHA" not in line
        )
        malformed_alias = base.replace(
            f"COMPATIBILITY_ALIAS: {ALIAS}",
            f"COMPATIBILITY_ALIAS={ALIAS}",
        )
        alternate_triple = base + _verify_release_job_log(
            alias="none", repetitions=1
        )
        cases = (
            (
                "requested alias differs",
                _verify_release_job_log(alias="none", repetitions=1),
                "expected value",
            ),
            ("missing SHA", missing_sha, "complete release input triples"),
            ("malformed alias", malformed_alias, "malformed"),
            ("spoofed alternate triple", alternate_triple, "expected value"),
        )
        for label, job_log, message in cases:
            with self.subTest(label=label), self.assertRaisesRegex(
                publisher.GateError, message
            ):
                publisher._require_source_release_inputs(
                    job_log, TAG, SHA, ALIAS
                )

    def test_resume_fetches_only_the_selected_verify_release_job_log(self):
        publisher = _load_script()
        expected_log = _verify_release_job_log(repetitions=1)
        result = subprocess.CompletedProcess(
            args=(),
            returncode=0,
            stdout=expected_log.encode("utf-8"),
            stderr=b"",
        )
        help_without_flag = subprocess.CompletedProcess(
            args=(), returncode=0, stdout=b"USAGE: gh api", stderr=b""
        )
        help_with_flag = subprocess.CompletedProcess(
            args=(),
            returncode=0,
            stdout=b"--allow-escape-sequences",
            stderr=b"",
        )
        with mock.patch.object(
            publisher,
            "_run_bytes",
            side_effect=[help_without_flag, result],
        ) as runner:
            actual = publisher._gh_job_log(Path("repo"), 31)

        self.assertEqual(actual, expected_log)
        self.assertEqual(
            runner.call_args_list,
            [
                mock.call(
                    ("gh", "api", "--help"),
                    cwd=Path("repo"),
                    max_stdout_bytes=publisher.MAX_GITHUB_HELP_BYTES,
                    max_stderr_bytes=publisher.MAX_GITHUB_HELP_BYTES,
                    timeout_seconds=publisher.MAX_GITHUB_COMMAND_SECONDS,
                ),
                mock.call(
                    [
                        "gh",
                        "api",
                        "--hostname",
                        "github.com",
                        "repos/yzm1/boundver/actions/jobs/31/logs",
                    ],
                    cwd=Path("repo"),
                    max_stdout_bytes=publisher.MAX_JOB_LOG_BYTES,
                    timeout_seconds=publisher.MAX_GITHUB_COMMAND_SECONDS,
                ),
            ],
        )

        with mock.patch.object(
            publisher,
            "_run_bytes",
            side_effect=[help_with_flag, result],
        ) as guarded_runner:
            guarded = publisher._gh_job_log(Path("repo"), 31)

        self.assertEqual(guarded, expected_log)
        self.assertEqual(
            guarded_runner.call_args_list,
            [
                mock.call(
                    ("gh", "api", "--help"),
                    cwd=Path("repo"),
                    max_stdout_bytes=publisher.MAX_GITHUB_HELP_BYTES,
                    max_stderr_bytes=publisher.MAX_GITHUB_HELP_BYTES,
                    timeout_seconds=publisher.MAX_GITHUB_COMMAND_SECONDS,
                ),
                mock.call(
                    [
                        "gh",
                        "api",
                        "--allow-escape-sequences",
                        "--hostname",
                        "github.com",
                        "repos/yzm1/boundver/actions/jobs/31/logs",
                    ],
                    cwd=Path("repo"),
                    max_stdout_bytes=publisher.MAX_JOB_LOG_BYTES,
                    timeout_seconds=publisher.MAX_GITHUB_COMMAND_SECONDS,
                ),
            ],
        )

        with mock.patch.object(
            publisher,
            "_run_bytes",
            return_value=subprocess.CompletedProcess(
                (), 1, b"", b"help unavailable"
            ),
        ), self.assertRaisesRegex(publisher.GateError, "API capabilities"):
            publisher._gh_job_log(Path("repo"), 31)

        for invalid_job_id in (0, -1, True, "31"):
            with self.subTest(job_id=invalid_job_id), self.assertRaisesRegex(
                publisher.GateError, "job ID is malformed"
            ):
                publisher._gh_job_log(Path("repo"), invalid_job_id)

        failures = (
            (
                subprocess.CompletedProcess((), 1, b"", b"forbidden"),
                "GitHub API failed",
            ),
            (subprocess.CompletedProcess((), 0, b"", b""), "job log is empty"),
            (
                subprocess.CompletedProcess((), 0, b"\x81", b""),
                "not valid UTF-8",
            ),
        )
        for response, message in failures:
            with self.subTest(message=message), mock.patch.object(
                publisher,
                "_run_bytes",
                side_effect=[help_without_flag, response],
            ), self.assertRaisesRegex(publisher.GateError, message):
                publisher._gh_job_log(Path("repo"), 31)

        with mock.patch.object(
            publisher,
            "_run_bytes",
            side_effect=[
                help_without_flag,
                subprocess.CompletedProcess((), 0, b"12345", b""),
            ],
        ), mock.patch.object(
            publisher, "MAX_JOB_LOG_BYTES", 4
        ), self.assertRaisesRegex(publisher.GateError, "inspection limit"):
            publisher._gh_job_log(Path("repo"), 31)

    def test_resume_requires_the_existing_exact_tag_and_no_legacy_branch(self):
        publisher = _load_script()
        with mock.patch.object(
            publisher,
            "_remote_ref",
            side_effect=(SHA, None),
        ):
            detail = publisher._resume_release_state(Path("."), "origin", TAG, SHA)
        self.assertIn(SHA, detail)

        for tag_sha, branch, message in (
            (None, None, "absent"),
            ("2" * 40, None, "not release SHA"),
            (SHA, "3" * 40, "legacy release branch"),
        ):
            with self.subTest(message=message), mock.patch.object(
                publisher,
                "_remote_ref",
                side_effect=(tag_sha, branch),
            ), self.assertRaisesRegex(publisher.GateError, message):
                publisher._resume_release_state(Path("."), "origin", TAG, SHA)

    def test_resume_rejects_stale_or_spoofed_source_evidence(self):
        publisher = _load_script()
        run_endpoint = f"repos/yzm1/boundver/actions/runs/{RUN_ID}"
        cases = {}

        stale = _resume_api_payloads()
        stale[run_endpoint]["head_sha"] = "2" * 40
        cases["stale source SHA"] = (stale, "exact release tag and SHA")

        malformed = _resume_api_payloads()
        malformed[run_endpoint] = []
        cases["malformed source run"] = (malformed, "malformed")

        future_attempt = _resume_api_payloads(artifact_attempt=RUN_ATTEMPT + 1)
        cases["future verification attempt"] = (future_attempt, "names")

        malformed_job = _resume_api_payloads()
        malformed_job[
            f"{run_endpoint}/jobs?filter=all&per_page=100"
        ]["jobs"][0]["id"] = True
        cases["malformed verification job"] = (malformed_job, "successful exact")

        boolean_attempt = _resume_api_payloads(run_attempt=1, artifact_attempt=1)
        boolean_attempt[
            f"{run_endpoint}/jobs?filter=all&per_page=100"
        ]["jobs"][0]["run_attempt"] = True
        cases["boolean verification attempt"] = (
            boolean_attempt,
            "successful exact",
        )

        expired = _resume_api_payloads()
        expired[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][0][
            "expires_at"
        ] = "2000-01-01T00:00:00Z"
        cases["expired artifact"] = (expired, "expired")

        spoofed_run = _resume_api_payloads()
        spoofed_run[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][0][
            "workflow_run"
        ]["id"] = RUN_ID + 1
        cases["spoofed artifact association"] = (spoofed_run, "association")

        spoofed_digest = _resume_api_payloads()
        spoofed_digest[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][0][
            "digest"
        ] = "sha256:not-a-digest"
        cases["spoofed artifact digest"] = (spoofed_digest, "digest")

        empty_artifact = _resume_api_payloads()
        empty_artifact[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][0][
            "size_in_bytes"
        ] = 0
        cases["empty artifact"] = (empty_artifact, "identity")

        wrong_name = _resume_api_payloads()
        wrong_name[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][0][
            "name"
        ] = f"python-dist-{TAG}-{RUN_ID + 1}-{RUN_ATTEMPT}"
        cases["artifact name from another run"] = (wrong_name, "names")

        unknown_extra = _resume_api_payloads(release_note_attempts=(1,))
        unknown_extra[f"{run_endpoint}/artifacts?per_page=100"]["artifacts"][2][
            "name"
        ] = f"unexpected-{SHA}-{RUN_ID}-1"
        cases["unknown extra artifact"] = (unknown_extra, "names")

        future_note = _resume_api_payloads(
            release_note_attempts=(RUN_ATTEMPT + 1,)
        )
        cases["future release-note attempt"] = (future_note, "names")

        for label, (payloads, message) in cases.items():
            def response(_repo, _repository, endpoint):
                return copy.deepcopy(payloads[endpoint])

            with self.subTest(label=label), mock.patch.object(
                publisher, "_gh_json", side_effect=response
            ), mock.patch.object(
                publisher,
                "_gh_job_log",
                return_value=_verify_release_job_log(),
            ), self.assertRaisesRegex(publisher.GateError, message):
                publisher._source_release_artifacts(
                    Path("."), RUN_ID, TAG, SHA, ALIAS
                )

    def test_resume_fails_closed_on_source_api_errors_or_incomplete_pages(self):
        publisher = _load_script()
        with mock.patch.object(
            publisher,
            "_gh_json",
            side_effect=publisher.GateError("GitHub API unavailable"),
        ), self.assertRaisesRegex(publisher.GateError, "API unavailable"):
            publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

        payloads = _resume_api_payloads()
        jobs_endpoint = (
            f"repos/yzm1/boundver/actions/runs/{RUN_ID}"
            "/jobs?filter=all&per_page=100"
        )
        payloads[jobs_endpoint]["total_count"] = 101

        def response(_repo, _repository, endpoint):
            return copy.deepcopy(payloads[endpoint])

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), self.assertRaisesRegex(publisher.GateError, "completely inspect"):
            publisher._source_release_artifacts(
                Path("."), RUN_ID, TAG, SHA, ALIAS
            )

    def test_resume_accepts_absent_draft_or_exact_immutable_github_release(self):
        publisher = _load_script()

        def response(_repo, _repository, endpoint):
            if endpoint.endswith(f"/releases/tags/{TAG}"):
                return {"tag_name": TAG, "draft": True}
            if endpoint == "repos/yzm1/boundver":
                return {
                    "full_name": "yzm1/boundver",
                    "default_branch": "main",
                    "archived": False,
                    "visibility": "public",
                    "homepage": "https://github.com/marketplace/actions/boundver",
                    "description": "Contract change detection",
                    "topics": [
                        "api-compatibility",
                        "ci",
                        "openapi",
                        "semantic-versioning",
                    ],
                    "security_and_analysis": {
                        "dependabot_security_updates": {"status": "enabled"},
                        "secret_scanning": {"status": "enabled"},
                        "secret_scanning_push_protection": {"status": "enabled"},
                    },
                }
            if endpoint.endswith("/private-vulnerability-reporting"):
                return {"enabled": True}
            if endpoint.endswith("/actions/permissions/workflow"):
                return {
                    "default_workflow_permissions": "read",
                    "can_approve_pull_request_reviews": False,
                }
            if endpoint.endswith("/actions/permissions"):
                return {"enabled": True, "sha_pinning_required": True}
            if endpoint == "repos/yzm1/boundver/pages":
                return {
                    "build_type": "workflow",
                    "html_url": "https://yzm1.github.io/boundver/",
                    "https_enforced": True,
                    "public": True,
                }
            if endpoint == "repos/yzm1/homebrew-boundver":
                return {
                    "full_name": "yzm1/homebrew-boundver",
                    "default_branch": "main",
                    "archived": False,
                    "visibility": "public",
                }
            if "/homebrew-boundver/contents/" in endpoint:
                return {"type": "file", "sha": "a" * 40, "size": 100}
            if endpoint.endswith("/homebrew-boundver/environments/formula-update"):
                return {
                    "protection_rules": [
                        {
                            "type": "required_reviewers",
                            "reviewers": [{"type": "User"}],
                        }
                    ]
                }
            if endpoint.endswith("/environments"):
                return {
                    "environments": [
                        {
                            "name": name,
                            "protection_rules": [
                                {
                                    "type": "required_reviewers",
                                    "reviewers": [{"type": "User"}],
                                }
                            ],
                        }
                        for name in (
                            "testpypi",
                            "pypi",
                            "marketplace",
                            "container",
                            "container-public",
                            "action-alias",
                        )
                    ]
                }
            if endpoint.endswith("/immutable-releases"):
                return {"enabled": True}
            if endpoint.endswith("/branches/main"):
                return _main_branch_detail()
            if endpoint.endswith("/rulesets?includes_parents=true"):
                return [
                    {"id": 7, "target": "tag", "enforcement": "active"},
                    {"id": 8, "target": "branch", "enforcement": "active"},
                ]
            if endpoint.endswith("/rulesets/7"):
                return {
                    "id": 7,
                    "target": "tag",
                    "enforcement": "active",
                    "rules": [{"type": "update"}, {"type": "deletion"}],
                    "conditions": {
                        "ref_name": {
                            "include": ["refs/tags/v*.*.*"],
                            "exclude": [],
                        }
                    },
                }
            if endpoint.endswith("/rulesets/8"):
                return _main_ruleset_detail()
            if "actions/workflows/ci.yml/runs" in endpoint:
                return {
                    "workflow_runs": [
                        {
                            "head_sha": SHA,
                            "head_branch": "main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ]
                }
            if "actions/workflows/" in endpoint:
                return {"workflow_runs": []}
            raise AssertionError(endpoint)

        rulesets = [
            {"id": 7, "target": "tag", "enforcement": "active"},
            {"id": 8, "target": "branch", "enforcement": "active"},
        ]
        draft_release = {"id": 42, "tag_name": TAG, "draft": True}

        def paginated(_repo, endpoint, *, collection=None):
            if "/code-scanning/analyses?" in endpoint:
                self.assertIsNone(collection)
                return [
                    {
                        "commit_sha": SHA,
                        "ref": "refs/heads/main",
                        "analysis_key": ".github/workflows/codeql.yml:analyze",
                        "category": "/language:python",
                        "tool": {"name": "CodeQL"},
                        "error": "",
                    }
                ]
            if "/alerts?state=open" in endpoint:
                self.assertIsNone(collection)
                return []
            if endpoint.endswith("/environments?per_page=100"):
                self.assertEqual(collection, "environments")
                return response(None, None, "repos/yzm1/boundver/environments")[
                    "environments"
                ]
            if "/rulesets?" in endpoint:
                self.assertIsNone(collection)
                return rulesets
            if "actions/workflows/ci.yml/runs" in endpoint:
                self.assertEqual(collection, "workflow_runs")
                return response(None, None, endpoint)["workflow_runs"]
            if "actions/workflows/" in endpoint:
                self.assertEqual(collection, "workflow_runs")
                return []
            raise AssertionError(endpoint)

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=draft_release
        ):
            publisher._github_controls(
                Path("."), SHA, TAG, allow_resumable_release=True
            )

        public_release = {
            "id": 42,
            "tag_name": TAG,
            "draft": False,
            "immutable": True,
            "prerelease": False,
            "published_at": "2026-08-17T13:19:01Z",
        }

        with mock.patch.object(
            publisher, "_gh_json", side_effect=response
        ), mock.patch.object(
            publisher, "_gh_paginated_list", side_effect=paginated
        ), mock.patch.object(
            publisher, "_github_release_for_tag", return_value=public_release
        ):
            publisher._github_controls(
                Path("."), SHA, TAG, allow_resumable_release=True
            )

        for field, value in (
            ("immutable", False),
            ("prerelease", True),
            ("published_at", ""),
        ):

            invalid_public_release = dict(public_release)
            invalid_public_release[field] = value

            with self.subTest(field=field), mock.patch.object(
                publisher, "_gh_json", side_effect=response
            ), mock.patch.object(
                publisher, "_gh_paginated_list", side_effect=paginated
            ), mock.patch.object(
                publisher,
                "_github_release_for_tag",
                return_value=invalid_public_release,
            ), self.assertRaisesRegex(publisher.GateError, "stable and immutable"):
                publisher._github_controls(
                    Path("."), SHA, TAG, allow_resumable_release=True
                )

    def test_version_tag_ruleset_does_not_capture_mutable_minor_alias(self):
        publisher = _load_script()
        self.assertTrue(
            publisher._github_ref_pattern_matches(
                "refs/tags/v*.*.*", f"refs/tags/{TAG}"
            )
        )
        self.assertFalse(
            publisher._github_ref_pattern_matches(
                "refs/tags/v*.*.*", f"refs/tags/{ALIAS}"
            )
        )
        self.assertTrue(
            publisher._github_ref_pattern_matches(
                "refs/tags/v*", f"refs/tags/{ALIAS}"
            )
        )
        exact = {"include": ["refs/tags/v*.*.*"], "exclude": []}
        broad = {"include": ["refs/tags/v*"], "exclude": []}
        self.assertTrue(
            publisher._ruleset_targets_ref(exact, f"refs/tags/{TAG}")
        )
        self.assertFalse(
            publisher._ruleset_targets_ref(exact, f"refs/tags/{ALIAS}")
        )

        self.assertTrue(
            publisher._ruleset_targets_ref(broad, f"refs/tags/{ALIAS}")
        )

        scoped = {
            "rules": [{"type": "update"}, {"type": "deletion"}],
            "conditions": {"ref_name": exact},
        }
        publisher._validate_tag_rulesets([scoped], TAG)
        broad_update = {
            "rules": [{"type": "update"}],
            "conditions": {"ref_name": broad},
        }
        with self.assertRaisesRegex(publisher.GateError, "mutable"):
            publisher._validate_tag_rulesets([scoped, broad_update], TAG)
        exact_creation = {
            "rules": [{"type": "creation"}],
            "conditions": {"ref_name": exact},
        }
        with self.assertRaisesRegex(publisher.GateError, "creation restriction"):
            publisher._validate_tag_rulesets([scoped, exact_creation], TAG)

    def test_ruleset_ref_matching_rejects_unbounded_patterns(self):
        publisher = _load_script()
        with self.assertRaisesRegex(publisher.GateError, "too complex"):
            publisher._github_ref_pattern_matches(
                "refs/tags/" + "*" * 5,
                f"refs/tags/{TAG}",
            )
        with self.assertRaisesRegex(publisher.GateError, "too many ref patterns"):
            publisher._ruleset_targets_ref(
                {
                    "include": ["refs/heads/main"]
                    * (publisher.MAX_RULESET_PATTERNS + 1),
                    "exclude": [],
                },
                "refs/heads/main",
            )

    def test_ruleset_segment_matcher_is_linear_and_fnmatch_compatible(self):
        publisher = _load_script()
        cases = (
            ("release", "rel*", True),
            ("abc", "a?c", True),
            ("abc", "a[bd]c", True),
            ("abc", "a[!a]c", True),
            ("a[c", "a[c", True),
            ("abc", "a[d]c", False),
        )
        for candidate, pattern, expected in cases:
            with self.subTest(candidate=candidate, pattern=pattern):
                self.assertEqual(
                    publisher._ruleset_segment_matches(candidate, pattern),
                    expected,
                )
                self.assertEqual(
                    publisher._ruleset_segment_matches(candidate, pattern),
                    publisher.fnmatch.fnmatchcase(candidate, pattern),
                )

        adversarial = "refs/tags/" + ("a" * 4_000)
        self.assertFalse(
            publisher._github_ref_pattern_matches(
                "refs/tags/*a*a*a*ab",
                adversarial,
            )
        )

    def test_main_ruleset_requires_complete_no_bypass_merge_contract(self):
        publisher = _load_script()
        valid = _main_ruleset_detail()
        contract = _main_ruleset_contract()
        publisher._validate_main_branch_rulesets([valid], contract)

        cases = {
            "bypass": {**valid, "bypass_actors": [{"actor_id": 5}]},
            "force push": {
                **valid,
                "rules": [
                    rule
                    for rule in valid["rules"]
                    if rule["type"] != "non_fast_forward"
                ],
            },
            "status": {
                **valid,
                "rules": [
                    {
                        **rule,
                        "parameters": {
                            **rule["parameters"],
                            "required_status_checks": [
                                {"context": "other", "integration_id": 15368}
                            ],
                        },
                    }
                    if rule["type"] == "required_status_checks"
                    else rule
                    for rule in valid["rules"]
                ],
            },
            "extra status": {
                **valid,
                "rules": [
                    {
                        **rule,
                        "parameters": {
                            **rule["parameters"],
                            "required_status_checks": [
                                *rule["parameters"]["required_status_checks"],
                                {"context": "stale", "integration_id": 15368},
                            ],
                        },
                    }
                    if rule["type"] == "required_status_checks"
                    else rule
                    for rule in valid["rules"]
                ],
            },
            "extra merge method": {
                **valid,
                "rules": [
                    {
                        **rule,
                        "parameters": {
                            **rule["parameters"],
                            "allowed_merge_methods": ["squash", "merge"],
                        },
                    }
                    if rule["type"] == "pull_request"
                    else rule
                    for rule in valid["rules"]
                ],
            },
            "approval count": {
                **valid,
                "rules": [
                    {
                        **rule,
                        "parameters": {
                            **rule["parameters"],
                            "required_approving_review_count": 1,
                        },
                    }
                    if rule["type"] == "pull_request"
                    else rule
                    for rule in valid["rules"]
                ],
            },
            "required reviewer": {
                **valid,
                "rules": [
                    {
                        **rule,
                        "parameters": {
                            **rule["parameters"],
                            "required_reviewers": [
                                {
                                    "file_patterns": ["**"],
                                    "minimum_approvals": 1,
                                    "reviewer": {"id": 1, "type": "Team"},
                                }
                            ],
                        },
                    }
                    if rule["type"] == "pull_request"
                    else rule
                    for rule in valid["rules"]
                ],
            },
        }
        for name, value in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(
                publisher.GateError,
                "main ruleset",
            ):
                publisher._validate_main_branch_rulesets([value], contract)

        inherited = {
            **valid,
            "name": "Inherited main policy",
            "source_type": "Organization",
            "source": "example-org",
            "conditions": {
                "ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}
            },
        }
        with self.assertRaisesRegex(publisher.GateError, "exactly one"):
            publisher._validate_main_branch_rulesets([valid, inherited], contract)
        with self.assertRaisesRegex(publisher.GateError, "repository-owned"):
            publisher._validate_main_branch_rulesets([inherited], contract)

        unrelated = {
            **inherited,
            "conditions": {
                "ref_name": {
                    "include": ["refs/heads/feature/**"],
                    "exclude": [],
                }
            },
        }
        publisher._validate_main_branch_rulesets([valid, unrelated], contract)

    def test_classic_main_protection_must_be_absent(self):
        publisher = _load_script()
        valid = _main_branch_detail()
        publisher._validate_no_classic_main_protection(valid, SHA)

        classic = copy.deepcopy(valid)
        classic["protection"]["enabled"] = True
        classic["protection"]["required_status_checks"] = {
            "enforcement_level": "everyone",
            "contexts": ["stale"],
            "checks": [{"context": "stale", "app_id": 15368}],
        }
        wrong_sha = copy.deepcopy(valid)
        wrong_sha["commit"]["sha"] = "f" * 40
        for name, value in (("classic", classic), ("wrong SHA", wrong_sha)):
            with self.subTest(name=name), self.assertRaisesRegex(
                publisher.GateError,
                "classic main branch protection",
            ):
                publisher._validate_no_classic_main_protection(value, SHA)

    def test_release_environments_require_real_reviewers(self):
        publisher = _load_script()
        self.assertFalse(
            publisher._environment_requires_review(
                {"protection_rules": [{"type": "wait_timer", "wait_timer": 30}]}
            )
        )
        self.assertFalse(
            publisher._environment_requires_review(
                {"protection_rules": [{"type": "required_reviewers", "reviewers": []}]}
            )
        )
        self.assertTrue(
            publisher._environment_requires_review(
                {
                    "protection_rules": [
                        {
                            "type": "required_reviewers",
                            "reviewers": [{"type": "User", "reviewer": {"id": 1}}],
                        }
                    ]
                }
            )
        )

    def test_surface_inventory_is_scoped_to_repo_and_checks_workflow_topology(self):
        publisher = _load_script()
        with tempfile.TemporaryDirectory() as td:
            incomplete_repo = Path(td)
            with self.assertRaisesRegex(publisher.GateError, "missing release surface"):
                publisher._surface_inventory(incomplete_repo)

        source = SCRIPT.read_text(encoding="utf-8")
        for workflow_contract in (
            "testpypi-preflight",
            "publish-testpypi",
            "verify-testpypi",
            "prepare-release-notes",
            "prepare-release-draft",
            "verify-marketplace",
            "pypi-preflight",
            "publish-pypi",
            "verify-pypi",
            "publish-container",
            "publish-container.yml",
            "render_homebrew_formula.py",
            "templates/boundver.yml",
            "advance-compatibility-alias",
            "advance-release-alias.yml",
            "release_alias.py",
            "verify-public-surfaces",
        ):
            self.assertIn(workflow_contract, source)

    def test_runbook_routes_maintainers_through_start_and_supported_resume(self):
        runbook = (REPO_ROOT / "docs" / "RELEASING.md").read_text(
            encoding="utf-8"
        )
        check_command = "scripts/publish_release.py check --tag"
        start_command = "scripts/publish_release.py start --tag"
        resume_command = "scripts/publish_release.py resume"
        alias_command = "scripts/publish_release.py alias"
        self.assertIn(check_command, runbook)
        self.assertIn(start_command, runbook)
        self.assertIn(resume_command, runbook)
        self.assertIn(alias_command, runbook)
        self.assertLess(runbook.index(check_command), runbook.index(start_command))
        self.assertIn("--confirm", runbook)
        self.assertIn("exact `untagged-*` draft URL", runbook)
        self.assertIn("Do not use", runbook)
        self.assertIn("a tag-derived `/releases/edit/vX.Y.Z` URL", runbook)
        self.assertIn("immutable Release or its tag", runbook)
        self.assertIn("--alias", runbook)
        self.assertIn("--run-id", runbook)
        self.assertIn("#$run_id", runbook)
        self.assertIn("COMPATIBILITY_ALIAS", runbook)
        self.assertIn("Missing, malformed,\nor alternate values fail closed", runbook)
        self.assertIn("read-only", runbook.lower())
        self.assertNotIn("gh workflow run publish.yml", runbook)

    def test_powershell_launcher_prompts_without_exposing_the_review_token(self):
        launcher = (REPO_ROOT / "scripts" / "publish_release.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'Read-Host "Read-only release-review token" -AsSecureString',
            launcher,
        )
        self.assertIn("SecureStringToBSTR", launcher)
        self.assertIn("ZeroFreeBSTR", launcher)
        self.assertIn('"BOUNDVER_RELEASE_REVIEW_TOKEN"', launcher)
        self.assertIn('@("check", "start")', launcher)
        self.assertIn('"-I" $pythonScript @releaseArguments', launcher)
        self.assertIn("Refusing a Python launcher inside the repository", launcher)
        self.assertIn("[Environment]::SetEnvironmentVariable", launcher)
        self.assertNotIn("ConvertFrom-SecureString", launcher)
        self.assertNotIn("Write-Host $plainToken", launcher)

    @unittest.skipIf(os.name == "nt", "Bash wrapper is exercised on POSIX")
    def test_bash_launcher_forwards_arguments_and_scopes_the_token(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "checkout with spaces"
            scripts = root / "scripts"
            scripts.mkdir(parents=True)
            wrapper = scripts / "publish_release.sh"
            shutil.copy2(REPO_ROOT / "scripts" / wrapper.name, wrapper)
            (scripts / "publish_release.py").write_text(
                "import json, os, sys\n"
                "print(json.dumps([sys.argv[1:], os.getcwd(), sys.flags.isolated, "
                "'BOUNDVER_RELEASE_REVIEW_TOKEN' in os.environ]))\n"
                "sys.exit(7)\n",
                encoding="utf-8",
            )
            token = "synthetic-review-token"
            shim_directory = Path(temporary) / "external-bin"
            shim_directory.mkdir()
            shim = shim_directory / "python3"
            shim.write_text(
                '#!/bin/bash\n'
                'if declare -F startup_probe >/dev/null; then exit 99; fi\n'
                'exec "$TEST_PYTHON" "$@"\n',
                encoding="utf-8",
            )
            shim.chmod(0o755)
            startup_file = root / "bash-startup"
            startup_file.write_text("exit 98\n", encoding="utf-8")
            environment = dict(
                os.environ,
                BOUNDVER_RELEASE_REVIEW_TOKEN=token,
                BASH_ENV=str(startup_file),
                PATH=f"{shim_directory}{os.pathsep}{os.environ['PATH']}",
                TEST_PYTHON=sys.executable,
            )
            environment["BASH_FUNC_startup_probe%%"] = "() { :; }"
            for command, arguments, token_expected in (
                ([str(wrapper)], ["check", "--tag", "v0.19.0"], True),
                (["/bin/bash", "-px", str(wrapper)], ["check"], True),
                ([str(wrapper)], ["check", "--help"], False),
                ([str(wrapper)], ["resume", "--confirm", "value with spaces"], False),
            ):
                with self.subTest(arguments=arguments):
                    result = subprocess.run(
                        [*command, *arguments],
                        cwd=temporary,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 7, result.stderr)
                    self.assertEqual(
                        json.loads(result.stdout),
                        [arguments, str(root.resolve()), 1, token_expected],
                    )
                    self.assertNotIn(token, result.stdout + result.stderr)

    @unittest.skipIf(os.name == "nt", "Bash wrapper is exercised on POSIX")
    def test_bash_launcher_refuses_missing_terminal_and_repo_local_python(self):
        wrapper = REPO_ROOT / "scripts" / "publish_release.sh"
        environment = os.environ.copy()
        environment.pop("BOUNDVER_RELEASE_REVIEW_TOKEN", None)
        common = {
            "env": environment,
            "capture_output": True,
            "text": True,
            "timeout": 30,
            "start_new_session": True,
        }
        no_terminal = subprocess.run(
            [str(wrapper), "start"], stdin=subprocess.DEVNULL, **common,
        )
        self.assertNotEqual(no_terminal.returncode, 0)
        self.assertIn("requires an interactive terminal", no_terminal.stderr)

        with tempfile.TemporaryDirectory() as temporary:
            scripts = Path(temporary) / "scripts"
            scripts.mkdir()
            shutil.copy2(wrapper, scripts / wrapper.name)
            (scripts / "publish_release.py").touch()
            (scripts / "python3").symlink_to(sys.executable)
            environment["PATH"] = str(scripts)
            local_python = subprocess.run(
                [str(scripts / wrapper.name), "--help"], **common,
            )
        self.assertNotEqual(local_python.returncode, 0)
        self.assertIn("Refusing a Python launcher inside the repository", local_python.stderr)

    def test_release_review_token_does_not_reach_ordinary_subprocesses(self):
        publisher = _load_script()
        name = publisher.REVIEW_TOKEN_ENV
        with mock.patch.dict(os.environ, {name: "synthetic-review-token"}):
            for environment in (None, {**os.environ, name.lower(): "synthetic-token"}):
                with self.subTest(explicit_environment=environment is not None):
                    result = publisher._run(
                        (
                            sys.executable, "-I", "-c",
                            f"import os; print(any(k.upper() == {name!r} for k in os.environ))",
                        ),
                        cwd=REPO_ROOT,
                        env=environment,
                    )
                    self.assertEqual(result.stdout.strip(), "False")

    @unittest.skipUnless(os.name == "nt", "PowerShell wrapper is exercised on Windows")
    def test_powershell_launcher_help_needs_no_secret(self):
        powershell = shutil.which("powershell.exe")
        self.assertIsNotNone(powershell)
        environment = os.environ.copy()
        environment.pop("BOUNDVER_RELEASE_REVIEW_TOKEN", None)
        result = subprocess.run(
            [
                powershell,
                "-NoLogo",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(REPO_ROOT / "scripts" / "publish_release.ps1"),
                "--help",
            ],
            cwd=REPO_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Gated boundver release", result.stdout)
        self.assertNotIn("Read-only release-review token", result.stdout)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
