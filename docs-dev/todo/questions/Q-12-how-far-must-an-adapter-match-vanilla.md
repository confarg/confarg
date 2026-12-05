---
filed: 2026-11-14
where:
  - src/confarg/_parse_cli.py::_parse_cli  # the host_parsed branches and the host_binds_run question
  - src/confarg/cli/_merge_tail.py::_merge_from_argv  # binds_runs, binds_equals_runs, _require_argv_spells
  - src/confarg/cli/_build.py::bound_runs  # what registration tells the loop the host bound
  - src/confarg/cli/argparse/_register.py  # _RefusingBareAction, _ExpressionTolerantChoices
  - src/confarg/cli/_clicklike/_options.py::_install_bare_filter  # the one argv rewrite click and typer already run
  - src/confarg/cli/cyclopts/_context.py::_merge_app  # the pre-parse scans, then app.parse_args
  - docs-dev/architecture/design-decisions/divergence-leans-to-the-backend.md
---

# Q-12 — How far must an adapter match vanilla?

Two parsers read one argv on every adapter: the host framework parses it with the flags confarg registered, then vanilla's loop reads it again in `host_parsed` mode ([argv is the only writer](../../architecture/cli-adapters/model.md#argv-is-the-only-writer)).
[Cross-channel parity](../../architecture/invariants.md#cross-channel-parity) asks both to mean the same thing, down to who words a refusal.
A review of two months of tickets counted 64 of 305 bugs as argv/adapter parity or host quirks; REF-72 collapsed the stream, but what still arrives is about which tokens the host bound and what it was told at registration: open BUG-96, BUG-113, BUG-181, BUG-332, BUG-333, BUG-346, recently closed BUG-345, BUG-347, BUG-349, and Q-10.
Each fix adds a per-host seam (`binds_runs`, `binds_equals_runs`, `_RefusingBareAction`, `refuse_bare_occurrences`, the bare filter, the choice gates).
The question is which bar the adapters are held to.

## Today

```python
@dataclass
class T:
    host: str = "x"
    pair: tuple[int, int] = (0, 0)
    xs: list[int] = field(default_factory=list)
```

Run 2026-11-14 (Python 3.12, click 8.5.1, typer 0.28.0, cyclopts 5.3.3), each adapter on a host command with the parameters named; a cell is the error, or the host's own binding then `merge_*`'s dict:

| argv (host params) | vanilla | argparse | click and typer | cyclopts |
|---|---|---|---|---|
| `--host` (none), BUG-96 | `Missing value for '--host'` | exit 2, `argument --host: expected one argument` | exit 2, `Option '--host' requires an argument.` | exit 2, `Parameter --host requires an argument.` |
| `--pair [1,2] 3` (none), BUG-346 | `Unexpected positional argument: '3'` | same as vanilla | `{'pair': [1, 2]}`, the `3` dropped | same as vanilla |
| `-- --host y` (`rest`), BUG-332 | no host | `rest=['--host','y']` and `{'host': 'y'}` | `rest=['--host','y']` and `{'host': 'y'}` | a host cannot add a positional |
| `--name --host y` (`--name`, `rest`), BUG-332 | no host | exit 2, `argument --name: expected one argument` | `name='--host'`, `rest=['y']` and `{'host': 'y'}` | as above |
| `--xs 1 a.txt` (`rest`), unfiled | `{'xs': [1, 'a.txt']}` | `rest=[]` and the same dict | `rest=['a.txt']` and `{'xs': [1, 'a.txt']}` | as above |

The last row is a fourth mechanism of BUG-332 found while writing this question: click binds one token per occurrence of a `multiple=True` flag, so `a.txt` is the host's positional, and the loop continues the run over it, so it is confarg's too.

## What is already recorded

- [Cross-channel parity](../../architecture/invariants.md#cross-channel-parity) and [adapter output equals vanilla output](../../architecture/invariants.md#adapter-output-equals-vanilla-output): every divergence needs a reason and approval.
  Option A is this as written.
- [A divergence leans towards the backend's own idiom](../../architecture/design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom): "the flag keeps answering as the host framework's own arguments answer, so confarg's arguments blend in with the host application's own", and "the refusal a user meets is the one their host framework raises at its own arguments".
  The second sentence is C's premise; the first is what B gives up.
- [Adapters instead of an own CLI framework](../../architecture/design-decisions/adapters-not-a-cli-framework.md): "configuration files are the primary interface, so a rich CLI UX is a secondary goal".
  It leans towards B and C.
- [A flag that stands bare](../../architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare) rejects "a pre-parse scan of argv" for argparse, because "the one place confarg could scan before the parse is `populate_parser`", and because the scan would refuse ahead of an earlier `--help`.
  B's experiment below shows the first premise no longer holds; the `--help` order is kept by reading up to the first help flag, as `cyclopts._context._before_eager_flag` does.
- No note rejects B or D outright, or approves a whole class of divergences as C would.

## The options

- **A, full parity, the status quo.**
  Every divergence is a bug; BUG-332 and BUG-346 need the loop to learn each host's arity and `--` (click's `Option.nargs`, argparse's action `nargs`), BUG-96 and BUG-181 a refusal scan or a widened gate per host.
  Tickets: all six stay open and are fixed one by one, each adding a seam to `_merge_tail.py`, `_build.py` and the host's package; tests per host.
  User loses: nothing; the maintainer keeps paying the stream.
- **B, the host lists, confarg reads.**
  The adapter keeps registering for `--help` and completion, but the host never sees confarg's tokens, so it never binds, counts or validates them.
  - **B1, the host passes them through** (argparse `parse_known_args`, click `ignore_unknown_options` + `allow_extra_args`, a cyclopts catch-all `*tokens`): **not feasible**.
    A flag the host does not parse is one it cannot list (argparse would need an epilog), and the host cannot know a value's arity: `--host x a.txt` gave argparse `files=['x', 'a.txt']`, click `files=('--host', 'x', 'a.txt')`, cyclopts `tokens=('--host', 'x', 'a.txt')`.
  - **B2, confarg reads first**: the parse is wrapped so vanilla's loop partitions argv, and the host parses only the tokens confarg does not take; refusals stay in `merge_*`, in vanilla's order.
    Feasible on all four by experiment (below); click, typer and cyclopts already rewrite the argv their parser sees (`drop_bare_occurrences`), so this widens an existing seam.
  Tickets under B2: BUG-332 fixed (`--` ends the partition; `--name --host y` becomes the host's `--name` refusal, `--name=--host` still works), BUG-346 and the unfiled row fixed, BUG-96 and BUG-181 fixed with confarg's wording (no host check runs), BUG-333 fixed (one reader, vanilla's order), BUG-113 unchanged (its help half is Q-10's).
  Six approved divergences go, since each exists because the host binds: click's list spelling and whole-value token, argparse's `=` run, click's multi-file `--config`, the clicklike `--help --config` refusal, and the dashed-value one.
  User loses: on click and typer, confarg's flags stop binding click's way: `--xs 1 a.txt` gives `a.txt` to `xs`, not to the app's positional (today it goes to both); a host reading its own parse result sees no confarg values (today it sees values nobody reads).
  Code (inferred, from module sizes): removes `binds_runs`, `binds_equals_runs`, `_host_binds_run`, `bound_runs`, `_binds_a_run`, `_RefusingBareAction`, `refuse_bare_occurrences` and `drop_bare_occurrences` (`cli/_argv.py`, 106 lines), the three choice gates, cyclopts' `allow_repeating`, and `_require_argv_spells` with the `argv=` mismatch limitation, since the hook sees the argv the host parses.
  The argv-scanned registration (`build_dynamic_flags` and its scans, about 550 of `_build.py`'s 2014 lines) would only serve help and completion, so it could go or shrink, a choice that meets Q-10.
  Adds a partition entry to `_parse_cli.py` (the loop already knows what it consumed), an instance-wrapped `parse_known_args` in `cli/argparse/`, and a completion stand-down.
- **C, parity of the result for what the host accepts.**
  For every argv the host accepts, the merged dict equals vanilla's; what the host refuses, and how it words it (missing value, choices, arity, ordering), is the host's and documented as one rule in `invariants.md`.
  Tickets: BUG-96, BUG-181, BUG-333 close as accepted limitations; BUG-332, BUG-346 and the unfiled row stay (the host accepts those argvs and the result differs), so `binds_runs`-style seams keep coming; BUG-113 unchanged.
  User loses: a caller of `load()` catching `ConfargError` gets a process exit on the adapters for invalid input.
  Code: little removed (`_RefusingBareAction`, the scalar half of `refuse_bare_occurrences`); the choice gates stay, since `${...}` is valid input.
- **D, fewer hosts.**
  cyclopts is named in 15 bug headlines, argparse in 8, click and typer in 7, but among the six open tickets it stands alone only in BUG-96's `--host --help` (it shows help): it matches vanilla in BUG-346 and BUG-333 rows 1 to 3, and BUG-332 could not be set up on it.
  Dropping cyclopts (`cli/cyclopts/`, about 500 lines) closes nothing open; dropping click and typer (`cli/click/`, `cli/typer/`, `cli/_clicklike/`, about 1000 lines) closes BUG-346, the click half of BUG-332 and the unfiled row.
  User loses: the dropped framework entirely; confarg has not shipped, so no migration is owed.
  It combines with any of A to C, and it weighs [FEAT-41](../features/FEAT-41-a-tyro-adapter.md), a fifth host, the other way.

## B2 by experiment

Scratch scripts, a stand-in partition with a hard-coded arity per flag in place of vanilla's loop:

- **argparse**: flags registered as today, `parser.parse_known_args` replaced on the instance.
  `--help` lists `[--host STR] [--xs [INT ...]]`; `--host x a.txt` gives `files=['a.txt']`; `-- --host y` gives `files=['--host', 'y']`; a subparser's wrapper is reached, since `_SubParsersAction` calls `subparser.parse_known_args` (run on 3.12, read in the 3.13 to 3.15 sources).
  argcomplete 3.7.2 breaks under the wrapper: `demo --lit <TAB>` on choices `aa ab` offered `aa ab` before and every option and file after, so the wrapper must stand down under `_ARGCOMPLETE`, as click's `ctx.resilient_parsing` would signal.
- **click**: an option's `add_to_parser` wraps the parser's `parse_args`, as `_install_bare_filter` does.
  `grp run --help` lists `--host STR` and `--xs INT`; `--host x a.txt` gives `files=('a.txt',)`; `-- --host y` gives `files=('--host', 'y')`; the partition is recorded on `ctx.meta`. typer was not run; it shares this hook through the clicklike seam *(inferred)*.
- **cyclopts**: `merge_app` already owns `app.parse_args`; handed the partition's rest, it binds `files=('a.txt',)` for `--host x a.txt` and still lists `--host STR` and `--xs INT...` in help.

## Precedents

None of these promises identical semantics on several host frameworks; confarg's A would be the only one.

- jsonargparse 4.53.0 (ran): its `ArgumentParser` subclasses argparse's and its package imports neither click nor typer; it is the parser, there is no host.
- pydantic-settings (read its docs): `CliSettingsSource(root_parser=...)` registers through the host's methods and parses through `parse_args_method`, so the host binds; a non-argparse parser needs "parser methods that support the same attributes as their `argparse` counterparts", and unsupported ones "can be set to `None`".
  That is A's registration with C's bar, for argparse-shaped hosts only.
- hydra (recalled, not run): overrides are free `key=value` positionals, and with the compose API an app's own parser collects them into a list and hands them over.
  That is B1, and it works because no override spans two tokens; confarg's runs do.
- tyro and simple-parsing (recalled): each builds or subclasses its own argparse parser; tyro's `return_unknown_args` hands back leftovers.
  No host framework.
- cyclopts (recalled): its own parser, no host.
- typed-settings (read its overview page): generates options for argparse and click; the page promises no identical behaviour across the two.

## Recommendation

**B2**: one reader of argv on every front-end, which is the delegate-to-the-canonical-function rule applied to the parser itself, and it closes five of the six tickets as fixed, deletes most host seams and removes the `argv=` mismatch limitation.
Its price is a recorded decision: confarg's flags would answer by vanilla's grammar on every host rather than blend in with the host's own, so the first sentence of `divergence-leans-to-the-backend.md` would be reversed for confarg's own flags, and the six approved divergences struck from `invariants.md`.
If blending in is to stay, **C**, knowing BUG-332 and BUG-346 still need A's seams.
D does not answer the question; dropping click and typer is the only cut that closes an open ticket.

| Ticket | A | B2 | C | D (no cyclopts) | D (no click, typer) |
|---|---|---|---|---|---|
| BUG-96 | fix per host | fixed | accepted | unchanged | narrowed |
| BUG-113 | Q-10 | Q-10 | Q-10 | unchanged | unchanged |
| BUG-181 | fix per host | fixed | accepted | unchanged | narrowed |
| BUG-332 | new arity seam | fixed | unchanged | unchanged | argparse half left |
| BUG-333 | fix per host | fixed | accepted | unchanged | argparse column left |
| BUG-346 | new seam | fixed | unchanged | unchanged | closed |
