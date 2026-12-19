"""Local search over the worktrail journal (issues, threads, files)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .journal import Journal
from .trail import Trail


@dataclass
class Match:
    kind: str  # issue | thread | file
    id: str
    status: str
    title: str
    detail: str = ""
    path: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def search(
    root: Path,
    query: str,
    *,
    kind: str = "all",
    status: str | None = None,
) -> list[Match]:
    needle = " ".join(query.lower().split())
    if not needle:
        return []
    wanted = None if status is None else status.lower().strip()
    journal = Journal(root)
    trail = Trail(root)
    results: list[Match] = []

    if kind in {"all", "issue"}:
        for issue in sorted(journal.issues.values(), key=lambda item: item.number, reverse=True):
            if wanted and issue.status.lower() != wanted:
                continue
            hay = "\n".join(
                [
                    issue.id,
                    issue.title,
                    issue.status,
                    issue.error,
                    issue.signature,
                    issue.text,
                ]
            ).lower()
            if needle not in hay:
                continue
            detail = issue.error or issue.title
            results.append(
                Match(
                    kind="issue",
                    id=issue.id,
                    status=issue.status,
                    title=issue.title or "(untitled)",
                    detail=_one_line(detail),
                )
            )

    if kind in {"all", "thread"}:
        for thread in sorted(trail.threads.values(), key=lambda item: item.number, reverse=True):
            if wanted and thread.status.lower() != wanted:
                continue
            hay = "\n".join(
                [
                    thread.id,
                    thread.title,
                    thread.goal,
                    thread.status,
                    " ".join(thread.commands),
                    " ".join(thread.steps),
                    " ".join(thread.files.keys()),
                    " ".join(thread.issues),
                ]
            ).lower()
            if needle not in hay:
                continue
            detail = thread.goal or (thread.commands[0] if thread.commands else "")
            results.append(
                Match(
                    kind="thread",
                    id=thread.id,
                    status=thread.status,
                    title=thread.title or "(untitled)",
                    detail=_one_line(detail),
                    path=", ".join(sorted(thread.files.keys())[:3]),
                )
            )

    if kind in {"all", "file"}:
        graph = trail.graph(journal)
        files = graph.get("files", {})
        for name in sorted(files.keys()):
            if needle not in name.lower():
                continue
            meta = files.get(name, {})
            thread_ids = meta.get("threads", [])
            issue_ids = meta.get("issues", [])
            if wanted:
                thread_ok = any(
                    (trail.threads[t].status.lower() == wanted)
                    for t in thread_ids
                    if t in trail.threads
                )
                issue_ok = any(
                    (journal.issues[i].status.lower() == wanted)
                    for i in issue_ids
                    if i in journal.issues
                )
                if not (thread_ok or issue_ok):
                    continue
            detail = (
                f"threads: {', '.join(thread_ids) or '-'}; issues: {', '.join(issue_ids) or '-'}"
            )
            results.append(
                Match(
                    kind="file",
                    id=name,
                    status="",
                    title=name,
                    detail=detail,
                )
            )

    return results


def _one_line(text: str, limit: int = 120) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."
