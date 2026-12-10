# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Regenerate each board's ticket table from the ticket files themselves, and query them.

Every ticket is its own file; a board's ``README.md`` carries a table of them. That table is a
*view*, so it must never be the thing anyone edits: a hand-maintained index drifts from the
files it claims to describe, and re-creates the shared file that one-ticket-one-file exists to
get rid of — two branches closing two tickets collide in it, exactly as they used to collide in
the old single-file boards.

Run it after filing, closing or re-sizing a ticket::

    uv run python docs-dev/todo/index.py

The table is written between the ``tickets:start`` and ``tickets:end`` markers in each board's
``README.md``; everything outside them is prose, and is left alone. ``--check`` writes nothing
and exits non-zero if a table is stale.

A ticket's fields live in YAML front matter, above its ``# <ID> — <headline>`` heading, so this
script reads them with a YAML parser rather than with patterns over prose. ``--where PATH``
lists the open tickets whose ``where`` names that file or directory — the question to ask
before editing one::

    uv run python docs-dev/todo/index.py --where src/confarg/_parse_env.py

Regenerating is the smaller half. The script also *validates* what it reads, because the rules
in ``README.md`` are otherwise enforced by nobody: a ticket whose filename disagrees with its
heading, a board holding another board's prefix, a missing, unknown or misspelled field, a bug
ticket with no reproduction, two tickets claiming one ID — which is not hypothetical, REF-26 was
issued twice and went unnoticed because the duplicates sat in different sections of one long
file — a ``where`` naming a file or symbol that no longer exists, a ``blocked_by`` naming a
ticket that is no longer open, or that closes a cycle of them, and a bug ticket that does not say
which revision introduced the bug.

The tables are sorted in *work order*, not by ID, and ``--next`` prints the head of that order
across every board::

    uv run python docs-dev/todo/index.py --next

A ticket only an exotic configuration reaches carries ``exotic: true`` and is ``minor`` at most;
``--exotic`` lists them, for the review that refuses, documents or keeps each. ``--release``
lists what still stands between the boards and a first release, and exits non-zero while
anything does.

The order is computed, never stored: a ticket carries its own ``severity``, and inherits the
highest severity of every ticket it transitively blocks, so a refactor blocking a critical bug
sorts as critical. A stored priority would go stale the moment *another* ticket gained a
blocker, which is the same drift a hand-maintained table suffers.

Validation *gates* the rewrite: when anything is wrong, every table is left exactly as it was
and the run exits non-zero. A table written beside an error is a table missing the row of a
ticket that is still open, which is the drift this script exists to prevent.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import graphlib
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

TODO = Path(__file__).resolve().parent
#: What a ``where`` path is relative to.
ROOT = TODO.parents[1]

#: Boards carrying effort, risk, impact and severity. ``questions`` is exempt: a question is
#: answered, not implemented, so there is nothing to size.
SIZED = ("bugs", "features", "refactors")
BOARDS = (*SIZED, "questions")
PREFIXES = {"bugs": "BUG", "features": "FEAT", "refactors": "REF", "questions": "Q"}

EFFORTS = ("S", "M", "L", "XL")
RISKS = ("low", "medium", "high")
IMPACTS = ("none", "behavior", "api", "config")
#: Highest first, which is the order the work order reads them in.
SEVERITIES = ("critical", "major", "minor", "trivial")

#: The front matter keys only a sized board may carry.
SIZING = ("effort", "risk", "impact", "severity", "needs_design", "exotic")
#: The rungs a ticket only an exotic configuration reaches may not carry.
ABOVE_MINOR = ("critical", "major")
KEYS = ("filed", "where", *SIZING, "inferred", "blocked_by", "introduced_by")

#: The day bug tickets started naming their origin. One filed since must carry ``introduced_by``;
#: an older one gains it when a sweep reaches it.
ORIGIN_SINCE = datetime.date(2026, 10, 7)

#: The agent-facing files are ``.gitignore``d, so they exist in a contributor's checkout but not
#: in the repository: a ``where`` naming one is not checked against the working tree.
UNVERSIONED = ("AGENTS.md", "CLAUDE.md", "docs-agents/")

