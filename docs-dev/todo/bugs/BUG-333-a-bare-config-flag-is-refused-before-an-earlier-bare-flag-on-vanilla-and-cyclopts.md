---
filed: 2026-11-12
where:
  - src/confarg/_parse_cli.py::_config_pairs_in  # refuses a bare --config, a subpath naming no node and `--config.+`, before the loop
  - src/confarg/_api.py::_merge  # loads the files the pairs name, also before the loop
  - src/confarg/cli/cyclopts/_context.py::_merge_app  # the config scan, then refuse_bare_occurrences: two passes, not argv order
effort: M  # the design pass: which refusal a command line holding two names
needs_design: true  # no note orders two refusals in one argv; the options below change different messages
risk: medium  # no test spells two refusals in one argv
impact: behavior
severity: minor  # close call with trivial: every message is true, only which flag the refusal names differs
exotic: true  # input only an adversary or an accident writes: two bare flags on one command line, and only which one the refusal names differs
blocked_by: [Q-12]  # where a bare flag is refused, and by whom, follows from who reads argv first
introduced_by: [BUG-51, BUG-233, BUG-236, BUG-110, BUG-114]  # cyclopts since BUG-51 (PR-222); vanilla since PR-447, which closed the other four
---

# BUG-333 — A bare config flag is refused before an earlier bare flag on vanilla and cyclopts

A command line holding two refusals, a refused flag before a refused `--config`, names a different one per front-end, and no note says which it should name.

The filing read [a flag that stands bare](../../architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare) as settling it: refused bare flags answer "in argv order", BUG-63's rule.
That rule orders a refused bare flag against `--help`, which shows help or not depending on which comes first; it says nothing about two refusals, where every front-end refuses and only the message differs.

Vanilla reads the `--config` pairs before its loop on purpose: the files they mount are part of the config level, which types the flags below a node it names, so the pipeline loads them before argv's values are typed ([a node types its keys by the class it names](../../architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#a-node-types-its-keys-by-the-class-it-names), `_pipeline._lower_layers`).
So everything that scan raises comes before anything the loop raises, wherever it sits in argv: a bare `--config`, a subpath naming no node (`_check_mount_subpath`), `--config.+` (which BUG-328 moved into the scan, `_consume_config_paths`), and a file that does not load.
cyclopts runs the same scan before its own parse, then `refuse_bare_occurrences`.
argparse refuses a bare fixed-arity flag inside `parse_args` (`_RefusingBareAction`), before any confarg code runs.
click and typer bind the next tokens to a fixed-arity option whatever they look like, so `--pair --config.nope x` gives `--pair` the two tokens and the config scan still meets `--config.nope`.

On `pair: tuple[int, int]`, today (run with the reproduction below):

| argv | vanilla | argparse | cyclopts | click (typer alike) |
|---|---|---|---|---|
| `--pair --config` | `Missing file path after --config` | `Missing value for '--pair'` | `Missing file path after --config` | its own `Option '--pair' requires 2 arguments.` |
| `--pair --config.nope x` | `--config.nope names no field of T …` | `Missing value for '--pair'` | `--config.nope names no field of T …` | `--config.nope names no field of T …` |
| `--pair --config.+ x` | `--config.+ requires a field path …` | `Missing value for '--pair'` | `--config.+ requires a field path …` | `--config.+ requires a field path …` |
| `--pair --config missing.json` | `Config file not found: …` | `Missing value for '--pair'` | `Missing value for '--pair'` | `Config file not found: …` |

## The options

