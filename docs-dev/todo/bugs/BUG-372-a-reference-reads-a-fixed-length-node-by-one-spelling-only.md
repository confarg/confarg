---
filed: 2026-12-21
where:
  - src/confarg/_dictexpr/_expressions.py
  - src/confarg/_default_layer.py::_merged_form
effort: M
risk: high
impact: behavior
severity: minor  # a loud miss, and the other spelling works until a source changes the node's form
introduced_by: [FEAT-37]  # PR-391, the layer laying a fixed-length default as its positional list
---

# BUG-372 — A reference reads a fixed-length node by one spelling only

A reference into a namedtuple or a fixed tuple reads a position by its field name or by its index depending on the form the data holds the node in, not on the type.
An untouched default is laid as the positional list, so `${pt.y}` misses there; a source writing a position by name leaves the node keyed by name, so `${pt[1]}` misses there, and `--pt.0 3` leaves it keyed by index, so `${pt.y}` misses again.
The reference walk (`_dictexpr._expressions`, the step raising `'y' is not a valid index`) reads no type; a fix reads a position the way construction does (`_types._fixed_position`), by either spelling, or lays and keys the node in one form ([which defaults are laid](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid)).
A namedtuple of struct instances, laid since FEAT-39, meets it one level down: `${pair.r.p}` misses over `pair: Pair = Pair(Sub(7), Sub(8))`.

Origin: latent since FEAT-37, which laid every sequence default as the positional list a file writes, so an expression could read a default nobody set; the reference walk had read a fixed-length node only in the form a source left it, and a laid namedtuple brought the positional form to a node sources spell by name.

```python
from dataclasses import dataclass
from typing import NamedTuple

import confarg
from confarg.exceptions import ConfargError


class Pt(NamedTuple):
    x: int = 1
    y: int = 2


@dataclass
class Cfg:
    pt: Pt = Pt(5, 6)
    m: int = 0


for argv in (["--m", "${pt.y}"], ["--m", "${pt[1]}", "--pt.x", "3"], ["--m", "${pt.y}", "--pt.0", "3"]):
    try:
        print(confarg.load(Cfg, argv=argv))
    except ConfargError as e:
        print(type(e).__name__, e)
# expected: Cfg(pt=Pt(x=5, y=6), m=6)
#           Cfg(pt=Pt(x=3, y=6), m=6)
#           Cfg(pt=Pt(x=3, y=6), m=6)
# actual:   MissingReferenceError Field 'pt.y' not found: 'y' is not a valid index
#           MissingReferenceError Field 'pt.1' not found in configuration
#           MissingReferenceError Field 'pt.y' not found: 'y' is not a valid index
```