START = "<!-- tickets:start -->"
END = "<!-- tickets:end -->"

_HEADING = re.compile(r"^# ((?:BUG|FEAT|REF|Q)-\d+) — (.+)$")
_TICKET_ID = re.compile(r"(?:BUG|FEAT|REF|Q)-\d+")
#: A revision is named by the ticket it closed or the PR that merged it: both survive a rebase
#: and a squash merge, which rewrite its commit ID.
_ORIGIN = re.compile(r"(?:BUG|FEAT|REF|Q|PR)-\d+")
_FENCE = re.compile(r"^\s*(?:`{3,}|~{3,})")
_GLOB = re.compile(r"[*?\[]")


@dataclass(frozen=True)
class Ticket:
    """One ticket file, parsed into the columns its board's table shows and the fields queried."""

    number: int
    tid: str
    headline: str
    effort: str
    risk: str
    impact: str
    severity: str
    exotic: bool
    filename: str
    board: str
    where: tuple[str, ...]
    blocked_by: tuple[str, ...]
    introduced_by: tuple[str, ...]


def _front(where: str, text: str, errors: list[str]) -> tuple[dict[str, object], list[str]] | None:
    """Return a ticket's front matter and the lines after it, or None if it has no readable one."""
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        errors.append(f"{where}: must open with front matter between two '---' lines")
        return None
    end = lines.index("---", 1)
    try:
        meta = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as exc:
        errors.append(f"{where}: front matter is not valid YAML: {exc}")
        return None
    if not isinstance(meta, dict):
        errors.append(f"{where}: front matter must be a mapping of keys to values")
        return None
    return meta, lines[end + 1 :]


def _strings(where: str, key: str, value: object, errors: list[str]) -> tuple[str, ...]:
    """Return ``value`` as a tuple of strings, or report that it is not a list of them."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        errors.append(f"{where}: {key} must be a list of strings")
        return ()
    return tuple(value)


def _check_where(where: str, entries: tuple[str, ...], errors: list[str]) -> None:
    """Check that each ``where`` entry names a path, and a symbol, that still exist."""
    for entry in entries:
        path, _, symbol = entry.partition("::")
        if path.startswith(("/", "../")) or "\\" in path:
            errors.append(f"{where}: where entry {entry!r} must be a repository-root path with '/' separators")
        elif path.startswith(UNVERSIONED):
            continue
        elif _GLOB.search(path):
            if not any(ROOT.glob(path.rstrip("/"))):
                errors.append(f"{where}: where entry {entry!r} matches no file; was it moved?")
        elif not (ROOT / path).exists():
            errors.append(f"{where}: where entry {entry!r} names a path that does not exist; was it moved?")
        elif symbol:
            target = ROOT / path
            text = target.read_text(encoding="utf-8") if target.is_file() else ""
            if not re.search(rf"(?<![\w.]){re.escape(symbol)}\b", text):
                errors.append(f"{where}: where entry {entry!r} names a symbol {path} no longer holds; was it renamed?")


def _check_fields(where: str, board: str, meta: dict[str, object], errors: list[str]) -> None:
    """Validate the front matter keys against the board's rules; ``where`` is checked apart."""
    errors.extend(f"{where}: unknown front matter key {key!r}" for key in meta if key not in KEYS)
    filed = meta.get("filed")
    if not isinstance(filed, datetime.date) or isinstance(filed, datetime.datetime):
        errors.append(f"{where}: filed must be a date, YYYY-MM-DD")
    flags = ("needs_design", "inferred", "exotic")
    errors.extend(f"{where}: {key} must be true or false" for key in flags if not isinstance(meta.get(key, True), bool))
    _check_origin(where, board, filed, meta.get("introduced_by"), errors)

    if board not in SIZED:
        errors.extend(
            f"{where}: {board}/ is exempt from sizing, so it must not carry {key}" for key in SIZING if key in meta
        )
        return
    for key, allowed in (("effort", EFFORTS), ("risk", RISKS), ("impact", IMPACTS), ("severity", SEVERITIES)):
        if key not in meta:
            errors.append(f"{where}: missing {key}")
        elif meta[key] not in allowed:
            errors.append(f"{where}: {key} is {meta[key]!r}, expected one of {', '.join(allowed)}")
    if meta.get("exotic") is True and meta.get("severity") in ABOVE_MINOR:
        errors.append(f"{where}: an exotic ticket is minor at most, and this one is {meta['severity']}")


