# AGENTS.md

Short rules for agents working on this repository.

## Scope

- This is **Milestone 1**: local-only, standard-library core, rule-based detection.
- M1 includes both halves of the journal: **issues** (lifecycle) and **threads** (one per session, with file churn), plus the `graph.json` model and `map` / `path` / `diff` views.
- Do not add network calls, vector stores, embeddings, a web UI, accounts, or team sharing.
- Do not start Milestone 2 (`--llm`, hooks, `mcp`) without asking the maintainer.

## Non-negotiable behaviour

- **Project gating:** never write outside a detected project root.
- **Determinism:** identical logs must produce identical journal files.
- **Idempotency:** `scan` twice must not duplicate entries or change bytes.
- **Redaction:** every string written to `.worktrail/` goes through `redact.redact`.
- **Stable identity:** thread/issue IDs and journal `key` fields must not contain absolute paths or change when logs move.
- **Defensive parsing:** unknown fields are ignored, malformed records are counted, nothing crashes.
- **No raw tool output** in the journal; store short summaries only.
- **Console safety:** any glyph printed to a terminal must go through the ASCII fallback (`trail._glyphs`); files stay UTF-8.

## Code style

- Python 3.10+, `from __future__ import annotations`, type hints on public functions.
- Standard library only for `worktrail` core. Ask before adding a runtime dependency.
- Small functions; `pathlib` everywhere; UTF-8; LF newlines.
- Keep `ruff check .` clean and add tests with every module.

## Log-format note (important)

At the time M1 was written, this machine had **no Claude Code, Codex, Gemini, Qwen, Copilot, Cline, or Aider logs**. The one real store available was OpenCode's SQLite database, which was inspected directly and is parsed by `sources/opencode.py`.

The other parsers are written from the documented/public record shapes and are validated against **simulated fixtures** in `tests/fixtures/`. Formats are not stable APIs. If a real log disagrees with a parser:

1. Follow the real log.
2. Add a small anonymized fixture that reproduces the difference.
3. Note the change here.

Never put real secrets, emails, or private code in fixtures.

## Source adapter contract

- `iter_sessions()` returns `SessionRef(source, key, path, session_id, cwd)` and must be cheap.
- `parse(ref)` returns `ParsedSession` with normalized `Event`s.
- `cwd` is required for gating; return `None` if it cannot be determined.
- `key` must be stable across runs (path or database id).
- Event `index` must be stable for the same log content (used for idempotency).
- Use `sources/common.py` helpers for timestamps, tool names, command/path extraction, and failure inference.

## Testing

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # Windows
.venv/bin/python -m pip install -e ".[dev]"       # macOS/Linux
ruff check .
pytest
```

Acceptance tests live in `tests/test_cli.py` and cover the M1 definition of done.
