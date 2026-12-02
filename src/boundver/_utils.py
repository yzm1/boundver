"""Shared utilities, enums, and exception types for boundver."""

from bisect import bisect_left
import io
import json
import math
import os
import re
import stat
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Callable,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from ._bounded_io import FileSizeLimitError, read_bounded_file


# Python 3.11+ limits decimal-to-int conversion to 4,300 digits by default,
# while earlier supported interpreters do not.  Enforce one explicit contract
# so parsing the same JSON cannot depend on the runner's Python version.
MAX_JSON_INTEGER_DIGITS = 4300
MAX_JSON_NUMBER_CHARACTERS = MAX_JSON_INTEGER_DIGITS + 32
_MAX_JSON_INTEGER_ABS = 10 ** MAX_JSON_INTEGER_DIGITS
MAX_YAML_INTEGER_CHARACTERS = MAX_JSON_INTEGER_DIGITS + 1

# 640 is the smallest non-zero decimal conversion limit accepted by CPython
# 3.11+. TOML parsers expose no parse-int hook, so reject longer numeric runs
# lexically before parsing. This keeps tomllib/tomli behavior aligned with
# older interpreters that have no process-wide decimal conversion limit.
MAX_TOML_INTEGER_DIGITS = 640

# Parsed config, lock, and canonical-provider trees are byte-bounded at their
# input boundaries, but a compact document can still contain a very deep or
# very wide value graph.  Keep traversal limits independent of parser/runtime
# recursion behavior.  Diagnostic paths are rendered lazily from linked path
# nodes so a chain of long object keys cannot retain every growing prefix.
MAX_JSON_TREE_DEPTH = 128
MAX_JSON_TREE_NODES = 100_000
# PyYAML composes mapping keys as nodes as well as values. Twice the public
# JSON-value ceiling is therefore the smallest pre-construction cap that never
# rejects an otherwise accepted tree merely because its keys are represented
# separately by the parser.
MAX_YAML_COMPOSE_NODES = 2 * MAX_JSON_TREE_NODES
MAX_YAML_COMPOSE_DEPTH = MAX_JSON_TREE_DEPTH + 2
MAX_JSON_TREE_ISSUES = 100
MAX_JSON_DIAGNOSTIC_PATH_BYTES = 4 * 1024
MAX_DIAGNOSTIC_VALUE_CHARS = 500
_JSON_PATH_TRUNCATION = "...[path truncated]"

# Validation and verification can amplify one invalid declaration into many
# messages before any CLI or Action renderer sees them. Keep the in-memory
# issue list bounded independently of the input-file limit. The count includes
# the explicit truncation sentinel and the byte budget includes every message
# as UTF-8.
MAX_DIAGNOSTIC_ITEMS = 256
MAX_DIAGNOSTIC_BYTES = 256 * 1024
MAX_DIAGNOSTIC_ITEM_CHARS = 4 * 1024
MAX_DIAGNOSTIC_ITEM_BYTES = 8 * 1024
DIAGNOSTIC_TRUNCATION_SENTINEL = (
    "DIAGNOSTICS TRUNCATED: additional diagnostics were omitted after the "
    "bounded count or UTF-8 byte budget was reached; truncation never changes "
    "the operation's pass/fail result."
)


class _DiagnosticTruncationMarker(str):
    """Collector-owned marker distinguishable from untrusted equal text."""


_DIAGNOSTIC_TRUNCATION_MARKER = _DiagnosticTruncationMarker(
    DIAGNOSTIC_TRUNCATION_SENTINEL
)

# Unicode formatting controls can reorder or hide adjacent terminal text even
# though they are not C0/C1 controls. Render them explicitly wherever
# repository-controlled text reaches a human-facing stream.
_INVISIBLE_DISPLAY_CODEPOINTS = frozenset(
    {
        0x061C,  # Arabic letter mark
        0x200B,  # zero-width space
        0x200C,  # zero-width non-joiner
        0x200D,  # zero-width joiner
        0x200E,  # left-to-right mark
        0x200F,  # right-to-left mark
        0x202A,  # left-to-right embedding
        0x202B,  # right-to-left embedding
        0x202C,  # pop directional formatting
        0x202D,  # left-to-right override
        0x202E,  # right-to-left override
        0x2060,  # word joiner
        0x2066,  # left-to-right isolate
        0x2067,  # right-to-left isolate
        0x2068,  # first strong isolate
        0x2069,  # pop directional isolate
        0xFEFF,  # zero-width no-break space / BOM
    }
)


def _safe_display_text(value: object, *, defang_workflow_command: bool = True) -> str:
    """Return an injective, single-line rendering for untrusted human text."""
    rendered: List[str] = []
    for character in str(value):
        codepoint = ord(character)
        if character == "\\":
            rendered.append("\\\\")
        elif character == "\n":
            rendered.append("\\n")
        elif character == "\r":
            rendered.append("\\r")
        elif character == "\t":
            rendered.append("\\t")
        elif character == "\b":
            rendered.append("\\b")
        elif character == "\f":
            rendered.append("\\f")
        elif codepoint < 0x20 or 0x7F <= codepoint <= 0x9F:
            rendered.append(f"\\x{codepoint:02x}")
        elif 0xD800 <= codepoint <= 0xDFFF:
            rendered.append(f"\\u{codepoint:04x}")
        elif codepoint in _INVISIBLE_DISPLAY_CODEPOINTS or codepoint in {
            0x2028,
            0x2029,
        }:
            rendered.append(f"\\u{codepoint:04x}")
        else:
            rendered.append(character)
    text = "".join(rendered)
    if defang_workflow_command and text.startswith("::"):
        return "\\x3a" + text[1:]
    return text


def _bounded_yaml_compose_node(
    loader: Any,
    parent: Any,
    index: Any,
    compose_node: Callable[[Any, Any], Any],
) -> Any:
    """Compose one YAML node under pre-construction count/depth ceilings."""
    nodes = getattr(loader, "_boundver_compose_nodes", 0) + 1
    depth = getattr(loader, "_boundver_compose_depth", 0) + 1
    if nodes > MAX_YAML_COMPOSE_NODES:
        raise GuardrailError(
            "YAML document exceeds the pre-parse structural node limit"
        )
    if depth > MAX_YAML_COMPOSE_DEPTH:
        raise GuardrailError(
            "YAML document exceeds the pre-parse structural depth limit"
        )
    loader._boundver_compose_nodes = nodes
    loader._boundver_compose_depth = depth
    try:
        return compose_node(parent, index)
    finally:
        loader._boundver_compose_depth = depth - 1

# Declared paths and glob matching are reachable through both built-in and
# extension-provider flows.  Keep the primitive itself bounded rather than
# relying on every caller/provider to impose the same limits.
MAX_DECLARED_PATH_BYTES = 16 * 1024
MAX_GLOB_PATH_BYTES = 64 * 1024
MAX_GLOB_SEGMENTS = 1024
MAX_GLOB_MATCH_STEPS = 100_000
MAX_GLOB_OPERATION_STEPS = 10_000_000
MAX_GLOB_PATTERN_SEGMENT_BYTES = 4 * 1024
MAX_GLOB_METACHARACTERS_PER_SEGMENT = 256

# Canonical public vocabularies. Keep ordering where it affects human output
# or severity-independent iteration, and use the frozen sets for membership.
SOURCE_MODES = ("head", "index", "working-tree")
SOURCE_MODE_SET = frozenset(SOURCE_MODES)
FACETS = ("exact", "behavior", "boundary", "compat")
FACET_SET = frozenset(FACETS)


def _bounded_json_int(value: str) -> int:
    """Parse one JSON integer under the cross-version decimal-size limit."""
    if not isinstance(value, str):
        raise TypeError("JSON integer must be text")
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value) is None:
        raise ValueError(
            "Invalid JSON integer: " f"{_bounded_diagnostic_repr(value)}"
        )
    negative = value.startswith("-")
    digits = value[1:] if negative else value
    if len(digits) > MAX_JSON_INTEGER_DIGITS:
        raise ValueError(
            "JSON integer exceeds the "
            f"{MAX_JSON_INTEGER_DIGITS}-decimal-digit limit"
        )
    # ``int(<decimal text>)`` observes the process-wide
    # ``sys.set_int_max_str_digits`` setting.  Parse short chunks so accepting
    # a value under our explicit contract does not depend on unrelated runtime
    # configuration (and without temporarily weakening that global setting).
    result = 0
    first = len(digits) % 9 or 9
    for end in range(first, len(digits) + 1, 9):
        chunk = digits[end - (first if end == first else 9):end]
        result = result * (10 ** len(chunk)) + int(chunk)
    return -result if negative else result


