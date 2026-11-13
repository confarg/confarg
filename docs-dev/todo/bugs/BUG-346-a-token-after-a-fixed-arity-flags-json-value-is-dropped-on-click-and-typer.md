---
filed: 2026-11-13
where:
  - src/confarg/_parse_cli.py::_consume_collection_or_scalar  # takes a `[`-led token as the fixed-arity flag's whole value
  - src/confarg/cli/_merge_tail.py::_merge_from_argv  # no stray test on click and typer (binds_runs False)
  - src/confarg/cli/_clicklike/_options.py  # a fixed-arity flag binds exactly its count
effort: M  # the design pass: which of two errors click and typer raise
needs_design: true
risk: medium  # click and typer only
impact: config  # `--pair [1,2] 3` loads today on click and typer, and would be refused
severity: critical  # silent: the `3` is dropped with no error
introduced_by: [BUG-87, REF-72]  # PR-274, the loop over argv writes the adapters' CLI channel
---

# BUG-346 — A token after a fixed-arity flag's JSON value is dropped on click and typer

click and typer register a fixed-arity flag with its exact count (`nargs=2` for a `tuple[int, int]`), so in `--pair [1,2] 3` they bind both tokens to `--pair`.
Vanilla's loop reads the `[`-led token alone as the whole value and leaves the `3`.
On click and typer, the loop does not ask whether the host bound the `3` (`binds_runs` is False there), so it skips the token as a positional of the host's, and the `3` is lost with no error.
Vanilla, argparse and cyclopts refuse it as a stray.
The cause is BUG-332's: the loop does not know which tokens the host bound to an option.

The fix is a choice, which is why the effort sizes a design pass:

- tell the loop that click and typer bound a fixed-arity flag's whole count, so that a token after a shorter run is the stray vanilla refuses (`Unexpected positional argument: '3'`);
- or have click and typer read the run positionally, since they decline the whole-value token ([whole-value flags](../../architecture/cli-adapters/whole-value-flags.md#whole-value-flags)), which refuses `[1,2]` as no `int` instead.

Origin: a regression from PR-274 (REF-72, BUG-87), the origin BUG-332 names too.
PR-274 made vanilla's loop the writer of the adapters' CLI channel, where before it the click collector read the values off click's parse.
At PR-274's parent, click answered `Unexpected positional argument: '3'`; at PR-274 it answers `T(pair=(1, 2))`.
Both runs were made with this reproduction.

```python
from dataclasses import dataclass

import click

import confarg
from confarg.cli.click import from_context, populate_command


@dataclass
class T:
    pair: tuple[int, int] = (0, 0)


argv = ["--pair", "[1,2]", "3"]
try:
    print("vanilla:", confarg.load(T, argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("vanilla:", e)


def callback(**_: object) -> object:
    return from_context(T, click.get_current_context(), argv=argv, env={})


cmd = click.Command("cli", callback=callback)
populate_command(T, cmd, argv=argv)
try:
    print("click  :", cmd.main(argv, standalone_mode=False))
except (confarg.exceptions.ConfargError, click.ClickException) as e:
    print("click  :", type(e).__name__, e)

# expected: an error on click, as on vanilla (typer answers as click does)
# actual:
#   vanilla: Unexpected positional argument: '3'. All arguments must be named flags (e.g. --fieldname value).
#   click  : T(pair=(1, 2))
```
