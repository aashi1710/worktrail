"""Shared helpers for converting agent-specific logs into events."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

SHELL_TOOLS = {
    "bash",
    "shell",
    "sh",
    "zsh",
    "exec",
    "exec_command",
    "run_command",
    "run_shell_command",
    "execute_command",
    "terminal",
    "local_shell",
    "local_shell_call",
    "powershell",
    "pwsh",
    "cmd",
    "container.exec",
}

EDIT_TOOLS = {
    "edit",
    "write",
    "multiedit",
    "str_replace",
    "str_replace_editor",
    "write_file",
    "replace_in_file",
    "apply_patch",
    "apply_diff",
    "patch",
    "insert_content",
    "search_and_replace",
    "notebookedit",
    "notebook_edit",
    "create_file",
    "write_to_file",
    "save_file",
    "edit_file",
    "editedexistingfile",
    "newfilecreated",
    "replace_symbol_body",
}

_FAILURE_PATTERNS = re.compile(
    r"(Traceback \(most recent call last\)|"
    r"^\s*FAILED\b|"
    r"\bAssertionError\b|"
    r"\bModuleNotFoundError\b|"
    r"\bImportError\b|"
    r"\bSyntaxError\b|"
    r"\bcommand not found\b|"
    r"\bNo such file or directory\b|"
    r"\bnpm ERR!\b|"
    r"\bProcess exited with code [1-9]\d*\b|"
    r"\bexit(?:ed)? (?:with )?code [1-9]\d*\b|"
    r"^\s*error(?:\[[^\]]+\])?:\s|"
    r"^\s*E\s+\w*(?:Error|Exception)\b)",
    re.MULTILINE,
)
_EXIT_CODE = re.compile(
    r"(?:Process exited with code|exit(?:ed)? (?:with )?code|exit code)\s*[:=]?\s*(\d+)",
    re.IGNORECASE,
)
_PATCH_PATH = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$", re.MULTILINE)
_PATCH_ADD = re.compile(r"^\+(?!\+\+)", re.MULTILINE)
_PATCH_DEL = re.compile(r"^-(?!--)", re.MULTILINE)

_OLD_KEYS = ("old_string", "old_str", "oldText", "old_text", "old")
_NEW_KEYS = ("new_string", "new_str", "newText", "new_text", "new")
_CONTENT_KEYS = ("content", "file_text", "new_content", "fileText")


def parse_timestamp(value: Any) -> datetime | None:
    """Parse ISO-8601 strings or epoch milliseconds into naive UTC."""
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10_000_000_000:
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def content_text(content: Any) -> str:
    """Flatten a string, content-block list, or tool result into text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [content_text(item) for item in content]
        return "\n".join(part for part in parts if part)
    if isinstance(content, dict):
        for key in ("text", "output", "stdout", "stderr", "content", "result", "message"):
            if key in content:
                text = content_text(content[key])
                if text:
                    return text
        # Gemini functionResponse shape.
        response = content.get("functionResponse")
        if isinstance(response, dict):
            nested = response.get("response")
            if isinstance(nested, dict):
                return content_text(nested)
        try:
            return json.dumps(content, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(content)
    return str(content)


def tool_args(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    parsed = as_dict(value)
    if parsed:
        return parsed
    if isinstance(value, list):
        return {"command": value}
    return {}


def tool_command(name: str, args: dict[str, Any]) -> str | None:
    """Extract a shell command from a tool invocation, if it is one."""
    if not is_shell_tool(name):
        return None
    for key in ("command", "cmd", "script", "shell_command", "command_line", "input"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list):
            return _argv_to_command(value)
    action = args.get("action")
    if isinstance(action, dict):
        nested = tool_command(name, action)
        if nested:
            return nested
    return None


def _argv_to_command(argv: list[Any]) -> str:
    parts = [str(part) for part in argv if part is not None]
    if len(parts) >= 3 and parts[0].lower() in {"bash", "sh", "zsh", "powershell", "pwsh", "cmd"}:
        option = parts[1].lower()
        if option in {"-lc", "-c", "/c", "-command"}:
            return " ".join(parts[2:])
    return " ".join(parts)


def tool_paths(name: str, args: dict[str, Any]) -> list[str]:
    """Extract edited file paths from a tool invocation."""
    paths: list[str] = []
    for key in (
        "file_path",
        "path",
        "filePath",
        "notebook_path",
        "target_file",
        "filename",
        "file",
    ):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            paths.append(value.strip())
    for edit in args.get("edits") or []:
        if isinstance(edit, dict):
            paths.extend(tool_paths(name, edit))
    patch = args.get("input") or args.get("patch") or args.get("content")
    if isinstance(patch, str) and "*** " in patch:
        paths.extend(_PATCH_PATH.findall(patch))
    seen: set[str] = set()
    unique: list[str] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def edit_stats(name: str, args: dict[str, Any]) -> tuple[int, int]:
    """Best-effort (added, removed) line counts for an edit invocation."""
    if not is_edit_tool(name):
        return 0, 0

    patch = args.get("input", args.get("patch"))
    if isinstance(patch, str) and "*** " in patch:
        return len(_PATCH_ADD.findall(patch)), len(_PATCH_DEL.findall(patch))

    removed = 0
    added = 0
    for key in _OLD_KEYS:
        value = args.get(key)
        if isinstance(value, str):
            removed = len(value.splitlines())
            break
    for key in _NEW_KEYS:
        value = args.get(key)
        if isinstance(value, str):
            added = len(value.splitlines())
            break
    if added or removed:
        return added, removed

    for key in _CONTENT_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value:
            return len(value.splitlines()), 0
    for edit in args.get("edits") or []:
        if isinstance(edit, dict):
            edit_added, edit_removed = edit_stats("edit", edit)
            added += edit_added
            removed += edit_removed
    return added, removed


def tool_output(value: Any, extra: Any = None) -> str:
    text = content_text(value)
    if extra is not None:
        extra_text = content_text(extra)
        if extra_text and extra_text not in text:
            text = f"{text}\n{extra_text}" if text else extra_text
    return text[:4000]


def looks_failed(text: str) -> bool:
    if not text:
        return False
    return bool(_FAILURE_PATTERNS.search(text))


def exit_code(text: str) -> int | None:
    match = _EXIT_CODE.search(text)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def is_shell_tool(name: str) -> bool:
    normalized = name.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized in SHELL_TOOLS:
        return True
    tokens = set(normalized.replace(".", "_").split("_"))
    return bool(tokens & {"bash", "shell", "sh", "zsh", "powershell", "pwsh", "terminal"})


def is_edit_tool(name: str) -> bool:
    normalized = name.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized in EDIT_TOOLS:
        return True
    tokens = set(normalized.replace(".", "_").split("_"))
    return bool(tokens & {"edit", "write", "patch", "replace", "apply_diff"})


def failed_from_result(
    explicit: Any,
    output: str,
    success: Any = None,
    status: Any = None,
) -> bool:
    """Best-effort failure decision that respects explicit source flags."""
    if explicit is True:
        return True
    if explicit is False:
        return False
    if success is False:
        return True
    if isinstance(status, str) and status.lower() in {"error", "failed", "failure"}:
        return True
    code = exit_code(output)
    if code is not None and code != 0:
        return True
    return looks_failed(output)
