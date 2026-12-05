---
filed: 2026-12-05
where:
  - src/confarg/_tags.py::_argv_writes  # decodes a `{`-led value only
effort: S
risk: medium  # the loop's `[` reading has rules of its own (a lone token, runs of tokens) the scan must mirror
impact: behavior  # --help lists flags it did not, and a class a list item names is imported before registration
severity: minor  # a missing help line and registration; every front-end parses and builds the value
exotic: true  # three advanced features meeting: a whole JSON list on argv, holding a callable spec or a class key, read at registration
introduced_by: [BUG-22]  # PR-153: the whole-value scan read `{`-led tokens alone
---

# BUG-363 — A whole list value on argv is not read for the specs and class keys it holds

The adapters read argv's whole values ahead of vanilla's loop for the callable specs and the class keys they hold (`_tags._argv_writes`, read by `_tags.argv_positions` and `_tags.argv_document_positions`), at the positions a `--config` file is read at ([static and dynamic flags](../../architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags)).
They decode a `{`-led token only, where the loop also decodes a lone `[`-led token at a field that reads it whole, and `_parse_cli._argv_named_nodes` reads both shapes.
So `--items '[{"f": "m.greet"}]'` lists no `--items.0.f.args.times` until one is typed, where the same list in a `--config` file lists it, and a class key such a list holds is not imported before registration.
Parsing is not affected: every front-end builds the value and its argument flag.

Origin: BUG-22 (PR-153) added the scan of whole values for the callable a blob names, decoding `{`-led tokens; BUG-360 read the class keys through the same scan, and BUG-343 gave a file's list items their positions, which left argv's list values the one shape not read.
Latent since PR-153.

```python
import argparse
import json
import pathlib
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

import confarg
from confarg.cli.argparse import populate_parser


def greet(times: int = 1) -> str:
    return "hi" * times


@dataclass
class Item:
    f: Callable[..., str] = greet


@dataclass
class Cfg:
    items: list[Item] = field(default_factory=list)


items = [{"f": "__main__.greet"}]
config = pathlib.Path(tempfile.mkdtemp()) / "c.json"
config.write_text(json.dumps({"items": items}))
for argv in (["--config", str(config)], ["--items", json.dumps(items)]):
    parser = argparse.ArgumentParser()
    populate_parser(Cfg, parser, argv=argv)
    listed = sorted(a.dest for a in parser._actions if a.dest.startswith("items.0"))
    built = confarg.load(Cfg, argv=[*argv, "--items.0.f.args.times", "2"], env={}).items[0].f()
    print(f"{argv[0]:8} lists: {listed}  builds with --items.0.f.args.times 2: {built}")
# expected: both lines list ['items.0.f.args.times']
# actual:
# --config lists: ['items.0.f.args.times']  builds with --items.0.f.args.times 2: hihi
# --items  lists: []  builds with --items.0.f.args.times 2: hihi
```
