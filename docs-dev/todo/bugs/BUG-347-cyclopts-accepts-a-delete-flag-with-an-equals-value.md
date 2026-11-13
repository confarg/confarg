---
filed: 2026-11-13
where:
  - src/confarg/_parse_cli.py::_parse_cli  # host_parsed mode skips the `_EqValue` as a positional of the host's
effort: S
risk: medium  # cyclopts only
impact: config  # `--xs-=1` loads today on cyclopts, and would be refused
severity: critical  # close call with minor: the input is invalid, but cyclopts drops the `1` and deletes the whole list with no error, where a user may have meant `--xs.1-`
introduced_by: [PR-72]  # registered the value-less delete flags on the adapters
---

# BUG-347 — cyclopts accepts a delete flag with an `=` value

A delete flag takes no value.
Vanilla normalizes `--xs-=1` to `--xs-` followed by the value `1` and refuses that `1` as a stray.
argparse, click and typer exit with their own usage errors.
cyclopts accepts the `=` value on the value-less flag it registered, and the adapters' loop then skips the `1` as a positional of the host's ([argv is the only writer](../../architecture/cli-adapters/model.md#argv-is-the-only-writer)).
So the whole list is deleted and the `1` is dropped with no error.
`--xs.0-=1` passes cyclopts the same way.

Fix direction, evident: the value half of a `--key=value` token (`_EqValue`) is bound to the flag before it by construction, so it is never a positional of the host's.
The loop in `host_parsed` mode refuses it at the top as vanilla does, instead of skipping it.

Origin: latent since PR-72 ("Close CLI-adapter parity gaps"), which first registered delete flags on the adapters.
At PR-72's parent, cyclopts refused `--xs-` as an unknown option.
At PR-72, PR-274's parent and PR-274, it answers `T(xs=[])`.
All four runs were made with this reproduction.
The same revision is the origin of BUG-345.

```python
from dataclasses import dataclass, field

import cyclopts

import confarg
from confarg.cli.cyclopts import from_app, populate_app


@dataclass
class T:
    xs: list[int] = field(default_factory=list)


argv = ["--xs", "5", "--xs-=1"]
try:
    print("vanilla :", confarg.load(T, argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("vanilla :", e)
app = cyclopts.App()
populate_app(T, app, argv=argv)
try:
    print("cyclopts:", from_app(T, app, argv=argv, env={}))
except confarg.exceptions.ConfargError as e:
    print("cyclopts:", e)

# expected (vanilla's answer):
#   Unexpected positional argument: '1'. All arguments must be named flags (e.g. --fieldname value).
# actual:
#   vanilla : Unexpected positional argument: '1'. All arguments must be named flags (e.g. --fieldname value).
#   cyclopts: T(xs=[])
```
