#!/usr/bin/env python3
"""Fail-closed maintainer gate and dispatcher for a boundver release.

``check`` is read-only.  ``start`` repeats every check and then performs one
mutation: it dispatches ``create-release-tag.yml``.  ``resume`` validates and
reuses the retained artifacts from one failed publication run before its one
mutation: dispatching ``publish.yml`` in explicit recovery mode.  ``alias`` is
the separately confirmed maintainer handoff that performs the one leased
compatibility-tag update after every prerequisite publisher has succeeded.
Protected workflows own exact tags, Releases, Marketplace, package-index, and
container writes and independently verify the compatibility alias.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import functools
import importlib.util
import json
import locale
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, Sequence


def _load_release_platform():
    """Load the exact adjacent helper even under isolated Python startup."""
    path = Path(__file__).resolve().with_name("_release_platform.py")
    spec = importlib.util.spec_from_file_location(
        "_boundver_release_platform", path
    )
    if spec is None or spec.loader is None:  # pragma: no cover - import invariant
        raise RuntimeError(f"cannot load release platform helper: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_release_platform = _load_release_platform()
resolve_bash = _release_platform.resolve_bash
sanitize_git_environment = _release_platform.sanitize_git_environment
sanitize_github_environment = _release_platform.sanitize_github_environment


def _load_release_workflow():
    """Load the exact adjacent workflow helper under isolated startup."""
    path = Path(__file__).resolve().with_name("release_workflow.py")
    name = "_boundver_release_workflow"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - import invariant
        raise RuntimeError(f"cannot load release workflow helper: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


release_workflow = _load_release_workflow()
ReleaseWorkflowError = release_workflow.ReleaseWorkflowError

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib


REPOSITORY = "yzm1/boundver"
HOMEBREW_REPOSITORY = "yzm1/homebrew-boundver"
GITHUB_API_ROOT = "https://api.github.com"
REVIEW_TOKEN_ENV = "BOUNDVER_RELEASE_REVIEW_TOKEN"
TAG_RE = re.compile(
    r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
)
SHA_RE = re.compile(r"[0-9a-f]{40}")
REMOTE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
ALIAS_RE = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
RUN_ID_RE = re.compile(r"[1-9][0-9]{0,19}")
MAX_COMMAND_STDOUT_BYTES = 32 * 1024 * 1024
MAX_COMMAND_STDERR_BYTES = 1024 * 1024
MAX_GITHUB_API_BYTES = 32 * 1024 * 1024
MAX_GITHUB_HELP_BYTES = 1024 * 1024
MAX_JOB_LOG_BYTES = 32 * 1024 * 1024
MAX_GITHUB_API_PAGES = 100
MAX_GITHUB_API_ITEMS = 10_000
MAX_RELEASE_METADATA_BYTES = 1024 * 1024
MAX_RELEASE_WORKFLOW_BYTES = 2 * 1024 * 1024
ALIAS_WORKFLOW_PATH = ".github/workflows/advance-release-alias.yml"
ACTIVE_PUBLICATION_STATES = {"requested", "pending", "queued", "in_progress", "waiting"}
GITHUB_ACTIONS_APP_ID = 15368
# Native wheels can remain locked briefly while Windows finishes unloading or
# scanning them. Keep this finite and fail closed after a 30-second wait.
WINDOWS_TEMP_CLEANUP_ATTEMPTS = 61
WINDOWS_TEMP_CLEANUP_DELAY_SECONDS = 0.5
CODEQL_ANALYSIS_KEY = ".github/workflows/codeql.yml:analyze"
CODEQL_PYTHON_CATEGORY = "/language:python"
REQUIRED_PR_GATE_CONTEXT = "required-pr-gate"
MAIN_RULESET_PATH = ".github/rulesets/protect-main.json"
MAX_MAIN_RULESET_BYTES = 64 * 1024
MAX_RELEASE_TAG_BYTES = 64
MAX_RULESET_PATTERNS = 256
MAX_RULESET_PATTERN_BYTES = 4 * 1024
MAX_RULESET_PATTERN_SEGMENTS = 64
MAX_RULESET_SEGMENT_BYTES = 256
MAX_RULESET_SEGMENT_METACHARACTERS = 4
MAX_RULESET_REF_BYTES = 8 * 1024
GITHUB_EFFECTIVE_PULL_REQUEST_DEFAULTS = {
    "required_reviewers": [],
    "require_extra_approval_for_unattributed_changes": True,
}
ALIAS_CONTROL_PATHS = (
    "scripts/publish_release.py",
    "scripts/release_alias.py",
    "scripts/release_workflow.py",
    "scripts/_release_platform.py",
)
MAX_DISTRIBUTION_FILE_BYTES = 128 * 1024 * 1024
MAX_DISTRIBUTION_TOTAL_BYTES = 256 * 1024 * 1024
MAX_DISTRIBUTION_DIRECTORY_ENTRIES = 10_000
MAX_DISTRIBUTION_NAME_BYTES = 4 * 1024
MAX_DISTRIBUTION_TOTAL_NAME_BYTES = 1024 * 1024
MAX_JSON_INTEGER_DIGITS = 4300
MAX_JSON_NUMBER_CHARS = MAX_JSON_INTEGER_DIGITS + 32
MAX_JSON_TOKENS = 1_000_000
MAX_JSON_DEPTH = 128
MAX_TOML_INTEGER_DIGITS = 640
MAX_GITHUB_NUMERIC_ID = (1 << 64) - 1
_STREAM_CHUNK_BYTES = 64 * 1024
DISPATCH_DISCOVERY_ATTEMPTS = 12
DISPATCH_DISCOVERY_DELAY_SECONDS = 5.0
MAX_COMMAND_SECONDS = 3_600
# Two independent two-hour assurance phases plus packaging and short checks.
# This is an outer safety ceiling, not a target runtime.
MAX_RELEASE_CANDIDATE_SECONDS = 19_800
MAX_GITHUB_COMMAND_SECONDS = 120
MAX_COMMAND_DIAGNOSTIC_CHARS = 4_096
SURFACES = (
    "repository hygiene",
    "README and hosted documentation",
    "project branding system",
    "changelog and release notes",
    "schema URLs, configs, and locks",
    "CI and review state",
    "reproducible wheel, sdist, and standalone archive",
    "GitHub Action and Marketplace",
    "TestPyPI",
    "PyPI",
    "GitHub Release assets",
    "compatibility alias",
    "GHCR multi-platform container",
    "Homebrew tap",
    "GitLab CI/CD Catalog component",
    "pre-commit",
)


class GateError(RuntimeError):
    """A release prerequisite is absent, conflicting, or unreadable."""


class UnsafeSubprocessCleanupError(GateError):
    """A disposable checkout must be retained until children are contained."""


def _bounded_json_int(value: str) -> int:
    """Parse a JSON integer independently of Python's mutable digit limit."""
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value) is None:
        raise ValueError("invalid JSON integer")
    negative = value.startswith("-")
    digits = value[1:] if negative else value
    if len(digits) > MAX_JSON_INTEGER_DIGITS:
        raise ValueError(
            "JSON integer exceeds the "
            f"{MAX_JSON_INTEGER_DIGITS}-decimal-digit limit"
        )
    result = 0
    for offset in range(0, len(digits), 9):
        chunk = digits[offset : offset + 9]
        result = result * (10 ** len(chunk)) + int(chunk)
    return -result if negative else result


def _bounded_json_float(value: str) -> float:
    if len(value) > MAX_JSON_NUMBER_CHARS:
        raise ValueError(
            f"JSON number exceeds the {MAX_JSON_NUMBER_CHARS}-character limit"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite JSON number is not supported")
    return result


def _reject_json_constant(_value: str) -> object:
    raise ValueError("non-finite JSON constant is not supported")


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key is not supported")
        result[key] = value
    return result


def _strict_json_loads(document: str) -> object:
    if not _json_shape_within_limits(document):
        raise ValueError("JSON exceeds the structural limit")
    return json.loads(
        document,
        object_pairs_hook=_unique_json_object,
        parse_constant=_reject_json_constant,
        parse_float=_bounded_json_float,
        parse_int=_bounded_json_int,
    )


def _json_shape_within_limits(document: str) -> bool:
    """Reject provably wide or deep JSON before the decoder allocates it."""
    tokens = 0
    depth = 0
    in_string = False
    escaped = False
    in_atom = False
    for character in document:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            tokens += 1
            in_string = True
            in_atom = False
        elif character in "[{":
            tokens += 1
            depth += 1
            in_atom = False
            if depth > MAX_JSON_DEPTH:
                return False
        elif character in "]}":
            depth = max(0, depth - 1)
            in_atom = False
        elif character in " \t\r\n,:":
            in_atom = False
        elif not in_atom:
            tokens += 1
            in_atom = True
        if tokens > MAX_JSON_TOKENS:
            return False
    return True


def _toml_has_oversized_numeric_token(text: str) -> bool:
    """Find oversized TOML value tokens without examining strings or keys."""
    index = 0
    state = "normal"
    root_in_value = False
    table_header_depth = 0
    at_statement_start = True
    array_frame = 0
    inline_key_frame = 1
    inline_value_frame = 2
    containers = bytearray()

    def in_key_context() -> bool:
        if table_header_depth:
            return True
        if containers:
            return containers[-1] == inline_key_frame
        return not root_in_value

    def reset_line() -> None:
        nonlocal root_in_value, table_header_depth, at_statement_start
        if not containers:
            root_in_value = False
            table_header_depth = 0
            at_statement_start = True

    while index < len(text):
        char = text[index]
        if state == "comment":
            if char in "\r\n":
                state = "normal"
                reset_line()
            index += 1
            continue
        if state in {"basic", "multiline-basic"}:
            if char == "\\":
                index += 2
                continue
            if state == "basic" and char == '"':
                state = "normal"
                index += 1
                continue
            if state == "multiline-basic" and char == '"':
                end = index
                while end < len(text) and text[end] == '"':
                    end += 1
                if end - index >= 3:
                    state = "normal"
                index = end
                continue
            index += 1
            continue
        if state in {"literal", "multiline-literal"}:
            if state == "literal" and char == "'":
                state = "normal"
                index += 1
                continue
            if state == "multiline-literal" and char == "'":
                end = index
                while end < len(text) and text[end] == "'":
                    end += 1
                if end - index >= 3:
                    state = "normal"
                index = end
                continue
            index += 1
            continue

        if char == "#":
            state = "comment"
            index += 1
            continue
        if char in "\r\n":
            reset_line()
            index += 1
            continue
        if char in " \t":
            index += 1
            continue
        if text.startswith('\"\"\"', index):
            state = "multiline-basic"
            at_statement_start = False
            index += 3
            continue
        if text.startswith("'''", index):
            state = "multiline-literal"
            at_statement_start = False
            index += 3
            continue
        if char == '"':
            state = "basic"
            at_statement_start = False
            index += 1
            continue
        if char == "'":
            state = "literal"
            at_statement_start = False
            index += 1
            continue
        if char == "[":
            if table_header_depth:
                table_header_depth += 1
            elif not containers and not root_in_value and at_statement_start:
                table_header_depth = 1
            else:
                containers.append(array_frame)
            at_statement_start = False
            index += 1
            continue
        if char == "]":
            if table_header_depth:
                table_header_depth -= 1
            elif containers and containers[-1] == array_frame:
                containers.pop()
            at_statement_start = False
            index += 1
            continue
        if char == "{":
            containers.append(inline_key_frame)
            at_statement_start = False
            index += 1
            continue
        if char == "}":
            if containers and containers[-1] in {
                inline_key_frame,
                inline_value_frame,
            }:
                containers.pop()
            at_statement_start = False
            index += 1
            continue
        if char == "=":
            if containers and containers[-1] == inline_key_frame:
                containers[-1] = inline_value_frame
            elif not containers and not table_header_depth:
                root_in_value = True
            at_statement_start = False
            index += 1
            continue
        if char == ",":
            if containers and containers[-1] == inline_value_frame:
                containers[-1] = inline_key_frame
            at_statement_start = False
            index += 1
            continue
        if (
            not in_key_context()
            and char == "0"
            and index + 1 < len(text)
            and text[index + 1] in "bBoOxX"
        ):
            prefix = text[index + 1].lower()
            valid_digits = {
                "b": "01",
                "o": "01234567",
                "x": "0123456789abcdefABCDEF",
            }[prefix]
            index += 2
            digits = 0
            while index < len(text) and (
                text[index] in valid_digits or text[index] == "_"
            ):
                if text[index] != "_":
                    digits += 1
                    if digits > MAX_TOML_INTEGER_DIGITS:
                        return True
                index += 1
            continue
        if not in_key_context() and "0" <= char <= "9":
            digits = 0
            while index < len(text) and (
                "0" <= text[index] <= "9" or text[index] == "_"
            ):
                if text[index] != "_":
                    digits += 1
                    if digits > MAX_TOML_INTEGER_DIGITS:
                        return True
                index += 1
            continue
        at_statement_start = False
        index += 1
    return False


def _strict_toml_loads(document: str) -> dict[str, object]:
    if _toml_has_oversized_numeric_token(document):
        raise ValueError(
            "TOML numeric token exceeds the "
            f"{MAX_TOML_INTEGER_DIGITS}-digit cross-runtime safety limit"
        )
    return tomllib.loads(document)


def _is_positive_github_id(value: object) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 < value <= MAX_GITHUB_NUMERIC_ID
    )


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def _trusted_tool(
    name: str,
    repo: Path,
    environment: dict[str, str] | None = None,
) -> str:
    """Resolve a host tool and reject repository-local executable shadowing."""
    search_path = None if environment is None else environment.get("PATH")
    raw = shutil.which(name, path=search_path)
    if raw is None:
        raise GateError(f"required command is unavailable: {name}")
    try:
        repo_root = repo.resolve(strict=True)
        selected = Path(os.path.abspath(raw))
        path = _release_platform.resolve_external_tool_path(selected, repo_root)
    except _release_platform.RepositoryToolError as error:
        raise GateError(
            f"required command resolves inside the repository: {name}"
        ) from error
    except (OSError, RuntimeError) as error:
        raise GateError(f"cannot resolve required command: {name}") from error
    try:
        metadata = path.stat()
    except OSError as error:
        raise GateError(f"cannot inspect required command: {name}") from error
    if not stat.S_ISREG(metadata.st_mode):
        raise GateError(f"required command is not a regular file: {name}")
    return str(path)


