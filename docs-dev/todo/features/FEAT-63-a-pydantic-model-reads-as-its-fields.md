---
filed: 2026-11-09
where:
  - src/confarg/_types.py::_init_fields
effort: M
needs_design: true  # whether to read the class's __signature__ before its __init__, which other classes it changes, and the dump side
risk: high  # the member walk feeds construction, argv, help, the default layer and the dump alike
impact: behavior
severity: minor  # the fields are reachable under `data`, a spelling nobody would guess
---

# FEAT-63 — A pydantic model reads as its fields

A `pydantic.BaseModel` field is read through its `__init__`, `(self, /, **data)`, so its fields sit under a member named `data`: `--p.a 4` is refused (`Unknown argument: '--p.a'`), a file's `p: {a: 4}` is refused (`Unknown field(s) ['a'] for Pm at 'p'. Valid fields: ['data']`), and `--p.data.a 4` builds `Pm(a=4)` (run, pydantic 2.14).
pydantic publishes the fields as the class's `__signature__`, `(*, a: int = 1)`, which [a struct's members are its constructor's parameters](../../architecture/design-decisions/a-structs-members-are-its-constructors-parameters.md) does not read.

The design pass decides whether the member walk reads `inspect.signature(cls)` where a class sets `__signature__`, which other classes that changes (any class with a custom `__signature__`), and how `dump()` reads such a model back.
Precedents: jsonargparse and tyro read a pydantic model by its fields.
A `**kwargs` is a member named by it, typed by its annotation ([design decision](../../architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it)); this one is the case where the class says what its keyword arguments are.
