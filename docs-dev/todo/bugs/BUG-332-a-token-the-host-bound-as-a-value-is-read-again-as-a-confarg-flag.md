---
filed: 2026-11-12
where:
  - src/confarg/_parse_cli.py::_parse_cli  # the host_parsed skip branches
  - src/confarg/_parse_cli.py::_skip_flag_values  # skips a host flag's values up to the next flag-shaped token
  - src/confarg/cli/_merge_tail.py::_merge_from_argv  # binds_runs and binds_equals_runs, which the registered count replaces
  - docs-dev/architecture/limitations.md  # the "no end-of-options separator" bullet, which the `--` half changes on the adapters
effort: M  # two changes to the loop: stop at the host's `--`, and read a confarg flag by the count its registration bound
risk: medium  # adapters only; vanilla has no host and is unaffected
impact: config  # a command line that sets the confarg field today would stop doing so
severity: critical  # silent: the host and confarg both take the token, with no error anywhere
introduced_by: [PR-72, REF-72]  # PR-72's patch scan read patch flags off argv; REF-72 (PR-274) made the loop over argv write every flag
---

# BUG-332 — A token the host framework bound as a value is read again as a confarg flag

On the adapters, confarg's CLI channel is vanilla's loop over the argv the user typed, run in `host_parsed` mode ([argv is the only writer](../../architecture/cli-adapters/model.md#argv-is-the-only-writer)).
The loop skips a host flag "with its values", but it counts as values only the tokens that do not look like a flag (`_skip_flag_values`).
It also treats a `--` as an ordinary token.
The host framework binds more than that.
A token that spells a confarg flag ends up taken twice, once by the host and once by confarg, with no error:

- **The value of a host option** on click and typer, which bind the next token whatever it starts with.
  With `--name --host x`, the host gets `name='--host'` and the positional `x`, and confarg gets `host='x'`.
  This one is accepted as a limit and is not this ticket's to fix: the input misses a value, and click does the same between two of its own options ([three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning)).
- **A positional after `--`** on argparse, click and typer, which all honor the separator.
  With `-- --host y`, the host gets `rest=['--host', 'y']`, and confarg gets `host='y'`.
- **A positional after an argparse `=` value**: argparse binds the text after `=` and nothing more ([whole-value flags](../../architecture/cli-adapters/whole-value-flags.md#whole-value-flags), BUG-75), so with a host positional the tokens that continue the run are the host's, while vanilla's loop continues the run over them.
  With `--xs=1 2` on `xs: list[int]`, the host gets `rest=['2']`, and confarg gets `xs=[1, 2]` (second reproduction below).
  This one is no flag read twice but a value: the loop learning what the host bound is the same fix.
  BUG-345 already taught the loop the other half, that the token after such a run is not a stray to refuse there (`binds_equals_runs`).
- **A positional after a `multiple=True` flag's occurrence** on click and typer, which bind one token per occurrence, so the next token is the host's positional while vanilla's loop keeps reading the run.
  With `--xs 1 a.txt` on `xs: list[int]`, the host gets `rest=('a.txt',)`, and confarg gets `xs=[1, 'a.txt']` (second reproduction below, last call).
  Found while the bar the adapters are held to was being settled; run on click, and typer shares the click seam *(inferred)*.

Vanilla is not affected, since it has no host. cyclopts was not checked: a host cannot add a positional to confarg's default command.
The fix is settled ([front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning)), in two parts that need nothing from the host:

- **The loop stops at a bare `--` in `host_parsed` mode.**
  All four hosts give what follows it to the application's positionals.
  Vanilla keeps refusing the token.
- **The loop reads a confarg flag by the count confarg's own registration made the host bind**, given before it reads in place of the questions it asks afterwards (`host_binds_run`, `host_binds_equals_run`).
  On click and typer a multi-token flag takes one token per occurrence, so `--xs 1 a.txt` sets `xs` to `[1]` and `--xs 1 --xs 2` is the list.
  On argparse the value half of `--xs=1` is all the flag binds.
  [BUG-346](BUG-346-a-token-after-a-fixed-arity-flags-json-value-is-dropped-on-click-and-typer.md) is the same rule on a fixed-arity flag.

Not to do: teach the loop a host option's arity (click's `Option.nargs`, argparse's action `nargs`).
That is the host application's own parameter, which the decision keeps out of the loop.

Related: [FEAT-17](../features/FEAT-17-end-of-options-separator.md), vanilla's own `--`, whose design pass has to agree with whatever the loop does with the host's `--`.

Since BUG-347, a host-bound token spelling a confarg delete with an `=` value is refused instead of applied in silence: the loop reads `--xs-` as the delete, then meets the `1`, which a `--key=value` gives its flag and the loop no longer leaves to the host.
So `-- --xs-=1` on argparse and click, and `--name --xs-=1` on click (whose `--name` takes the token), went from deleting `xs` with no word (the environment's `APP_XS=[5]` built `T(xs=[])`) to `Unexpected positional argument: '1'`: still wrong, since the host owns the token, but no longer silent.

Origin: REF-72 (PR-274) replaced the adapters' collector, which read field values off the framework's parse result, with vanilla's loop over argv.
That made the loop the only writer for every flag, and from then on it took a token the host had bound.
Before it, a field flag spelled after `--` or as a host option's value was never written.
That is checked: this reproduction gives `confarg: {}` on all three lines at PR-274's parent and the actual output below at PR-274.
Patch flags (`--d.a 1`) were already read off argv by the patch scan PR-72 added (`_parse_cli(..., patch_only=True)`), so for them the bug is latent since PR-72.
That is checked too: `-- --d.a 1` on argparse merges `{'d': {'a': 1}}` at PR-274's parent.
REF-72 was a refactor and closed no bug, so this is a regression it introduced, not the second half of a fix loop.

```python
import argparse
from dataclasses import dataclass

import click

from confarg.cli.argparse import merge_namespace, populate_parser
from confarg.cli.click import merge_context, populate_command


@dataclass
class T:
    host: str = "x"


# argparse: the host's positionals, after the `--` argparse honors
argv = ["--", "--host", "y"]
parser = argparse.ArgumentParser()
parser.add_argument("rest", nargs="*")
populate_parser(T, parser, argv=argv)
ns = parser.parse_args(argv)
print("argparse", argv, "host:", {"rest": ns.rest}, "confarg:", merge_namespace(T, ns, argv=argv, env={}))


# click: the value of the host's own --name option, and the host's positionals after `--`
def run(argv: list[str]) -> None:
    def callback(name: str | None, rest: tuple[str, ...]) -> tuple:
        return {"name": name, "rest": rest}, merge_context(T, click.get_current_context(), argv=argv, env={})

    cmd = click.Command("cli", callback=callback, params=[click.Option(["--name"]), click.Argument(["rest"], nargs=-1)])
    populate_command(T, cmd, argv=argv)
    host, merged = cmd.main(argv, standalone_mode=False)
    print("click   ", argv, "host:", host, "confarg:", merged)


run(["--name", "--host", "x"])
run(["--", "--host", "y"])

# expected: confarg: {} on the two `--` lines (the host bound those tokens); the `--name --host x` line is the accepted limit
# actual (typer answers as click does):
#   argparse ['--', '--host', 'y'] host: {'rest': ['--host', 'y']} confarg: {'host': 'y'}
#   click    ['--name', '--host', 'x'] host: {'name': '--host', 'rest': ('x',)} confarg: {'host': 'x'}
#   click    ['--', '--host', 'y'] host: {'name': None, 'rest': ('--host', 'y')} confarg: {'host': 'y'}
```

The third mechanism, and BUG-347's effect on the first two (run at BUG-347's parent and at its child):

```python
import argparse
from dataclasses import dataclass, field

import click

import confarg
from confarg.cli.argparse import merge_namespace, populate_parser
from confarg.cli.click import merge_context, populate_command


@dataclass
class T:
    xs: list[int] = field(default_factory=list)


def on_argparse(argv: list[str]) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("rest", nargs="*")
    populate_parser(T, parser, argv=argv)
    ns = parser.parse_args(argv)
    try:
        print("argparse", argv, "host:", {"rest": ns.rest}, "confarg:", merge_namespace(T, ns, argv=argv, env={}))
    except confarg.exceptions.ConfargError as e:
        print("argparse", argv, "host:", {"rest": ns.rest}, "confarg:", e)


def on_click(argv: list[str]) -> None:
    def callback(name: str | None, rest: tuple[str, ...]) -> None:
        host = {"name": name, "rest": rest}
        try:
            print(
                "click   ",
                argv,
                "host:",
                host,
                "confarg:",
                merge_context(T, click.get_current_context(), argv=argv, env={}),
            )
        except confarg.exceptions.ConfargError as e:
            print("click   ", argv, "host:", host, "confarg:", e)

    cmd = click.Command("cli", callback=callback, params=[click.Option(["--name"]), click.Argument(["rest"], nargs=-1)])
    populate_command(T, cmd, argv=argv)
    cmd.main(argv, standalone_mode=False)


on_argparse(["--xs=1", "2"])
on_argparse(["--", "--xs-=1"])
on_click(["--", "--xs-=1"])
on_click(["--name", "--xs-=1"])
on_click(["--xs", "1", "a.txt"])

# expected: confarg: {'xs': [1]} on the first and the last line, {} on the two `--` lines; `--name --xs-=1` is the accepted limit
# actual, before BUG-347:
#   argparse ['--xs=1', '2'] host: {'rest': ['2']} confarg: {'xs': [1, 2]}
#   argparse ['--', '--xs-=1'] host: {'rest': ['--xs-=1']} confarg: {}
#   click    ['--', '--xs-=1'] host: {'name': None, 'rest': ('--xs-=1',)} confarg: {}
#   click    ['--name', '--xs-=1'] host: {'name': '--xs-=1', 'rest': ()} confarg: {}
#   click    ['--xs', '1', 'a.txt'] host: {'name': None, 'rest': ('a.txt',)} confarg: {'xs': [1, 'a.txt']}
# (the last line is the same before and after BUG-347; for it the expected confarg is {'xs': [1]})
# actual, since BUG-347 (the first line unchanged):
#   argparse ['--', '--xs-=1'] host: {'rest': ['--xs-=1']} confarg: Unexpected positional argument: '1'. All arguments must be named flags (e.g. --fieldname value).
#   click    ['--', '--xs-=1'] host: {'name': None, 'rest': ('--xs-=1',)} confarg: Unexpected positional argument: '1'. All arguments must be named flags (e.g. --fieldname value).
#   click    ['--name', '--xs-=1'] host: {'name': '--xs-=1', 'rest': ()} confarg: Unexpected positional argument: '1'. All arguments must be named flags (e.g. --fieldname value).
```
