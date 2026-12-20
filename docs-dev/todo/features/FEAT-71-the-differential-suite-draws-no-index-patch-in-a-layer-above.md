---
filed: 2026-11-23
where:
  - tests/test_differential.py::_split
  - tests/_differential.py
  - docs-dev/architecture/testing.md
effort: M  # a fourth choice in _split and a patch spelling per channel; the argv and env spellings exist (examples/13_collection_items)
risk: low  # test code only; a red run names a cell, it breaks nothing
impact: none
severity: minor  # no user-facing defect; a hole in the generated search
---

# FEAT-71 — The differential suite draws no index patch in a layer above

Since Q-11, every sequence on every channel reads an index key through the one reader `_types._spelled_position` ([an index is spelled as `str()` writes it](../../architecture/design-decisions/an-index-is-spelled-as-str-writes-it.md)): a file's `{"0": v}` or `{"-1": v}`, a `--xs.0` flag, an `APP_XS__0` variable, a `${xs.0}` reference.
That is a cross-channel decision, but the tests that hold it check each channel by hand.

The split property of `tests/test_differential.py` (d) parts a value between a file below and argv or the environment above, each field whole in one layer, both for a struct, or a decoy below; it never has the upper layer patch one item of a sequence the lower one holds.
Add that choice for a `Shape.SEQ` field (and `Shape.FIXED`): the lower layer holds a whole value, the upper one patches drawn indices, spelled non-negative or negative, through each channel's index spelling, and the expected object is the lower value with those items replaced.
A patch in a file above a file is a second form of the same cell; the file-below/argv-above form comes first.

Only spellings confarg already reads are drawn, so the [surface freeze](../README.md#release-gate) does not hold this back; refused spellings (`01`, `+1`) keep their hand-written tests in `tests/_typedload/test_construct.py`.
Update the scope paragraph of [testing.md § The differential suite](../../architecture/testing.md#the-differential-suite) once it lands.