def _bounded_json_float(value: str) -> float:
    """Parse one finite JSON number under an explicit lexical-size limit."""
    if not isinstance(value, str):
        raise TypeError("JSON number must be text")
    if len(value) > MAX_JSON_NUMBER_CHARACTERS:
        raise ValueError(
            "JSON number exceeds the "
            f"{MAX_JSON_NUMBER_CHARACTERS}-character limit"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite JSON number is not supported")
    return result


def _bounded_yaml_int(value: str) -> int:
    """Parse only the JSON integer subset accepted across config formats."""
    if not isinstance(value, str):
        raise TypeError("YAML integer must be text")
    if not value or len(value) > MAX_YAML_INTEGER_CHARACTERS:
        raise ValueError("YAML integer representation exceeds the safety limit")
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value) is None:
        raise ValueError(
            "YAML integer must use JSON decimal syntax without plus signs, "
            "separators, prefixes, leading zeroes, or sexagesimal notation"
        )
    return _bounded_json_int(value)


def _json_integer_is_bounded(value: int) -> bool:
    """Return whether *value* fits the JSON decimal-size contract."""
    return abs(value) < _MAX_JSON_INTEGER_ABS


def _bounded_int_to_decimal(value: int) -> str:
    """Render a bounded integer without consulting ``int_max_str_digits``."""
    if not _json_integer_is_bounded(value):
        raise ValueError(
            "JSON integer exceeds the "
            f"{MAX_JSON_INTEGER_DIGITS}-decimal-digit limit"
        )
    if value == 0:
        return "0"
    negative = value < 0
    remaining = -value if negative else value
    chunks = []
    while remaining:
        remaining, chunk = divmod(remaining, 1_000_000_000)
        chunks.append(chunk)
    rendered = str(chunks.pop())
    while chunks:
        rendered += f"{chunks.pop():09d}"
    return "-" + rendered if negative else rendered


def _bounded_diagnostic_repr(
    value: Any,
    *,
    max_chars: int = MAX_DIAGNOSTIC_VALUE_CHARS,
) -> str:
    """Render an untrusted value without invoking its arbitrary ``repr``.

    CPython's process-wide decimal conversion limit can make even an error
    message raise for an otherwise accepted JSON integer.  Containers and
    strings can also make diagnostics duplicate a large fraction of a bounded
    input.  This renderer handles exact JSON types itself and caps the result;
    unsupported values are represented by type name only.
    """
    if max_chars < 0:
        raise ValueError("Diagnostic character limit must be non-negative")
    if max_chars == 0:
        return ""

    def truncate(text: str) -> str:
        if len(text) <= max_chars:
            return text
        if max_chars <= 3:
            return "." * max_chars
        return text[: max_chars - 3] + "..."

    active: Set[int] = set()

    def render(item: Any, depth: int) -> str:
        if item is None:
            return "None"
        if item is True:
            return "True"
        if item is False:
            return "False"
        if type(item) is int:
            try:
                return truncate(_bounded_int_to_decimal(item))
            except ValueError:
                return "<integer outside the JSON safety limit>"
        if type(item) is float:
            return truncate(repr(item))
        if type(item) is str:
            # Slice before escaping so a very large source string cannot make
            # a correspondingly large temporary representation.
            prefix = item[: max_chars + 1]
            return truncate(ascii(prefix))
        if type(item) is bytes:
            return truncate(repr(item[: max_chars + 1]))
        if type(item) not in {list, dict, tuple}:
            return truncate(f"<{type(item).__name__}>")
        if depth >= 4:
            return "[...]" if type(item) in {list, tuple} else "{...}"

        marker = id(item)
        if marker in active:
            return "<reference cycle>"
        active.add(marker)
        try:
            if type(item) is dict:
                pieces = []
                for index, (key, child) in enumerate(item.items()):
                    if index >= 8:
                        pieces.append("...")
                        break
                    pieces.append(
                        f"{render(key, depth + 1)}: {render(child, depth + 1)}"
                    )
                return truncate("{" + ", ".join(pieces) + "}")

            pieces = []
            for index, child in enumerate(item):
                if index >= 8:
                    pieces.append("...")
                    break
                pieces.append(render(child, depth + 1))
            opening, closing = ("[", "]") if type(item) is list else ("(", ")")
            return truncate(opening + ", ".join(pieces) + closing)
        finally:
            active.remove(marker)

    return render(value, 0)


def _bounded_diagnostic_text(
    value: Any,
    *,
    max_chars: int = MAX_DIAGNOSTIC_VALUE_CHARS,
) -> str:
    """Render bounded plain text, using safe representation for non-strings."""
    if type(value) is not str:
        return _bounded_diagnostic_repr(value, max_chars=max_chars)
    if max_chars < 0:
        raise ValueError("Diagnostic character limit must be non-negative")
    if max_chars == 0:
        return ""
    prefix = value[: max_chars + 1]
    rendered = prefix.encode("utf-8", errors="backslashreplace").decode("utf-8")
    if len(rendered) <= max_chars:
        return rendered
    if max_chars <= 3:
        return "." * max_chars
    return rendered[: max_chars - 3] + "..."


def _bounded_exception_text(
    exc: BaseException,
    *,
    max_chars: int = MAX_DIAGNOSTIC_ITEM_CHARS,
) -> str:
    """Return one useful, bounded exception diagnostic.

    Exception text is frequently derived from repository paths, parser input,
    or subprocess diagnostics.  Keep that text from becoming an unbounded CI
    log or JSON field, and tolerate extension exceptions whose ``__str__`` is
    itself broken.  Terminal escaping remains the responsibility of the human
    output layer so structured output retains ordinary diagnostic characters.
    """
    try:
        exception_name = type.__getattribute__(type(exc), "__name__")
    except BaseException:
        exception_name = "BaseException"
    if type(exception_name) is not str or not exception_name:
        exception_name = "BaseException"
    try:
        detail = str(exc).strip()
    except BaseException:
        detail = ""
    if not isinstance(exc, Exception):
        detail = f"{exception_name}: {detail}" if detail else exception_name
    return _bounded_diagnostic_text(
        detail or exception_name,
        max_chars=max_chars,
    )


def _bounded_diagnostic_utf8(value: Any) -> str:
    """Render one diagnostic under both character and UTF-8 byte limits."""
    text = _bounded_diagnostic_text(
        value,
        max_chars=MAX_DIAGNOSTIC_ITEM_CHARS,
    )
    encoded = text.encode("utf-8", errors="backslashreplace")
    if len(encoded) <= MAX_DIAGNOSTIC_ITEM_BYTES:
        return encoded.decode("utf-8")
    suffix = b"...[diagnostic truncated]"
    available = max(0, MAX_DIAGNOSTIC_ITEM_BYTES - len(suffix))
    prefix = encoded[:available].decode("utf-8", errors="ignore")
    return prefix + suffix.decode("ascii")


def _bounded_diagnostic_list_preview(
    values: Sequence[Any],
    *,
    limit: int = 8,
) -> str:
    """Render a bounded prefix and explicit omitted count for a sequence."""
    if limit < 0:
        raise ValueError("Diagnostic preview limit must be non-negative")
    rendered = ", ".join(
        _bounded_diagnostic_text(value) for value in values[:limit]
    )
    if len(values) > limit:
        rendered += f", +{len(values) - limit} more"
    return rendered


class BoundedDiagnosticList(list):
    """A list-compatible, fail-closed aggregate diagnostic collector."""

    def __init__(self, values: Iterable[Any] = ()) -> None:
        super().__init__()
        self.utf8_bytes = 0
        self.truncated = False
        self.extend(values)

    def _mark_truncated(self) -> None:
        if self.truncated:
            return
        self.truncated = True
        sentinel_bytes = len(DIAGNOSTIC_TRUNCATION_SENTINEL.encode("utf-8"))
        if len(self) >= MAX_DIAGNOSTIC_ITEMS:
            removed = super().pop()
            self.utf8_bytes -= len(removed.encode("utf-8"))
        while self and self.utf8_bytes + sentinel_bytes > MAX_DIAGNOSTIC_BYTES:
            removed = super().pop()
            self.utf8_bytes -= len(removed.encode("utf-8"))
        super().append(_DIAGNOSTIC_TRUNCATION_MARKER)
        self.utf8_bytes += sentinel_bytes

    def append(self, value: Any) -> None:
        if self.truncated:
            return
        if isinstance(value, _DiagnosticTruncationMarker):
            self._mark_truncated()
            return
        rendered = _bounded_diagnostic_utf8(value)
        rendered_bytes = len(rendered.encode("utf-8"))
        sentinel_bytes = len(DIAGNOSTIC_TRUNCATION_SENTINEL.encode("utf-8"))
        if (
            len(self) >= MAX_DIAGNOSTIC_ITEMS - 1
            or self.utf8_bytes + rendered_bytes + sentinel_bytes
            > MAX_DIAGNOSTIC_BYTES
        ):
            self._mark_truncated()
            return
        super().append(rendered)
        self.utf8_bytes += rendered_bytes

    def extend(self, values: Iterable[Any]) -> None:
        for value in values:
            self.append(value)
            if self.truncated:
                break

    def __iadd__(self, values: Iterable[Any]):
        self.extend(values)
        return self


