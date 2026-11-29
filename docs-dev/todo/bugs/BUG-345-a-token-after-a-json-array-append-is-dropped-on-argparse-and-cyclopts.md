---
filed: 2026-11-13
where:
  - src/confarg/_parse_cli.py::_parse_cli  # the append branch continues before the host_binds_run stray test
effort: S
risk: medium  # argparse and cyclopts only; vanilla, click and typer already refuse
impact: config  # `--xs+ [1,2] 3` loads today on argparse and cyclopts, and would be refused
severity: critical  # silent: the `3` is dropped with no error
introduced_by: [PR-72]  # registered `--<list>+` on the adapters; PR-274 (REF-72) kept the gap in the loop
---

# BUG-345 — A token after a JSON-array append is dropped on argparse and cyclopts

An append whose first token is a JSON array takes that one token (`_collect_append_items`), so in `--xs+ [1,2] 3` the `3` is a stray: vanilla refuses it.
argparse and cyclopts register `--xs+` greedily (`nargs="*"`), so they bound the `3` to the flag.
The adapters' loop skips a token after a run as a positional of the host's unless the host bound it (`host_binds_run`, [argv is the only writer](../../architecture/cli-adapters/model.md#argv-is-the-only-writer)), but the append branch `continue`s before that test is asked, so the `3` is dropped without a word.
This is the BUG-179 mechanism ([collection patch parity](../../architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity)), on the one branch that never asks the question.
click and typer exit with their own usage error.

Fix direction, evident: ask the same stray test after an append's run as after a value flag's, so that argparse and cyclopts raise vanilla's `Unexpected positional argument`.

Origin: latent since PR-72 ("Close CLI-adapter parity gaps"), which first registered `--<list>+` on the adapters.
At PR-72's parent, argparse refused `--xs+` outright (`unrecognized arguments`); at PR-72, argparse and cyclopts both answered `T(xs=[1, 2])`.
Both runs were made with this reproduction.
PR-274 (REF-72) moved the adapters' CLI channel onto vanilla's loop and added the `host_binds_run` stray test to the value branch only, so the gap carried over unchanged (checked at PR-274 and its parent).

```python
from dataclasses import dataclass, field

import cyclopts

import confarg
from confarg.cli.argparse import from_namespace, make_parser
from confarg.cli.cyclopts import from_app, populate_app


@dataclass
class T:
    xs: list[int] = field(default_factory=list)


argv = ["--xs+", "[1,2]", "3"]
try:
    print("vanilla :", confarg.load(T, argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("vanilla :", e)
try:
    print("argparse:", from_namespace(T, make_parser(T, argv=argv).parse_args(argv), argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("argparse:", e)
app = cyclopts.App()
populate_app(T, app, argv=argv)
try:
    print("cyclopts:", from_app(T, app, argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("cyclopts:", e)

# expected (vanilla's answer, on all three):
#   Unexpected positional argument: '3'. All arguments must be named flags (e.g. --fieldname value).
# actual:
#   vanilla : Unexpected positional argument: '3'. All arguments must be named flags (e.g. --fieldname value).
#   argparse: T(xs=[1, 2])
#   cyclopts: T(xs=[1, 2])
```