def _git_environment(
    environment: dict[str, str] | None = None,
) -> dict[str, str]:
    """Disable Git hooks, replacement objects, lazy fetches, and prompts."""
    result = sanitize_git_environment(environment)
    result.update(
        {
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": os.devnull,
            "GIT_CONFIG_KEY_1": "core.fsmonitor",
            "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
        }
    )
    return result


def _run_bytes(
    command: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    max_stdout_bytes: int | None = None,
    max_stderr_bytes: int | None = None,
    timeout_seconds: int = MAX_COMMAND_SECONDS,
) -> subprocess.CompletedProcess[bytes]:
    """Run a command while enforcing independent hard stream ceilings."""
    stdout_limit = (
        MAX_COMMAND_STDOUT_BYTES
        if max_stdout_bytes is None
        else max_stdout_bytes
    )
    stderr_limit = (
        MAX_COMMAND_STDERR_BYTES
        if max_stderr_bytes is None
        else max_stderr_bytes
    )
    if stdout_limit < 0 or stderr_limit < 0 or timeout_seconds <= 0:
        raise ValueError("subprocess output limits must be non-negative")

    argv = list(command)
    # Only the trusted review audit receives this credential, under GH_TOKEN.
    # Ordinary Git/GitHub commands and local helpers never inherit its input name.
    source_environment = os.environ if env is None else env
    process_environment = {
        key: value
        for key, value in source_environment.items()
        if key.upper() != REVIEW_TOKEN_ENV
    }
    if argv and argv[0] in {"git", "gh"}:
        original_name = argv[0]
        argv[0] = _trusted_tool(original_name, cwd, env)
        if original_name == "gh":
            process_environment = sanitize_github_environment(process_environment)
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=process_environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as error:
        raise GateError(f"required command is unavailable: {command[0]}") from error
    if process.stdout is None or process.stderr is None:
        try:
            process.kill()
        except OSError:
            pass
        raise UnsafeSubprocessCleanupError(
            "required command output pipes are unavailable; child containment is uncertain"
        )

    captured: dict[str, bytes] = {}
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    overflows: list[str] = []
    read_errors: list[BaseException] = []
    termination_failures: list[UnsafeSubprocessCleanupError] = []
    state_lock = threading.Lock()

    def terminate() -> None:
        try:
            if os.name == "nt":
                _release_platform.terminate_windows_process_tree(process)
            else:
                # Setup helpers do not all implement the verifier's signal
                # cleanup protocol. Even a prompt root exit cannot establish
                # that children (including ones with closed pipes) stopped.
                with state_lock:
                    termination_failures.append(UnsafeSubprocessCleanupError(
                        "POSIX command termination cannot prove descendant containment"
                    ))
                # The verifier owns detached phase groups and handles SIGTERM.
                # Give it bounded time to reap those groups before escalating;
                # immediate SIGKILL can interrupt that cleanup on Ctrl-C.
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    with state_lock:
                        termination_failures.append(UnsafeSubprocessCleanupError(
                            "command cleanup grace expired; child containment is uncertain"
                        ))
                    process.kill()
        except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyboardInterrupt, SystemExit) as error:
            with state_lock:
                termination_failures.append(UnsafeSubprocessCleanupError(
                    f"command tree termination failed ({type(error).__name__}); "
                    "child containment is uncertain"
                ))
            # Reap the owned root if possible, but never treat this fallback as
            # proof that its descendants stopped. The workspace is retained.
            try:
                process.kill()
            except (OSError, KeyboardInterrupt, SystemExit):
                pass

    def read_stream(stream: BinaryIO, name: str, limit: int) -> None:
        data = buffers[name]
        try:
            while True:
                remaining = limit - len(data)
                # read1 exposes already-written diagnostics even when a
                # descendant retains the pipe after its parent exits.
                read = getattr(stream, "read1", stream.read)
                chunk = read(min(_STREAM_CHUNK_BYTES, remaining + 1))
                if not chunk:
                    break
                if len(chunk) > remaining:
                    with state_lock:
                        overflows.append(name)
                    terminate()
                    break
                with state_lock:
                    data.extend(chunk)
        except BaseException as error:
            with state_lock:
                read_errors.append(error)
            terminate()
        finally:
            captured[name] = bytes(data)
            stream.close()

    readers = (
        threading.Thread(
            target=read_stream,
            args=(process.stdout, "stdout", stdout_limit),
            daemon=True,
        ),
        threading.Thread(
            target=read_stream,
            args=(process.stderr, "stderr", stderr_limit),
            daemon=True,
        ),
    )
    for reader in readers:
        reader.start()
    try:
        returncode = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as error:
        terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            termination_failures.append(UnsafeSubprocessCleanupError(
                "owned command did not exit after termination; child containment is uncertain"
            ))
        if _release_platform.uncertain_command_exit(process.returncode):
            termination_failures.append(UnsafeSubprocessCleanupError(
                "child command reported uncertain containment"
            ))
        if termination_failures:
            raise UnsafeSubprocessCleanupError(
                f"{' '.join(command)}: command timed out; {termination_failures[0]}"
            ) from error
        raise GateError(f"{' '.join(command)}: command timed out") from error
    except BaseException as error:
        terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            termination_failures.append(UnsafeSubprocessCleanupError(
                "owned command did not exit after termination; child containment is uncertain"
            ))
        if _release_platform.uncertain_command_exit(process.returncode):
            termination_failures.append(UnsafeSubprocessCleanupError(
                "child command reported uncertain containment"
            ))
        if termination_failures:
            raise termination_failures[0] from error
        raise
    finally:
        for reader in readers:
            reader.join(timeout=5)

    if termination_failures:
        if overflows:
            name = "stdout" if "stdout" in overflows else "stderr"
            limit = stdout_limit if name == "stdout" else stderr_limit
            raise UnsafeSubprocessCleanupError(
                f"{name} exceeds the {limit}-byte limit; {termination_failures[0]}"
            )
        raise termination_failures[0]
    if _release_platform.uncertain_command_exit(returncode):
        raise UnsafeSubprocessCleanupError("child command reported uncertain containment")
    if any(reader.is_alive() for reader in readers):
        terminate()
        # Fail closed, but do not discard the failure that preceded the pipe
        # leak. Snapshot bounded heads and tails while readers may still run:
        # progress is usually at the head and the actual failure at the tail.
        with state_lock:
            names = [name for name in ("stdout", "stderr") if buffers[name]]
            # Divide the FINAL budget first. Trimming a concatenation again
            # would discard stdout's tail and stderr's head.
            budget, extra = divmod(
                MAX_COMMAND_DIAGNOSTIC_CHARS - max(0, len(names) - 1),
                max(1, len(names)),
            )
            pieces = []
            marker = b"\n...[diagnostic truncated]...\n"
            for index, name in enumerate(names):
                allowance = budget + int(index < extra)
                buffer = buffers[name]
                if len(buffer) <= allowance:
                    pieces.append(bytes(buffer))
                else:
                    retained = allowance - len(marker)
                    prefix = retained // 2
                    pieces.append(
                        bytes(buffer[:prefix]) + marker
                        + bytes(buffer[-(retained - prefix):])
                    )
            raw_detail = b"\n".join(pieces)
        detail = raw_detail.decode(locale.getpreferredencoding(False), "replace")
        suffix = f"\n{detail}" if detail else ""
        raise UnsafeSubprocessCleanupError(
            f"{' '.join(command)}: output pipes did not close "
            f"(parent exit {returncode}){suffix}"
        )

    if read_errors:
        raise read_errors[0]
    if overflows:
        name = "stdout" if "stdout" in overflows else "stderr"
        limit = stdout_limit if name == "stdout" else stderr_limit
        raise GateError(
            f"{' '.join(command)}: {name} exceeds the {limit}-byte limit"
        )
    return subprocess.CompletedProcess(
        argv,
        returncode,
        captured["stdout"],
        captured["stderr"],
    )


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    check: bool = True,
    max_stdout_bytes: int | None = None,
    max_stderr_bytes: int | None = None,
    timeout_seconds: int = MAX_COMMAND_SECONDS,
) -> subprocess.CompletedProcess[str]:
    raw = _run_bytes(
        command,
        cwd=cwd,
        env=env,
        max_stdout_bytes=max_stdout_bytes,
        max_stderr_bytes=max_stderr_bytes,
        timeout_seconds=timeout_seconds,
    )
    # GitHub CLI emits UTF-8 independently of the Windows ANSI code page.
    # Keep native command decoding unchanged and reject invalid protocol bytes.
    encoding = (
        "utf-8" if command and command[0] == "gh" else locale.getpreferredencoding(False)
    )

    def as_text(value: bytes) -> str:
        return value.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")

    stdout = as_text(raw.stdout)
    stderr = as_text(raw.stderr)
    result = subprocess.CompletedProcess(raw.args, raw.returncode, stdout, stderr)
    if check and result.returncode != 0:
        detail = "\n".join(
            stream.strip()
            for stream in (result.stdout, result.stderr)
            if stream.strip()
        ) or "command failed"
        if len(detail) > MAX_COMMAND_DIAGNOSTIC_CHARS:
            marker = "\n...[diagnostic truncated]...\n"
            retained = MAX_COMMAND_DIAGNOSTIC_CHARS - len(marker)
            prefix = retained // 2
            detail = detail[:prefix] + marker + detail[-(retained - prefix) :]
        raise GateError(f"{' '.join(command)}: {detail}")
    return result


def _git_result(
    repo: Path,
    arguments: Sequence[str],
    *,
    check: bool = True,
    env: dict[str, str] | None = None,
    max_stdout_bytes: int | None = None,
) -> subprocess.CompletedProcess[str]:
    return _run(
        ("git", *arguments),
        cwd=repo,
        check=check,
        env=_git_environment(env),
        max_stdout_bytes=max_stdout_bytes,
    )


def _git(
    repo: Path,
    *arguments: str,
    check: bool = True,
    env: dict[str, str] | None = None,
    max_stdout_bytes: int | None = None,
) -> str:
    return _git_result(
        repo,
        arguments,
        check=check,
        env=env,
        max_stdout_bytes=max_stdout_bytes,
    ).stdout.strip()