def _bounded_json_dumps(
    value: Any,
    *,
    skipkeys: bool = False,
    ensure_ascii: bool = True,
    check_circular: bool = True,
    allow_nan: bool = True,
    indent: Any = None,
    separators: Optional[tuple] = None,
    default: Optional[Callable[[Any], Any]] = None,
    sort_keys: bool = False,
    max_bytes: Optional[int] = None,
) -> str:
    """Serialize JSON with deterministic integers and an optional byte cap.

    This small encoder intentionally uses only the public ``json.dumps`` API
    for individual strings and floats. Container traversal and integer
    rendering stay in boundver, avoiding the private ``json.encoder`` helpers
    whose signatures can change between supported Python releases. When
    ``max_bytes`` is provided, emitted UTF-8 is accounted incrementally so an
    oversized aggregate is rejected before the complete string is allocated.
    """
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
        raise ValueError("JSON output byte limit must be a non-negative integer")
    indent_width = 1
    if indent is None or isinstance(indent, str):
        indent_text = indent
    elif max_bytes is None:
        indent_text = " " * indent
    elif isinstance(indent, int):
        indent_text = " "
        indent_width = max(0, indent)
    else:
        # Preserve the public encoder's TypeError for unsupported indentation
        # types without adding a separate compatibility vocabulary.
        indent_text = " " * indent
    if separators is None:
        item_separator = ", " if indent_text is None else ","
        key_separator = ": "
    else:
        item_separator, key_separator = separators
    active: Set[int] = set()
    output = io.StringIO()
    emitted_bytes = 0

    def emit(text: str) -> None:
        nonlocal emitted_bytes
        if max_bytes is not None:
            emitted_bytes += (
                len(text) if text.isascii() else len(text.encode("utf-8"))
            )
            if emitted_bytes > max_bytes:
                raise GuardrailError(
                    f"JSON output exceeds the {max_bytes}-byte limit"
                )
        output.write(text)

    def emit_quoted(text: str) -> None:
        """Emit one JSON string without allocating its complete escaped form."""
        if any(0xD800 <= ord(character) <= 0xDFFF for character in text):
            raise GuardrailError(
                "JSON output contains a lone surrogate and is not portable"
            )
        if max_bytes is None:
            emit(json.dumps(text, ensure_ascii=ensure_ascii))
            return

        emit('"')
        safe_start = 0
        # Bound the largest temporary slice independently of the caller's
        # input.  In particular, a control-heavy string can expand sixfold
        # under JSON escaping and must hit ``max_bytes`` before that escaped
        # copy exists in memory.
        safe_chunk_chars = 4096
        short_escapes = {
            '"': '\\"',
            "\\": "\\\\",
            "\b": "\\b",
            "\f": "\\f",
            "\n": "\\n",
            "\r": "\\r",
            "\t": "\\t",
        }
        for index, character in enumerate(text):
            replacement = short_escapes.get(character)
            codepoint = ord(character)
            if replacement is None and codepoint < 0x20:
                replacement = f"\\u{codepoint:04x}"
            elif replacement is None and ensure_ascii and codepoint >= 0x7F:
                if codepoint <= 0xFFFF:
                    replacement = f"\\u{codepoint:04x}"
                else:
                    adjusted = codepoint - 0x10000
                    high = 0xD800 | (adjusted >> 10)
                    low = 0xDC00 | (adjusted & 0x3FF)
                    replacement = f"\\u{high:04x}\\u{low:04x}"

            if replacement is not None:
                if safe_start < index:
                    emit(text[safe_start:index])
                emit(replacement)
                safe_start = index + 1
            elif index + 1 - safe_start >= safe_chunk_chars:
                emit(text[safe_start : index + 1])
                safe_start = index + 1
        if safe_start < len(text):
            emit(text[safe_start:])
        emit('"')

    def emit_indent(level: int) -> None:
        if indent_text is None:
            return
        emit("\n")
        repeats = level * indent_width
        if not repeats:
            return
        if max_bytes is not None:
            unit_bytes = (
                len(indent_text)
                if indent_text.isascii()
                else len(indent_text.encode("utf-8"))
            )
            if unit_bytes * repeats > max_bytes - emitted_bytes:
                raise GuardrailError(
                    f"JSON output exceeds the {max_bytes}-byte limit"
                )
        emit(indent_text * repeats)

    def enter(container: Any) -> Optional[int]:
        if not check_circular:
            return None
        marker = id(container)
        if marker in active:
            raise ValueError("Circular reference detected")
        active.add(marker)
        return marker

    def leave(marker: Optional[int]) -> None:
        if marker is not None:
            active.remove(marker)

    def encode_key(key: Any) -> Optional[str]:
        if isinstance(key, str):
            text = key
        elif key is None:
            text = "null"
        elif key is True:
            text = "true"
        elif key is False:
            text = "false"
        elif isinstance(key, int):
            text = _bounded_int_to_decimal(key)
        elif isinstance(key, float):
            text = json.dumps(key, allow_nan=allow_nan)
        elif skipkeys:
            return None
        else:
            raise TypeError(
                "keys must be str, int, float, bool or None, "
                f"not {type(key).__name__}"
            )
        return text

    def encode(item: Any, level: int) -> None:
        if item is None:
            emit("null")
            return
        if item is True:
            emit("true")
            return
        if item is False:
            emit("false")
            return
        if isinstance(item, str):
            emit_quoted(item)
            return
        if isinstance(item, int):
            emit(_bounded_int_to_decimal(item))
            return
        if isinstance(item, float):
            emit(json.dumps(item, allow_nan=allow_nan))
            return
        if isinstance(item, (list, tuple)):
            marker = enter(item)
            try:
                emit("[")
                for index, child in enumerate(item):
                    if index:
                        emit(item_separator)
                    if indent_text is not None:
                        emit_indent(level + 1)
                    encode(child, level + 1)
                if item and indent_text is not None:
                    emit_indent(level)
                emit("]")
            finally:
                leave(marker)
            return
        if isinstance(item, dict):
            marker = enter(item)
            try:
                if (
                    max_bytes is not None
                    and sort_keys
                    and item
                    and isinstance(item_separator, str)
                    and isinstance(key_separator, str)
                    and all(isinstance(key, str) for key in item)
                ):
                    # Sorting materializes the complete key set. Prove from a
                    # conservative lower bound that the object can fit before
                    # making that allocation. Every string-key pair needs two
                    # quotes, a key separator, and at least one value byte.
                    pair_count = len(item)
                    item_separator_bytes = len(item_separator.encode("utf-8"))
                    key_separator_bytes = len(key_separator.encode("utf-8"))
                    minimum_bytes = (
                        2
                        + pair_count * (3 + key_separator_bytes)
                        + (pair_count - 1) * item_separator_bytes
                    )
                    if emitted_bytes + minimum_bytes > max_bytes:
                        raise GuardrailError(
                            f"JSON output exceeds the {max_bytes}-byte limit"
                        )
                pairs = (
                    sorted(item.items(), key=lambda pair: pair[0])
                    if sort_keys
                    else item.items()
                )
                emit("{")
                emitted_pair = False
                for key, child in pairs:
                    key_text = encode_key(key)
                    if key_text is None:
                        continue
                    if emitted_pair:
                        emit(item_separator)
                    if indent_text is not None:
                        emit_indent(level + 1)
                    emit_quoted(key_text)
                    emit(key_separator)
                    encode(child, level + 1)
                    emitted_pair = True
                if emitted_pair and indent_text is not None:
                    emit_indent(level)
                emit("}")
            finally:
                leave(marker)
            return
        if default is None:
            raise TypeError(
                f"Object of type {type(item).__name__} is not JSON serializable"
            )
        marker = enter(item)
        try:
            encode(default(item), level)
        finally:
            leave(marker)

    encode(value, 0)
    return output.getvalue()