def _check_origin(where: str, board: str, filed: object, origin: object, errors: list[str]) -> None:
    """Check ``introduced_by``: bugs only, required since ``ORIGIN_SINCE``, IDs or ``unknown``."""
    if board != "bugs":
        if origin is not None:
            errors.append(f"{where}: only a bug has an origin, so {board}/ must not carry introduced_by")
    elif origin is None:
        if isinstance(filed, datetime.date) and filed >= ORIGIN_SINCE:
            errors.append(f"{where}: missing introduced_by; name the revision that introduced the bug, or unknown")
    elif origin != "unknown" and not (
        isinstance(origin, list) and origin and all(isinstance(o, str) and _ORIGIN.fullmatch(o) for o in origin)
    ):
        errors.append(f"{where}: introduced_by must be a list of ticket IDs and PR-<n> numbers, or unknown")


def _parse(path: Path, board: str, errors: list[str]) -> Ticket | None:
    """Parse one ticket file, appending to ``errors`` and returning None if it is malformed."""
    where = f"{board}/{path.name}"
    front = _front(where, path.read_text(encoding="utf-8"), errors)
    if front is None:
        return None
    meta, lines = front
    # One blank line may part the front matter from the heading, as a Markdown linter wants one
    # before a heading.
    if lines[:1] == [""]:
        lines = lines[1:]

    heading = _HEADING.match(lines[0]) if lines else None
    if heading is None:
        errors.append(
            f"{where}: the line after the front matter, or after one blank line, must read '# <ID> — <headline>'",
        )
        return None
    tid, headline = heading.group(1), heading.group(2)
    prefix, _, number = tid.partition("-")
    if prefix != PREFIXES[board]:
        errors.append(f"{where}: {tid} carries the {prefix} prefix, but this board issues {PREFIXES[board]}")
        return None
    if not path.name.startswith(f"{tid}-"):
        errors.append(f"{where}: filename does not start with '{tid}-', so the heading and the file disagree")
        return None

    _check_fields(where, board, meta, errors)
    entries = _strings(where, "where", meta.get("where", []), errors)
    _check_where(where, entries, errors)
    blocked_by = _strings(where, "blocked_by", meta.get("blocked_by", []), errors)
    origin = meta.get("introduced_by", [])
    introduced_by = tuple(map(str, origin)) if isinstance(origin, list) else (str(origin),)
    if board == "bugs" and not any(_FENCE.match(line) for line in lines):
        errors.append(f"{where}: a bug ticket ends with a reproduction, and this one has no fenced block")

    return Ticket(
        number=int(number),
        tid=tid,
        headline=headline,
        effort=str(meta.get("effort", "")),
        risk=str(meta.get("risk", "")),
        impact=str(meta.get("impact", "")),
        severity=str(meta.get("severity", "")),
        exotic=meta.get("exotic") is True,
        filename=path.name,
        board=board,
        where=entries,
        blocked_by=blocked_by,
        introduced_by=introduced_by,
    )


def _collect(board: str, errors: list[str]) -> list[Ticket]:
    """Return a board's tickets, sorted by ID, which is filing order."""
    folder = TODO / board
    if not folder.is_dir():
        errors.append(f"{board}/: no such board folder")
        return []

    tickets = [
        ticket
        for path in sorted(folder.glob("*.md"))
        if path.name != "README.md"
        for ticket in (_parse(path, board, errors),)
        if ticket is not None
    ]

    seen: dict[str, str] = {}
    for ticket in tickets:
        if ticket.tid in seen:
            errors.append(f"{board}/: {ticket.tid} is claimed by both {seen[ticket.tid]} and {ticket.filename}")
        seen[ticket.tid] = ticket.filename

    tickets.sort(key=lambda t: t.number)
    return tickets


