"""Command-line interface for issuetrail."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .detect import process_sessions
from .gating import find_project_root, journal_dir, same_path
from .journal import Journal
from .sources import AGENT_CHOICES, auto_sources, create_source
from .sources.base import SessionRef, Source
from .state import State


@dataclass
class DiscoveryStats:
    logs_found: int = 0
    sessions_in_project: int = 0
    skipped_no_project: int = 0
    skipped_other_project: int = 0
    parse_errors: int = 0
    sources: list[str] = field(default_factory=list)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="issuetrail",
        description="Keep a compact journal of coding-agent issues in your project.",
    )
    parser.add_argument("--version", action="version", version=f"issuetrail {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan", help="scan session logs for this project")
    scan.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    scan.add_argument(
        "--agent",
        choices=AGENT_CHOICES,
        default="auto",
        help="session log source (default: auto)",
    )
    scan.add_argument("--quiet", action="store_true", help="suppress summary output")
    scan.add_argument("--dry-run", action="store_true", help="report changes without writing")
    scan.add_argument(
        "--logs-dir",
        type=Path,
        default=None,
        help="override the log directory (useful for custom agents and tests)",
    )

    index = subparsers.add_parser("index", help="print the issue index")
    index.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")

    show = subparsers.add_parser("show", help="print one issue")
    show.add_argument("issue", help="issue id, e.g. ISS-014")
    show.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")

    doctor = subparsers.add_parser("doctor", help="report what scan can see")
    doctor.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    doctor.add_argument(
        "--agent",
        choices=AGENT_CHOICES,
        default="auto",
        help="session log source (default: auto)",
    )
    doctor.add_argument(
        "--logs-dir",
        type=Path,
        default=None,
        help="override the log directory",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "scan":
        return cmd_scan(args)
    if args.command == "index":
        return cmd_index(args)
    if args.command == "show":
        return cmd_show(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    parser.print_help()
    return 2


def cmd_scan(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        if not args.quiet:
            print("issuetrail: no project root found (nothing written)")
        return 0

    sources = _sources(args.agent, args.logs_dir)
    refs, discovery = _discover(sources, root)
    parsed = _parse_refs(refs, root, discovery)

    journal = Journal(root)
    state = State.load(journal_dir(root) / "state.json")
    if not journal.issues and state.processed_entries:
        # The journal was deleted or never written; don't let stale entry keys
        # suppress rebuilding it.
        state.clear_entries()

    before = set(journal.issues)
    detection = process_sessions(parsed, journal, state)
    changed = journal.save(dry_run=args.dry_run)

    if not args.dry_run:
        by_key = {f"{ref.source}:{ref.key}": ref for _, ref in refs}
        for session in parsed:
            ref = by_key.get(f"{session.source}:{session.key}")
            if ref is None:
                continue
            try:
                size = ref.path.stat().st_size
            except OSError:
                size = 0
            state.mark_session(
                key=f"{session.source}:{session.key}",
                size=size,
                lines=session.lines,
                last_line_hash=session.last_line_hash,
                session_id=session.session_id,
                cwd=session.cwd or "",
            )
        if journal.issues or state.path.exists() or journal.dir.exists():
            state.save()

    if not args.quiet:
        _print_scan_summary(root, discovery, detection, changed, before, journal, args.dry_run)
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("issuetrail: no project root found", file=sys.stderr)
        return 1
    journal = Journal(root)
    sys.stdout.write(journal.read_index())
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("issuetrail: no project root found", file=sys.stderr)
        return 1
    match = re.fullmatch(r"(?:ISS-)?(\d+)", args.issue.strip(), re.IGNORECASE)
    if not match:
        print(f"issuetrail: invalid issue id {args.issue!r}", file=sys.stderr)
        return 2
    issue_id = f"ISS-{int(match.group(1)):03d}"
    journal = Journal(root)
    issue = journal.find(issue_id)
    if issue is None:
        print(f"issuetrail: {issue_id} not found", file=sys.stderr)
        return 1
    sys.stdout.write(issue.text)
    if not issue.text.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("issuetrail: no project root found")
        return 0
    sources = _sources(args.agent, args.logs_dir)
    refs, discovery = _discover(sources, root)
    parsed = _parse_refs(refs, root, discovery)
    journal = Journal(root)

    print(f"Project: {root}")
    print(f"Journal: {journal_dir(root)} ({'exists' if journal.dir.exists() else 'not created'})")
    print(f"Sources: {', '.join(discovery.sources) if discovery.sources else 'none found'}")
    print(f"Session logs found: {discovery.logs_found}")
    print(f"Sessions parsed in project: {len(parsed)}")
    print(f"Sessions skipped (no project): {discovery.skipped_no_project}")
    print(f"Sessions skipped (other project): {discovery.skipped_other_project}")
    print(f"Parse warnings: {discovery.parse_errors}")
    print(f"Issues: {len(journal.issues)}")
    for warning in journal.warnings:
        print(f"Warning: {warning}")
    return 0


def _sources(agent: str, logs_dir: Path | None) -> list[Source]:
    if agent == "auto":
        return auto_sources(logs_dir)
    return [create_source(agent, logs_dir)]


def _discover(
    sources: list[Source], root: Path
) -> tuple[list[tuple[Source, SessionRef]], DiscoveryStats]:
    stats = DiscoveryStats()
    refs: list[tuple[Source, SessionRef]] = []
    seen: set[str] = set()
    for source in sources:
        found_any = False
        try:
            iterator = source.iter_sessions()
            for ref in iterator:
                found_any = True
                stats.logs_found += 1
                unique = f"{ref.source}:{ref.key}"
                if unique in seen:
                    continue
                seen.add(unique)
                if not ref.cwd:
                    stats.skipped_no_project += 1
                    continue
                session_root = find_project_root(ref.cwd)
                if session_root is None:
                    stats.skipped_no_project += 1
                    continue
                if not same_path(session_root, root):
                    stats.skipped_other_project += 1
                    continue
                refs.append((source, ref))
        except Exception:
            stats.parse_errors += 1
            continue
        if found_any:
            stats.sources.append(source.display_name)
    return refs, stats


def _parse_refs(refs: list[tuple[Source, SessionRef]], root: Path, stats: DiscoveryStats) -> list:
    parsed = []
    for source, ref in refs:
        try:
            session = source.parse(ref)
        except Exception:
            stats.parse_errors += 1
            continue
        stats.parse_errors += session.parse_errors
        if session.cwd:
            session_root = find_project_root(session.cwd)
            if session_root is None or not same_path(session_root, root):
                stats.skipped_other_project += 1
                continue
        parsed.append(session)
    stats.sessions_in_project = len(parsed)
    return parsed


def _print_scan_summary(
    root: Path,
    discovery: DiscoveryStats,
    detection,
    changed: list[str],
    before: set[str],
    journal: Journal,
    dry_run: bool,
) -> None:
    parts = [f"{detection.sessions} session(s) in project"]
    skipped = discovery.skipped_no_project + discovery.skipped_other_project
    if skipped:
        parts.append(f"{skipped} skipped")
    if detection.sessions == 0 and discovery.logs_found == 0:
        parts.append("no session logs found")
    print("issuetrail scan: " + ", ".join(parts))
    new = [issue_id for issue_id in changed if issue_id not in before]
    updated = [issue_id for issue_id in changed if issue_id in before]
    verb = "would write" if dry_run else "wrote"
    if new:
        print(f"  new: {', '.join(new)}")
    if updated:
        print(f"  updated: {', '.join(updated)}")
    if not changed:
        print("  no changes")
    print(f"  {verb}: {journal_dir(root)}")