class _BoundedJsonPath:
    """One shared link in a lazily rendered JSON diagnostic path."""

    __slots__ = ("parent", "segment", "is_index")

    def __init__(
        self,
        parent: Optional["_BoundedJsonPath"],
        segment: object,
        *,
        is_index: bool = False,
    ) -> None:
        self.parent = parent
        self.segment = segment
        self.is_index = is_index


def _json_path_child(
    parent: _BoundedJsonPath,
    segment: object,
    *,
    is_index: bool = False,
) -> _BoundedJsonPath:
    """Return a child path without copying any ancestor text."""
    return _BoundedJsonPath(parent, segment, is_index=is_index)


def _render_bounded_json_path(path: _BoundedJsonPath) -> str:
    """Render an ASCII diagnostic path under one hard byte ceiling."""
    nodes = []
    current: Optional[_BoundedJsonPath] = path
    while current is not None:
        nodes.append(current)
        current = current.parent
    nodes.reverse()

    path_limit = max(0, MAX_JSON_DIAGNOSTIC_PATH_BYTES)
    suffix = _JSON_PATH_TRUNCATION[:path_limit]
    content_limit = path_limit - len(suffix)
    rendered: List[str] = []
    used = 0
    truncated = False

    def append_ascii(text: str) -> bool:
        nonlocal used, truncated
        for character in text:
            codepoint = ord(character)
            if 0x20 <= codepoint <= 0x7E and character != "\\":
                encoded = character
            elif character == "\\":
                encoded = "\\\\"
            elif codepoint <= 0xFF:
                encoded = f"\\x{codepoint:02x}"
            elif codepoint <= 0xFFFF:
                encoded = f"\\u{codepoint:04x}"
            else:
                encoded = f"\\U{codepoint:08x}"
            if used + len(encoded) > content_limit:
                truncated = True
                return False
            rendered.append(encoded)
            used += len(encoded)
        return True

    for index, node in enumerate(nodes):
        if index == 0:
            piece = str(node.segment)
        elif node.is_index:
            piece = f"[{node.segment}]"
        else:
            piece = "." + str(node.segment)
        if not append_ascii(piece):
            break
    if truncated:
        rendered.append(suffix)
    return "".join(rendered)


def _iter_bounded_json_values(
    value: Any,
    *,
    path: str = "$",
) -> Iterator[Tuple[Any, _BoundedJsonPath]]:
    """Yield a JSON-like tree in depth-first order with bounded live state.

    Container iterators are resumed one child at a time.  A wide array or
    object therefore cannot allocate a second work list before the node limit
    is checked.  Object-key text is retained by reference in linked path nodes
    and rendered only for an actual diagnostic.
    """
    root_path = _BoundedJsonPath(None, path)
    stack: List[tuple] = [("visit", value, root_path, 0)]
    active: Set[int] = set()
    nodes = 0

    while stack:
        frame = stack.pop()
        if frame[0] == "iterate":
            _, iterator, parent_path, depth, marker, is_mapping = frame
            try:
                key, child = next(iterator)
            except StopIteration:
                active.remove(marker)
                continue
            stack.append(frame)
            if is_mapping:
                if type(key) is not str:
                    raise ValueError(
                        f"{_render_bounded_json_path(parent_path)} contains "
                        "non-string mapping key"
                    )
                try:
                    key.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise ValueError(
                        f"{_render_bounded_json_path(parent_path)} contains an "
                        "object key that is not valid Unicode/UTF-8"
                    ) from exc
                child_path = _json_path_child(parent_path, key)
            else:
                child_path = _json_path_child(
                    parent_path,
                    key,
                    is_index=True,
                )
            stack.append(("visit", child, child_path, depth + 1))
            continue

        _, item, item_path, depth = frame
        nodes += 1
        rendered_path: Optional[str] = None
        if depth > MAX_JSON_TREE_DEPTH:
            rendered_path = _render_bounded_json_path(item_path)
            raise GuardrailError(
                f"{rendered_path} is nested too deeply (maximum "
                f"{MAX_JSON_TREE_DEPTH} levels)"
            )
        if nodes > MAX_JSON_TREE_NODES:
            rendered_path = _render_bounded_json_path(item_path)
            raise GuardrailError(
                f"{rendered_path} exceeds the "
                f"{MAX_JSON_TREE_NODES}-value JSON tree limit"
            )

        if type(item) in {list, dict}:
            marker = id(item)
            if marker in active:
                raise ValueError(
                    f"{_render_bounded_json_path(item_path)} contains a "
                    "reference cycle"
                )
            active.add(marker)
            if type(item) is dict:
                iterator = iter(item.items())
                is_mapping = True
            else:
                iterator = iter(enumerate(item))
                is_mapping = False
            stack.append(
                (
                    "iterate",
                    iterator,
                    item_path,
                    depth,
                    marker,
                    is_mapping,
                )
            )
        yield item, item_path


def _bounded_json_value_issues(
    value: Any,
    *,
    path: str = "value",
) -> List[str]:
    """Return bounded reasons that *value* is not a safe JSON value tree."""
    issues: List[str] = []
    walker = _iter_bounded_json_values(value, path=path)

    def append_issue(message: str) -> bool:
        if len(issues) >= MAX_JSON_TREE_ISSUES - 1:
            issues.append(
                "JSON value validation stopped after reaching the "
                f"{MAX_JSON_TREE_ISSUES}-issue limit"
            )
            return False
        issues.append(message)
        return True

    try:
        for item, item_path in walker:
            if item is None or type(item) in {str, bool, int}:
                if type(item) is str:
                    try:
                        item.encode("utf-8")
                    except UnicodeEncodeError:
                        if not append_issue(
                            f"{_render_bounded_json_path(item_path)} contains a "
                            "string that is not valid Unicode/UTF-8"
                        ):
                            break
                elif type(item) is int and not _json_integer_is_bounded(item):
                    if not append_issue(
                        f"{_render_bounded_json_path(item_path)} contains an "
                        "oversized integer"
                    ):
                        break
                continue
            if type(item) is float:
                if not math.isfinite(item) and not append_issue(
                    f"{_render_bounded_json_path(item_path)} contains a "
                    "non-finite number"
                ):
                    break
                continue
            if type(item) in {list, dict}:
                continue
            if not append_issue(
                f"{_render_bounded_json_path(item_path)} contains non-JSON "
                f"scalar type {type(item).__name__}"
            ):
                break
    except (GuardrailError, RuntimeError, ValueError) as exc:
        append_issue(_bounded_exception_text(exc))
    finally:
        walker.close()
    return issues