def _read_bounded_file(path: Path, label: str, *, max_bytes: int) -> bytes:
    """Read a stable regular file through a fixed-size buffer and sentinel."""
    if max_bytes < 0:
        raise ValueError("file byte limit must be non-negative")
    initial = path.lstat()
    if not stat.S_ISREG(initial.st_mode):
        raise GateError(f"{label} is not a regular file")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or (initial.st_dev, initial.st_ino) != (opened.st_dev, opened.st_ino)
        ):
            raise GateError(f"{label} changed while it was opened")
        if opened.st_size > max_bytes:
            raise GateError(f"{label} exceeds the {max_bytes}-byte limit")

        data = bytearray()
        while True:
            remaining = max_bytes - len(data)
            chunk = stream.read(min(_STREAM_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            if len(chunk) > remaining:
                raise GateError(f"{label} exceeds the {max_bytes}-byte limit")
            data.extend(chunk)

        finished = os.fstat(stream.fileno())
    try:
        current = path.lstat()
    except FileNotFoundError as error:
        raise GateError(f"{label} disappeared while it was read") from error
    if (
        not stat.S_ISREG(current.st_mode)
        or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)
        or opened.st_size != finished.st_size
        or opened.st_mtime_ns != finished.st_mtime_ns
        or finished.st_size != len(data)
        or current.st_size != finished.st_size
        or current.st_mtime_ns != finished.st_mtime_ns
    ):
        raise GateError(f"{label} changed while it was read")
    return bytes(data)


def _read_bounded_text(path: Path, label: str, *, max_bytes: int) -> str:
    try:
        return _read_bounded_file(path, label, max_bytes=max_bytes).decode("utf-8")
    except UnicodeDecodeError as error:
        raise GateError(f"{label} is not valid UTF-8") from error


def _distribution_files(checkout: Path) -> tuple[Path, Path]:
    """Enumerate the candidate dist directory under entry/name ceilings."""
    directory = checkout / "dist"
    wheels: list[Path] = []
    sdists: list[Path] = []
    total_name_bytes = 0
    try:
        with os.scandir(directory) as entries:
            for entry_count, entry in enumerate(entries, start=1):
                if entry_count > MAX_DISTRIBUTION_DIRECTORY_ENTRIES:
                    raise GateError(
                        "candidate dist directory exceeds the "
                        f"{MAX_DISTRIBUTION_DIRECTORY_ENTRIES}-entry limit"
                    )
                name_bytes = os.fsencode(entry.name)
                if len(name_bytes) > MAX_DISTRIBUTION_NAME_BYTES:
                    raise GateError(
                        "candidate distribution name exceeds the "
                        f"{MAX_DISTRIBUTION_NAME_BYTES}-byte limit"
                    )
                total_name_bytes += len(name_bytes)
                if total_name_bytes > MAX_DISTRIBUTION_TOTAL_NAME_BYTES:
                    raise GateError(
                        "candidate dist names exceed the "
                        f"{MAX_DISTRIBUTION_TOTAL_NAME_BYTES}-byte aggregate limit"
                    )
                candidate = Path(entry.path)
                if entry.name.endswith(".whl"):
                    wheels.append(candidate)
                elif entry.name.endswith(".tar.gz"):
                    sdists.append(candidate)
    except FileNotFoundError as error:
        raise GateError("packaging smoke did not create a dist directory") from error
    if len(wheels) != 1 or len(sdists) != 1:
        raise GateError("packaging smoke did not create exactly one wheel and sdist")
    return sorted(wheels)[0], sorted(sdists)[0]


def _copy_bounded_distribution(
    source: Path,
    destination: Path,
    *,
    copied_bytes: int,
) -> int:
    """Copy one stable regular distribution within file and aggregate limits."""
    if copied_bytes < 0 or copied_bytes > MAX_DISTRIBUTION_TOTAL_BYTES:
        raise ValueError("copied distribution byte count is outside its limit")
    initial = source.lstat()
    if not stat.S_ISREG(initial.st_mode):
        raise GateError(f"candidate distribution is not a regular file: {source.name}")
    if initial.st_size > MAX_DISTRIBUTION_FILE_BYTES:
        raise GateError(
            f"candidate distribution {source.name} exceeds the "
            f"{MAX_DISTRIBUTION_FILE_BYTES}-byte file limit"
        )
    if copied_bytes + initial.st_size > MAX_DISTRIBUTION_TOTAL_BYTES:
        raise GateError(
            "candidate distributions exceed the "
            f"{MAX_DISTRIBUTION_TOTAL_BYTES}-byte aggregate limit"
        )

    copied = 0
    with source.open("rb") as source_stream:
        opened = os.fstat(source_stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or (initial.st_dev, initial.st_ino) != (opened.st_dev, opened.st_ino)
        ):
            raise GateError(f"candidate distribution changed: {source.name}")
        with destination.open("xb") as destination_stream:
            while True:
                file_remaining = MAX_DISTRIBUTION_FILE_BYTES - copied
                aggregate_remaining = (
                    MAX_DISTRIBUTION_TOTAL_BYTES - copied_bytes - copied
                )
                remaining = min(file_remaining, aggregate_remaining)
                chunk = source_stream.read(
                    min(_STREAM_CHUNK_BYTES, remaining + 1)
                )
                if not chunk:
                    break
                if len(chunk) > remaining:
                    if len(chunk) > file_remaining:
                        raise GateError(
                            f"candidate distribution {source.name} exceeds the "
                            f"{MAX_DISTRIBUTION_FILE_BYTES}-byte file limit"
                        )
                    raise GateError(
                        "candidate distributions exceed the "
                        f"{MAX_DISTRIBUTION_TOTAL_BYTES}-byte aggregate limit"
                    )
                destination_stream.write(chunk)
                copied += len(chunk)
        finished = os.fstat(source_stream.fileno())
    try:
        current = source.lstat()
    except FileNotFoundError as error:
        raise GateError(
            f"candidate distribution disappeared while copying: {source.name}"
        ) from error
    if (
        not stat.S_ISREG(current.st_mode)
        or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)
        or opened.st_size != finished.st_size
        or opened.st_mtime_ns != finished.st_mtime_ns
        or finished.st_size != copied
        or current.st_size != finished.st_size
        or current.st_mtime_ns != finished.st_mtime_ns
    ):
        raise GateError(f"candidate distribution changed while copying: {source.name}")
    return copied_bytes + copied


def _head(repo: Path) -> str | None:
    result = _git_result(repo, ("rev-parse", "--verify", "HEAD"), check=False)
    value = result.stdout.strip()
    return value if result.returncode == 0 and SHA_RE.fullmatch(value) else None


def _sanitized_tool_environment(
    environment: dict[str, str] | None = None,
    *,
    sandbox_root: Path,
) -> dict[str, str]:
    """Build a minimal tool environment rooted in disposable directories."""
    source = os.environ if environment is None else environment
    by_upper_name = {name.upper(): value for name, value in source.items()}
    sanitized = {
        name: by_upper_name[name]
        for name in (
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "SYSTEMDRIVE",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "TZ",
        )
        if name in by_upper_name
    }

    sandbox_root = sandbox_root.resolve()
    home = sandbox_root / "home"
    temporary = sandbox_root / "tmp"
    config = sandbox_root / "config"
    cache = sandbox_root / "cache"
    data = sandbox_root / "data"
    runtime = sandbox_root / "run"
    for directory in (home, temporary, config, cache, data, runtime):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    sanitized.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "APPDATA": str(config / "roaming"),
            "LOCALAPPDATA": str(config / "local"),
            "TMPDIR": str(temporary),
            "TEMP": str(temporary),
            "TMP": str(temporary),
            "XDG_CONFIG_HOME": str(config),
            "XDG_CACHE_HOME": str(cache),
            "XDG_DATA_HOME": str(data),
            "XDG_RUNTIME_DIR": str(runtime),
            "GH_CONFIG_DIR": str(config / "gh"),
            "DOCKER_CONFIG": str(config / "docker"),
            "KUBECONFIG": str(config / "kube" / "config"),
            "GNUPGHOME": str(config / "gnupg"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_PAGER": "cat",
            "GH_HOST": "github.com",
            "GH_PAGER": "cat",
            "PAGER": "cat",
            "PIP_CONFIG_FILE": os.devnull,
            "PIP_INDEX_URL": "https://pypi.org/simple",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONSAFEPATH": "1",
            "TERM": "dumb",
        }
    )
    if home.drive:
        sanitized["HOMEDRIVE"] = home.drive
        sanitized["HOMEPATH"] = str(home)[len(home.drive) :]
    return sanitized


def _canonical_origin(value: str) -> str | None:
    value = value.strip().removesuffix(".git")
    match = re.fullmatch(
        r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
        r"(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        value,
    )
    return match.group("repo") if match else None