def _check_blockers(tickets: list[Ticket], errors: list[str]) -> None:
    """Check that every ``blocked_by`` names another ticket that is still open, on any board."""
    open_ids = {ticket.tid for ticket in tickets}
    for ticket in tickets:
        where = f"{ticket.board}/{ticket.filename}"
        for blocker in ticket.blocked_by:
            if not _TICKET_ID.fullmatch(blocker):
                errors.append(f"{where}: blocked_by entry {blocker!r} is not a ticket ID")
            elif blocker == ticket.tid:
                errors.append(f"{where}: a ticket cannot be blocked by itself")
            elif blocker not in open_ids:
                errors.append(f"{where}: blocked by {blocker}, which is no longer open; drop it from blocked_by")


@dataclass(frozen=True)
class _Severity:
    """A ticket's effective severity, and the ticket it comes from: itself, or one it blocks."""

    rank: int
    origin: str

    def label(self, tid: str) -> str:
        """Spell it for a table cell: the rung, and where it was inherited from if not ``tid``."""
        if self.rank == len(SEVERITIES):
            return ""
        rung = SEVERITIES[self.rank]
        return rung if self.origin == tid else f"{rung} (via {self.origin})"


def _effective(tickets: list[Ticket], errors: list[str]) -> dict[str, _Severity]:
    """Return each ticket's effective severity: its own, or a higher one it blocks, transitively.

    A question has no severity of its own and only ever inherits one; with nothing to inherit it
    ranks after ``trivial``. A ``blocked_by`` cycle is reported, and the tickets then keep their
    own severity, since a cycle leaves no order to inherit along.
    """
    unranked = len(SEVERITIES)
    own = {
        t.tid: _Severity(SEVERITIES.index(t.severity) if t.severity in SEVERITIES else unranked, t.tid) for t in tickets
    }
    graph = {t.tid: [b for b in t.blocked_by if b in own and b != t.tid] for t in tickets}
    try:
        # Blockers come before the tickets they block; reversed, every dependent is settled
        # before the blocker that inherits from it.
        order = list(graphlib.TopologicalSorter(graph).static_order())
    except graphlib.CycleError as exc:
        errors.append(f"blocked_by forms a cycle: {' -> '.join(exc.args[1])}")
        return own
    dependents: dict[str, list[str]] = {tid: [] for tid in own}
    for tid, blockers in graph.items():
        for blocker in blockers:
            dependents[blocker].append(tid)
    effective = dict(own)
    for tid in reversed(order):
        effective[tid] = min([own[tid], *(effective[d] for d in dependents[tid])], key=lambda s: s.rank)
    return effective


def _severity_cell(ticket: Ticket, effective: dict[str, _Severity]) -> str:
    """Spell a ticket's effective severity, marked when only an exotic configuration reaches it."""
    label = effective[ticket.tid].label(ticket.tid)
    return f"{label}, exotic" if ticket.exotic else label


def _work_order(ticket: Ticket, effective: dict[str, _Severity]) -> tuple[int, bool, int, int, int]:
    """Sort key: most severe first, unblocked before blocked, cheapest first, then filing order."""
    effort = EFFORTS.index(ticket.effort) if ticket.effort in EFFORTS else len(EFFORTS)
    return (effective[ticket.tid].rank, bool(ticket.blocked_by), effort, ticket.number, BOARDS.index(ticket.board))


def _table(board: str, tickets: list[Ticket], effective: dict[str, _Severity]) -> str:
    """Render a board's tickets as a markdown table, in work order."""
    if not tickets:
        return "*No open tickets.*"
    ordered = sorted(tickets, key=lambda t: _work_order(t, effective))
    leads = [
        f"| [{t.tid} — {t.headline}]({t.filename}) | {_severity_cell(t, effective)} | {', '.join(t.blocked_by)} |"
        for t in ordered
    ]
    if board not in SIZED:
        return "\n".join(["| Ticket | Severity | Blocked by |", "|---|---|---|", *leads])
    rows = [f"{lead} {t.effort} | {t.risk} | {t.impact} |" for lead, t in zip(leads, ordered, strict=True)]
    header = "| Ticket | Severity | Blocked by | Effort | Risk | Impact |"
    if board != "bugs":
        return "\n".join([header, "|---|---|---|---|---|---|", *rows])
    # Bugs from one revision share a cell value, so a reader scanning the column sees them together.
    rows = [f"{row} {', '.join(t.introduced_by)} |" for row, t in zip(rows, ordered, strict=True)]
    return "\n".join([f"{header} Introduced by |", "|---|---|---|---|---|---|---|", *rows])