def _toml_preparse_issues(text: str) -> Tuple[bool, bool]:
    """Detect oversized numeric or structural TOML before parser allocation.

    The scanner understands basic, literal, and multiline strings. It runs
    before the real TOML parser because tomllib/tomli provide ``parse_float``
    but no integer hook, leaving decimal acceptance dependent on Python's
    mutable conversion limit unless boundver applies this lexical ceiling.
    Bare keys are deliberately excluded: TOML permits digits in identifiers,
    and those digits are never converted to Python integers by the parser.
    """
    index = 0
    length = len(text)
    state = "normal"
    root_in_value = False
    table_header_depth = 0
    at_statement_start = True
    # Compact frame codes keep this pre-parser bounded even for maliciously
    # nested input. Arrays are value context; inline tables alternate between
    # a bare/quoted key and its value.
    array_frame = 0
    inline_key_frame = 1
    inline_value_frame = 2
    containers = bytearray()
    oversized_numeric = False
    structural_tokens = 0
    key_depth = 0

    def spend_structure(amount: int = 1) -> bool:
        nonlocal structural_tokens
        structural_tokens += amount
        return structural_tokens > 2 * MAX_JSON_TREE_NODES

    def in_key_context() -> bool:
        if table_header_depth:
            return True
        if containers:
            return containers[-1] == inline_key_frame
        return not root_in_value

    def reset_line() -> None:
        nonlocal root_in_value, table_header_depth, at_statement_start, key_depth
        if not containers:
            root_in_value = False
            table_header_depth = 0
            at_statement_start = True
            key_depth = 0

    while index < length:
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
                while end < length and text[end] == '"':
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
                while end < length and text[end] == "'":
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
        if text.startswith('"""', index):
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
            if spend_structure():
                return oversized_numeric, True
            if table_header_depth:
                table_header_depth += 1
            elif not containers and not root_in_value and at_statement_start:
                table_header_depth = 1
            else:
                containers.append(array_frame)
                if len(containers) > MAX_JSON_TREE_DEPTH + 2:
                    return oversized_numeric, True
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
            if spend_structure():
                return oversized_numeric, True
            containers.append(inline_key_frame)
            if len(containers) > MAX_JSON_TREE_DEPTH + 2:
                return oversized_numeric, True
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
            if spend_structure():
                return oversized_numeric, True
            if containers and containers[-1] == inline_key_frame:
                containers[-1] = inline_value_frame
            elif not containers and not table_header_depth:
                root_in_value = True
            key_depth = 0
            at_statement_start = False
            index += 1
            continue
        if char == ",":
            if spend_structure():
                return oversized_numeric, True
            if containers and containers[-1] == inline_value_frame:
                containers[-1] = inline_key_frame
                key_depth = 0
            at_statement_start = False
            index += 1
            continue
        if char == "." and in_key_context():
            key_depth += 1
            if key_depth > MAX_JSON_TREE_DEPTH or spend_structure():
                return oversized_numeric, True
            at_statement_start = False
            index += 1
            continue
        if (
            not in_key_context()
            and char == "0"
            and index + 1 < length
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
            while index < length and (
                text[index] in valid_digits or text[index] == "_"
            ):
                if text[index] != "_":
                    digits += 1
                    if digits > MAX_TOML_INTEGER_DIGITS:
                        oversized_numeric = True
                index += 1
            continue
        if not in_key_context() and "0" <= char <= "9":
            digits = 0
            while index < length and (
                "0" <= text[index] <= "9" or text[index] == "_"
            ):
                if text[index] != "_":
                    digits += 1
                    if digits > MAX_TOML_INTEGER_DIGITS:
                        oversized_numeric = True
                index += 1
            continue
        at_statement_start = False
        index += 1
    return oversized_numeric, False


def _toml_has_oversized_numeric_token(text: str) -> bool:
    """Return whether TOML contains an unsafe numeric value token."""
    return _toml_preparse_issues(text)[0]


# ---------------------------------------------------------------------------
# Source mode enum
# ---------------------------------------------------------------------------

class SourceMode(str, Enum):
    """Which version of the file tree to fingerprint.

    Inherits from ``str`` so instances compare equal to their value string
    and can be passed directly to functions expecting ``str``.
    """

    HEAD = SOURCE_MODES[0]
    INDEX = SOURCE_MODES[1]
    WORKING_TREE = SOURCE_MODES[2]

    def __str__(self) -> str:  # pragma: no cover
        return self.value


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------

class BoundverError(Exception):
    """Base for all boundver-specific errors."""


class ConfigError(BoundverError, ValueError):
    """Configuration file is invalid or missing."""


class LockfileError(BoundverError, ValueError):
    """Lockfile is malformed, missing, or cannot be migrated."""


class ProviderError(BoundverError, ValueError):
    """A boundary provider failed to load or execute."""


class GuardrailError(BoundverError, ValueError):
    """A safety guardrail was triggered (file count, size, etc.)."""


class GitDeadlineError(GuardrailError):
    """Git could not complete within the available wall-clock budget."""


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _is_windows_reparse_point(identity: os.stat_result) -> bool:
    """Return whether a stat sample redirects path traversal on Windows."""
    attributes = getattr(identity, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_flag)


def _bounded_sorted_paths(
    paths: Iterable[Path],
    *,
    max_paths: int,
    exceeded_message: str,
) -> List[Path]:
    """Materialize and sort paths without allowing an unbounded allocation.

    Callers should filter the iterable to the entries governed by their
    contract before passing it here.  One sentinel entry is inspected but not
    retained when the limit is exceeded, so both successful and failing paths
    use bounded memory.
    """
    if max_paths < 0:
        raise ValueError("Path limit must be non-negative")
    collected: List[Path] = []
    iterator = iter(paths)
    try:
        for path in iterator:
            if len(collected) >= max_paths:
                raise GuardrailError(exceeded_message)
            collected.append(path)
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()
    return sorted(collected)


def _iter_bounded_filesystem_paths(
    root: Path,
    *,
    recursive: bool,
    max_entries: int,
    exceeded_message: str,
    should_descend: Optional[Callable[[Path], bool]] = None,
) -> Iterator[Path]:
    """Yield directory entries lazily under one aggregate traversal limit.

    ``Path.iterdir``/``Path.rglob`` have used eager directory listings on some
    supported Python versions.  ``os.scandir`` gives us a stable lazy
    primitive. Directory symlinks are yielded but never followed, matching the
    filesystem fallback's historical behavior and avoiding traversal cycles.
    """
    if max_entries < 0:
        raise ValueError("Filesystem traversal limit must be non-negative")
    pending = [root]
    seen = 0
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if seen >= max_entries:
                    raise GuardrailError(exceeded_message)
                seen += 1
                path = Path(entry.path)
                yield path
                if not recursive or not entry.is_dir(follow_symlinks=False):
                    continue
                if _is_windows_reparse_point(entry.stat(follow_symlinks=False)):
                    continue
                if should_descend is None or should_descend(path):
                    pending.append(path)


def _read_bounded_path_bytes(
    full_path: Path,
    path_label: str,
    *,
    max_bytes: int,
    trusted_root: Optional[Path] = None,
    operation: str = "hashing",
) -> bytes:
    """Read one stable regular file under a hard byte ceiling."""
    try:
        return read_bounded_file(
            full_path,
            max_bytes,
            path_label=path_label,
            operation=operation,
            trusted_root=trusted_root,
        )
    except FileSizeLimitError as exc:
        observed = f">{max_bytes}" if exc.grew_during_read else str(exc.size)
        raise GuardrailError(
            "Hash guardrail exceeded: file too large "
            f"({observed} bytes) at {path_label}"
        ) from exc


def _is_glob(pattern: str) -> bool:
    """Return True if the pattern contains glob metacharacters."""
    return any(c in pattern for c in ("*", "?", "["))


def _validate_glob_pattern_complexity(
    pattern: str,
    *,
    _allow_surrogate_pattern: bool = False,
) -> None:
    """Reject wildcard segments that exceed the public matching contract.

    Whole declared paths have their own byte and segment limits.  These
    per-segment limits keep a single wildcard expression bounded as well,
    including when a caller reaches the matcher without config validation.
    """
    for segment in pattern.split("/"):
        if not _is_glob(segment):
            continue
        try:
            segment_bytes = len(
                segment.encode(
                    "utf-8",
                    errors=(
                        "surrogateescape" if _allow_surrogate_pattern else "strict"
                    ),
                )
            )
        except UnicodeEncodeError as exc:
            raise ValueError("glob segments must contain valid Unicode") from exc
        if segment_bytes > MAX_GLOB_PATTERN_SEGMENT_BYTES:
            raise ValueError(
                "glob segments must not exceed "
                f"{MAX_GLOB_PATTERN_SEGMENT_BYTES} UTF-8 bytes"
            )
        metacharacters = sum(character in "*?[" for character in segment)
        if metacharacters > MAX_GLOB_METACHARACTERS_PER_SEGMENT:
            raise ValueError(
                "glob segments must not contain more than "
                f"{MAX_GLOB_METACHARACTERS_PER_SEGMENT} wildcard metacharacters"
            )


def _normalize_declared_path(path: str) -> str:
    """Return a canonical component/repository-relative declared path.

    The same validation is used before hashing and by config diagnostics so a
    path cannot mean one thing in one source mode and another elsewhere.
    A trailing slash is accepted for directory literals; all other redundant
    or unsafe segments are rejected.
    """
    if not isinstance(path, str):
        raise ValueError("must be a string")
    if not path or not path.strip():
        raise ValueError("must not be empty or whitespace")
    if path != path.strip():
        raise ValueError("must not have leading or trailing whitespace")
    try:
        encoded_path = path.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("must contain valid Unicode") from exc
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in path):
        raise ValueError("must not contain control characters")
    if len(encoded_path) > MAX_DECLARED_PATH_BYTES:
        raise ValueError(
            f"must not exceed {MAX_DECLARED_PATH_BYTES} UTF-8 bytes"
        )
    if "\\" in path:
        raise ValueError("must use '/' separators")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise ValueError("must be relative")
    normalized = path[:-1] if path.endswith("/") else path
    parts = normalized.split("/")
    if len(parts) > MAX_GLOB_SEGMENTS:
        raise ValueError(f"must not exceed {MAX_GLOB_SEGMENTS} path segments")
    if any(part == "" for part in parts):
        raise ValueError("must not contain empty path segments")
    if "." in parts:
        raise ValueError("must not contain '.' path segments")
    if ".." in parts:
        raise ValueError(
            "must not contain '..' path segments; the path escapes its declared root"
        )
    _validate_glob_pattern_complexity(normalized)
    return normalized


