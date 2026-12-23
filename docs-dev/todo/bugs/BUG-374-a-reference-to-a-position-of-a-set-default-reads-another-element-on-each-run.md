---
filed: 2026-12-23
where:
  - src/confarg/_default_layer.py::_SetItems
  - src/confarg/_typed_read.py::TypedReading
effort: M
risk: medium
impact: behavior  # a reference that read a random element is refused
severity: critical  # a value that changes from run to run, with no error; exotic if reading a set by position counts as malformed input
introduced_by: [FEAT-38]
---

# BUG-374 — A reference to a position of a set default reads another element on each run

The default layer lays a set default as the list of its items, in the set's own order, so `${tags[0]}` reads whichever element the run's hash seed puts first.
A patch naming a position of a set default is refused for that reason ([a set default has no position](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#a-set-default-has-no-position)); a reference is not.
A list a source writes at a set field has an order, and `${tags[0]}` over it reads the same element on each run.
Fix direction: refuse the subscript where the list is a set default's, which the layer knows (`_SetItems`) and the resolver does not, as the mark is dropped before resolution.

Origin: FEAT-38 laid `default_factory` values, sets included, so that references read them, and did not ask what a position of a set means; before it, the reference missed with a `MissingReferenceError`, so the bug is a regression.

```python
from dataclasses import dataclass, field

import confarg


@dataclass
class S:
    tags: set[str] = field(default_factory=lambda: {"a", "b", "c"})
    m: str = ""


print(confarg.load(S, argv=["--m", "x${tags[0]}"], env={}).m)
# expected: an error, as a set has no first element
# actual, under PYTHONHASHSEED=1, 2 and 4: xa, xc, xb
```
