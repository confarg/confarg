---
filed: 2026-11-22
where:
  - src/confarg/_serialize.py::_held_attribute  # the class-attribute rule, applied to a dataclass field too
  - src/confarg/_serialize.py::_unheld_member_error  # "is not set on the instance", for a field that reads its default
effort: S  # a dataclass field whose class attribute is its declared default counts as held; the plain-class rule stays
risk: medium  # TestDumpWritesWhatTheObjectHolds covers an init=False field set in __post_init__ and one never set, not this one
impact: behavior
severity: minor  # refused loudly; default_factory, or an assignment in __post_init__, puts the value on the instance
introduced_by: [FEAT-14, BUG-153]  # PR-449, which read a struct's members through _held_attribute
---

# BUG-354 — An `init=False` field with a plain default is refused by the dump

`dump()` refuses a dataclass whose `init=False` field has a plain `default` and was never assigned, with `field 'last' of Gate is not set on the instance`.
Python keeps such a default on the class only, since the generated `__init__` does not assign an `init=False` field that has no `default_factory`, but the dataclass reads it as the instance's value: `gate.last`, `asdict()`, `repr()` and `==` all see `0.0`.
[A dataclass dumps the fields it stores](../../architecture/design-decisions/the-object-dump-writes-state.md#a-dataclass-dumps-the-fields-it-stores) says the field is written.
`_held_attribute` applies the plain-class rule to it instead, that a class attribute is the class's value and not the instance's ([a plain class dumps the parameters it holds](../../architecture/design-decisions/the-object-dump-writes-state.md#a-plain-class-dumps-the-parameters-it-holds)).
That rule was argued for `class P: seed = 0` beside an `__init__` that never stores `seed`, where the class attribute is unrelated to what was passed; on a dataclass, the class attribute is the field's declared default.
The message is wrong too: the field reads `0.0` on the instance.
The test of a field never set, `_StateNeverSet`, declares no default, so the field there is really unset.
Fix direction: for a dataclass field, a class attribute that is the field's declared `default` counts as held.

Origin: regression from FEAT-14 and BUG-153 (PR-449, "Set a struct through its constructor's parameters, a dataclass's too").
Before it, `_serialize_struct` read every field of `dataclasses.fields()` with a plain `getattr`, which finds the class default, so the dump wrote `{period: 1.0, last: 0.0}` *(inferred from the parent's code, not run there)*.
PR-449 introduced `_held_attribute`, to stop a plain class from dumping a class attribute its constructor never stored, and routed the dataclass's stored fields through it as well.
No other open bug names that origin.

```python
from dataclasses import asdict, dataclass, field

import confarg


@dataclass
class Gate:
    period: float = 1.0
    last: float = field(init=False, default=0.0)


gate = Gate()
print("asdict:", asdict(gate))
print("dump:  ", confarg.dump(gate))
# expected: dump:   {'period': 1.0, 'last': 0.0}, as asdict() writes it
# actual:   confarg.exceptions.ConfargError: Cannot serialize Gate at the root: field 'last' of Gate is not set on the instance.
```