_RESERVED_WINDOWS_OUTPUT_STEMS = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
        *(f"COM{index}" for index in "¹²³"),
        *(f"LPT{index}" for index in "¹²³"),
    }
)

_WINDOWS_INVALID_OUTPUT_CHARACTERS = frozenset('<>:"\\|?*')


def _has_windows_invalid_output_character(value: str) -> bool:
    """Return whether *value* contains a Windows-forbidden filename character."""
    return any(
        ord(character) < 32
        or character in _WINDOWS_INVALID_OUTPUT_CHARACTERS
        for character in value
    )


def _has_unportable_output_segment(parts: Iterable[str]) -> bool:
    """Return whether any path segment cannot name a portable output file."""
    for part in parts:
        try:
            part.encode("utf-8")
        except UnicodeEncodeError:
            return True
        stem = part.split(".", 1)[0].upper()
        if (
            part in {"", ".", ".."}
            or _has_windows_invalid_output_character(part)
            or part.endswith((".", " "))
            or stem in _RESERVED_WINDOWS_OUTPUT_STEMS
        ):
            return True
    return False


_GLOB_LITERAL = 0
_GLOB_ANY = 1
_GLOB_STAR = 2
_GLOB_CLASS = 3


def _normalize_glob_class_chunks(
    content: str,
    spend_step: Callable[[], None],
) -> Tuple[str, ...]:
    """Normalize one character class using stable ``fnmatch`` semantics.

    CPython 3.10+ removes reversed ranges before compiling a shell class.  That
    normalization has observable edge cases: for example, ``[a--c]`` becomes
    ``[c]`` and ``[a--!]`` becomes a single-character wildcard.  Reproduce the
    normalization directly so supported runtimes agree without invoking the
    regex engine.  Hyphens retained inside a chunk are literals; hyphens
    between chunks are ranges.
    """
    chunks: List[str] = []
    chunk_start = 0
    search_index = 2 if content.startswith("!") else 1
    content_length = len(content)

    # A leading hyphen (or one immediately after ``!``) is literal.  After a
    # range separator, skip its two endpoints before looking for another range
    # separator.  This is the bounded equivalent of fnmatch's class splitting.
    while search_index < content_length:
        spend_step()
        if content[search_index] != "-":
            search_index += 1
            continue
        chunks.append(content[chunk_start:search_index])
        chunk_start = search_index + 1
        search_index += 3

    if not chunks:
        return (content,)

    tail = content[chunk_start:]
    if tail:
        chunks.append(tail)
    else:
        # A final hyphen is literal rather than a range separator.
        chunks[-1] += "-"

    # Remove reversed ranges from right to left exactly as fnmatch does.  An
    # invalid range can collapse the complete class to an empty or negated
    # empty class, represented here without a regex.
    for chunk_index in range(len(chunks) - 1, 0, -1):
        spend_step()
        previous = chunks[chunk_index - 1]
        current = chunks[chunk_index]
        if previous[-1] > current[0]:
            chunks[chunk_index - 1] = previous[:-1] + current[1:]
            del chunks[chunk_index]

    return tuple(chunks)


def _compile_glob_class(
    content: str,
    spend_step: Callable[[], None],
) -> Tuple[bool, Tuple[Tuple[int, int], ...]]:
    """Compile a normalized shell class to bounded code-point intervals."""
    chunks = _normalize_glob_class_chunks(content, spend_step)
    # Keep normalized range separators distinct from literal hyphens retained
    # inside chunks.  Removing a leading negation marker can move a separator
    # to the start of the class (for example ``[a-!!-a]`` normalizes to
    # ``[^-a]``); a leading or trailing separator is a literal hyphen rather
    # than a range operator.
    units: List[Tuple[bool, str]] = []
    for chunk_index, chunk in enumerate(chunks):
        for character in chunk:
            spend_step()
            units.append((False, character))
        if chunk_index < len(chunks) - 1:
            spend_step()
            units.append((True, "-"))

    negated = bool(units and not units[0][0] and units[0][1] == "!")
    unit_start = 1 if negated else 0
    range_separators: Set[int] = set()
    for unit_index in range(unit_start, len(units)):
        spend_step()
        is_separator, _character = units[unit_index]
        if (
            is_separator
            and unit_index > unit_start
            and unit_index + 1 < len(units)
            and not units[unit_index - 1][0]
            and not units[unit_index + 1][0]
        ):
            range_separators.add(unit_index)

    intervals: List[Tuple[int, int]] = []
    for unit_index in range(unit_start, len(units)):
        spend_step()
        is_separator, character = units[unit_index]
        if is_separator:
            if unit_index in range_separators:
                intervals.append(
                    (
                        ord(units[unit_index - 1][1]),
                        ord(units[unit_index + 1][1]),
                    )
                )
            else:
                intervals.append((ord("-"), ord("-")))
            continue
        if (
            unit_index - 1 in range_separators
            or unit_index + 1 in range_separators
        ):
            continue
        value = ord(character)
        intervals.append((value, value))

    return negated, tuple(intervals)


def _compile_text_glob(
    pattern: str,
    spend_step: Callable[[], None],
) -> Tuple[tuple, ...]:
    """Compile one shell-style text glob without constructing a regex."""
    tokens: List[tuple] = []
    index = 0
    pattern_length = len(pattern)
    while index < pattern_length:
        spend_step()
        character = pattern[index]
        if character == "*":
            if not tokens or tokens[-1][0] != _GLOB_STAR:
                tokens.append((_GLOB_STAR, None))
            index += 1
            continue
        if character == "?":
            tokens.append((_GLOB_ANY, None))
            index += 1
            continue
        if character != "[":
            tokens.append((_GLOB_LITERAL, character))
            index += 1
            continue

        # Match fnmatch's documented class grammar: ! negates a class, ] is
        # literal in the first class position, and an unclosed [ is literal.
        closing = index + 1
        if closing < pattern_length and pattern[closing] == "!":
            closing += 1
        if closing < pattern_length and pattern[closing] == "]":
            closing += 1
        while closing < pattern_length and pattern[closing] != "]":
            spend_step()
            closing += 1
        if closing >= pattern_length:
            tokens.append((_GLOB_LITERAL, "["))
            index += 1
            continue

        content = pattern[index + 1 : closing]
        tokens.append((_GLOB_CLASS, _compile_glob_class(content, spend_step)))
        index = closing + 1
    return tuple(tokens)


def _glob_token_matches(
    token: tuple,
    character: str,
    spend_step: Callable[[], None],
) -> bool:
    kind, value = token
    if kind == _GLOB_LITERAL:
        return character == value
    if kind == _GLOB_ANY:
        return True
    if kind != _GLOB_CLASS:  # pragma: no cover - internal compiler invariant
        return False
    negated, intervals = value
    codepoint = ord(character)
    matched = False
    for lower, upper in intervals:
        spend_step()
        if lower <= codepoint <= upper:
            matched = True
            break
    return not matched if negated else matched


def _bounded_text_equal(
    candidate: str,
    pattern: str,
    spend_step: Callable[[], None],
) -> bool:
    if len(candidate) != len(pattern):
        spend_step()
        return False
    for candidate_character, pattern_character in zip(candidate, pattern):
        spend_step()
        if candidate_character != pattern_character:
            return False
    return True


def _match_compiled_text_glob(
    candidate: str,
    tokens: Tuple[tuple, ...],
    spend_step: Callable[[], None],
) -> bool:
    """Run a bounded NFA over one already-compiled text glob."""
    token_count = len(tokens)

    def epsilon_closure(states: Set[int]) -> Set[int]:
        closed = set(states)
        pending = list(states)
        while pending:
            token_index = pending.pop()
            spend_step()
            if (
                token_index < token_count
                and tokens[token_index][0] == _GLOB_STAR
                and token_index + 1 not in closed
            ):
                closed.add(token_index + 1)
                pending.append(token_index + 1)
        return closed

    states = epsilon_closure({0})
    for character in candidate:
        next_states: Set[int] = set()
        for token_index in states:
            spend_step()
            if token_index >= token_count:
                continue
            token = tokens[token_index]
            if token[0] == _GLOB_STAR:
                next_states.add(token_index)
            elif _glob_token_matches(token, character, spend_step):
                next_states.add(token_index + 1)
        states = epsilon_closure(next_states)
        if not states:
            return False
    states = epsilon_closure(states)
    return token_count in states


