"""Error normalization, stable signatures, and fuzzy matching.

The journal needs a deterministic identity for an error.  We extract the most
meaningful line from a tool result, strip everything volatile (paths, line
numbers, ids, quoted literals, long numbers), and hash the result.  The
normalized text is kept next to the hash so similar errors can be matched with
``difflib`` when the hash differs.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .redact import redact

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_TIMESTAMP = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"
)
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_WIN_PATH = re.compile(r"(?<![\w])(?:[A-Za-z]:\\|\\\\)[^\s\"'<>|]+")
_POSIX_PATH = re.compile(r"(?<![\w.<>])/(?:[^\s\"'<>/]+/)*[^\s\"'<>/]*")
_HEX_ADDR = re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE)
_HEX_LONG = re.compile(r"\b[0-9a-f]{8,}\b", re.IGNORECASE)
_LINE_COL = re.compile(r":\d+(?::\d+)?\b")
_SINGLE_QUOTED = re.compile(r"'[^'\n]*'")
_DOUBLE_QUOTED = re.compile(r'"[^"\n]*"')
_DURATION = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:ms|msec|millis|milliseconds?|s|sec|secs|seconds?|"
    r"m|min|mins|minutes?|h|hr|hrs|hours?)\b",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(r"\b\d{4,}\b")

_EXCEPTION_LINE = re.compile(
    r"^(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Failure|Timeout|Interrupt))"
    r"\b\s*:?\s*(.*)$"
)
_FAILED_LINE = re.compile(r"^FAILED\s+(\S+)(?:\s+-\s+(.*))?$")
_NPM_ERR_LINE = re.compile(r"^npm ERR!\s+(.+)$")
_GENERIC_ERR_LINE = re.compile(r"^(?:error|fatal|panic|exception):\s*(.+)$", re.IGNORECASE)
_ERROR_TYPE = re.compile(r"\b([A-Za-z_][\w.]*(?:Error|Exception|Failure|Timeout))\b")

_MAX_SIGNATURE_CHARS = 300
_MAX_TITLE_CHARS = 80


@dataclass(frozen=True)
class Signature:
    """A normalized error and its stable identity."""

    hash: str
    text: str
    raw: str
    title: str
    error_type: str


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def normalize_error(text: str) -> str:
    """Collapse an error message into a stable, comparable form."""
    text = strip_ansi(text).lower()
    text = _TIMESTAMP.sub(" <ts> ", text)
    text = _UUID.sub(" <id> ", text)
    text = _WIN_PATH.sub(" <path> ", text)
    text = _POSIX_PATH.sub(" <path> ", text)
    text = _HEX_ADDR.sub(" <addr> ", text)
    text = _HEX_LONG.sub(" <id> ", text)
    text = _LINE_COL.sub(":<n>", text)
    text = _SINGLE_QUOTED.sub("<str>", text)
    text = _DOUBLE_QUOTED.sub("<str>", text)
    text = _DURATION.sub("<duration>", text)
    text = _LONG_NUMBER.sub("<n>", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:_MAX_SIGNATURE_CHARS]


def error_hash(normalized: str) -> str:
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _meaningful_lines(text: str) -> list[str]:
    lines = [strip_ansi(line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line and line not in {"^", "|", "v"}]
    return lines


def _pick_raw_error(text: str) -> str | None:
    lines = _meaningful_lines(text)
    if not lines:
        return None

    for line in reversed(lines):
        if _EXCEPTION_LINE.match(line):
            return line
    for line in reversed(lines):
        if _FAILED_LINE.match(line):
            return line
    for line in reversed(lines):
        if _NPM_ERR_LINE.match(line):
            return line
    for line in reversed(lines):
        if _GENERIC_ERR_LINE.match(line):
            return line
    return lines[-1]


def _clean_raw(raw: str) -> str:
    raw = strip_ansi(raw).strip()
    raw = re.sub(r"^E\s+", "", raw)
    raw = re.sub(r"^ERROR\s+", "", raw)
    raw = re.sub(r"\s+", " ", raw)
    return raw


def _title_from_raw(raw: str) -> str:
    title = _clean_raw(raw)
    failed = _FAILED_LINE.match(title)
    if failed:
        test_name = failed.group(1)
        detail = failed.group(2)
        title = f"{test_name}: {detail}" if detail else f"{test_name} failed"
    title = redact(title)
    if len(title) > _MAX_TITLE_CHARS:
        title = title[: _MAX_TITLE_CHARS - 3].rstrip() + "..."
    return title or "Unknown error"


def _error_type_from_raw(raw: str, normalized: str) -> str:
    match = _ERROR_TYPE.search(_clean_raw(raw))
    if match:
        return match.group(1)
    match = _ERROR_TYPE.search(normalized)
    if match:
        return match.group(1)
    return "error"


def extract_signature(output: str) -> Signature | None:
    """Build a signature from tool output, or None when there is nothing useful."""
    if not output or not output.strip():
        return None

    raw = _pick_raw_error(output)
    if raw is None:
        return None

    raw = redact(_clean_raw(raw))
    if not raw:
        return None

    normalized = normalize_error(raw)
    if not normalized:
        return None

    return Signature(
        hash=error_hash(normalized),
        text=normalized,
        raw=raw,
        title=_title_from_raw(raw),
        error_type=_error_type_from_raw(raw, normalized),
    )
