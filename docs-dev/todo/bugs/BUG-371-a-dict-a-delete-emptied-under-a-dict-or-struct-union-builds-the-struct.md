---
filed: 2026-12-21
where:
  - src/confarg/_typedload/_construct.py::_construct_union
  - src/confarg/_default_layer.py::_held
effort: M
risk: medium
impact: behavior  # an emptied dict stays a dict at a dict-or-struct union
severity: critical  # no error: the field holds another type than the one the sources wrote; ordinary by reach, two features meeting (a dict-or-struct union read from a file, a key delete)
introduced_by: [PR-5]  # latent: union construction has tried the struct variants' structural match before the collection variants since the initial version
---

# BUG-371 — A dict a delete emptied under a dict-or-struct union builds the struct

At `d: dict[str, int] | Inner`, where `Inner` builds from nothing, a dict whose keys a delete removed reaches construction as `{}`, and the union's structural match reads `{}` as `Inner`, before any collection variant is tried ([union construction](../../architecture/types/construction.md#union-construction)).
A file's `d: {a: 1}` and `--d.a-` build `Inner(v=0)`, and so does `--d.a-` over the default `field(default_factory=lambda: {"a": 1})`, which is laid as the layer below every source ([a field default is the base layer](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#a-dicts-deleted-key-stays-gone)).
No spelling selects the dict variant, so there is no workaround but declaring the field otherwise.
A `{}` a source writes itself builds `Inner` by the same rule; that one is the union's recorded reading of an ambiguous value, and this ticket is about the dict that was one before its keys were deleted.
Fix direction: the union keeps the variant the value below the delete was built as, as the dict variant's base, rather than reading the remainder afresh; a pin only where the default layer laid the dict would make a default differ from a file holding the same value.

Origin: the initial version (#5) tried the struct variants' structural match before the collection variants, so any `{}` at a union holding an all-defaults struct builds the struct; a key delete that empties a dict meets that rule, which no revision since has asked about.
Latent.

```python
import os
import tempfile
from dataclasses import dataclass, field

import confarg


@dataclass
class Inner:
    v: int = 0


@dataclass
class U:
    d: dict[str, int] | Inner


@dataclass
class WithDefault:
    d: dict[str, int] | Inner = field(default_factory=lambda: {"a": 1})


base = os.path.join(tempfile.mkdtemp(), "u.yaml")
with open(base, "w") as f:
    f.write("d: {a: 1}\n")
print(confarg.load(U, files=[base], argv=["--d.a-"], env={}))
print(confarg.load(WithDefault, argv=["--d.a-"], env={}))
# expected: U(d={}) and WithDefault(d={})
# actual:
# U(d=Inner(v=0))
# WithDefault(d=Inner(v=0))
```
