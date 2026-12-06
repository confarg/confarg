---
filed: 2026-12-02
where:
  - src/confarg/typedload/_construct.py::_float_matches_value  # takes a native float and a token, not a native int
effort: S
needs_design: true  # a file's 1 would also match `float` beside `int`, which builds the `int` variant today
risk: high  # the structural match is shared by every channel
impact: behavior  # a refusal becomes a build
severity: minor  # a loud refusal with a workaround: write `1.0`, or the `class` key
introduced_by: [BUG-154]  # made a float read an int, and left the structural match refusing it
---

# BUG-361 — A file's int does not match a float field when two structs are told apart

Under `s: A | B`, two dataclasses each with one field `x`, typed `float` and `bool`, a file's `s: {x: 1.0}` builds `A(x=1.0)`, and `s: {x: 1}` is refused as ambiguous, though a `float` reads an `int` ([a float reads an int as its digits](../../architecture/design-decisions/a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits)) and a `bool` refuses it.
`_float_matches_value` takes a native `float` and a token only, so neither variant matches and the refinement keeps both.
Taking a native int there also makes `A(x: float) | C(x: int)` match twice for `1`, which builds `C` today, so the match needs the rank `int` has above `float`; [BUG-351](BUG-351-a-sub-path-below-a-union-of-two-structs-a-file-builds-is-refused-on-argv-and-the-environment.md) is the same gap for a token.

Origin: a regression of intent in BUG-154, a bug fix, which made `_coerce_float_value` read a native int and did not touch `_float_matches_value`, whose native reading has stood since it was written; before it, the refusal agreed with the coercion.

```python
from dataclasses import dataclass

import confarg
import confarg.exceptions


@dataclass
class A:
    x: float


@dataclass
class B:
    x: bool


@dataclass
class C:
    s: A | B


for x in (1.0, 1):
    try:
        print(confarg.build(C, {"s": {"x": x}}))
    except confarg.exceptions.ConfargError as e:
        print(type(e).__name__, str(e).splitlines()[0])

# expected: C(s=A(x=1.0)) twice
# actual:   C(s=A(x=1.0))
#           AmbiguousUnionError Ambiguous union at 's': cannot distinguish between A, B.
```
