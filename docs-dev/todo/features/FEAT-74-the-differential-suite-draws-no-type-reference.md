---
filed: 2026-11-26
where:
  - tests/_differential.py
  - tests/test_differential.py
  - docs-dev/architecture/testing.md
effort: M  # a type[X] leaf drawn from a fixed set of importable classes, and a map kind argv and the environment spell whole
risk: low  # test code only; a red run names a cell, it breaks nothing
impact: none
severity: minor  # no user-facing defect; a hole in the generated search
---

# FEAT-74 — The differential suite draws no type reference

The generated differential suite (`tests/_differential.py`) holds no `type[X]` leaf, and its dict kind draws only `dict[str, V]` keys (`DICT_KEYS`).
So neither a `type[X]` value nor a dict keyed by classes (`dict[type[X], V]`, FEAT-73) is ever spelled across the channel × front-end matrix; their cross-channel reading is pinned by the hand-written `TestClassKeyedDictContract` in `tests/cli/test_backend_contract.py` alone.

Add to `KINDS`:

- a `type[X]` leaf, its values drawn from a fixed set of importable classes (a builtin, a re-exported class such as `json.JSONDecodeError`, its defining module's path), each encoder writing the class's dotted path;
- a map kind keyed by such a leaf, which argv and the environment encode whole (`--w '{...}'`, `APP_W='{...}'`), since a per-key flag or variable is refused there ([a dict keyed by classes is set whole](../../architecture/design-decisions/a-dict-keyed-by-classes-is-set-whole.md)), and a file encodes key by key.

Only spellings confarg already reads are drawn, so the [surface freeze](../README.md#release-gate) does not hold this back.
Update the scope paragraph of [testing.md § The differential suite](../../architecture/testing.md#the-differential-suite) once it lands.