def _match_text_glob(
    candidate: str,
    pattern: str,
    *,
    _step_consumer: Optional[Callable[[int], None]] = None,
    _allow_surrogate_pattern: bool = False,
) -> bool:
    """Match a bounded shell-style glob against text, including ``/``."""
    if not isinstance(candidate, str) or not isinstance(pattern, str):
        return False
    try:
        candidate_bytes = len(candidate.encode("utf-8", errors="surrogateescape"))
        pattern_bytes = len(
            pattern.encode(
                "utf-8",
                errors=("surrogateescape" if _allow_surrogate_pattern else "strict"),
            )
        )
    except UnicodeEncodeError as exc:
        raise GuardrailError(
            "Glob match failed closed: candidate or pattern contains invalid Unicode"
        ) from exc
    if candidate_bytes > MAX_GLOB_PATH_BYTES:
        raise GuardrailError(
            "Glob match guardrail exceeded: candidate path exceeds "
            f"{MAX_GLOB_PATH_BYTES} UTF-8 bytes"
        )
    if pattern_bytes > MAX_DECLARED_PATH_BYTES:
        raise GuardrailError(
            "Glob match guardrail exceeded: pattern exceeds "
            f"{MAX_DECLARED_PATH_BYTES} UTF-8 bytes"
        )
    try:
        _validate_glob_pattern_complexity(
            pattern,
            _allow_surrogate_pattern=_allow_surrogate_pattern,
        )
    except ValueError as exc:
        raise GuardrailError(
            "Glob match guardrail exceeded: " f"{_bounded_exception_text(exc)}"
        ) from exc

    steps = 0

    def spend_step() -> None:
        nonlocal steps
        steps += 1
        if steps > MAX_GLOB_MATCH_STEPS:
            raise GuardrailError(
                "Glob match guardrail exceeded: more than "
                f"{MAX_GLOB_MATCH_STEPS} matcher steps"
            )
        if _step_consumer is not None:
            _step_consumer(1)

    if not _is_glob(pattern):
        return _bounded_text_equal(candidate, pattern, spend_step)
    tokens = _compile_text_glob(pattern, spend_step)
    return _match_compiled_text_glob(candidate, tokens, spend_step)


class _CompiledPathGlob:
    """One immutable segment-aware path-glob program."""

    __slots__ = ("parts", "pattern")

    def __init__(self, pattern: str, parts: Tuple[tuple, ...]) -> None:
        self.pattern = pattern
        self.parts = parts


def _glob_step_spender(
    step_consumer: Optional[Callable[[int], None]],
) -> Callable[[], None]:
    """Create one per-compile or per-match primitive work counter."""
    steps = 0

    def spend_step() -> None:
        nonlocal steps
        steps += 1
        if steps > MAX_GLOB_MATCH_STEPS:
            raise GuardrailError(
                "Glob match guardrail exceeded: more than "
                f"{MAX_GLOB_MATCH_STEPS} matcher steps"
            )
        if step_consumer is not None:
            step_consumer(1)

    return spend_step


def _validated_path_glob_candidate(path: object) -> Optional[Tuple[str, ...]]:
    if not isinstance(path, str) or not path or path.startswith("/"):
        return None
    try:
        path_bytes = len(path.encode("utf-8", errors="surrogateescape"))
    except UnicodeEncodeError as exc:
        raise GuardrailError(
            "Glob match failed closed: candidate path contains invalid Unicode"
        ) from exc
    if path_bytes > MAX_GLOB_PATH_BYTES:
        raise GuardrailError(
            "Glob match guardrail exceeded: candidate path exceeds "
            f"{MAX_GLOB_PATH_BYTES} UTF-8 bytes"
        )
    path_parts = tuple(path.split("/")) if path else tuple()
    if any(part == "" for part in path_parts):
        return None
    if len(path_parts) > MAX_GLOB_SEGMENTS:
        raise GuardrailError(
            "Glob match guardrail exceeded: candidate path exceeds "
            f"{MAX_GLOB_SEGMENTS} segments"
        )
    return path_parts


def _compile_path_glob_with_spender(
    pattern: object,
    spend_step: Callable[[], None],
    *,
    allow_surrogate_pattern: bool = False,
) -> Optional[_CompiledPathGlob]:
    if not isinstance(pattern, str) or not pattern or pattern.startswith("/"):
        return None
    try:
        pattern_bytes = len(
            pattern.encode(
                "utf-8",
                errors=("surrogateescape" if allow_surrogate_pattern else "strict"),
            )
        )
    except UnicodeEncodeError as exc:
        raise GuardrailError(
            "Glob match failed closed: path glob contains invalid Unicode"
        ) from exc
    if pattern_bytes > MAX_DECLARED_PATH_BYTES:
        raise GuardrailError(
            "Glob match guardrail exceeded: pattern exceeds "
            f"{MAX_DECLARED_PATH_BYTES} UTF-8 bytes"
        )
    pattern_parts = tuple(pattern.split("/")) if pattern else tuple()
    if any(part in {"", ".", ".."} for part in pattern_parts):
        return None
    if len(pattern_parts) > MAX_GLOB_SEGMENTS:
        raise GuardrailError(
            "Glob match guardrail exceeded: pattern exceeds "
            f"{MAX_GLOB_SEGMENTS} segments"
        )
    try:
        _validate_glob_pattern_complexity(
            pattern,
            _allow_surrogate_pattern=allow_surrogate_pattern,
        )
    except ValueError as exc:
        raise GuardrailError(
            "Glob match guardrail exceeded: " f"{_bounded_exception_text(exc)}"
        ) from exc

    # Consecutive recursive wildcards are equivalent to one and needlessly
    # multiply the state space. Charge every source segment so compiling long
    # mostly-literal patterns remains visible to an operation-wide budget.
    collapsed: List[str] = []
    for token in pattern_parts:
        spend_step()
        if token != "**" or not collapsed or collapsed[-1] != "**":
            collapsed.append(token)

    compiled_parts = []
    for token in collapsed:
        spend_step()
        if token == "**":
            compiled_parts.append(("recursive", None))
        elif _is_glob(token):
            compiled_parts.append(("glob", _compile_text_glob(token, spend_step)))
        else:
            compiled_parts.append(("literal", token))
    return _CompiledPathGlob(pattern, tuple(compiled_parts))


def _compile_path_glob(
    pattern: object,
    *,
    _step_consumer: Optional[Callable[[int], None]] = None,
    _allow_surrogate_pattern: bool = False,
) -> Optional[_CompiledPathGlob]:
    """Compile one bounded path glob for reuse across candidate paths."""
    return _compile_path_glob_with_spender(
        pattern,
        _glob_step_spender(_step_consumer),
        allow_surrogate_pattern=_allow_surrogate_pattern,
    )


def _match_compiled_path_glob_with_spender(
    path_parts: Tuple[str, ...],
    compiled: _CompiledPathGlob,
    spend_step: Callable[[], None],
    *,
    allow_descendants: bool,
    allow_ancestors: bool = False,
) -> bool:
    compiled_parts = compiled.parts
    pattern_count = len(compiled_parts)

    def epsilon_closure(states: Set[int]) -> Set[int]:
        closed = set(states)
        pending = list(states)
        while pending:
            index = pending.pop()
            spend_step()
            if (
                index < pattern_count
                and compiled_parts[index][0] == "recursive"
                and index + 1 not in closed
            ):
                closed.add(index + 1)
                pending.append(index + 1)
        return closed

    states = epsilon_closure({0})
    for segment in path_parts:
        next_states: Set[int] = set()
        for index in states:
            spend_step()
            if index >= pattern_count:
                continue
            kind, value = compiled_parts[index]
            if kind == "recursive":
                next_states.add(index)
            elif kind == "literal" and _bounded_text_equal(
                segment, value, spend_step
            ):
                next_states.add(index + 1)
            elif kind == "glob" and _match_compiled_text_glob(
                segment, value, spend_step
            ):
                next_states.add(index + 1)
        states = epsilon_closure(next_states)
        if allow_descendants and pattern_count in states:
            return True
        if not states:
            return False
    states = epsilon_closure(states)
    # A surviving state means a proposed directory may contain a match.
    return bool(states) if allow_ancestors else pattern_count in states


