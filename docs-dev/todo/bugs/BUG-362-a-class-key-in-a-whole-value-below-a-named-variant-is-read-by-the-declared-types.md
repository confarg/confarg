---
filed: 2026-12-05
where:
  - src/confarg/_tags.py::argv_values  # types each path by the walk of the declared types, never by the naming argv gives
  - src/confarg/_tags.py::_tags_from_argv_values
effort: M
risk: medium  # the scan feeds both the adapters' class keys and their callable argument flags
impact: none  # registration and completion only: what parses and builds is unchanged
severity: minor  # help and completion offer a flag the parse refuses; nothing that builds is refused
exotic: true  # three advanced features meeting: union variants typing one member apart, a tag naming one, a class key inside a whole value below it
introduced_by: [BUG-360]
---

# BUG-362 — A class key in a whole value below a named variant is read by the declared types

The adapters' tag scan reads the class keys of argv's whole `{…}` values where the walk of the target's declared types decodes them (`_tags.argv_values`, `_resolve_field_type`), with no naming.
Where the variant a tag names types a member apart from the other variants, that walk does not find the field that reads the value whole.
The scan then skips the value, its class key names nothing, and registration falls back to every subclass below that path: the defect [a named node registers its class alone](../../architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone) closed, one level down.
Vanilla's loop types the path by the named variant and builds the class the value names.

Origin: BUG-360, a bug fix, added the scan of whole values so a value restating a tag names a class as `--<path>.class` does, and typed its paths as the existing blob scan (`cli._build._blob_document_from_argv`) does, by the declared types.
Before it, registration folded below every node whatever the tags said, so this corner is latent, not a regression.

## Reproduction

```python
import argparse
from dataclasses import dataclass, field

import confarg
from confarg.cli.argparse import populate_parser


@dataclass
class InnerA:
    a: int = 0


@dataclass
class InnerA1(InnerA):
    a1: int = 0


@dataclass
class InnerA2(InnerA):
    a2: int = 0


@dataclass
class S1:
    inner: InnerA = field(default_factory=InnerA)


@dataclass
class S2:
    inner: int = 0


@dataclass
class Cfg:
    u: S1 | S2 = field(default_factory=S1)


argv = ["--u.class", "__main__.S1", "--u.inner", '{"class": "__main__.InnerA1"}']
parser = argparse.ArgumentParser()
populate_parser(Cfg, parser, argv=argv)
print("registered:", sorted(a.dest for a in parser._actions if "inner" in a.dest))
print("vanilla builds:", confarg.load(Cfg, argv=argv, env={}))
```

Expected: `registered: ['u.inner', 'u.inner.a', 'u.inner.a1', 'u.inner.class']`, the class the value names alone.

Actual:

```text
registered: ['u.inner', 'u.inner.a', 'u.inner.a1', 'u.inner.a2', 'u.inner.class']
vanilla builds: Cfg(u=S1(inner=InnerA1(a=0, a1=0)))
```
