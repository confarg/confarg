---
filed: 2026-12-20
where:
  - src/confarg/_pipeline.py::_LayerReading
  - src/confarg/_pipeline.py::_apply_locals_layer
effort: M
risk: medium
impact: behavior  # an index override of an appended item's local reaches the item build() puts there
severity: minor  # capped by reach; the symptom is a silent no-op
exotic: true  # three advanced features meeting: a namespace in a namedtuple fragment, appended by --config.<list>+ over a non-empty laid default, then overridden by index
introduced_by: [BUG-219]  # latent: the revision reading a list op's items in merge() assumed no laid default holds an item with a namespace, while FEAT-37 already laid a tuple of namedtuples
---

# BUG-370 — A local in an item appended over a laid default is read at the wrong index

`merge()`'s locals checks read a layer's list ops over the layers below it and nothing else (`_pipeline._LayerReading`), so an item `--config.pts+ frag.yaml` appends is item 0 there; `build()` lays the field default below every source, and puts the item after the default's items.
Over `pts: tuple[Pt, ...] = (Pt(1, 2),)`, `--pts.0.locals.n 5` passes the checks as the fragment's local and then patches the default's item, silently doing nothing, while `--pts.1.locals.n 5`, the index the fragment lands at, is refused as undeclared.
A list default a `default_factory` makes is laid the same way ([a field default is the base layer](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid)), so `list[Pt]` fields meet it too; only a namedtuple among a laid default's items can hold a namespace ([locals](../../architecture/locals.md#a-namespace-in-an-item-a-list-op-holds)).
Fix direction: the locals walk reads the laid defaults as the lowest layer, which calls the factories in `merge()`.

Origin: BUG-219 (#458) read a pending list op's items as the list `build()` makes, and wrote that no laid default holds an item with a namespace; FEAT-37 already laid a tuple of namedtuples, so the bug is latent since then.

```python
import os
import tempfile
from dataclasses import dataclass
from typing import NamedTuple

import confarg


class Pt(NamedTuple):
    x: int = 0
    y: int = 0


@dataclass
class A:
    pts: tuple[Pt, ...] = (Pt(1, 2),)


frag = os.path.join(tempfile.mkdtemp(), "frag.yaml")
with open(frag, "w") as f:
    f.write("x: '${locals.n}'\ny: 9\nlocals: {n: 3}\n")
for i in (0, 1):
    try:
        print(i, confarg.load(A, argv=["--config.pts+", frag, f"--pts.{i}.locals.n", "5"], env={}).pts)
    except confarg.exceptions.ConfargError as e:
        print(i, type(e).__name__, e)
# expected: 0 refused as undeclared (or patching the default's item, which holds no namespace), 1 -> (Pt(x=1, y=2), Pt(x=5, y=9))
# actual:
# 0 (Pt(x=1, y=2), Pt(x=3, y=9))
# 1 LocalsError Local variable 'pts.1.locals.n' is set on the command line but declared by no configuration file. Declare it in a configuration file, or add one with --config.pts.1.locals FILE.
```
