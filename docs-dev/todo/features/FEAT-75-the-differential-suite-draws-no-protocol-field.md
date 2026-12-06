---
filed: 2026-11-29
where:
  - tests/_differential.py
  - tests/test_differential.py
  - docs-dev/architecture/testing.md
effort: M  # a tagged-struct shape in the KINDS tables, its spelling per channel; the Greets pool exists
risk: low  # test code only; a red run names a cell, it breaks nothing
impact: none
severity: minor  # no user-facing defect; a hole in the generated search
---

# FEAT-75 — The differential suite draws no Protocol field

FEAT-57 reads a Protocol field by the class its class key names, and FEAT-2 reads a callback Protocol as a Callable, on every channel and front-end ([a class conforms to a Protocol by its members](../../architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members), [a callback Protocol reads as a Callable](../../architecture/design-decisions/a-callback-protocol-reads-as-a-callable.md#a-callback-protocol-reads-as-a-callable)).
The generated suite draws a Protocol only as the `type[Greets]` leaf; a field annotated `Greets` and a callback Protocol field are checked across channels by the hand-written `tests/test_protocol_fields.py` alone.

Add a tagged-struct shape to the `KINDS` tables: a `Greets` field whose value names `StructuralGreeter` or `NominalGreeter` with the class key, its fields beside it, spelled through each channel (`--g.class`, `APP_G__CLASS`, a file's `class` key), the expected object built from the drawn class.
The same shape then serves the struct unions and plain classes the scope paragraph lists as undrawn; a callback Protocol cell, drawing a function path, can follow once `Callable` is drawn.
It serves subclass dispatch too, which nothing draws either: a field typed by a struct with subclasses, its value naming by the class key a subclass or the declared base itself, and a generic base at a parameterized field (`Box` named at `Box[int]`).
The `Greets` pool names an implementer, never the declared type, so it cannot spell the base named at its own field, whose registration recursed on every adapter (BUG-358); that cell is checked by the hand-written `TestATagNamingTheBaseItselfContract` alone.

Only spellings confarg already reads are drawn, so the [surface freeze](../README.md#release-gate) does not hold this back.
Update the scope paragraph of [testing.md § The differential suite](../../architecture/testing.md#the-differential-suite) once it lands.
