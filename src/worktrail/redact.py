"""Secret redaction.

Everything that leaves the raw session log (journal text, issue titles,
optional LLM prompts) must pass through :func:`redact`.
"""

from __future__ import annotations

import re

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_SK_KEY = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}\b")
_ANTHROPIC_KEY = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{12,}\b")
_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_SLACK_TOKEN = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}")
_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?key|secret|token|password|passwd|pwd|auth)"
    r"\b\s*[:=]\s*[\"']?([^\s\"',;]{6,})"
)
_URL_CREDENTIALS = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_ENV_LINE = re.compile(r"(?m)^\s*(?:export\s+)?([A-Z][A-Z0-9_]{2,})\s*=\s*(.+)$")


def redact(text: str) -> str:
    """Return *text* with common credentials and identifiers removed."""
    if not text:
        return ""

    text = _PRIVATE_KEY.sub("<private-key>", text)
    text = _ANTHROPIC_KEY.sub("<api-key>", text)
    text = _SK_KEY.sub("<api-key>", text)
    text = _GITHUB_TOKEN.sub("<github-token>", text)
    text = _AWS_KEY.sub("<aws-key>", text)
    text = _SLACK_TOKEN.sub("<slack-token>", text)
    text = _JWT.sub("<jwt>", text)
    text = _BEARER.sub("Bearer <redacted>", text)
    text = _ASSIGNMENT.sub(r"\1=<redacted>", text)
    text = _URL_CREDENTIALS.sub(r"\1<redacted>@", text)
    text = _EMAIL.sub("<email>", text)
    text = _ENV_LINE.sub(r"\1=<redacted>", text)
    return text


def redact_truncate(text: str, limit: int = 4000) -> str:
    """Redact then clamp to *limit* characters."""
    text = redact(text)
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[truncated]"
