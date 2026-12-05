---
filed: 2026-11-13
where:
  - src/confarg/_parse_cli.py::_consume_collection_or_scalar  # takes a `[`-led token as the fixed-arity flag's whole value
  - src/confarg/cli/_merge_tail.py::_merge_from_argv  # no stray test on click and typer (binds_runs False)
  - src/confarg/cli/_clicklike/_options.py  # a fixed-arity flag binds exactly its count
effort: M  # the loop reads a fixed-arity flag by its registered count on click and typer; BUG-332 changes the same branch
risk: medium  # click and typer only
impact: config  # `--pair [1,2] 3` loads today on click and typer, and would be refused
severity: minor  # capped by reach; the symptom alone is critical: silent: the `3` is dropped with no error
exotic: true  # input only an adversary or an accident writes: a stray token after a JSON-spelled fixed-arity value, where the defect is a missing refusal
introduced_by: [BUG-87, REF-72]  # PR-274, the loop over argv writes the adapters' CLI channel
---

# BUG-346 — A token after a fixed-arity flag's JSON value is dropped on click and typer

click and typer register a fixed-arity flag with its exact count (`nargs=2` for a `tuple[int, int]`), so in `--pair [1,2] 3` they bind both tokens to `--pair`.
Vanilla's loop reads the `[`-led token alone as the whole value and leaves the `3`.
On click and typer, the loop does not ask whether the host bound the `3` (`binds_runs` is False there), so it skips the token as a positional of the host's, and the `3` is lost with no error.
Vanilla, argparse and cyclopts refuse it as a stray.
The cause is BUG-332's: the loop does not know which tokens the host bound to an option.

The fix is settled ([front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning)): the loop reads a confarg flag by the count confarg's own registration made the host bind.
click and typer register a fixed-arity flag with its exact count and decline the whole-value token ([whole-value flags](../../architecture/cli-adapters/whole-value-flags.md#whole-value-flags)), so there the loop reads the run positionally: `--pair [1,2] 3` is the two items `[1,2]` and `3`, and the first is refused as no `int`.
[BUG-332](BUG-332-a-token-the-host-bound-as-a-value-is-read-again-as-a-confarg-flag.md) applies the same rule to a multi-token flag; the two change one branch.

The `=` spelling drops the token the same way: `--pair=[1,2] 3` merges `{'pair': [1, 2]}` on click and typer (run 2026-11-13, the contract loaders), where vanilla, cyclopts and argparse refuse the `3` (argparse in its own words, or, with a host positional, giving it to that positional, BUG-345).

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

# expected: an error on click (typer answers as click does): read as the two items click bound, `[1,2]` is no int
# actual:
#   vanilla: Unexpected positional argument: '3'. All arguments must be named flags (e.g. --fieldname value).
#   click  : T(pair=(1, 2))
```
