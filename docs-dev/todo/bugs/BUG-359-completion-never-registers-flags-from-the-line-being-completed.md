---
filed: 2026-12-02
where:
  - src/confarg/cli/argparse/_completion.py::setup_completion
  - src/confarg/cli/_clicklike/_completion.py::setup_completion
  - src/confarg/cli/_build.py::registered_flags  # static registration, given argv=[] in completion mode
  - docs-dev/architecture/cli-adapters/completion.md  # says argparse reads the partial command line
effort: M
risk: medium  # no test drives a shell's protocol, so a mistake is silent in completion alone
impact: behavior
severity: minor  # the flag is accepted when typed; completion does not offer it
introduced_by: [PR-5, PR-13]  # PR-5 argparse's sys.argv default; PR-13 click's, the shape typer took
---

# BUG-359 — Completion never registers flags from the line being completed

In completion mode the shell runs the program without the words being completed, so `sys.argv[1:]` is empty and the parser is built for no command line.
A class the line names by `--item.class` is never imported, and its fields are never offered, on argparse, click and typer.
argparse's `setup_completion` falls back to `sys.argv[1:]`, where argcomplete hands the line over in `COMP_LINE` and `COMP_POINT`; click's and typer's reads `COMP_WORDS`, but only through `build_dynamic_flags`, which registers the flags already typed and not the fields of a class they name.

Fix direction: in completion mode, every step that registers flags reads the line being completed as its argv.
Run as an experiment, `sys.argv[1:]` set from that line before `populate_*` makes all three offer the plugin's fields.
Not run: zsh, fish, and a class `files=` or the environment names.
cyclopts has no confarg completion ([FEAT-1](../features/FEAT-1-uneven-shell-completion-coverage.md)).
See [completion](../../architecture/cli-adapters/completion.md#completion) and [a named node registers its class alone](../../architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone).

Origin: latent, from the first completion helper of each family.
PR-5's argparse helper defaulted to `sys.argv[1:]`, as a normal run does; PR-13's click helper read the shell's variables but asked the argv scan alone.
Its tests pass `argv` in.

Four files, run as `python tab.py` with argcomplete and click installed:

```python
# base.py
from dataclasses import dataclass, field


@dataclass
class Base: ...


@dataclass
class S1(Base):
    one: int = 1


@dataclass
class Cfg:
    item: Base = field(default_factory=Base)
```

```python
# plug.py
from dataclasses import dataclass

from base import Base


@dataclass
class Plugin(Base):
    three: int = 3
```

```python
# app.py
import os

import click

import confarg.cli.argparse as ca
import confarg.cli.click as cc
from base import Cfg

if "_APP_COMPLETE" in os.environ:

    @click.command(name="app")
    @click.pass_context
    def run(ctx):
        print(cc.from_context(Cfg, ctx))

    cc.populate_command(Cfg, run)
    cc.setup_completion(run, Cfg)
    run(prog_name="app")
else:
    parser = ca.make_parser(Cfg)
    ca.setup_completion(parser, Cfg)
    print(ca.from_namespace(Cfg, parser.parse_args()))
```

```python
# tab.py
import os
import subprocess
import sys

line = "app --item.class plug.Plugin --item."
argcomplete = {
    "_ARGCOMPLETE": "1",
    "COMP_LINE": line,
    "COMP_POINT": str(len(line)),
    "_ARGCOMPLETE_STDOUT_FILENAME": "out.txt",
}
click = {"_APP_COMPLETE": "bash_complete", "COMP_WORDS": line, "COMP_CWORD": "3"}
for name, shell in (("argparse", argcomplete), ("click", click)):
    run = subprocess.run(
        [sys.executable, "app.py"], env={**os.environ, **shell}, capture_output=True, text=True, encoding="utf-8"
    )
    offered = (
        open("out.txt").read().split("\x0b") if name == "argparse" else [c.split(",")[-1] for c in run.stdout.split()]
    )
    print(name, [o for o in offered if o.strip().startswith("--item")])
run = subprocess.run(
    [sys.executable, "app.py", "--item.class", "plug.Plugin", "--item.three", "4"], capture_output=True, text=True
)
print(run.stdout.strip())

# expected: both list --item.three
# actual:
#   argparse ['--item.class', '--item.one']
#   click ['--item.one']
#   Cfg(item=Plugin(three=4))
```