def _rewrite(readme: Path, table: str, errors: list[str]) -> str | None:
    """Return the README with its table replaced, or None if its markers are missing."""
    text = readme.read_text(encoding="utf-8")
    start, end = text.find(START), text.find(END)
    if start == -1 or end == -1 or end < start:
        errors.append(f"{readme.parent.name}/README.md: needs a '{START}' … '{END}' pair around its table")
        return None
    return f"{text[: start + len(START)]}\n\n{table}\n\n{text[end:]}"


@dataclass(frozen=True)
class _Board:
    """One board's README, and the text its ticket files say that README should hold."""

    name: str
    readme: Path
    updated: str
    count: int


def _plan(board: str, tickets: list[Ticket], effective: dict[str, _Severity], errors: list[str]) -> _Board | None:
    """Return what one board's README should hold, or None if it cannot be read."""
    readme = TODO / board / "README.md"
    if not readme.is_file():
        errors.append(f"{board}/README.md: missing")
        return None

    updated = _rewrite(readme, _table(board, tickets, effective), errors)
    return None if updated is None else _Board(board, readme, updated, len(tickets))


def _touches(entry: str, query: str) -> bool:
    """Whether a ``where`` entry names ``query``, a directory holding it, or a file inside it."""
    path = entry.partition("::")[0].rstrip("/")
    return (
        path == query
        or query.startswith(f"{path}/")
        or path.startswith(f"{query}/")
        or (_GLOB.search(path) is not None and fnmatch.fnmatchcase(query, path))
    )


def _query(tickets: list[Ticket], queries: list[str], errors: list[str]) -> int:
    """Print the open tickets whose ``where`` touches any of ``queries``."""
    wanted = [query.replace("\\", "/").removeprefix("./").rstrip("/") for query in queries]
    _utf8_stdout()
    for ticket in sorted(tickets, key=lambda t: (BOARDS.index(t.board), t.number)):
        hits = [entry for entry in ticket.where if any(_touches(entry, query) for query in wanted)]
        if hits:
            print(f"{ticket.board}/{ticket.filename}")
            print(f"  {ticket.tid} — {ticket.headline}")
            print("".join(f"  where: {entry}\n" for entry in hits), end="")
    _warn(errors)
    return 0


def _listing(tickets: list[Ticket], effective: dict[str, _Severity]) -> None:
    """Print ``tickets`` in work order, numbered, each with its severity, effort and file."""
    _utf8_stdout()
    for position, ticket in enumerate(sorted(tickets, key=lambda t: _work_order(t, effective)), start=1):
        severity = _severity_cell(ticket, effective) or "no severity"
        facts = [severity, ticket.effort, f"{ticket.board}/{ticket.filename}"]
        print(f"{position:>2}. {ticket.tid} — {ticket.headline}")
        print(f"    {' · '.join(fact for fact in facts if fact)}")


def _next(tickets: list[Ticket], effective: dict[str, _Severity], count: int, errors: list[str]) -> int:
    """Print the first ``count`` unblocked tickets across every board, in work order."""
    ready = sorted((t for t in tickets if not t.blocked_by), key=lambda t: _work_order(t, effective))
    _listing(ready[:count], effective)
    _warn(errors)
    return 0


def _exotic(tickets: list[Ticket], effective: dict[str, _Severity], errors: list[str]) -> int:
    """Print the tickets only an exotic configuration reaches: what a reach review goes through."""
    _listing([t for t in tickets if t.exotic], effective)
    _warn(errors)
    return 0


