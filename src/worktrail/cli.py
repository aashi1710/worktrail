"""Command-line interface for worktrail."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .detect import process_sessions
from .gating import find_project_root, journal_dir, same_path
from .journal import Journal
from .search import search as search_journal
from .sources import AGENT_CHOICES, auto_sources, create_source
from .sources.base import SessionRef, Source
from .state import State
from .trail import Trail, read_text


def _write(text: str) -> None:
    """Write to stdout, replacing characters the console cannot encode."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None)
        if not encoding:
            raise
        cleaned = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        sys.stdout.write(cleaned)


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
        prog="worktrail",
        description="Keep a compact trail of what your coding agent did: issues, threads, files.",
    )
    parser.add_argument("--version", action="version", version=f"worktrail {__version__}")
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

    show = subparsers.add_parser("show", help="print one issue or thread")
    show.add_argument("issue", help="issue or thread id, e.g. ISS-014 or THR-003")
    show.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")

    map_cmd = subparsers.add_parser("map", help="show the thread/file/issue map")
    map_cmd.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    map_cmd.add_argument(
        "--mermaid", action="store_true", help="print a Mermaid flowchart instead of a tree"
    )
    map_cmd.add_argument("--ascii", action="store_true", help="never use Unicode glyphs")

    path_cmd = subparsers.add_parser("path", help="history of one file across threads")
    path_cmd.add_argument("file", help="file path or basename, e.g. src/app.py")
    path_cmd.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    path_cmd.add_argument("--ascii", action="store_true", help="never use Unicode glyphs")

    diff_cmd = subparsers.add_parser("diff", help="what one thread changed")
    diff_cmd.add_argument("thread", help="thread id, e.g. THR-003")
    diff_cmd.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    diff_cmd.add_argument("--ascii", action="store_true", help="never use Unicode glyphs")

    search_cmd = subparsers.add_parser("search", help="search issues, threads, and files")
    search_cmd.add_argument("query", help="text to search for")
    search_cmd.add_argument("--path", type=Path, default=None, help="project path (default: cwd)")
    search_cmd.add_argument(
        "--type",
        choices=("all", "issue", "thread", "file"),
        default="all",
        help="what to search (default: all)",
    )
    search_cmd.add_argument("--status", default=None, help="filter by status (e.g. open, fixed)")
    search_cmd.add_argument("--json", action="store_true", help="print matches as JSON")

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
    if args.command == "map":
        return cmd_map(args)
    if args.command == "path":
        return cmd_path(args)
    if args.command == "diff":
        return cmd_diff(args)
    if args.command == "search":
        return cmd_search(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    parser.print_help()
    return 2


def cmd_scan(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        if not args.quiet:
            print("worktrail: no project root found (nothing written)")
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
    trail = Trail(root)
    trail.build(parsed, detection.links, journal)
    changed = journal.save(dry_run=args.dry_run, threads=trail.index_lines())
    trail.save(dry_run=args.dry_run, journal=journal)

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
        _print_scan_summary(
            root, discovery, detection, changed, before, journal, trail, args.dry_run
        )
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    journal = Journal(root)
    _write(journal.read_index())
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    raw = args.issue.strip()
    if re.fullmatch(r"(?:THR-)?\d+", raw, re.IGNORECASE) and raw.upper().startswith("THR"):
        thread_id = f"THR-{int(raw.split('-')[-1]):03d}"
        trail = Trail(root)
        if not trail.find(thread_id):
            print(f"worktrail: {thread_id} not found", file=sys.stderr)
            return 1
        text = read_text(trail.threads_dir / f"{thread_id}.md")
        if not text:
            print(f"worktrail: {thread_id} has no file on disk", file=sys.stderr)
            return 1
        _write(text)
        if not text.endswith("\n"):
            _write("\n")
        return 0

    match = re.fullmatch(r"(?:ISS-)?(\d+)", raw, re.IGNORECASE)
    if not match:
        print(f"worktrail: invalid id {args.issue!r}", file=sys.stderr)
        return 2
    issue_id = f"ISS-{int(match.group(1)):03d}"
    journal = Journal(root)
    issue = journal.find(issue_id)
    if issue is None:
        print(f"worktrail: {issue_id} not found", file=sys.stderr)
        return 1
    _write(issue.text)
    if not issue.text.endswith("\n"):
        _write("\n")
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    output = Trail(root).render_map(mermaid=args.mermaid, unicode=False if args.ascii else None)
    _write(output + "\n")
    return 0


def cmd_path(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    output = Trail(root).render_path(args.file, unicode=False if args.ascii else None)
    if output is None:
        print(f"worktrail: no thread touched {args.file!r}", file=sys.stderr)
        return 1
    _write(output + "\n")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    match = re.fullmatch(r"(?:THR-)?(\d+)", args.thread.strip(), re.IGNORECASE)
    if not match:
        print(f"worktrail: invalid thread id {args.thread!r}", file=sys.stderr)
        return 2
    thread_id = f"THR-{int(match.group(1)):03d}"
    output = Trail(root).render_diff(thread_id, unicode=False if args.ascii else None)
    if output is None:
        print(f"worktrail: {thread_id} not found", file=sys.stderr)
        return 1
    _write(output + "\n")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found", file=sys.stderr)
        return 1
    query = args.query.strip()
    if not query:
        print("worktrail: search query cannot be empty", file=sys.stderr)
        return 2
    matches = search_journal(root, query, kind=args.type, status=args.status)
    if args.json:
        payload = {"query": query, "matches": [item.to_dict() for item in matches]}
        _write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        return 0
    if not matches:
        print(f"worktrail: no matches for {query!r}")
        return 0
    for item in matches:
        if item.kind == "file":
            line = f"[file] {item.id}  {item.detail}"
        else:
            status = f" {item.status}" if item.status else ""
            detail = f"  {item.detail}" if item.detail else ""
            line = f"[{item.kind}] {item.id}{status}  {item.title}{detail}"
        _write(line + "\n")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    root = find_project_root(args.path or Path.cwd())
    if root is None:
        print("worktrail: no project root found")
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
    print(f"Threads: {len(Trail(root).threads)}")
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
    trail: Trail,
    dry_run: bool,
) -> None:
    parts = [f"{detection.sessions} session(s) in project"]
    skipped = discovery.skipped_no_project + discovery.skipped_other_project
    if skipped:
        parts.append(f"{skipped} skipped")
    if detection.sessions == 0 and discovery.logs_found == 0:
        parts.append("no session logs found")
    print("worktrail scan: " + ", ".join(parts))
    new = [issue_id for issue_id in changed if issue_id not in before]
    updated = [issue_id for issue_id in changed if issue_id in before]
    verb = "would write" if dry_run else "wrote"
    if new:
        print(f"  new issues: {', '.join(new)}")
    if updated:
        print(f"  updated issues: {', '.join(updated)}")
    if trail.threads:
        print(f"  threads: {len(trail.threads)}")
    if not changed:
        print("  no issue changes")
    print(f"  {verb}: {journal_dir(root)}")
