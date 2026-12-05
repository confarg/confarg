---
filed: 2026-12-05
where:
  - tests/_differential.py
  - tests/test_differential.py
  - docs-dev/architecture/testing.md
effort: M  # a shape of two struct variants sharing a key, told apart by its value's type, spelled per channel
risk: low  # test code only; a red run names a cell, it breaks nothing
impact: none
severity: minor  # no user-facing defect; a hole in the generated search
---

# FEAT-78 — The differential suite draws no struct union

BUG-351 made argv and the environment tell struct variants apart by a value's type as a file does ([a struct match reads a value as the union of its field types](../../architecture/design-decisions/a-struct-match-reads-a-value-as-its-field-types-union.md#a-struct-match-reads-a-value-as-the-union-of-its-field-types)), a cross-channel parity fix checked by seven hand-picked cells alone (`TestAStructMatchReadsATokenAsItsFieldTypesUnionContract`).
The generated suite lists struct unions among the kinds it does not draw ([testing.md § The differential suite](../../architecture/testing.md#the-differential-suite)), so no other pair of field types is searched.

Add a struct-union row to the `KINDS` tables: two variants sharing a key, each typed by a drawn leaf, the value drawn from either leaf and spelled through each channel (`--u.x`, `APP_U__X`, a file's `u: {x: …}`), the expected object the one the [stealing rank](../../architecture/types/stealing-rule.md#stealing-rule) picks at the two field types, or the ambiguity where they tie.
The recorded order switches it on after variable-length tuples, sets and namedtuples, still off in `KINDS` ("each is switched on when the kinds before it pass"); the tagged shape [FEAT-75](FEAT-75-the-differential-suite-draws-no-protocol-field.md) adds can serve its tagged cells.

Only spellings confarg already reads are drawn, so the [surface freeze](../README.md#release-gate) does not hold this back.
Update the scope paragraph of [testing.md § The differential suite](../../architecture/testing.md#the-differential-suite) once it lands.
