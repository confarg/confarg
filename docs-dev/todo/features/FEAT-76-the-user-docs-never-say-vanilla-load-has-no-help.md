---
filed: 2026-11-29
where:
  - README.md
  - src/confarg/exceptions.py  # only if the refusal of --help is to point at the adapters
  - src/confarg/_parse_cli.py  # likewise: where the loop refuses the token
effort: S  # a paragraph in the README and the integration page; a message hint is one branch
risk: low  # the README's console blocks are replayed by pytest-markdown-console
impact: behavior  # a user reads that help comes from an adapter; nothing they wrote changes
severity: minor  # a misleading refusal with a workaround: use an adapter
---

# FEAT-76 — The user docs never say vanilla `load()` has no `--help`

By design, help and shell completion are the host framework's: the adapters register confarg's flags into argparse, click, typer or cyclopts, which parse argv for "validation, `--help`, completion" ([CLI adapters](../../architecture/cli-adapters/model.md)), and vanilla `confarg.load()` reads argv with no help of its own ([front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).
No user-facing page says so.
The README's quick tour runs `myapp.py --config config.yaml --subconfig.names+ carol` through vanilla `load()`, and its intro says confarg "integrates with your favorite argument parser library", without saying that the parser is where `--help` comes from; `examples/90_integration/README.md` shows the adapters, but not why one would reach for them.
A user of the quick tour who types `--help` meets a refusal naming a field:

```python
import dataclasses

import confarg


@dataclasses.dataclass
class Cfg:
    x: int = 1


confarg.load(Cfg, argv=["--help"], env={})
# UnknownArgumentError: Unknown argument: '--help' (field 'help' not found)
confarg.load(Cfg, argv=["-h"], env={})
# UnknownArgumentError: Unexpected positional argument: '-h'. All arguments must be named flags (e.g. --fieldname value).
```

Observed at `oztlultk` and at its parent `ovqtuxkm` on 2026-11-29: not introduced by recent work.

Say it where the user meets argv: a sentence after the README's quick tour console block (vanilla reads every flag but lists none; `--help` and completion come with an adapter, linking `examples/90_integration`), and the same at the top of the integration page.
Optionally, have vanilla's refusal of a `--help` or `-h` that names no field add that hint; that changes a message, not what is read, so the [surface freeze](../README.md#release-gate) does not hold it back — whether a message special-cases those two spellings is for the maintainer.
A field named `help` keeps reading `--help` as today.