def _match_compiled_path_glob(
    path: object,
    compiled: object,
    *,
    _step_consumer: Optional[Callable[[int], None]] = None,
    _allow_descendants: bool = False,
    _allow_ancestors: bool = False,
) -> bool:
    """Match one candidate against an already-compiled path glob."""
    if not isinstance(compiled, _CompiledPathGlob):
        return False
    path_parts = _validated_path_glob_candidate(path)
    if path_parts is None:
        return False
    return _match_compiled_path_glob_with_spender(
        path_parts,
        compiled,
        _glob_step_spender(_step_consumer),
        allow_descendants=_allow_descendants,
        allow_ancestors=_allow_ancestors,
    )


class _PathGlobOperation:
    """Compile-once matcher with one aggregate work budget per operation."""

    def __init__(
        self,
        context: str,
        *,
        max_steps: Optional[int] = None,
    ) -> None:
        self.context = context
        self.max_steps = (
            MAX_GLOB_OPERATION_STEPS if max_steps is None else max_steps
        )
        if self.max_steps < 0:
            raise ValueError("glob operation work limit must be non-negative")
        self.steps = 0
        self._compiled: dict[str, _CompiledPathGlob] = {}

    @property
    def compiled_patterns(self) -> int:
        return len(self._compiled)

    def _spend(self, amount: int) -> None:
        if amount < 0 or amount > self.max_steps - self.steps:
            raise GuardrailError(
                f"{self.context} guardrail exceeded: more than "
                f"{self.max_steps} aggregate glob compile/match steps; "
                "reduce wildcard declarations or split the component"
            )
        self.steps += amount

    def spend(self, amount: int = 1) -> None:
        """Charge non-glob selector work to this operation's shared budget."""
        self._spend(amount)

    def prepare(self, pattern: str) -> _CompiledPathGlob:
        compiled = self._compiled.get(pattern)
        if compiled is not None:
            return compiled
        self._spend(1)
        compiled = _compile_path_glob(
            pattern,
            _step_consumer=self._spend,
        )
        if compiled is None:
            raise GuardrailError(
                f"{self.context} failed closed: invalid path glob "
                f"{_bounded_diagnostic_repr(pattern)}"
            )
        self._compiled[pattern] = compiled
        return compiled

    def matches(
        self,
        path: str,
        pattern: str,
        *,
        allow_descendants: bool = False,
        allow_ancestors: bool = False,
    ) -> bool:
        compiled = self.prepare(pattern)
        return _match_compiled_path_glob(
            path,
            compiled,
            _step_consumer=self._spend,
            _allow_descendants=allow_descendants,
            _allow_ancestors=allow_ancestors,
        )


def _select_literal_path_prefix(
    sorted_paths: Sequence[str],
    selector: str,
    operation: _PathGlobOperation,
) -> List[str]:
    """Select one literal or directory prefix with bounded indexed work."""
    exact_index = bisect_left(sorted_paths, selector)
    matches: List[str] = []
    if exact_index < len(sorted_paths) and sorted_paths[exact_index] == selector:
        matches.append(sorted_paths[exact_index])

    descendant_start = bisect_left(sorted_paths, selector + "/")
    # '/' sorts immediately before '0', so selector + '0' is an exclusive
    # upper bound for every path beginning with selector + '/'.
    descendant_end = bisect_left(
        sorted_paths,
        selector + "0",
        descendant_start,
    )
    matches.extend(sorted_paths[descendant_start:descendant_end])

    # Charge admission and every returned path. Repeated or overlapping
    # literals therefore remain bounded even though their lookup is indexed.
    operation.spend(1 + len(matches))
    return matches


def _match_path_glob(
    path: str,
    pattern: str,
    *,
    _step_consumer: Optional[Callable[[int], None]] = None,
    _allow_descendants: bool = False,
    _allow_surrogate_pattern: bool = False,
) -> bool:
    """Match a POSIX path with deterministic, segment-aware glob semantics.

    Ordinary wildcard segments use a bounded NFA, so ``*``, ``?``, and
    character classes never cross ``/``.  A segment that is exactly ``**``
    consumes zero or more complete path segments.  Matching is always
    case-sensitive and includes leading-dot names.

    Internal bounded-analysis callers may supply ``_step_consumer`` to charge
    every compile/state/epsilon transition to an aggregate work budget.  The
    ordinary two-argument API and boolean result remain unchanged.
    """
    if not isinstance(pattern, str):
        raise GuardrailError(
            "Glob match failed closed: invalid path glob "
            f"{_bounded_diagnostic_repr(pattern)}"
        )
    spend_step = _glob_step_spender(_step_consumer)
    compiled = _compile_path_glob_with_spender(
        pattern,
        spend_step,
        allow_surrogate_pattern=_allow_surrogate_pattern,
    )
    if compiled is None:
        raise GuardrailError(
            "Glob match failed closed: invalid path glob "
            f"{_bounded_diagnostic_repr(pattern)}"
        )
    if not isinstance(path, str):
        return False
    path_parts = _validated_path_glob_candidate(path)
    if path_parts is None:
        return False
    return _match_compiled_path_glob_with_spender(
        path_parts,
        compiled,
        spend_step,
        allow_descendants=_allow_descendants,
    )


_FACET_ISSUE_RE = re.compile(
    r"^(?:MISMATCH|SLICE MISMATCH|UNAVAILABLE FACET) "
    r".+\.(exact|behavior|boundary|compat):",
    re.DOTALL,
)


def _issue_facet(message: str) -> Optional[str]:
    """Return the structured facet encoded by a verification issue."""
    match = _FACET_ISSUE_RE.match(message)
    return match.group(1) if match else None


def _available_component_facets(component: Mapping[str, object]) -> Set[str]:
    """Return facets the declaration can intentionally produce.

    This is the policy-free fallback used by verify and its JSON policy view.
    It describes declared capability, not computation success: provider or
    source failures are reported independently as digest errors.
    """
    available = {"exact"}
    boundary = component.get("boundary")
    if isinstance(boundary, dict):
        provider = boundary_provider_name(boundary)
        paths = boundary.get("paths", [])
        if provider not in {"leaf", "implicit"} or (
            provider == "implicit" and isinstance(paths, list) and bool(paths)
        ):
            available.add("boundary")
    behavior = component.get("behavior")
    if isinstance(behavior, dict):
        paths = behavior.get("paths")
        if isinstance(paths, list) and bool(paths):
            available.add("behavior")
    if isinstance(component.get("version_source"), dict):
        available.add("compat")
    return available


def _effective_component_facets(
    config: Mapping[str, object],
    component_name: str,
    explicit_facets: Optional[Iterable[str]] = None,
) -> Set[str]:
    """Return the facets that gate one component under the effective policy.

    This is shared by verification and diagnostic commands so ``why`` and
    ``status`` cannot classify a configured non-gating observation as a gate
    failure.  An explicit CLI-wide policy wins, followed by a component
    override, configured defaults, and finally all facets the declaration can
    intentionally produce.
    """
    if explicit_facets is not None:
        return {facet for facet in explicit_facets if isinstance(facet, str)}

    components = config.get("components", {})
    component = (
        components.get(component_name, {})
        if isinstance(components, Mapping)
        else {}
    )
    if not isinstance(component, Mapping):
        return set()
    component_facets = component.get("verify_facets")
    if isinstance(component_facets, list) and all(
        isinstance(facet, str) for facet in component_facets
    ):
        return set(component_facets)

    defaults = config.get("defaults", {})
    if isinstance(defaults, Mapping) and "verify_facets" in defaults:
        default_facets = defaults.get("verify_facets")
        if isinstance(default_facets, list) and all(
            isinstance(facet, str) for facet in default_facets
        ):
            return set(default_facets)
        return set()
    return _available_component_facets(component)


def boundary_provider_name(boundary: Mapping[str, object]) -> str:
    """Return boundary provider name from a component's boundary config."""
    provider = boundary.get("provider")
    return provider if isinstance(provider, str) and provider else "unknown"


def _short(h: Optional[str]) -> str:
    """Truncate a hex digest for display."""
    if h is None:
        return "none"
    return h if len(h) <= 12 else h[:12] + "..."


def _is_within(base: Path, candidate: Path) -> bool:
    """Return True if candidate path is within base path."""
    try:
        candidate.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False
