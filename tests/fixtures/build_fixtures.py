"""Generate the simulated session logs under tests/fixtures.

The fixtures are committed; run this script only when changing their shape.
Every project path is written as the literal placeholder __PROJECT__ so tests
can substitute a temporary directory.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent
PROJECT = "__PROJECT__"
OUTSIDE = "__OUTSIDE__"

SESSION_FIXED = "11111111-1111-4111-8111-111111111111"
SESSION_RECURRING = "22222222-2222-4222-8222-222222222222"
SESSION_OPEN = "33333333-3333-4333-8333-333333333333"

ERROR_FIXED = (
    "Traceback (most recent call last):\n"
    '  File "tests/test_login.py", line 42, in test_login\n'
    "    page.wait_for_selector('#login')\n"
    "TimeoutError: waiting for selector '#login' after 30000ms\n"
    "FAILED tests/test_login.py::test_login - TimeoutError"
)
ERROR_RECURRING = (
    "Traceback (most recent call last):\n"
    '  File "tests/test_login.py", line 57, in test_login\n'
    '    page.wait_for_selector("#login-form")\n'
    'TimeoutError: waiting for selector "#login-form" after 45000ms\n'
    "FAILED tests/test_login.py::test_login - TimeoutError\n"
    "api_key=sk-test-abcdef1234567890\n"
    "contact dev@example.com"
)
ERROR_OTHER = (
    "npm ERR! code MODULE_NOT_FOUND\n"
    "ModuleNotFoundError: No module named 'left-pad'\n"
    "npm ERR! A complete log of this run can be found in: npm-debug.log"
)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def jsonl(records: list[dict]) -> str:
    return "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)


def main() -> None:
    build_claude()
    build_codex()
    build_gemini("gemini", "gemini-cli", "44444444-4444-4444-8444-444444444444")
    build_gemini("qwen", "qwen-code", "55555555-5555-4555-8555-555555555555")
    build_copilot()
    build_cline()
    build_generic()


def build_claude() -> None:
    base = ROOT / "claude-code"

    def user(ts: str, sid: str, content: object, cwd: str = PROJECT) -> dict:
        return {
            "type": "user",
            "timestamp": ts,
            "cwd": cwd,
            "sessionId": sid,
            "message": {"role": "user", "content": content},
        }

    def assistant(ts: str, sid: str, content: object, cwd: str = PROJECT) -> dict:
        return {
            "type": "assistant",
            "timestamp": ts,
            "cwd": cwd,
            "sessionId": sid,
            "message": {"role": "assistant", "content": content},
        }

    def tool_use(tool_id: str, name: str, payload: dict) -> dict:
        return {"type": "tool_use", "id": tool_id, "name": name, "input": payload}

    def tool_result(tool_id: str, content: str, is_error: bool) -> dict:
        return {
            "type": "tool_result",
            "tool_use_id": tool_id,
            "is_error": is_error,
            "content": content,
        }

    fixed = [
        user("2026-11-10T09:00:00.000Z", SESSION_FIXED, "Fix the failing login test."),
        assistant(
            "2026-11-10T09:00:05.000Z",
            SESSION_FIXED,
            [tool_use("toolu_001", "Bash", {"command": "pytest tests/test_login.py -q"})],
        ),
        user(
            "2026-11-10T09:00:09.000Z",
            SESSION_FIXED,
            [tool_result("toolu_001", ERROR_FIXED, True)],
        ),
        assistant(
            "2026-11-10T09:00:20.000Z",
            SESSION_FIXED,
            [
                tool_use(
                    "toolu_002",
                    "Edit",
                    {
                        "file_path": "tests/test_login.py",
                        "old_string": "#login",
                        "new_string": "#login-form",
                    },
                )
            ],
        ),
        user(
            "2026-11-10T09:00:21.000Z",
            SESSION_FIXED,
            [tool_result("toolu_002", "File updated", False)],
        ),
        assistant(
            "2026-11-10T09:00:30.000Z",
            SESSION_FIXED,
            [tool_use("toolu_003", "Bash", {"command": "pytest tests/test_login.py -q"})],
        ),
        user(
            "2026-11-10T09:00:34.000Z",
            SESSION_FIXED,
            [tool_result("toolu_003", "1 passed in 2.31s", False)],
        ),
    ]
    write(base / f"{SESSION_FIXED}.jsonl", jsonl(fixed))

    recurring = [
        assistant(
            "2026-11-15T14:00:00.000Z",
            SESSION_RECURRING,
            [tool_use("toolu_101", "Bash", {"command": "pytest tests/test_login.py -q"})],
        ),
        user(
            "2026-11-15T14:00:04.000Z",
            SESSION_RECURRING,
            [tool_result("toolu_101", ERROR_RECURRING, True)],
        ),
    ]
    text = jsonl(recurring)
    text += "this line is not json at all\n"
    write(base / f"{SESSION_RECURRING}.jsonl", text)

    other = [
        assistant(
            "2026-11-16T10:00:00.000Z",
            SESSION_OPEN,
            [tool_use("toolu_201", "Bash", {"command": "npm test"})],
        ),
        user(
            "2026-11-16T10:00:06.000Z",
            SESSION_OPEN,
            [tool_result("toolu_201", ERROR_OTHER, True)],
        ),
    ]
    write(base / f"{SESSION_OPEN}.jsonl", jsonl(other))

    outside = [
        assistant(
            "2026-11-17T11:00:00.000Z",
            "99999999-9999-4999-8999-999999999999",
            [tool_use("toolu_301", "Bash", {"command": "pytest"})],
            cwd=OUTSIDE,
        ),
        user(
            "2026-11-17T11:00:04.000Z",
            "99999999-9999-4999-8999-999999999999",
            [tool_result("toolu_301", ERROR_OTHER, True)],
            cwd=OUTSIDE,
        ),
    ]
    write(base / "outside-project.jsonl", jsonl(outside))


def build_codex() -> None:
    base = ROOT / "codex"
    sid = "66666666-6666-4666-8666-666666666666"
    records = [
        {
            "timestamp": "2026-11-10T09:00:00.000Z",
            "type": "session_meta",
            "payload": {
                "id": sid,
                "session_id": sid,
                "timestamp": "2026-11-10T09:00:00.000Z",
                "cwd": PROJECT,
                "originator": "codex_cli_rs",
                "cli_version": "0.150.0",
            },
        },
        {
            "timestamp": "2026-11-10T09:00:05.000Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call_1",
                "arguments": json.dumps({"cmd": ["bash", "-lc", "pytest tests/test_login.py -q"]}),
            },
        },
        {
            "timestamp": "2026-11-10T09:00:09.000Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "call_1",
                "output": ERROR_FIXED + "\nProcess exited with code 1",
            },
        },
        {
            "timestamp": "2026-11-10T09:00:20.000Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "name": "apply_patch",
                "call_id": "call_2",
                "input": (
                    "*** Begin Patch\n"
                    "*** Update File: tests/test_login.py\n"
                    "@@\n-#login\n+#login-form\n"
                    "*** End Patch"
                ),
            },
        },
        {
            "timestamp": "2026-11-10T09:00:21.000Z",
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": "call_2",
                "output": "Success. Updated the following files:\nM tests/test_login.py",
            },
        },
        {
            "timestamp": "2026-11-10T09:00:30.000Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call_3",
                "arguments": json.dumps({"cmd": ["bash", "-lc", "pytest tests/test_login.py -q"]}),
            },
        },
        {
            "timestamp": "2026-11-10T09:00:34.000Z",
            "type": "event_msg",
            "payload": {
                "type": "exec_command_end",
                "call_id": "call_3",
                "command": ["bash", "-lc", "pytest tests/test_login.py -q"],
                "exit_code": 0,
                "aggregated_output": "1 passed in 2.31s",
            },
        },
    ]
    write(base / f"rollout-2026-11-10T09-00-00-{sid}.jsonl", jsonl(records))


def build_gemini(folder: str, name: str, sid: str) -> None:
    base = ROOT / folder
    write(base / "project" / ".project_root", PROJECT + "\n")
    records = [
        {
            "sessionId": sid,
            "projectHash": "abc123",
            "startTime": "2026-11-10T09:00:00.000Z",
            "lastUpdated": "2026-11-10T09:00:34.000Z",
            "kind": "main",
        },
        {
            "id": "u1",
            "timestamp": "2026-11-10T09:00:00.000Z",
            "type": "user",
            "content": [{"text": "Fix the failing login test."}],
        },
        {
            "id": "g1",
            "timestamp": "2026-11-10T09:00:05.000Z",
            "type": "gemini",
            "content": "",
            "model": "gemini-2.5-pro",
            "toolCalls": [
                {
                    "id": "call_1",
                    "name": "run_shell_command",
                    "args": {"command": "pytest tests/test_login.py -q"},
                    "result": [{"functionResponse": {"response": {"output": ERROR_FIXED}}}],
                    "status": "error",
                    "timestamp": "2026-11-10T09:00:09.000Z",
                }
            ],
        },
        {
            "id": "g2",
            "timestamp": "2026-11-10T09:00:20.000Z",
            "type": "gemini",
            "content": "",
            "toolCalls": [
                {
                    "id": "call_2",
                    "name": "replace",
                    "args": {
                        "file_path": "tests/test_login.py",
                        "old_string": "#login",
                        "new_string": "#login-form",
                    },
                    "result": [{"functionResponse": {"response": {"output": "ok"}}}],
                    "status": "success",
                    "timestamp": "2026-11-10T09:00:21.000Z",
                }
            ],
        },
        {
            "id": "g3",
            "timestamp": "2026-11-10T09:00:30.000Z",
            "type": "gemini",
            "content": "",
            "toolCalls": [
                {
                    "id": "call_3",
                    "name": "run_shell_command",
                    "args": {"command": "pytest tests/test_login.py -q"},
                    "result": [{"functionResponse": {"response": {"output": "1 passed in 2.31s"}}}],
                    "status": "success",
                    "timestamp": "2026-11-10T09:00:34.000Z",
                }
            ],
        },
    ]
    write(base / "project" / "chats" / f"session-2026-11-10T09-00-{name}.jsonl", jsonl(records))


def build_copilot() -> None:
    base = ROOT / "copilot"
    sid = "77777777-7777-4777-8777-777777777777"
    records = [
        {
            "type": "session.start",
            "timestamp": "2026-11-10T09:00:00.000Z",
            "data": {
                "sessionId": sid,
                "copilotVersion": "1.0.80",
                "context": {"cwd": PROJECT},
            },
        },
        {
            "type": "user.message",
            "timestamp": "2026-11-10T09:00:01.000Z",
            "data": {"content": "Fix the failing login test."},
        },
        {
            "type": "assistant.message",
            "timestamp": "2026-11-10T09:00:04.000Z",
            "data": {
                "content": "",
                "toolRequests": [
                    {
                        "toolCallId": "tc1",
                        "name": "bash",
                        "arguments": {"command": "pytest tests/test_login.py -q"},
                    }
                ],
            },
        },
        {
            "type": "tool.execution_start",
            "timestamp": "2026-11-10T09:00:05.000Z",
            "data": {
                "toolCallId": "tc1",
                "toolName": "bash",
                "arguments": {"command": "pytest tests/test_login.py -q"},
            },
        },
        {
            "type": "tool.execution_complete",
            "timestamp": "2026-11-10T09:00:09.000Z",
            "data": {
                "toolCallId": "tc1",
                "toolName": "bash",
                "success": False,
                "result": {"content": ERROR_FIXED},
            },
        },
        {
            "type": "assistant.message",
            "timestamp": "2026-11-10T09:00:19.000Z",
            "data": {
                "content": "",
                "toolRequests": [
                    {
                        "toolCallId": "tc2",
                        "name": "edit",
                        "arguments": {"path": "tests/test_login.py"},
                    }
                ],
            },
        },
        {
            "type": "tool.execution_start",
            "timestamp": "2026-11-10T09:00:20.000Z",
            "data": {
                "toolCallId": "tc2",
                "toolName": "edit",
                "arguments": {"path": "tests/test_login.py"},
            },
        },
        {
            "type": "tool.execution_complete",
            "timestamp": "2026-11-10T09:00:21.000Z",
            "data": {
                "toolCallId": "tc2",
                "toolName": "edit",
                "success": True,
                "result": {"content": "file updated"},
            },
        },
        {
            "type": "assistant.message",
            "timestamp": "2026-11-10T09:00:29.000Z",
            "data": {
                "content": "",
                "toolRequests": [
                    {
                        "toolCallId": "tc3",
                        "name": "bash",
                        "arguments": {"command": "pytest tests/test_login.py -q"},
                    }
                ],
            },
        },
        {
            "type": "tool.execution_start",
            "timestamp": "2026-11-10T09:00:30.000Z",
            "data": {
                "toolCallId": "tc3",
                "toolName": "bash",
                "arguments": {"command": "pytest tests/test_login.py -q"},
            },
        },
        {
            "type": "tool.execution_complete",
            "timestamp": "2026-11-10T09:00:34.000Z",
            "data": {
                "toolCallId": "tc3",
                "toolName": "bash",
                "success": True,
                "result": {"content": "1 passed in 2.31s"},
            },
        },
    ]
    write(base / sid / "events.jsonl", jsonl(records))


def build_cline() -> None:
    base = ROOT / "cline"
    task_id = "1762760400000"
    task_dir = base / "tasks" / task_id
    history = [
        {
            "role": "user",
            "content": [{"type": "text", "text": "Fix the failing login test."}],
        },
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "execute_command",
                    "input": {"command": "pytest tests/test_login.py -q"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "is_error": True,
                    "content": [{"type": "text", "text": ERROR_FIXED}],
                }
            ],
        },
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_2",
                    "name": "write_to_file",
                    "input": {"path": "tests/test_login.py", "content": "# login-form"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_2",
                    "is_error": False,
                    "content": [{"type": "text", "text": "File written"}],
                }
            ],
        },
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_3",
                    "name": "execute_command",
                    "input": {"command": "pytest tests/test_login.py -q"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_3",
                    "is_error": False,
                    "content": [{"type": "text", "text": "1 passed in 2.31s"}],
                }
            ],
        },
    ]
    write(task_dir / "api_conversation_history.json", json.dumps(history, indent=2) + "\n")
    ui_messages = [
        {
            "ts": 1762760400000 + index * 1000,
            "type": "say",
            "say": "tool",
            "text": json.dumps({"tool": "readFile", "path": "tests/test_login.py"}),
            "conversationHistoryIndex": index,
        }
        for index in range(len(history))
    ]
    write(task_dir / "ui_messages.json", json.dumps(ui_messages, indent=2) + "\n")
    metadata = {
        "taskId": task_id,
        "createdAt": "2026-11-10T09:00:00.000Z",
        "lastModified": "2026-11-10T09:00:34.000Z",
        "cwdOnTaskInitialization": PROJECT,
    }
    write(task_dir / "task_metadata.json", json.dumps(metadata, indent=2) + "\n")


def build_generic() -> None:
    base = ROOT / "generic"
    records = [
        {
            "timestamp": "2026-11-10T09:00:00.000Z",
            "session_id": "generic-session",
            "cwd": PROJECT,
            "type": "tool_call",
            "name": "bash",
            "id": "g1",
            "input": {"command": "pytest tests/test_login.py -q"},
        },
        {
            "timestamp": "2026-11-10T09:00:09.000Z",
            "type": "tool_output",
            "tool_use_id": "g1",
            "is_error": True,
            "output": ERROR_FIXED,
        },
        {
            "timestamp": "2026-11-10T09:00:20.000Z",
            "type": "tool_call",
            "name": "edit",
            "id": "g2",
            "input": {"path": "tests/test_login.py"},
        },
        {
            "timestamp": "2026-11-10T09:00:21.000Z",
            "type": "tool_output",
            "tool_use_id": "g2",
            "output": "file updated",
        },
        {
            "timestamp": "2026-11-10T09:00:30.000Z",
            "type": "tool_call",
            "name": "bash",
            "id": "g3",
            "input": {"command": "pytest tests/test_login.py -q"},
        },
        {
            "timestamp": "2026-11-10T09:00:34.000Z",
            "type": "tool_output",
            "tool_use_id": "g3",
            "output": "1 passed in 2.31s",
        },
    ]
    write(base / "generic-session.jsonl", jsonl(records))


if __name__ == "__main__":
    main()