def _release(tickets: list[Ticket], effective: dict[str, _Severity], errors: list[str]) -> int:
    """Print what stands before a first release, and return 1 while anything does.

    That is every open bug above ``minor``, and every ticket on any board such a bug waits
    for, following ``blocked_by`` transitively.
    """
    by_id = {t.tid: t for t in tickets}
    pending = [t.tid for t in tickets if t.board == "bugs" and t.severity in ABOVE_MINOR]
    held: set[str] = set()
    while pending:
        tid = pending.pop()
        if tid not in held and tid in by_id:
            held.add(tid)
            pending.extend(by_id[tid].blocked_by)
    standing = [t for t in tickets if t.tid in held]
    _listing(standing, effective)
    if not standing:
        print("No open bug above minor: the boards hold nothing before a release.")
    _warn(errors)
    return 1 if standing else 0


def _utf8_stdout() -> None:
    """Headlines carry an em dash, which a Windows pipe would otherwise encode in its code page."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")


def _warn(errors: list[str]) -> None:
    """A stale entry elsewhere on a board must not hide a query's answer, nor go unseen."""
    for error in errors:
        print(f"warning: {error}", file=sys.stderr)


def _answer(
    args: argparse.Namespace,
    tickets: list[Ticket],
    effective: dict[str, _Severity],
    errors: list[str],
) -> int | None:
    """Run the query ``args`` asks for and return its exit code, or None when it asks for none."""
    if args.where:
        return _query(tickets, args.where, errors)
    if args.next is not None:
        return _next(tickets, effective, args.next, errors)
    if args.exotic:
        return _exotic(tickets, effective, errors)
    if args.release:
        return _release(tickets, effective, errors)
    return None


def main(argv: list[str]) -> int:
    """Regenerate every board table, check them with ``--check``, or query them with one of the listing flags."""
    parser = argparse.ArgumentParser(prog="index.py", description="Regenerate, check or query the ticket boards.")
    parser.add_argument("--check", action="store_true", help="write nothing; exit non-zero on a stale table")
    parser.add_argument("--where", nargs="+", metavar="PATH", help="list the open tickets touching PATH")
    parser.add_argument(
        "--next",
        nargs="?",
        const=10,
        type=int,
        metavar="N",
        help="list the first N (10) unblocked tickets in work order",
    )
    parser.add_argument("--exotic", action="store_true", help="list the tickets only an exotic configuration reaches")
    parser.add_argument("--release", action="store_true", help="list what stands before a release; non-zero if any")
    args = parser.parse_args(argv)

    # Every board is read and validated before anything is written.  A ticket `_parse` rejects is
    # dropped by `_collect`, so a table generated beside an error is a table missing the row of a
    # ticket that is still open -- the drift this script exists to prevent, produced by the script
    # itself (BUG-36).  Validation therefore gates the rewrite instead of running beside it.
    errors: list[str] = []
    boards = {board: _collect(board, errors) for board in BOARDS}
    tickets = [ticket for board in BOARDS for ticket in boards[board]]
    _check_blockers(tickets, errors)
    effective = _effective(tickets, errors)
    listed = _answer(args, tickets, effective, errors)
    if listed is not None:
        return listed

    plans = [plan for board in BOARDS for plan in (_plan(board, boards[board], effective, errors),) if plan is not None]
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        print("error: no table was rewritten; fix the error(s) above and rerun", file=sys.stderr)
        return 1

    stale: list[str] = []
    for plan in plans:
        if plan.updated == plan.readme.read_text(encoding="utf-8"):
            print(f"{plan.name}/: {plan.count} ticket(s), table up to date")
        elif args.check:
            stale.append(plan.name)
            print(f"{plan.name}/: {plan.count} ticket(s), TABLE STALE")
        else:
            plan.readme.write_text(plan.updated, encoding="utf-8", newline="\n")
            print(f"{plan.name}/: {plan.count} ticket(s), table rewritten")

    if stale:
        print(f"error: rerun 'uv run python docs-dev/todo/index.py' to refresh: {', '.join(stale)}", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
