"""Session-log sources and the auto-detection registry."""

from __future__ import annotations

from pathlib import Path

from .base import SessionRef, Source
from .claude_code import ClaudeCodeSource
from .cline import ClineSource
from .codex import CodexSource
from .copilot import CopilotSource
from .gemini import GeminiSource, QwenSource
from .generic import GenericJsonlSource
from .opencode import OpenCodeSource

SOURCE_CLASSES: dict[str, type[Source]] = {
    ClaudeCodeSource.name: ClaudeCodeSource,
    CodexSource.name: CodexSource,
    GeminiSource.name: GeminiSource,
    QwenSource.name: QwenSource,
    OpenCodeSource.name: OpenCodeSource,
    CopilotSource.name: CopilotSource,
    ClineSource.name: ClineSource,
    GenericJsonlSource.name: GenericJsonlSource,
}

AGENT_CHOICES = ("auto", *SOURCE_CLASSES)

ALIASES = {
    "claude": "claude-code",
    "claudecode": "claude-code",
    "gemini": "gemini-cli",
    "qwen": "qwen-code",
    "copilot": "copilot-cli",
    "roo": "cline",
    "roo-code": "cline",
    "kilo": "cline",
    "kilo-code": "cline",
    "generic": "generic-jsonl",
    "jsonl": "generic-jsonl",
}


def create_source(name: str, base_dir: Path | None = None) -> Source:
    key = ALIASES.get(name.lower(), name.lower())
    try:
        cls = SOURCE_CLASSES[key]
    except KeyError as exc:
        raise ValueError(f"unknown agent source: {name}") from exc
    return cls(base_dir)


def auto_sources(base_dir: Path | None = None) -> list[Source]:
    """Return every source, skipping ones whose storage is absent.

    When *base_dir* is provided the user explicitly pointed at a directory, so
    we treat it as generic JSONL instead of guessing which agent wrote it.
    """
    if base_dir is not None:
        return [GenericJsonlSource(base_dir)]
    sources: list[Source] = []
    for cls in SOURCE_CLASSES.values():
        if cls is GenericJsonlSource:
            source = cls()
            if source.base_dir.is_dir():
                sources.append(source)
            continue
        try:
            source = cls()
        except Exception:
            continue
        if source.available():
            sources.append(source)
    return sources


__all__ = [
    "AGENT_CHOICES",
    "ALIASES",
    "SOURCE_CLASSES",
    "SessionRef",
    "Source",
    "auto_sources",
    "create_source",
]