def _github_ref_pattern_matches(pattern: str, ref: str) -> bool:
    """Match GitHub ruleset ref patterns with slash-aware bounded semantics."""
    if pattern == "~ALL":
        return True
    if pattern == "~DEFAULT_BRANCH":
        return ref == "refs/heads/main"
    try:
        pattern_bytes = pattern.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise GateError("GitHub ruleset contains an invalid ref pattern") from exc
    if len(pattern_bytes) > MAX_RULESET_PATTERN_BYTES:
        raise GateError("GitHub ruleset ref pattern exceeds the safety limit")
    pattern_parts = pattern.split("/")
    ref_parts = ref.split("/")
    try:
        ref_bytes = len(ref.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise GateError("GitHub ref contains invalid Unicode") from exc
    if ref_bytes > MAX_RULESET_REF_BYTES:
        raise GateError("GitHub ref exceeds the safety limit")
    if len(pattern_parts) > MAX_RULESET_PATTERN_SEGMENTS:
        raise GateError("GitHub ruleset ref pattern has too many segments")
    if len(ref_parts) > MAX_RULESET_PATTERN_SEGMENTS:
        raise GateError("GitHub ref has too many segments")
    for segment in pattern_parts:
        if (
            len(segment.encode("utf-8")) > MAX_RULESET_SEGMENT_BYTES
            or sum(character in "*?[" for character in segment)
            > MAX_RULESET_SEGMENT_METACHARACTERS
        ):
            raise GateError("GitHub ruleset ref pattern is too complex")

    @functools.lru_cache(maxsize=None)
    def match(pattern_index: int, ref_index: int) -> bool:
        if pattern_index == len(pattern_parts):
            return ref_index == len(ref_parts)
        segment = pattern_parts[pattern_index]
        if segment == "**":
            return match(pattern_index + 1, ref_index) or (
                ref_index < len(ref_parts)
                and match(pattern_index, ref_index + 1)
            )
        return (
            ref_index < len(ref_parts)
            and _ruleset_segment_matches(ref_parts[ref_index], segment)
            and match(pattern_index + 1, ref_index + 1)
        )

    return match(0, 0)


def _ruleset_segment_tokens(pattern: str) -> tuple[tuple[str, str], ...]:
    """Compile one bounded fnmatch segment without constructing a regex."""
    tokens: list[tuple[str, str]] = []
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if character == "*":
            if not tokens or tokens[-1][0] != "star":
                tokens.append(("star", ""))
            index += 1
            continue
        if character == "?":
            tokens.append(("any", ""))
            index += 1
            continue
        if character != "[":
            tokens.append(("literal", character))
            index += 1
            continue
        closing = index + 1
        if closing < len(pattern) and pattern[closing] == "!":
            closing += 1
        if closing < len(pattern) and pattern[closing] == "]":
            closing += 1
        while closing < len(pattern) and pattern[closing] != "]":
            closing += 1
        if closing >= len(pattern):
            tokens.append(("literal", "["))
            index += 1
            continue
        tokens.append(("class", pattern[index : closing + 1]))
        index = closing + 1
    return tuple(tokens)


def _ruleset_segment_matches(candidate: str, pattern: str) -> bool:
    """Run a linear NFA; class checks use fnmatch only on one character."""
    tokens = _ruleset_segment_tokens(pattern)

    def closure(states: set[int]) -> set[int]:
        closed = set(states)
        pending = list(states)
        while pending:
            token_index = pending.pop()
            if (
                token_index < len(tokens)
                and tokens[token_index][0] == "star"
                and token_index + 1 not in closed
            ):
                closed.add(token_index + 1)
                pending.append(token_index + 1)
        return closed

    states = closure({0})
    for character in candidate:
        next_states: set[int] = set()
        for token_index in states:
            if token_index >= len(tokens):
                continue
            kind, value = tokens[token_index]
            if kind == "star":
                next_states.add(token_index)
            elif kind == "any" or (
                kind == "literal" and character == value
            ) or (kind == "class" and fnmatch.fnmatchcase(character, value)):
                next_states.add(token_index + 1)
        states = closure(next_states)
        if not states:
            return False
    return len(tokens) in closure(states)


def _ruleset_targets_ref(ref_name: object, ref: str) -> bool:
    if not isinstance(ref_name, dict):
        return False
    includes = ref_name.get("include")
    excludes = ref_name.get("exclude")
    if not isinstance(includes, list) or not all(
        isinstance(item, str) for item in includes
    ):
        return False
    if not isinstance(excludes, list) or not all(
        isinstance(item, str) for item in excludes
    ):
        return False
    if len(includes) > MAX_RULESET_PATTERNS or len(excludes) > MAX_RULESET_PATTERNS:
        raise GateError("GitHub ruleset contains too many ref patterns")
    return any(_github_ref_pattern_matches(item, ref) for item in includes) and not any(
        _github_ref_pattern_matches(item, ref) for item in excludes
    )


def _environment_requires_review(item: object) -> bool:
    rules = item.get("protection_rules") if isinstance(item, dict) else None
    return any(
        isinstance(rule, dict)
        and rule.get("type") == "required_reviewers"
        and isinstance(rule.get("reviewers"), list)
        and bool(rule["reviewers"])
        for rule in rules or []
    )


def _validate_tag_rulesets(rulesets: Sequence[dict], tag: str) -> None:
    exact_ref = f"refs/tags/{tag}"
    alias_ref = f"refs/tags/{tag.rsplit('.', 1)[0]}"
    exact_update = False
    exact_deletion = False
    exact_creation = False
    alias_mutation = False
    for detail in rulesets:
        rules = detail.get("rules")
        conditions = detail.get("conditions")
        rule_types = {
            rule.get("type") for rule in rules or [] if isinstance(rule, dict)
        }
        ref_name = conditions.get("ref_name") if isinstance(conditions, dict) else None
        if _ruleset_targets_ref(ref_name, exact_ref):
            exact_update = exact_update or "update" in rule_types
            exact_deletion = exact_deletion or "deletion" in rule_types
            exact_creation = exact_creation or "creation" in rule_types
        if _ruleset_targets_ref(ref_name, alias_ref):
            alias_mutation = alias_mutation or bool(
                {"update", "creation"} & rule_types
            )
    if not exact_update or not exact_deletion:
        raise GateError(
            "active tag rulesets must block update and deletion for the exact version tag"
        )
    if exact_creation:
        raise GateError(
            "an active creation restriction targets the exact version tag and can block the workflow"
        )
    if alias_mutation:
        raise GateError(
            "an active creation/update restriction targets the mutable vMAJOR.MINOR alias"
        )


def _main_ruleset_policy(value: object, *, expected: bool) -> dict[str, object]:
    """Return every effective policy field, independent of API rule ordering."""
    if not isinstance(value, dict):
        raise GateError("main ruleset contract must be an object")
    policy_keys = {
        "name",
        "target",
        "enforcement",
        "bypass_actors",
        "conditions",
        "rules",
    }
    if expected and set(value) != policy_keys:
        raise GateError("checked-in main ruleset has unexpected or missing fields")
    rules = value.get("rules")
    if not isinstance(rules, list) or not rules:
        raise GateError("main ruleset contract has no rules")
    normalized_rules: dict[str, dict[str, object]] = {}
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
            raise GateError("main ruleset contract contains a malformed rule")
        rule_type = rule["type"]
        if rule_type in normalized_rules:
            raise GateError(f"main ruleset repeats rule type {rule_type!r}")
        normalized = dict(rule)
        if expected and rule_type == "pull_request":
            parameters = normalized.get("parameters")
            if not isinstance(parameters, dict):
                raise GateError("main pull-request rule has malformed parameters")
            effective_parameters = dict(parameters)
            for key, default in GITHUB_EFFECTIVE_PULL_REQUEST_DEFAULTS.items():
                effective_parameters.setdefault(key, default)
            normalized["parameters"] = effective_parameters
        normalized_rules[rule_type] = normalized
    return {
        "name": value.get("name"),
        "target": value.get("target"),
        "enforcement": value.get("enforcement"),
        "bypass_actors": value.get("bypass_actors"),
        "conditions": value.get("conditions"),
        "rules": normalized_rules,
    }


def _validate_main_branch_rulesets(
    rulesets: Sequence[dict], expected_contract: dict
) -> None:
    """Require exactly the checked-in effective policy and no overlapping rule."""
    main_ref = "refs/heads/main"
    applicable: list[dict] = []
    for detail in rulesets:
        if not isinstance(detail, dict):
            raise GateError("active branch ruleset detail is malformed")
        if detail.get("target") != "branch" or detail.get("enforcement") != "active":
            raise GateError("active branch ruleset detail has inconsistent state")
        conditions = detail.get("conditions")
        ref_name = conditions.get("ref_name") if isinstance(conditions, dict) else None
        if not (
            isinstance(ref_name, dict)
            and isinstance(ref_name.get("include"), list)
            and all(isinstance(item, str) for item in ref_name["include"])
            and isinstance(ref_name.get("exclude"), list)
            and all(isinstance(item, str) for item in ref_name["exclude"])
        ):
            raise GateError("active branch ruleset has malformed ref conditions")
        if _ruleset_targets_ref(ref_name, main_ref):
            applicable.append(detail)

    if len(applicable) != 1:
        raise GateError(
            "exactly one active main ruleset must define the complete effective policy"
        )
    live = applicable[0]
    if (
        live.get("source_type") != "Repository"
        or live.get("source") != REPOSITORY
        or live.get("current_user_can_bypass") != "never"
    ):
        raise GateError(
            "the active main ruleset must be repository-owned with no effective bypass"
        )
    if _main_ruleset_policy(live, expected=False) != _main_ruleset_policy(
        expected_contract, expected=True
    ):
        raise GateError(
            "the active main ruleset effective policy differs from the checked-in contract"
        )


def _load_main_ruleset_contract(repo: Path) -> dict:
    path = repo / MAIN_RULESET_PATH
    try:
        value = _strict_json_loads(
            _read_bounded_text(
                path,
                "checked-in main ruleset",
                max_bytes=MAX_MAIN_RULESET_BYTES,
            )
        )
    except (OSError, ValueError, RecursionError) as exc:
        raise GateError(f"cannot load checked-in main ruleset contract: {exc}") from exc
    if not isinstance(value, dict):
        raise GateError("checked-in main ruleset contract must be an object")
    return value


def _validate_no_classic_main_protection(value: object, sha: str) -> None:
    """Reject classic branch protection layered beside the canonical ruleset."""
    if not isinstance(value, dict) or value.get("name") != "main":
        raise GateError("GitHub returned malformed main branch protection state")
    commit = value.get("commit")
    protection = value.get("protection")
    checks = (
        protection.get("required_status_checks")
        if isinstance(protection, dict)
        else None
    )
    if (
        not isinstance(commit, dict)
        or commit.get("sha") != sha
        or value.get("protected") is not True
        or value.get("protection_url")
        != f"{GITHUB_API_ROOT}/repos/{REPOSITORY}/branches/main/protection"
        or not isinstance(protection, dict)
        or protection.get("enabled") is not False
        or checks
        != {
            "enforcement_level": "off",
            "contexts": [],
            "checks": [],
        }
    ):
        raise GateError(
            "classic main branch protection must be absent; the canonical ruleset "
            "must be the complete effective policy"
        )


def _remote_ref(repo: Path, remote: str, ref: str) -> str | None:
    fields = _git(repo, "ls-remote", remote, ref).split()
    if not fields:
        return None
    if len(fields) != 2 or fields[1] != ref or SHA_RE.fullmatch(fields[0]) is None:
        raise GateError(f"remote returned malformed ref data for {ref}")
    return fields[0]


def _gh_json(repo: Path, repository: str, endpoint: str) -> object:
    result = _run(
        ("gh", "api", "--hostname", "github.com", endpoint),
        cwd=repo,
        check=False,
        max_stdout_bytes=MAX_GITHUB_API_BYTES,
        timeout_seconds=MAX_GITHUB_COMMAND_SECONDS,
    )
    if result.returncode != 0:
        raise GateError(
            f"GitHub API failed for {endpoint}: "
            f"{(result.stderr or result.stdout).strip() or 'unknown error'}"
        )
    try:
        return _strict_json_loads(result.stdout)
    except (json.JSONDecodeError, ValueError) as error:
        raise GateError(f"GitHub API returned invalid JSON for {endpoint}") from error


def _gh_paginated_list(
    repo: Path,
    endpoint: str,
    *,
    collection: str | None = None,
) -> list[object]:
    """Read every REST page as one bounded list, failing closed on shape drift."""
    result = _run(
        (
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--paginate",
            "--slurp",
            endpoint,
        ),
        cwd=repo,
        check=False,
        max_stdout_bytes=MAX_GITHUB_API_BYTES,
        timeout_seconds=MAX_GITHUB_COMMAND_SECONDS,
    )
    if result.returncode != 0:
        raise GateError(
            f"GitHub API failed for {endpoint}: "
            f"{(result.stderr or result.stdout).strip() or 'unknown error'}"
        )
    try:
        pages = _strict_json_loads(result.stdout)
    except (json.JSONDecodeError, ValueError) as error:
        raise GateError(f"GitHub API returned invalid JSON for {endpoint}") from error
    if not isinstance(pages, list) or len(pages) > MAX_GITHUB_API_PAGES:
        raise GateError(f"GitHub API pagination is malformed or excessive for {endpoint}")
    items: list[object] = []
    for page in pages:
        values = page.get(collection) if collection and isinstance(page, dict) else page
        if not isinstance(values, list):
            raise GateError(f"GitHub API page is not a list for {endpoint}")
        items.extend(values)
        if len(items) > MAX_GITHUB_API_ITEMS:
            raise GateError(f"GitHub API returned too many items for {endpoint}")
    return items


def _github_release_for_tag(repo: Path, tag: str) -> dict | None:
    """Find one authenticated draft/public release and bind reads to its ID."""
    endpoint = f"repos/{REPOSITORY}/releases?per_page=100"
    releases = _gh_paginated_list(repo, endpoint)
    matches = [
        item
        for item in releases
        if isinstance(item, dict) and item.get("tag_name") == tag
    ]
    if len(matches) > 1:
        raise GateError(f"GitHub returned multiple Releases for exact tag {tag}")
    if not matches:
        return None
    release_id = matches[0].get("id")
    if not _is_positive_github_id(release_id):
        raise GateError("GitHub Release has an invalid numeric ID")
    detail = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/releases/{release_id}")
    if (
        not isinstance(detail, dict)
        or detail.get("id") != release_id
        or detail.get("tag_name") != tag
    ):
        raise GateError("GitHub Release detail disagrees with the paginated release list")
    return detail


def _dispatch_title(
    workflow: str,
    tag: str,
    sha: str,
    alias: str,
    resume_run_id: int | None,
    container_run_id: int | None = None,
) -> str:
    if (
        workflow == "create-release-tag.yml"
        and resume_run_id is None
        and container_run_id is None
    ):
        return f"release-tag:{tag}@{sha}:alias={alias}"
    if workflow == "publish.yml" and resume_run_id is not None:
        title = f"publish:{tag}@{sha}:alias={alias}:resume={resume_run_id}"
        if container_run_id is not None:
            title += f":container={container_run_id}"
        return title
    raise GateError("workflow dispatch identity is internally inconsistent")


def _find_dispatch_run(
    repo: Path,
    workflow: str,
    control_sha: str,
    title: str,
) -> dict | None:
    endpoint = (
        f"repos/{REPOSITORY}/actions/workflows/{workflow}/runs"
        f"?event=workflow_dispatch&head_sha={control_sha}&per_page=100"
    )
    runs = _gh_paginated_list(repo, endpoint, collection="workflow_runs")
    matches = [
        run
        for run in runs
        if isinstance(run, dict)
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == "main"
        and run.get("head_sha") == control_sha
        and run.get("display_title") == title
    ]
    if len(matches) > 1:
        raise GateError("multiple workflow runs match the exact dispatch identity")
    if not matches:
        return None
    run = matches[0]
    run_id = run.get("id")
    url = run.get("html_url")
    if (
        not _is_positive_github_id(run_id)
        or not isinstance(url, str)
        or not url.startswith(f"https://github.com/{REPOSITORY}/actions/runs/")
    ):
        raise GateError("matching workflow run has malformed identity metadata")
    return run


def _dispatch_workflow(
    repo: Path,
    command: Sequence[str],
    *,
    workflow: str,
    control_sha: str,
    title: str,
) -> str:
    existing = _find_dispatch_run(repo, workflow, control_sha, title)
    if existing is not None:
        return f"exact workflow dispatch already exists at {existing['html_url']}"

    result = _run(
        command,
        cwd=repo,
        check=False,
        timeout_seconds=MAX_GITHUB_COMMAND_SECONDS,
    )
    for attempt in range(DISPATCH_DISCOVERY_ATTEMPTS):
        accepted = _find_dispatch_run(repo, workflow, control_sha, title)
        if accepted is not None:
            return f"workflow dispatch accepted at {accepted['html_url']}"
        if attempt + 1 < DISPATCH_DISCOVERY_ATTEMPTS:
            time.sleep(DISPATCH_DISCOVERY_DELAY_SECONDS)

    detail = (result.stderr or result.stdout).strip()
    if result.returncode != 0:
        raise GateError(
            "workflow dispatch response was ambiguous and no exact run appeared: "
            + (detail or "unknown error")
        )
    raise GateError("workflow dispatch returned success but no exact run appeared")


def _gh_job_log(repo: Path, job_id: int) -> str:
    if not _is_positive_github_id(job_id):
        raise GateError("source verify-release job ID is malformed")
    endpoint = f"repos/{REPOSITORY}/actions/jobs/{job_id}/logs"
    help_result = _run_bytes(
        ("gh", "api", "--help"),
        cwd=repo,
        max_stdout_bytes=MAX_GITHUB_HELP_BYTES,
        max_stderr_bytes=MAX_GITHUB_HELP_BYTES,
        timeout_seconds=MAX_GITHUB_COMMAND_SECONDS,
    )
    if help_result.returncode != 0:
        detail = (help_result.stderr or help_result.stdout).decode(
            "utf-8", errors="replace"
        )
        raise GateError(
            "cannot inspect GitHub CLI API capabilities: "
            f"{detail.strip() or 'unknown error'}"
        )
    help_output = (help_result.stdout or b"") + (help_result.stderr or b"")
    command = ["gh", "api"]
    if b"--allow-escape-sequences" in help_output:
        command.append("--allow-escape-sequences")
    command.extend(("--hostname", "github.com", endpoint))
    result = _run_bytes(
        command,
        cwd=repo,
        max_stdout_bytes=MAX_JOB_LOG_BYTES,
        timeout_seconds=MAX_GITHUB_COMMAND_SECONDS,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", errors="replace")
        raise GateError(
            f"GitHub API failed for {endpoint}: "
            f"{detail.strip() or 'unknown error'}"
        )
    if not result.stdout:
        raise GateError("source verify-release job log is empty")
    if len(result.stdout) > MAX_JOB_LOG_BYTES:
        raise GateError("source verify-release job log exceeds the inspection limit")
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise GateError("source verify-release job log is not valid UTF-8") from error


def _record(checks: list[Check], name: str, operation) -> object | None:
    try:
        detail = operation()
    except (GateError, OSError, ValueError, KeyError, TypeError) as error:
        checks.append(Check(name, "failed", str(error)))
        return None
    checks.append(Check(name, "passed", str(detail or "passed")))
    return detail


def _project(repo: Path, tag: str) -> str:
    try:
        metadata = _strict_toml_loads(
            _read_bounded_text(
                repo / "pyproject.toml",
                "pyproject.toml",
                max_bytes=MAX_RELEASE_METADATA_BYTES,
            )
        )
        project = metadata["project"]
        if not isinstance(project, dict):
            raise TypeError("project metadata must be a TOML table")
    except (
        OSError,
        UnicodeError,
        KeyError,
        TypeError,
        ValueError,
        tomllib.TOMLDecodeError,
    ) as error:
        raise GateError(f"cannot read pyproject.toml metadata: {error}") from error
    if project.get("name") != "boundver" or project.get("version") != tag[1:]:
        raise GateError("pyproject name/version does not match boundver and the release tag")
    return f"boundver {project['version']}"


def _project_at_commit(repo: Path, sha: str, tag: str) -> str:
    try:
        metadata = _git(
            repo,
            "show",
            f"{sha}:pyproject.toml",
            max_stdout_bytes=MAX_RELEASE_METADATA_BYTES,
        )
        parsed = _strict_toml_loads(metadata)
        project = parsed["project"]
        if not isinstance(project, dict):
            raise TypeError("project metadata must be a TOML table")
    except (
        OSError,
        UnicodeError,
        KeyError,
        TypeError,
        ValueError,
        tomllib.TOMLDecodeError,
    ) as error:
        raise GateError(
            f"cannot read pyproject.toml metadata at release commit {sha}: {error}"
        ) from error
    if project.get("name") != "boundver" or project.get("version") != tag[1:]:
        raise GateError(
            "release-commit pyproject name/version does not match boundver and the release tag"
        )
    return f"boundver {project['version']} at {sha}"


def _release_alias_workflow_at_commit(
    repo: Path, remote: str, release_sha: str, tag: str, alias: str
) -> str:
    """Require exact-tag alias handoff verification in the immutable release."""
    if alias == "none":
        return "no compatibility alias was requested"
    entry = _git(
        repo,
        "ls-tree",
        "--full-tree",
        release_sha,
        "--",
        ALIAS_WORKFLOW_PATH,
        max_stdout_bytes=1024,
    )
    if not entry:
        if _remote_ref(repo, remote, f"refs/tags/{alias}") == release_sha:
            return f"{alias} already resolves to immutable release {release_sha}"
        raise GateError(
            f"immutable release {tag} at {release_sha} predates the exact-tag "
            "alias verification workflow; recovery cannot independently verify "
            f"the {alias} maintainer handoff"
        )
    header, separator, path = entry.partition("\t")
    fields = header.split()
    if (
        separator != "\t"
        or len(fields) != 3
        or fields[0] not in {"100644", "100755"}
        or fields[1] != "blob"
        or SHA_RE.fullmatch(fields[2]) is None
        or path != ALIAS_WORKFLOW_PATH
    ):
        raise GateError(
            f"immutable release {tag} does not contain a regular "
            f"{ALIAS_WORKFLOW_PATH} workflow"
        )
    return f"{ALIAS_WORKFLOW_PATH} is present at immutable release {release_sha}"


def _clean(repo: Path) -> str:
    state = _git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    if state:
        raise GateError("worktree and index must be clean (tracked, staged, and untracked)")
    git_dir = Path(_git(repo, "rev-parse", "--git-dir"))
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if (git_dir / marker).exists():
            raise GateError(f"Git operation is still active: {marker}")
    return "clean worktree/index; no merge, rebase, cherry-pick, or revert"


def _repository_hygiene(repo: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="boundver-hygiene-env-") as temporary:
        tool_env = _sanitized_tool_environment(sandbox_root=Path(temporary))
        result = _run(
            (sys.executable, "-I", "scripts/check_repo_hygiene.py", "--repo", "."),
            cwd=repo,
            env=tool_env,
        )
    return result.stdout.strip() or "tracked repository tree is portable and clean"


def _repo_identity(repo: Path, remote: str) -> str:
    if REMOTE_RE.fullmatch(remote) is None:
        raise GateError("release remote name is malformed")
    if Path(_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo.resolve():
        raise GateError("--repo must be the repository root")
    origin = _git(repo, "remote", "get-url", remote)
    if _canonical_origin(origin) != REPOSITORY:
        raise GateError(f"{remote} is not canonical repository {REPOSITORY}")
    return f"{REPOSITORY} via {remote}"


def _main_identity(repo: Path, remote: str, sha: str) -> str:
    if _git(repo, "symbolic-ref", "--short", "HEAD") != "main":
        raise GateError("release checks must run from branch main")
    if _head(repo) != sha:
        raise GateError("HEAD changed during release checks")
    main = _remote_ref(repo, remote, "refs/heads/main")
    if main != sha:
        raise GateError(f"HEAD {sha} is not current remote main {main}")
    return sha


def _remote_release_state(repo: Path, remote: str, tag: str) -> str:
    tag_sha = _remote_ref(repo, remote, f"refs/tags/{tag}")
    if tag_sha is not None:
        raise GateError(f"exact tag already exists at {tag_sha}; use the original run to resume")
    branch = _remote_ref(repo, remote, f"refs/heads/release/{tag}")
    if branch is not None:
        raise GateError(f"legacy release branch already exists at {branch}; inspect its run")
    return "exact tag and legacy release branch are absent"


def _github_controls(
    repo: Path,
    sha: str,
    tag: str,
    *,
    allow_resumable_release: bool = False,
    expected_active_publication_run_id: int | None = None,
) -> str:
    if expected_active_publication_run_id is not None and not _is_positive_github_id(
        expected_active_publication_run_id
    ):
        raise GateError("expected active publication run ID is malformed")
    metadata = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}")
    if not isinstance(metadata, dict) or metadata.get("full_name") != REPOSITORY:
        raise GateError("authenticated GitHub repository identity disagrees")
    if metadata.get("default_branch") != "main" or metadata.get("archived") is not False:
        raise GateError("GitHub repository must be active with main as default branch")
    if metadata.get("visibility") != "public":
        raise GateError("GitHub repository must be public before release promotion")
    if metadata.get("homepage") != "https://github.com/marketplace/actions/boundver":
        raise GateError("GitHub repository homepage must point to the Marketplace listing")
    if not isinstance(metadata.get("description"), str) or not metadata["description"].strip():
        raise GateError("GitHub repository description must be populated")
    topics = metadata.get("topics")
    required_topics = {"api-compatibility", "ci", "openapi", "semantic-versioning"}
    if not isinstance(topics, list) or not required_topics <= set(topics):
        raise GateError(
            "GitHub repository topics must include " + ", ".join(sorted(required_topics))
        )
    security = metadata.get("security_and_analysis")
    required_security_features = (
        "dependabot_security_updates",
        "secret_scanning",
        "secret_scanning_push_protection",
    )
    if not isinstance(security, dict) or any(
        not isinstance(security.get(name), dict)
        or security[name].get("status") not in ("enabled", "disabled")
        for name in required_security_features
    ):
        raise GateError(
            "GitHub did not return complete repository security settings. "
            "Check gh authentication for this environment and ensure the signed-in "
            "account can read security settings for this repository."
        )
    if any(security[name]["status"] != "enabled" for name in required_security_features):
        raise GateError(
            "Dependabot security updates, secret scanning, and push protection "
            "must be enabled"
        )
    private_reporting = _gh_json(
        repo,
        REPOSITORY,
        f"repos/{REPOSITORY}/private-vulnerability-reporting",
    )
    if (
        not isinstance(private_reporting, dict)
        or private_reporting.get("enabled") is not True
    ):
        raise GateError("GitHub private vulnerability reporting must be enabled")
    actions_policy = _gh_json(
        repo,
        REPOSITORY,
        f"repos/{REPOSITORY}/actions/permissions",
    )
    if (
        not isinstance(actions_policy, dict)
        or actions_policy.get("enabled") is not True
        or actions_policy.get("sha_pinning_required") is not True
    ):
        raise GateError(
            "GitHub Actions must be enabled with full-length SHA pinning required"
        )
    workflow_policy = _gh_json(
        repo,
        REPOSITORY,
        f"repos/{REPOSITORY}/actions/permissions/workflow",
    )
    if (
        not isinstance(workflow_policy, dict)
        or workflow_policy.get("default_workflow_permissions") != "read"
        or workflow_policy.get("can_approve_pull_request_reviews") is not False
    ):
        raise GateError(
            "GitHub Actions default token permissions must be read-only and "
            "must not approve pull requests"
        )
    analyses = _gh_paginated_list(
        repo,
        f"repos/{REPOSITORY}/code-scanning/analyses"
        "?ref=refs/heads/main&per_page=100",
    )
    if not any(
        isinstance(analysis, dict)
        and analysis.get("commit_sha") == sha
        and analysis.get("ref") == "refs/heads/main"
        and analysis.get("analysis_key") == CODEQL_ANALYSIS_KEY
        and analysis.get("category") == CODEQL_PYTHON_CATEGORY
        and isinstance(analysis.get("tool"), dict)
        and analysis["tool"].get("name") == "CodeQL"
        and analysis.get("error") in (None, "")
        for analysis in analyses
    ):
        raise GateError(
            "the exact main release commit must have a successful Python "
            "CodeQL security-extended analysis"
        )
    for label, endpoint in (
        (
            "Dependabot",
            f"repos/{REPOSITORY}/dependabot/alerts?state=open&per_page=100",
        ),
        (
            "secret scanning",
            f"repos/{REPOSITORY}/secret-scanning/alerts?state=open&per_page=100",
        ),
        (
            "code scanning",
            f"repos/{REPOSITORY}/code-scanning/alerts?state=open&per_page=100",
        ),
    ):
        if _gh_paginated_list(repo, endpoint):
            raise GateError(f"GitHub has unresolved open {label} alerts")
    values = _gh_paginated_list(
        repo,
        f"repos/{REPOSITORY}/environments?per_page=100",
        collection="environments",
    )
    by_name = {item.get("name"): item for item in values if isinstance(item, dict)}
    for name in (
        "testpypi",
        "pypi",
        "marketplace",
        "container",
        "container-public",
        "action-alias",
    ):
        item = by_name.get(name)
        if not _environment_requires_review(item):
            raise GateError(
                f"GitHub environment {name!r} must require at least one reviewer"
            )
    pages = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/pages")
    if (
        not isinstance(pages, dict)
        or pages.get("build_type") != "workflow"
        or pages.get("html_url") != "https://yzm1.github.io/boundver/"
        or pages.get("https_enforced") is not True
        or pages.get("public") is not True
    ):
        raise GateError(
            "GitHub Pages must use the public HTTPS GitHub Actions deployment"
        )
    tap = _gh_json(repo, HOMEBREW_REPOSITORY, f"repos/{HOMEBREW_REPOSITORY}")
    if (
        not isinstance(tap, dict)
        or tap.get("full_name") != HOMEBREW_REPOSITORY
        or tap.get("default_branch") != "main"
        or tap.get("archived") is not False
        or tap.get("visibility") != "public"
    ):
        raise GateError("the canonical Homebrew tap must be public and active")
    for path in ("Formula/boundver.rb", ".github/workflows/update-formula.yml"):
        item = _gh_json(
            repo,
            HOMEBREW_REPOSITORY,
            f"repos/{HOMEBREW_REPOSITORY}/contents/{path}?ref=main",
        )
        if (
            not isinstance(item, dict)
            or item.get("type") != "file"
            or not isinstance(item.get("sha"), str)
            or SHA_RE.fullmatch(item["sha"]) is None
            or not isinstance(item.get("size"), int)
            or not 0 < item["size"] <= MAX_RELEASE_WORKFLOW_BYTES
        ):
            raise GateError(f"Homebrew tap contract is absent or malformed: {path}")
    tap_environment = _gh_json(
        repo,
        HOMEBREW_REPOSITORY,
        f"repos/{HOMEBREW_REPOSITORY}/environments/formula-update",
    )
    if not _environment_requires_review(tap_environment):
        raise GateError(
            "Homebrew formula-update environment must require at least one reviewer"
        )
    immutable = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/immutable-releases")
    if not isinstance(immutable, dict) or immutable.get("enabled") is not True:
        raise GateError("immutable GitHub Releases are not enabled")
    _validate_no_classic_main_protection(
        _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/branches/main"),
        sha,
    )
    rulesets = _gh_paginated_list(
        repo,
        f"repos/{REPOSITORY}/rulesets?includes_parents=true&per_page=100",
    )
    tag_rulesets: list[dict] = []
    branch_rulesets: list[dict] = []
    for summary in rulesets:
        if not isinstance(summary, dict):
            raise GateError("GitHub returned a malformed ruleset summary")
        target = summary.get("target")
        if target not in {"tag", "branch"}:
            continue
        if summary.get("enforcement") != "active":
            continue
        ruleset_id = summary.get("id")
        if not _is_positive_github_id(ruleset_id):
            raise GateError("active GitHub ruleset has a malformed ID")
        detail = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/rulesets/{ruleset_id}")
        if (
            not isinstance(detail, dict)
            or detail.get("id") != ruleset_id
            or detail.get("target") != target
            or detail.get("enforcement") != "active"
        ):
            raise GateError("active GitHub ruleset detail is malformed or inconsistent")
        if target == "tag":
            tag_rulesets.append(detail)
        else:
            branch_rulesets.append(detail)
    _validate_tag_rulesets(tag_rulesets, tag)
    _validate_main_branch_rulesets(
        branch_rulesets,
        _load_main_ruleset_contract(repo),
    )
    workflow_runs = _gh_paginated_list(
        repo,
        f"repos/{REPOSITORY}/actions/workflows/ci.yml/runs"
        f"?head_sha={sha}&event=push&per_page=100",
        collection="workflow_runs",
    )
    if not any(
        isinstance(run, dict)
        and run.get("head_sha") == sha
        and run.get("head_branch") == "main"
        and run.get("event") == "push"
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        for run in workflow_runs
    ):
        raise GateError("no successful completed ci.yml push run for exact main SHA")
    active_states = {"requested", "pending", "queued", "in_progress", "waiting"}
    for workflow in (
        "create-release-tag.yml",
        "publish.yml",
        "publish-container.yml",
    ):
        runs_value = _gh_paginated_list(
            repo,
            f"repos/{REPOSITORY}/actions/workflows/{workflow}/runs?per_page=100",
            collection="workflow_runs",
        )
        active_runs = [
            run
            for run in runs_value
            if isinstance(run, dict) and run.get("status") in active_states
        ]
        if workflow == "publish.yml" and expected_active_publication_run_id is not None:
            if (
                len(active_runs) != 1
                or active_runs[0].get("id") != expected_active_publication_run_id
            ):
                raise GateError(
                    "the expected publication must be the only active publish.yml run"
                )
            continue
        if active_runs:
            raise GateError(f"another release operation is active in {workflow}")
    release_detail = _github_release_for_tag(repo, tag)
    if release_detail is not None:
        if not allow_resumable_release:
            raise GateError("a GitHub Release already exists; use the original run to resume")
        if (
            not isinstance(release_detail.get("draft"), bool)
        ):
            raise GateError("GitHub Release state is malformed or disagrees with the tag")
        if release_detail["draft"] is False and (
            release_detail.get("immutable") is not True
            or release_detail.get("prerelease") is not False
            or not isinstance(release_detail.get("published_at"), str)
            or not release_detail["published_at"]
        ):
            raise GateError(
                "an existing public GitHub Release must be stable and immutable "
                "before recovery"
            )
    return (
        "repository, exact CI, Pages, Homebrew tap, environments, immutability, "
        "and promotion state verified"
    )


def _resume_release_state(repo: Path, remote: str, tag: str, sha: str) -> str:
    tag_sha = _remote_ref(repo, remote, f"refs/tags/{tag}")
    if tag_sha is None:
        raise GateError(f"exact tag {tag} is absent; only the original start path may create it")
    if tag_sha != sha:
        raise GateError(f"exact tag {tag} resolves to {tag_sha}, not release SHA {sha}")
    branch = _remote_ref(repo, remote, f"refs/heads/release/{tag}")
    if branch is not None:
        raise GateError(f"legacy release branch already exists at {branch}; inspect its run")
    return f"exact tag resolves to {sha}; legacy release branch is absent"


def _release_is_on_main(repo: Path, release_sha: str, main_sha: str) -> str:
    result = _git_result(
        repo,
        ("merge-base", "--is-ancestor", release_sha, main_sha),
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if result.returncode == 1:
            detail = "release commit is not an ancestor of current main"
        raise GateError(detail or "cannot prove that the release commit is on main")
    return f"release commit {release_sha} is an ancestor of current main {main_sha}"


def _active_alias_publication(
    repo: Path,
    run_id: int,
    tag: str,
    release_sha: str,
    control_sha: str,
) -> dict[str, object]:
    """Read the exact active publication identity used by the alias handoff."""
    payload = _gh_json(repo, REPOSITORY, f"repos/{REPOSITORY}/actions/runs/{run_id}")
    if not isinstance(payload, dict):
        raise GateError("alias publication run is malformed")
    attempt = payload.get("run_attempt")
    if not _is_positive_github_id(payload.get("id")) or payload["id"] != run_id:
        raise GateError("alias publication run ID is malformed or different")
    if not _is_positive_github_id(attempt):
        raise GateError("alias publication attempt is malformed")
    repository = payload.get("repository")
    publication_ref = payload.get("head_branch")
    publication_sha = payload.get("head_sha")
    if (
        payload.get("event") != "workflow_dispatch"
        or payload.get("path") != ".github/workflows/publish.yml"
        or payload.get("status") not in ACTIVE_PUBLICATION_STATES
        or payload.get("conclusion") is not None
        or not isinstance(repository, dict)
        or repository.get("full_name") != REPOSITORY
        or publication_ref not in {tag, "main"}
        or not isinstance(publication_sha, str)
        or SHA_RE.fullmatch(publication_sha) is None
    ):
        raise GateError("alias publication is not the active exact publish workflow")
    _require_reviewed_alias_control(repo, publication_sha, control_sha)
    if publication_ref == tag:
        if publication_sha != release_sha:
            raise GateError("exact-tag publication SHA differs from the release SHA")
    return {
        "run_id": run_id,
        "attempt": attempt,
        "ref": publication_ref,
        "sha": publication_sha,
        "detail": (
            f"active publish run {run_id} attempt {attempt} is controlled by "
            f"{publication_ref} at {publication_sha}"
        ),
    }


def _require_reviewed_alias_control(
    repo: Path, publication_sha: str, control_sha: str
) -> str:
    """Allow later main commits only when the credentialed control code is identical."""
    ancestry = _git_result(
        repo,
        ("merge-base", "--is-ancestor", publication_sha, control_sha),
        check=False,
    )
    if ancestry.returncode != 0:
        raise GateError("active publication control is not an ancestor of current main")
    for path in ALIAS_CONTROL_PATHS:
        publication_blob = _git(
            repo,
            "rev-parse",
            f"{publication_sha}:{path}",
            max_stdout_bytes=1024,
        )
        current_blob = _git(
            repo,
            "rev-parse",
            f"{control_sha}:{path}",
            max_stdout_bytes=1024,
        )
        if (
            SHA_RE.fullmatch(publication_blob) is None
            or SHA_RE.fullmatch(current_blob) is None
        ):
            raise GateError(f"cannot bind reviewed alias control file {path}")
        if publication_blob != current_blob:
            raise GateError(
                f"alias control file {path} changed after publication dispatch; "
                "resume publication from reviewed current main"
            )
    return "credentialed alias-control scripts match the reviewed publication commit"


def _authenticated_alias_actor(repo: Path) -> str:
    payload = _gh_json(repo, REPOSITORY, "user")
    owner = REPOSITORY.partition("/")[0]
    if (
        not isinstance(payload, dict)
        or payload.get("login") != owner
        or payload.get("type") != "User"
    ):
        raise GateError(
            f"compatibility alias mutation must authenticate gh as repository owner {owner}"
        )
    return f"gh is authenticated as repository owner {owner}"


def _advance_alias_locally(
    repo: Path,
    tag: str,
    release_sha: str,
    alias: str,
    publication: dict[str, object],
) -> str:
    """Apply the reviewed local handoff without exposing credentials to candidate code."""
    _authenticated_alias_actor(repo)
    authenticated_remote = f"https://github.com/{REPOSITORY}.git"
    environment = os.environ.copy()
    environment.pop(REVIEW_TOKEN_ENV, None)
    result = _run(
        (
            sys.executable,
            "-I",
            str(repo / "scripts" / "release_alias.py"),
            "advance",
            "--repo-root",
            str(repo),
            "--repository",
            REPOSITORY,
            "--remote",
            authenticated_remote,
            "--tag",
            tag,
            "--sha",
            release_sha,
            "--alias",
            alias,
            "--publication-run-id",
            str(publication["run_id"]),
            "--publication-attempt",
            str(publication["attempt"]),
            "--publication-ref",
            str(publication["ref"]),
            "--publication-sha",
            str(publication["sha"]),
        ),
        cwd=repo,
        env=environment,
        max_stdout_bytes=1024 * 1024,
    )
    return result.stdout.strip() or f"advanced {alias} to {release_sha}"


def _require_source_release_inputs(
    job_log: str,
    tag: str,
    sha: str,
    alias: str,
) -> str:
    """Compatibility adapter for the extracted release-log validator."""
    try:
        return release_workflow.require_release_input_evidence(
            job_log,
            tag=tag,
            sha=sha,
            alias=alias,
        )
    except ReleaseWorkflowError as error:
        raise GateError(str(error)) from error


def _source_release_artifacts(
    repo: Path,
    run_id: int,
    tag: str,
    sha: str,
    alias: str,
    container_run_id: int | None = None,
    control_sha: str | None = None,
) -> str:
    """Bind an interrupted publication to its exact retained verified artifacts."""
    run_endpoint = f"repos/{REPOSITORY}/actions/runs/{run_id}"
    run = _gh_json(repo, REPOSITORY, run_endpoint)
    jobs_payload = _gh_json(
        repo,
        REPOSITORY,
        f"{run_endpoint}/jobs?filter=all&per_page=100",
    )
    artifacts_payload = _gh_json(
        repo,
        REPOSITORY,
        f"{run_endpoint}/artifacts?per_page=100",
    )
    try:
        selection = release_workflow.select_recovery_artifacts(
            run,
            jobs_payload,
            artifacts_payload,
            repository=REPOSITORY,
            run_id=run_id,
            tag=tag,
            sha=sha,
        )
    except ReleaseWorkflowError as error:
        raise GateError(str(error)) from error
    source_inputs = _require_source_release_inputs(
        _gh_job_log(repo, selection.verification_job_id),
        tag,
        sha,
        alias,
    )
    detail = (
        f"source publish run {run_id} attempt {selection.source_run_attempt} "
        f"reuses successful verify-release attempt {selection.artifact_attempt} "
        "and its two exact unexpired artifacts; "
        f"validated {selection.release_note_artifact_count} retained "
        f"release-note artifact(s) and {selection.downstream_artifact_count} "
        f"downstream artifact(s); {source_inputs}"
    )
    if container_run_id is None:
        return detail
    if control_sha is None or SHA_RE.fullmatch(control_sha) is None:
        raise GateError("current recovery control SHA is unavailable")
    if selection.container_artifact_id is not None:
        raise GateError(
            "the original publication run already contains a retained container; "
            "a second container source would be ambiguous"
        )
    container_endpoint = f"repos/{REPOSITORY}/actions/runs/{container_run_id}"
    container_run = _gh_json(repo, REPOSITORY, container_endpoint)
    container_jobs = _gh_json(
        repo,
        REPOSITORY,
        f"{container_endpoint}/jobs?filter=all&per_page=100",
    )
    container_artifacts = _gh_json(
        repo,
        REPOSITORY,
        f"{container_endpoint}/artifacts?per_page=100",
    )
    try:
        container = release_workflow.select_container_recovery_artifact(
            container_run,
            container_jobs,
            container_artifacts,
            repository=REPOSITORY,
            run_id=container_run_id,
            original_run_id=run_id,
            tag=tag,
            sha=sha,
            alias=alias,
        )
    except ReleaseWorkflowError as error:
        raise GateError(str(error)) from error
    ancestry = _release_is_on_main(repo, container.control_sha, control_sha)
    container_inputs = _require_source_release_inputs(
        _gh_job_log(repo, container.verification_job_id),
        tag,
        sha,
        alias,
    )
    return (
        f"{detail}; selected exact OCI artifact {container.container_artifact_id} "
        f"from later recovery run {container_run_id} attempt "
        f"{container.artifact_attempt}; {ancestry}; {container_inputs}"
    )


def _is_transient_windows_cleanup_error(error: OSError) -> bool:
    return os.name == "nt" and getattr(error, "winerror", None) in {5, 32, 145}


@contextlib.contextmanager
def _release_temporary_directory(cleanup_warnings: list[str] | None = None):
    """Remove the disposable release tree despite delayed Windows handle closes.

    A completed child process can briefly retain a file handle while Windows
    finishes tearing it down. Retry only sharing/access violations and the
    resulting non-empty-directory race. After the bounded retry budget, report
    a known Windows teardown race separately from release verification; all
    other cleanup failures remain fatal.
    """
    temporary = tempfile.TemporaryDirectory(prefix="bv-rel-")
    retained = False
    try:
        yield temporary.name
    except (UnsafeSubprocessCleanupError, KeyboardInterrupt, SystemExit) as error:
        # TemporaryDirectory's finalizer would otherwise remove the checkout
        # when this frame is collected, even after explicit cleanup is skipped.
        retained = True
        temporary._finalizer.detach()
        raise UnsafeSubprocessCleanupError(
            f"{error}; disposable workspace retained at {temporary.name}"
        ) from error
    finally:
        for attempt in range(0 if retained else WINDOWS_TEMP_CLEANUP_ATTEMPTS):
            try:
                temporary.cleanup()
                break
            except OSError as error:
                if not _is_transient_windows_cleanup_error(error):
                    raise
                if attempt + 1 == WINDOWS_TEMP_CLEANUP_ATTEMPTS:
                    if cleanup_warnings is not None:
                        cleanup_warnings.append(
                            "Windows retained a file in disposable workspace "
                            f"{temporary.name!r} after the 30-second cleanup retry"
                        )
                    break
                time.sleep(WINDOWS_TEMP_CLEANUP_DELAY_SECONDS)


def _disposable_gate(repo: Path, remote: str, sha: str, tag: str) -> str:
    token = os.environ.get(REVIEW_TOKEN_ENV, "")
    if not token or token != token.strip() or any(character.isspace() for character in token):
        raise GateError(
            f"{REVIEW_TOKEN_ENV} must contain an explicit fine-grained, read-only "
            "token for the release review audit"
        )
    # Keep the Windows path budget small.  The packaging smoke creates nested
    # virtual environments, and build-tool wheels can contain paths more than
    # 130 characters below those environments.
    cleanup_warnings: list[str] = []
    with _release_temporary_directory(cleanup_warnings) as temporary:
        checkout = Path(temporary) / "c"
        tool_env = _sanitized_tool_environment(
            sandbox_root=Path(temporary) / "e"
        )
        bash = resolve_bash(tool_env.get("PATH"), forbidden_root=repo)
        if bash is None:
            raise GateError(
                "Git-for-Windows Bash is required on Windows; a WSL launcher is "
                "not compatible with the local release gate"
            )
        configured_source = _git(repo, "remote", "get-url", remote, env=tool_env)
        if _canonical_origin(configured_source) != REPOSITORY:
            raise GateError(f"{remote} is not canonical repository {REPOSITORY}")
        source = f"https://github.com/{REPOSITORY}.git"
        print("[RUN] Preparing a disposable release checkout.", file=sys.stderr, flush=True)
        _git_result(
            repo,
            ("clone", "--quiet", source, str(checkout)),
            env=tool_env,
        )
        _git_result(
            checkout,
            ("checkout", "--quiet", "--detach", sha),
            env=tool_env,
        )
        checked_out_sha = _git_result(
            checkout,
            ("rev-parse", "--verify", "HEAD"),
            env=tool_env,
        ).stdout.strip()
        if checked_out_sha != sha:
            raise GateError("disposable checkout did not resolve the release SHA")
        # Keep the credentialed audit on the already-reviewed control checkout.
        # The candidate checkout receives only the credential-free tool environment.
        audit_env = tool_env.copy()
        audit_env["GITHUB_REPOSITORY"] = REPOSITORY
        audit_env["GH_TOKEN"] = token
        audit_env["PYTHON"] = Path(sys.executable).resolve().as_posix()
        print("[RUN] Auditing the release review on GitHub.", file=sys.stderr, flush=True)
        _run(
            (bash, "scripts/audit_release_reviews.sh", sha, tag),
            cwd=repo,
            env=audit_env,
        )
        if tag == "v0.20.0":
            _run(
                (
                    sys.executable,
                    "-I",
                    "scripts/audit_semantic_provider_proposal.py",
                    "--gate",
                    "semantic-provider-release",
                    "--release-tag",
                    tag,
                    "--release-sha",
                    sha,
                ),
                cwd=repo,
                env=audit_env,
            )
        print("[RUN] Installing locked release tools.", file=sys.stderr, flush=True)
        tooling = Path(temporary) / "t"
        _run(
            (sys.executable, "-I", "-m", "venv", str(tooling)),
            cwd=checkout,
            env=tool_env,
        )
        if os.name == "nt":
            tooling_python = tooling / "Scripts" / "python.exe"
            tooling_bin = tooling / "Scripts"
        else:
            tooling_python = tooling / "bin" / "python"
            tooling_bin = tooling / "bin"
        _run(
            (
                str(tooling_python),
                "-I",
                "scripts/install_locked_tools.py",
                "release",
            ),
            cwd=checkout,
            env=tool_env,
        )
        _run(
            (
                str(tooling_python),
                "-I",
                "-m",
                "pip",
                "--isolated",
                "install",
                "--disable-pip-version-check",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                "-e",
                ".",
            ),
            cwd=checkout,
            env=tool_env,
        )
        print("[RUN] Running the full candidate suite and reproducible package checks. This can take tens of minutes.", file=sys.stderr, flush=True)
        tool_env["PATH"] = str(tooling_bin) + os.pathsep + tool_env.get("PATH", "")
        _run(
            (
                str(tooling_python),
                "-I",
                "scripts/verify_release_candidate.py",
                "--tag",
                tag,
                "--release-sha",
                sha,
            ),
            cwd=checkout,
            env=tool_env,
            timeout_seconds=MAX_RELEASE_CANDIDATE_SECONDS,
        )
        print("[RUN] Checking package indexes before publication.", file=sys.stderr, flush=True)
        distributions = _distribution_files(checkout)
        python_dist = checkout / "python-dist"
        python_dist.mkdir()
        copied_bytes = 0
        for distribution in distributions:
            copied_bytes = _copy_bounded_distribution(
                distribution,
                python_dist / distribution.name,
                copied_bytes=copied_bytes,
            )
        for api_base, origin, registry in (
            (
                "https://test.pypi.org/pypi",
                "https://test-files.pythonhosted.org",
                "TestPyPI",
            ),
            (
                "https://pypi.org/pypi",
                "https://files.pythonhosted.org",
                "PyPI",
            ),
        ):
            preflight = _run(
                (
                    str(tooling_python),
                    "-I",
                    "scripts/verify_testpypi_release.py",
                    "preflight",
                    "--dist",
                    "python-dist",
                    "--project",
                    "boundver",
                    "--version",
                    tag[1:],
                    "--api-base",
                    api_base,
                    "--download-origin",
                    origin,
                ),
                cwd=checkout,
                env=tool_env,
            )
            if "does not exist yet" not in preflight.stdout:
                raise GateError(
                    f"{registry} already has exact or partial files for {tag}; "
                    "resume the original workflow run instead of starting a new one"
                )
    detail = (
        "readiness, reviews, tests, reproducible build, Twine, TestPyPI, and "
        "PyPI preflights passed"
    )
    if cleanup_warnings:
        detail += "; WARNING: " + "; ".join(cleanup_warnings)
    return detail


def _surface_inventory(repo: Path) -> str:
    required = {
        "repository hygiene": ("scripts/check_repo_hygiene.py", ".gitignore", ".gitattributes"),
        "README and hosted documentation": (
            "README.md",
            "mkdocs.yml",
            "docs/index.md",
            "docs/demo.md",
            "docs/case-study-range-review.md",
            "docs/comparison.md",
            "docs/distribution.md",
            "docs/RELEASING.md",
            "docs/assets/verify-demo.svg",
            "docs/assets/logo.svg",
            "docs/assets/logo.png",
            "docs/assets/social-preview.svg",
            "docs/assets/social-preview.png",
            ".github/workflows/docs.yml",
            "scripts/requirements/docs.lock",
            "scripts/demo_range_review.py",
            "examples/range-review/fixture/boundary.config.json",
        ),
        "project branding system": (
            "assets/brand/README.md",
            "assets/brand/logo.svg",
            "assets/brand/logo-light.svg",
            "assets/brand/logo-dark.svg",
            "assets/brand/logo-mono-dark.svg",
            "assets/brand/logo-mono-light.svg",
            "assets/brand/logo-small.svg",
            "assets/brand/favicon.svg",
            "assets/brand/boundver-lockup.svg",
            "assets/brand/boundver-lockup-dark.svg",
            "assets/brand/logo-64.png",
            "assets/brand/logo-128.png",
            "assets/brand/logo-256.png",
            "assets/brand/logo-512.png",
            "assets/brand/logo-1024.png",
            "assets/brand/favicon-16x16.png",
            "assets/brand/favicon-32x32.png",
            "assets/brand/favicon-48x48.png",
            "assets/brand/legacy/logo-pre-boundary-notch.svg",
            "assets/brand/legacy/logo-pre-boundary-notch.png",
            "assets/brand/previews/backgrounds.svg",
            "assets/brand/previews/backgrounds.png",
            "assets/brand/previews/grayscale.svg",
            "assets/brand/previews/grayscale.png",
            "assets/brand/previews/lockups.svg",
            "assets/brand/previews/lockups.png",
            "assets/brand/previews/monochrome.svg",
            "assets/brand/previews/monochrome.png",
            "assets/brand/previews/sizes.svg",
            "assets/brand/previews/sizes.png",
            "docs/assets/logo-small.svg",
            "docs/assets/favicon.svg",
            "docs/assets/favicon-16x16.png",
            "docs/assets/favicon-32x32.png",
            "docs/assets/favicon-48x48.png",
        ),
        "changelog and release notes": ("CHANGELOG.md", "scripts/release_changelog.py"),
        "schema URLs, configs, and locks": (
            "boundary.config.schema.json",
            "spec/boundary.lock.schema.json",
            "spec/cli-output.review.schema.json",
            "spec/cli-output.plan.schema.json",
            "spec/cli-output.coverage.schema.json",
            "spec/derivation.schema.json",
            "boundary.lock.json",
        ),
        "CI and review state": (
            ".github/workflows/ci.yml",
            "scripts/audit_release_reviews.sh",
            "scripts/github_api_read.py",
            "scripts/publish_release.ps1",
            "scripts/test_tiers.py",
            "spec/test-tiers.json",
        ),
        "reproducible wheel, sdist, and standalone archive": (
            "scripts/verify_release_candidate.py",
            "scripts/packaging_smoke.sh",
            "scripts/build_release_artifacts.py",
            "scripts/install_locked_tools.py",
            "scripts/lock_release_tools.py",
            "scripts/release-tool-lock.toml",
            "scripts/release-tool-artifacts.json",
            "scripts/requirements/action.lock",
            "scripts/requirements/ci.lock",
            "scripts/requirements/release.lock",
        ),
        "GitHub Action and Marketplace": (
            "action.yml",
            "scripts/export_action_outputs.py",
            ".github/workflows/publish.yml",
        ),
        "TestPyPI": ("scripts/verify_testpypi_release.py",),
        "PyPI": ("scripts/verify_testpypi_release.py",),
        "GitHub Release assets": ("scripts/verify_release_surfaces.py",),
        "compatibility alias": (
            ".github/workflows/publish.yml",
            ALIAS_WORKFLOW_PATH,
            "scripts/release_alias.py",
        ),
        "GHCR multi-platform container": (
            "Dockerfile",
            ".trivyignore.yaml",
            ".github/workflows/publish-container.yml",
            ".github/workflows/publish.yml",
            "scripts/prepare_oci_scan_layout.py",
        ),
        "Homebrew tap": (
            "scripts/render_homebrew_formula.py",
            "docs/distribution.md",
        ),
        "GitLab CI/CD Catalog component": (
            ".gitlab-ci.yml",
            "templates/boundver.yml",
            "scripts/validate_gitlab_component.py",
        ),
        "pre-commit": (".pre-commit-hooks.yaml",),
    }
    if tuple(required) != SURFACES:
        raise GateError("release surface inventory labels do not match the public contract")
    missing = [
        f"{surface}: {path}"
        for surface, paths in required.items()
        for path in paths
        if not (repo / path).exists()
    ]
    if missing:
        raise GateError("missing release surface files: " + ", ".join(missing))
    publish_workflow = _read_bounded_text(
        repo / ".github/workflows/publish.yml",
        ".github/workflows/publish.yml",
        max_bytes=MAX_RELEASE_WORKFLOW_BYTES,
    )
    required_jobs = (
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
    absent_jobs = [name for name in required_jobs if f"  {name}:" not in publish_workflow]
    if absent_jobs:
        raise GateError(
            "publication workflow is missing release phases: " + ", ".join(absent_jobs)
        )
    required_marketplace_handoff_contracts = (
        "release-id: ${{ steps.release-draft.outputs.release-id }}",
        "release-url: ${{ steps.release-draft.outputs.release-url }}",
        "url: ${{ needs.prepare-release-draft.outputs.release-url }}",
        '--release-id "${{ needs.prepare-release-draft.outputs.release-id }}"',
        "Do not create another release",
    )
    missing_marketplace_handoff_contracts = [
        value
        for value in required_marketplace_handoff_contracts
        if value not in publish_workflow
    ]
    if missing_marketplace_handoff_contracts:
        raise GateError(
            "publication workflow is missing exact Marketplace draft handoff contracts: "
            + ", ".join(missing_marketplace_handoff_contracts)
        )
    required_recovery_contracts = (
        "container_run_id:",
        "container-source-run-id:",
        "container-artifact-id:",
        "container-artifact-name:",
        "Locate the exact later-run container artifact for recovery",
        "Require the later container source control to be reviewed main history",
        "Re-retain the exact recovered OCI image for the protected publisher",
        "reuse_retained_artifact: ${{ needs.verify-release.outputs.container-artifact-id != '' }}",
        "retained_artifact_name: ${{ needs.verify-release.outputs.container-artifact-name }}",
    )
    missing_recovery_contracts = [
        value for value in required_recovery_contracts if value not in publish_workflow
    ]
    if missing_recovery_contracts:
        raise GateError(
            "publication workflow is missing retained-container recovery contracts: "
            + ", ".join(missing_recovery_contracts)
        )
    container_workflow = _read_bounded_text(
        repo / ".github/workflows/publish-container.yml",
        ".github/workflows/publish-container.yml",
        max_bytes=MAX_RELEASE_WORKFLOW_BYTES,
    )
    required_container_contracts = (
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
    missing_container_contracts = [
        value for value in required_container_contracts if value not in container_workflow
    ]
    if missing_container_contracts:
        raise GateError(
            "container workflow is missing release contracts: "
            + ", ".join(missing_container_contracts)
        )
    alias_workflow = _read_bounded_text(
        repo / ALIAS_WORKFLOW_PATH,
        ALIAS_WORKFLOW_PATH,
        max_bytes=MAX_RELEASE_WORKFLOW_BYTES,
    )
    required_alias_contracts = (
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
    required_publish_alias_contracts = (
        "environment: action-alias",
        "Dispatch exact-tag alias handoff verification",
    )
    missing_publish_alias_contracts = [
        value for value in required_publish_alias_contracts if value not in publish_workflow
    ]
    if missing_publish_alias_contracts:
        raise GateError(
            "publication workflow is missing alias handoff contracts: "
            + ", ".join(missing_publish_alias_contracts)
        )
    missing_alias_contracts = [
        value for value in required_alias_contracts if value not in alias_workflow
    ]
    if missing_alias_contracts:
        raise GateError(
            "alias workflow is missing exact-control release contracts: "
            + ", ".join(missing_alias_contracts)
        )
    return "; ".join(SURFACES)


def _evaluate(repo: Path, remote: str, tag: str) -> tuple[str | None, list[Check]]:
    repo = repo.resolve()
    checks: list[Check] = []
    sha = _head(repo)
    _record(checks, "release surface inventory", lambda: _surface_inventory(repo))
    _record(checks, "repository identity", lambda: _repo_identity(repo, remote))
    _record(checks, "clean repository", lambda: _clean(repo))
    _record(checks, "repository hygiene", lambda: _repository_hygiene(repo))
    _record(checks, "project version", lambda: _project(repo, tag))
    local_ready = all(item.status == "passed" for item in checks)
    if sha is None:
        checks.append(Check("main identity", "failed", "HEAD is not a full commit SHA"))
    elif local_ready:
        _record(checks, "main identity", lambda: _main_identity(repo, remote, sha))
        _record(checks, "remote release state", lambda: _remote_release_state(repo, remote, tag))
        if all(item.status == "passed" for item in checks):
            _record(checks, "GitHub controls", lambda: _github_controls(repo, sha, tag))
        if all(item.status == "passed" for item in checks):
            _record(
                checks,
                "complete release gate",
                lambda: _disposable_gate(repo, remote, sha, tag),
            )
    return sha, checks


def _evaluate_resume(
    repo: Path,
    remote: str,
    tag: str,
    alias: str,
    run_id: int,
    release_sha: str,
    container_run_id: int | None = None,
) -> tuple[str | None, list[Check]]:
    repo = repo.resolve()
    checks: list[Check] = []
    control_sha = _head(repo)
    _record(checks, "release surface inventory", lambda: _surface_inventory(repo))
    _record(checks, "repository identity", lambda: _repo_identity(repo, remote))
    _record(checks, "clean repository", lambda: _clean(repo))
    _record(checks, "repository hygiene", lambda: _repository_hygiene(repo))
    _record(
        checks,
        "release project version",
        lambda: _project_at_commit(repo, release_sha, tag),
    )
    local_ready = all(item.status == "passed" for item in checks)
    if control_sha is None:
        checks.append(Check("main identity", "failed", "HEAD is not a full commit SHA"))
    elif local_ready:
        _record(
            checks,
            "main identity",
            lambda: _main_identity(repo, remote, control_sha),
        )
        _record(
            checks,
            "existing release tag",
            lambda: _resume_release_state(repo, remote, tag, release_sha),
        )
        _record(
            checks,
            "release commit ancestry",
            lambda: _release_is_on_main(repo, release_sha, control_sha),
        )
        if alias != "none" and all(item.status == "passed" for item in checks):
            _record(
                checks,
                "release alias recovery capability",
                lambda: _release_alias_workflow_at_commit(
                    repo, remote, release_sha, tag, alias
                ),
            )
        if all(item.status == "passed" for item in checks):
            _record(
                checks,
                "GitHub controls",
                lambda: _github_controls(
                    repo, control_sha, tag, allow_resumable_release=True
                ),
            )
        if all(item.status == "passed" for item in checks):
            _record(
                checks,
                "source publication artifacts",
                lambda: _source_release_artifacts(
                    repo,
                    run_id,
                    tag,
                    release_sha,
                    alias,
                    container_run_id,
                    control_sha,
                ),
            )
    return control_sha, checks


def _evaluate_alias(
    repo: Path,
    remote: str,
    tag: str,
    alias: str,
    run_id: int,
    release_sha: str,
) -> tuple[str | None, dict[str, object] | None, list[Check]]:
    """Gate the local compatibility-alias handoff against one active publication."""
    repo = repo.resolve()
    checks: list[Check] = []
    control_sha = _head(repo)
    publication: dict[str, object] | None = None
    _record(checks, "release surface inventory", lambda: _surface_inventory(repo))
    _record(checks, "repository identity", lambda: _repo_identity(repo, remote))
    _record(checks, "clean repository", lambda: _clean(repo))
    _record(checks, "repository hygiene", lambda: _repository_hygiene(repo))
    _record(
        checks,
        "release project version",
        lambda: _project_at_commit(repo, release_sha, tag),
    )
    local_ready = all(item.status == "passed" for item in checks)
    if control_sha is None:
        checks.append(Check("main identity", "failed", "HEAD is not a full commit SHA"))
    elif local_ready:
        _record(
            checks,
            "main identity",
            lambda: _main_identity(repo, remote, control_sha),
        )
        _record(
            checks,
            "existing release tag",
            lambda: _resume_release_state(repo, remote, tag, release_sha),
        )
        _record(
            checks,
            "release commit ancestry",
            lambda: _release_is_on_main(repo, release_sha, control_sha),
        )
        if all(item.status == "passed" for item in checks):
            _record(
                checks,
                "GitHub controls",
                lambda: _github_controls(
                    repo,
                    control_sha,
                    tag,
                    allow_resumable_release=True,
                    expected_active_publication_run_id=run_id,
                ),
            )
        if all(item.status == "passed" for item in checks):
            publication = _record(
                checks,
                "active alias publication",
                lambda: _active_alias_publication(
                    repo, run_id, tag, release_sha, control_sha
                ),
            )
            if isinstance(publication, dict):
                checks[-1] = Check(
                    "active alias publication", "passed", str(publication["detail"])
                )
    if alias != tag.rsplit(".", 1)[0]:
        checks.append(
            Check(
                "compatibility alias policy",
                "failed",
                f"alias must be the release line {tag.rsplit('.', 1)[0]}",
            )
        )
    return control_sha, publication, checks


def _emit(
    args: argparse.Namespace,
    sha: str | None,
    checks: list[Check],
    dispatch: dict[str, str] | None,
) -> int:
    ok = all(item.status == "passed" for item in checks)
    status = "failed"
    if ok:
        if args.command in {"start", "resume"}:
            status = "dispatched"
        elif args.command == "alias":
            status = "advanced"
        else:
            status = "ready"
    payload = {
        "schema_version": 1,
        "phase": args.command,
        "tag": args.tag,
        "sha": sha,
        "status": status,
        "checks": [asdict(item) for item in checks],
        "dispatch": dispatch,
    }
    if args.format == "json":
        print(json.dumps(payload, sort_keys=True))
    else:
        for item in checks:
            marker = "PASS" if item.status == "passed" else "FAIL"
            print(f"[{marker}] {item.name}: {item.detail}")
        if dispatch:
            print(dispatch["detail"])
        print(f"Release {args.command} {'passed' if ok else 'failed'} for {args.tag}.")
    return 0 if ok else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Gated boundver release: check, start, safely resume, or advance the "
            "Action alias."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("check", "start", "resume"):
        child = subparsers.add_parser(command)
        child.add_argument("--tag", required=True, help="Exact vMAJOR.MINOR.PATCH tag")
        child.add_argument("--repo", type=Path, default=Path("."))
        child.add_argument("--remote", default="origin")
        child.add_argument("--format", choices=("text", "json"), default="text")
        if command in {"start", "resume"}:
            child.add_argument("--alias", required=True, help="Explicit vMAJOR.MINOR alias or none")
            confirmation_help = "Exact TAG@40-character-SHA confirmation"
            if command == "resume":
                child.add_argument(
                    "--run-id",
                    required=True,
                    help="Positive decimal ID of the failed original publish run",
                )
                child.add_argument(
                    "--container-run-id",
                    help=(
                        "Optional positive decimal ID of a later failed recovery "
                        "run containing the retained OCI image"
                    ),
                )
                confirmation_help += " followed by #RUNID[+CONTAINER_RUN_ID]"
            child.add_argument("--confirm", required=True, help=confirmation_help)
    alias = subparsers.add_parser("alias")
    alias.add_argument("--tag", required=True, help="Exact vMAJOR.MINOR.PATCH tag")
    alias.add_argument("--repo", type=Path, default=Path("."))
    alias.add_argument("--remote", default="origin")
    alias.add_argument("--format", choices=("text", "json"), default="text")
    alias.add_argument("--alias", required=True, help="Exact vMAJOR.MINOR alias")
    alias.add_argument(
        "--run-id", required=True, help="Positive decimal ID of the active publish run"
    )
    alias.add_argument(
        "--confirm",
        required=True,
        help="Exact TAG@40-character-SHA#RUNID confirmation",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if (
        len(args.tag.encode("utf-8", errors="surrogatepass"))
        > MAX_RELEASE_TAG_BYTES
        or TAG_RE.fullmatch(args.tag) is None
    ):
        parser.error("--tag must be an exact vMAJOR.MINOR.PATCH release")
    confirmation_sha: str | None = None
    if args.command in {"start", "resume", "alias"}:
        expected_alias = args.tag.rsplit(".", 1)[0]
        if args.command == "alias":
            if ALIAS_RE.fullmatch(args.alias) is None or args.alias != expected_alias:
                parser.error(f"--alias must be {expected_alias}")
        elif args.alias != "none" and (
            ALIAS_RE.fullmatch(args.alias) is None or args.alias != expected_alias
        ):
            parser.error(f"--alias must be {expected_alias} or none")
        if args.command == "start":
            confirmation = args.confirm.partition("@")
            if (
                confirmation[0] != args.tag
                or confirmation[1] != "@"
                or SHA_RE.fullmatch(confirmation[2]) is None
            ):
                parser.error("--confirm must be the exact TAG@lowercase-40-character-SHA")
            confirmation_sha = confirmation[2]
        else:
            if RUN_ID_RE.fullmatch(args.run_id) is None:
                parser.error("--run-id must be a positive decimal with no leading zero")
            args.run_id = int(args.run_id)
            if args.run_id > MAX_GITHUB_NUMERIC_ID:
                parser.error("--run-id exceeds the supported GitHub numeric ID range")
            container_suffix = ""
            if args.command == "resume" and args.container_run_id is not None:
                if RUN_ID_RE.fullmatch(args.container_run_id) is None:
                    parser.error(
                        "--container-run-id must be a positive decimal with no leading zero"
                    )
                args.container_run_id = int(args.container_run_id)
                if args.container_run_id > MAX_GITHUB_NUMERIC_ID:
                    parser.error(
                        "--container-run-id exceeds the supported GitHub numeric ID range"
                    )
                if args.container_run_id == args.run_id:
                    parser.error("--container-run-id must differ from --run-id")
                container_suffix = r"\+(?P<container_run_id>[1-9][0-9]{0,19})"
            match = re.fullmatch(
                rf"{re.escape(args.tag)}@(?P<sha>[0-9a-f]{{40}})#"
                rf"(?P<run_id>[1-9][0-9]{{0,19}}){container_suffix}",
                args.confirm,
            )
            if (
                match is None
                or int(match.group("run_id")) != args.run_id
                or (
                    args.command == "resume"
                    and args.container_run_id is not None
                    and int(match.group("container_run_id"))
                    != args.container_run_id
                )
            ):
                parser.error(
                    "--confirm must bind the exact tag, SHA, and every selected run ID"
                )
            confirmation_sha = match.group("sha")

    control_sha: str | None = None
    if args.command == "resume":
        if confirmation_sha is None:
            parser.error("resume requires an exact confirmation SHA")
        control_sha, checks = _evaluate_resume(
            args.repo,
            args.remote,
            args.tag,
            args.alias,
            args.run_id,
            confirmation_sha,
            args.container_run_id,
        )
        sha = confirmation_sha
    elif args.command == "alias":
        if confirmation_sha is None:
            parser.error("alias requires an exact confirmation SHA")
        control_sha, publication, checks = _evaluate_alias(
            args.repo,
            args.remote,
            args.tag,
            args.alias,
            args.run_id,
            confirmation_sha,
        )
        sha = confirmation_sha
    else:
        sha, checks = _evaluate(args.repo, args.remote, args.tag)
    if args.command == "start" and sha != confirmation_sha:
        checks.append(Check("explicit confirmation", "failed", "confirmation SHA does not equal HEAD"))
    if any(item.status == "failed" for item in checks):
        return _emit(args, sha, checks, None)
    if args.command == "check":
        return _emit(args, sha, checks, None)

    if args.command == "alias":
        if publication is None:
            return _emit(args, sha, checks, None)
        if sha is None or control_sha is None:
            checks.append(
                Check(
                    "compatibility alias advance",
                    "failed",
                    "validated release identity is unavailable",
                )
            )
            return _emit(args, sha, checks, None)
        try:
            # Re-read current main immediately before exposing the maintainer's
            # credential to the reviewed, bounded alias updater.
            _main_identity(args.repo.resolve(), args.remote, control_sha)
            detail = _advance_alias_locally(
                args.repo.resolve(),
                args.tag,
                sha,
                args.alias,
                publication,
            )
        except GateError as error:
            checks.append(Check("compatibility alias advance", "failed", str(error)))
            return _emit(args, sha, checks, None)
        checks.append(Check("compatibility alias advance", "passed", detail))
        return _emit(args, sha, checks, None)

    if sha is None:
        checks.append(
            Check(
                "workflow dispatch",
                "failed",
                "validated release identity is unavailable",
            )
        )
        return _emit(args, sha, checks, None)
    # Re-read remote main immediately before the command's only mutation.
    try:
        dispatch_control_sha = control_sha if args.command == "resume" else sha
        if dispatch_control_sha is None:
            raise GateError("validated release control identity is unavailable")
        _main_identity(args.repo.resolve(), args.remote, dispatch_control_sha)
        workflow = "create-release-tag.yml"
        fields = (
            "--field", f"release_tag={args.tag}",
            "--field", f"release_sha={sha}",
            "--field", f"compatibility_alias={args.alias}",
        )
        if args.command == "resume":
            workflow = "publish.yml"
            fields += ("--field", f"resume_run_id={args.run_id}")
            if args.container_run_id is not None:
                fields += (
                    "--field",
                    f"container_run_id={args.container_run_id}",
                )
        command = (
            "gh", "workflow", "run", workflow,
            "--repo", REPOSITORY,
            "--ref", "main",
            *fields,
        )
        title = _dispatch_title(
            workflow,
            args.tag,
            sha,
            args.alias,
            args.run_id if args.command == "resume" else None,
            args.container_run_id if args.command == "resume" else None,
        )
        detail = _dispatch_workflow(
            args.repo.resolve(),
            command,
            workflow=workflow,
            control_sha=dispatch_control_sha,
            title=title,
        )
    except GateError as error:
        checks.append(Check("workflow dispatch", "failed", str(error)))
        return _emit(args, sha, checks, None)
    checks.append(Check("workflow dispatch", "passed", detail))
    dispatch = {
        "workflow": workflow,
        "ref": "main",
        "tag": args.tag,
        "sha": sha,
        "control_sha": dispatch_control_sha,
        "alias": args.alias,
        "title": title,
        "detail": detail,
    }
    if args.command == "resume":
        dispatch["resume_run_id"] = str(args.run_id)
        if args.container_run_id is not None:
            dispatch["container_run_id"] = str(args.container_run_id)
    return _emit(args, sha, checks, dispatch)


if __name__ == "__main__":
    raise SystemExit(main())