- **A, the bare config refusal in argv order** (the filing's fix): the pre-scan leaves a bare occurrence for the loop to refuse where it stands, and cyclopts makes its two pre-parse refusals one argv-order pass (its refusal map built off `FlagSpec.bare_refusal()`, which the config specs already answer).
  Row 1 then names `--pair` on vanilla, argparse and cyclopts; rows 2 to 4 are unchanged, so the rule holds for one of the scan's refusals and not the others.
- **B, every refusal of the config scan in argv order**: the scan stops at its first refusal, the pairs before it still loaded, and the loop raises whichever comes first.
  Rows 1 to 3 then name `--pair` on vanilla, argparse and cyclopts.
  Row 4 still differs: a file that does not load is met when the pipeline loads it, before the loop, so vanilla and click name the file and argparse and cyclopts `--pair`.
  Ordering that too would mean typing argv's values before the files that type them, against the reason the scan runs first.
- **C, the config level first, as vanilla has it**: record that a command line's config refusals and file errors come before its value refusals, because the files are read first, and approve argparse's parse-time refusal as a divergence towards its own idiom ([design decisions](../../architecture/design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom)), as BUG-96's option B would for a bare scalar.
  No code changes on vanilla; cyclopts' row 4 would follow vanilla only if its `refuse_bare_occurrences` waited for the config files, which it runs before cyclopts parses.

Precedents: argparse reports the first refusal its actions meet in argv order, and the unrecognized arguments only once the parse ends; click stops at the first option it cannot satisfy.
Neither has a two-phase read like the config level's.

Origin: two revisions, each a fix.

- BUG-51 (PR-222) gave cyclopts its pre-parse `--config` refusal, needed because cyclopts asserted on a bare `nargs="*"` flag.
  From then on cyclopts refused the config flag first, while vanilla and argparse still answered `--pair` (checked by running the filing's reproduction at PR-222 and at its parent).
  BUG-74 (PR-251) later added `refuse_bare_occurrences` after that scan and kept the order.
- PR-447 (BUG-233, BUG-236, BUG-110, BUG-114) moved vanilla's config-pair scan ahead of its loop, so that the mounted files type the flags.
  Since then vanilla answers `--config` too, while argparse, which BUG-63 (PR-393) made refuse at its own parse, kept naming `--pair` (checked at PR-447 and at its parent).

```python
from dataclasses import dataclass

import click
import cyclopts

import confarg
from confarg.cli.argparse import make_parser, merge_namespace
from confarg.cli.click import merge_context, populate_command
from confarg.cli.cyclopts import merge_app, populate_app


@dataclass
class T:
    pair: tuple[int, int] = (0, 0)


def answer(run) -> str:
    try:
        run()
    except confarg.exceptions.ConfargError as e:
        return str(e)
    except (SystemExit, click.ClickException) as e:
        return f"{type(e).__name__}: {e}"
    return "no error"


for argv in (
    ["--pair", "--config"],
    ["--pair", "--config.nope", "x"],
    ["--pair", "--config.+", "x"],
    ["--pair", "--config", "missing.json"],
):
    print(argv)
    print("  vanilla :", answer(lambda: confarg.merge(T, argv=argv, env={})))
    print(
        "  argparse:", answer(lambda: merge_namespace(T, make_parser(T, argv=argv).parse_args(argv), argv=argv, env={}))
    )

    def on_cyclopts() -> None:
        app = cyclopts.App(name="demo")
        populate_app(T, app, argv=argv)
        merge_app(T, app, argv=argv, env={})

    print("  cyclopts:", answer(on_cyclopts))

    def on_click() -> None:
        cmd = click.Command(
            "demo", callback=lambda **_: merge_context(T, click.get_current_context(), argv=argv, env={})
        )
        populate_command(T, cmd, argv=argv)
        cmd.main(argv, standalone_mode=False)

    print("  click   :", answer(on_click))

# actual:
# ['--pair', '--config']
#   vanilla : Missing file path after --config. Usage: --config /path/to/config.yaml
#   argparse: Missing value for '--pair'. Usage: --pair <value> <value>
#   cyclopts: Missing file path after --config. Usage: --config /path/to/config.yaml
#   click   : BadOptionUsage: Option '--pair' requires 2 arguments.
# ['--pair', '--config.nope', 'x']
#   vanilla : --config.nope names no field of T to mount a config file at. Valid fields: ['pair'].
#   argparse: Missing value for '--pair'. Usage: --pair <value> <value>
#   cyclopts: --config.nope names no field of T to mount a config file at. Valid fields: ['pair'].
#   click   : --config.nope names no field of T to mount a config file at. Valid fields: ['pair'].
# ['--pair', '--config.+', 'x']
#   vanilla : --config.+ requires a field path to append to. Use --config.fieldname+ /path/to/file.
#   argparse: Missing value for '--pair'. Usage: --pair <value> <value>
#   cyclopts: --config.+ requires a field path to append to. Use --config.fieldname+ /path/to/file.
#   click   : --config.+ requires a field path to append to. Use --config.fieldname+ /path/to/file.
# ['--pair', '--config', 'missing.json']
#   vanilla : Config file not found: <cwd>/missing.json
#   argparse: Missing value for '--pair'. Usage: --pair <value> <value>
#   cyclopts: Missing value for '--pair'. Usage: --pair <value> <value>
#   click   : Config file not found: <cwd>/missing.json
```
