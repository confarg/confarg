---
filed: 2026-11-13
where:
  - src/confarg/_tags.py::config_positions
  - src/confarg/_tags.py::_tags_from_config
  - src/confarg/cli/_build.py::_collect_fn_paths_from_config  # shares the walk, so its positions grow too
effort: M
risk: medium
impact: behavior  # --help lists flags it did not: a subclass's, and the arguments of a spec named at a new position
severity: minor  # a missing help line and registration; every front-end still parses and builds the configuration
exotic: true  # three or more advanced features meeting: a class key in a lower layer, at a position the config walk does not reach, read at registration
introduced_by: [BUG-6]  # PR-150: the file scan walked struct and union fields only
---

# BUG-343 — A class key a lower layer holds where the config walk does not reach is not imported before registration

The class keys argv names are imported before registration wherever the type reads them as selecting a class ([a named tag is imported before registration](../../architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration)), at any path the type walk reaches.
The same key in a `--config` file or `files=` is read at the positions `_tags.config_positions` walks only: the root and the fields of a struct node, an optional one included.
A list item, a dict entry, the field of the variant or the subclass a node names, and a union root are none of those, so a class named there is not imported, and a subclass its module declares has no flags on argparse, click, typer and cyclopts until something else imports it; the same key on argv lists them.
Parsing is not affected: vanilla's loop types each key by the class its node names, importing it then, so every front-end builds the configuration.

| position | named in a file | named on argv |
| --- | --- | --- |
| `items.0` (`list[Item]`) | not imported | imported |
| `table.k` (`dict[str, Item]`) | not imported | imported |
| `union.item`, below `union: Holder \| Base` naming `Holder` | not imported | imported |
| `other.inner`, a field only the subclass `other` names declares | not imported | imported |
| root `Base \| None` | not imported | imported |
| root `Item \| Base` | not imported | imported |

A Callable's and an `Any`'s spec at a position the walk does reach were the same gap, closed by BUG-341.
(The environment imported a Callable's class as a side effect, its reader listing the members of the class a node names, `_parse_env._env_spelling`; whether it does so at these positions *(inferred)* was not run.)

Fix direction: walk the layer's data with the type walk vanilla's loop steps by, `_parse_cli._step_states`, given the class each node names, as `_pipeline._iter_namespace_nodes` does for the locals namespaces, and yield every position it reaches, items, named variants and subclasses and union roots included; `_tags_from_config` keeps asking `tag_selects_a_class` of each.
Side effect to decide on: `_collect_fn_paths_from_config` reads the same positions (REF-58), so `--help` would also describe the argument flags of a callable spec a file names at those positions (`--items.0.f.args.times`), which it lists today only when argv names the spec; parsing those flags already works on all five front-ends.

Origin: BUG-6 (PR-150) added the file scan for the class keys its reproduction used, a struct field's and a union field's, beside a lexical argv scan that imported a class key at any path.
BUG-286 later gave argv's scan the type walk, and BUG-341 the file scan's question, `tag_selects_a_class`; neither changed the positions the file scan walks.
Latent since PR-150.

```python
import json
import pathlib
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

from confarg.cli.argparse import make_parser


@dataclass
class Base:
    a: int = 0


@dataclass
class Item:
    i: int = 0


@dataclass
class Holder:
    item: Item = field(default_factory=Item)


@dataclass
class LocalSub(Base):
    inner: Item = field(default_factory=Item)


@dataclass
class Cfg:
    base: Base = field(default_factory=Base)
    items: list[Item] = field(default_factory=list)
    table: dict[str, Item] = field(default_factory=dict)
    union: Holder | Base = field(default_factory=Holder)
    other: Base = field(default_factory=Base)


PLUGIN = (
    "from dataclasses import dataclass\nfrom __main__ import Base, Item\n\n\n"
    "@dataclass\nclass ItemSub(Item):\n    extra: int = 0\n\n\n"
    "@dataclass\nclass SubB(Base):\n    only_in_plug: int = 0\n"
)
CASES = {
    "items.0": (Cfg, {"items": [{"class": "plug.ItemSub"}]}),
    "table.k": (Cfg, {"table": {"k": {"class": "plug.ItemSub"}}}),
    "union.item": (Cfg, {"union": {"class": "__main__.Holder", "item": {"class": "plug.ItemSub"}}}),
    "other.inner": (Cfg, {"other": {"class": "__main__.LocalSub", "inner": {"class": "plug.ItemSub"}}}),
    "": (Base | None, {"class": "plug.SubB"}),
    "|": (Item | Base, {"class": "plug.SubB"}),
}

if len(sys.argv) == 1:  # one process per case: a subclass, once imported, stays listed
    for at in CASES:
        for source in ("file", "argv"):
            subprocess.run([sys.executable, __file__, at, source], check=True)
    sys.exit()

at, source = sys.argv[1:]
target, doc = CASES[at]
tmp = pathlib.Path(tempfile.mkdtemp())
sys.path.insert(0, str(tmp))
(tmp / "plug.py").write_text(PLUGIN)
root = at in ("", "|")
if source == "file":
    (tmp / "c.json").write_text(json.dumps(doc))
    argv = ["--config", str(tmp / "c.json")]
else:
    argv = ["--class" if root else f"--{at}.class", "plug.SubB" if root else "plug.ItemSub"]
flag = "--only_in_plug" if root else "--base.only_in_plug"
parser = make_parser(target, argv=argv)
listed = any(flag in a.option_strings for a in parser._actions)
name = {"": "Base | None", "|": "Item | Base"}.get(at, f"Cfg {at}")
print(f"{name:15} named by {source}: {flag} registered: {listed}")
# expected: registered: True on every line, as argv's tag imports its module
# actual:
# Cfg items.0     named by file: --base.only_in_plug registered: False
# Cfg items.0     named by argv: --base.only_in_plug registered: True
# Cfg table.k     named by file: --base.only_in_plug registered: False
# Cfg table.k     named by argv: --base.only_in_plug registered: True
# Cfg union.item  named by file: --base.only_in_plug registered: False
# Cfg union.item  named by argv: --base.only_in_plug registered: True
# Cfg other.inner named by file: --base.only_in_plug registered: False
# Cfg other.inner named by argv: --base.only_in_plug registered: True
# Base | None     named by file: --only_in_plug registered: False
# Base | None     named by argv: --only_in_plug registered: True
# Item | Base     named by file: --only_in_plug registered: False
# Item | Base     named by argv: --only_in_plug registered: True
```
