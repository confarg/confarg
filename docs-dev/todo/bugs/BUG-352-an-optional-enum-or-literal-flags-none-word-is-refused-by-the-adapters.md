---
filed: 2026-11-14
where:
  - src/confarg/cli/_build.py::_leaf_spec  # the choices of a Literal or an Enum, drawn from the type with its None stripped
  - src/confarg/cli/_build.py::_literal_cli_choices
  - src/confarg/cli/_build.py::_enum_choices
  - tests/test_differential.py  # the KNOWN row that excludes the cell
effort: S  # the none words join the choices where the field counts None; the three choice gates read that one list
risk: medium  # adapters only, and the differential suite covers the cell once its KNOWN row is deleted
impact: behavior
severity: minor  # refused loudly; a file's `null` or the environment's `none` sets the field
introduced_by: [PR-5, PR-13, PR-26]  # the adapters' choice registration, as BUG-181 names it; not bisected
---

# BUG-352 — An optional Enum or Literal flag's none word is refused by the adapters

`--color none` sets a `Color | None` field to `None` on vanilla, and `APP_COLOR=none` does in the environment ([a lone none word](../../architecture/design-decisions/a-lone-none-word-nulls-an-optional-sequence.md) is the spelling construction's own error recommends: `To set this field to None, pass 'none' or 'null'`).
The four adapters register the flag with the members as the framework's choices, and the none words are not among them, so argparse, click, typer and cyclopts refuse the value with their own choice error before confarg reads it.
The value is inside the field's domain, which sets this apart from a value outside it, whose refusal by the host is accepted ([limitations](../../architecture/limitations.md#cli-front-ends), closed BUG-181); the gates are the same.
Fix direction: where the field counts `None`, the choices `_leaf_spec` registers include the none words, so every gate admits them and `--help` lists them.
The gates stay: setting an optional field to `None` is a capability every front-end owes, and widening a gate is the second rung of the ladder ([front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#capability)).

Reach: ordinary.
An optional `Literal` or `Enum` field is what an application writes, and the none word is the documented way to null it from the command line.

Origin: latent since the adapters first registered an Enum's or a Literal's members as the framework's choices (PR-5 for argparse, PR-13 for click, PR-26 for cyclopts, typer on click's seam), which read the members off the type with its `None` stripped and never added the words that spell it.
The origin is the one closed BUG-181 named, read off that ticket and `git blame` of the gates, whose lines PR-99 last rewrote; it was not bisected.
Found by the generated differential suite (`tests/test_differential.py`), which excludes the cell by a `KNOWN` row naming this ticket.

```python
import contextlib
import enum
import io
from dataclasses import dataclass
from typing import Literal

import click

import confarg
from confarg.cli.argparse import from_namespace, make_parser
from confarg.cli.click import from_context, populate_command


class Color(enum.Enum):
    RED = "red"


@dataclass
class Cfg:
    color: Color | None = Color.RED
    level: Literal["debug", "info"] | None = "info"


for argv in (["--color", "none"], ["--level", "none"]):
    print(argv)
    print("  vanilla: ", confarg.load(Cfg, argv=argv, env={}))
    print("  env:     ", confarg.load(Cfg, argv=[], env={"APP_" + argv[0][2:].upper(): argv[1]}, env_prefix="APP_"))
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            print("  argparse:", from_namespace(Cfg, make_parser(Cfg, argv=argv).parse_args(argv), argv=argv))
    except SystemExit as e:
        print("  argparse: SystemExit", e.code, err.getvalue().strip().splitlines()[-1])

    cmd = click.Command(
        "cli", callback=lambda **kw: print("  click:   ", from_context(Cfg, click.get_current_context(), argv=argv))
    )
    populate_command(Cfg, cmd, argv=argv)
    try:
        cmd.main(argv, standalone_mode=False)
    except click.UsageError as e:
        print("  click:    UsageError", e)

# expected: every front-end builds color=None, then level=None, as vanilla and the environment do
# actual (typer answers as click does, and cyclopts exits the same way):
#   ['--color', 'none']
#     vanilla:  Cfg(color=None, level='info')
#     env:      Cfg(color=None, level='info')
#     argparse: SystemExit 2 repro.py: error: argument --color: invalid choice: 'none' (choose from RED, red)
#     click:    UsageError 'none' is not one of 'RED', 'red'.
#   ['--level', 'none']
#     vanilla:  Cfg(color=<Color.RED: 'red'>, level=None)
#     env:      Cfg(color=<Color.RED: 'red'>, level=None)
#     argparse: SystemExit 2 repro.py: error: argument --level: invalid choice: 'none' (choose from debug, info)
#     click:    UsageError 'none' is not one of 'debug', 'info'.
```
