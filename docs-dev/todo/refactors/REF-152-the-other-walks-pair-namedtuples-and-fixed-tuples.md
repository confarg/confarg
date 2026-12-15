---
filed: 2026-12-15
where:
  - src/confarg/_default_layer.py::_lay_index_patches
  - src/confarg/_typed_merge.py
  - src/confarg/_serialize.py
  - src/confarg/cli/_build.py
  - src/confarg/_naming.py
effort: L
risk: medium
impact: none
severity: trivial
needs_design: true  # the saving is estimated, not measured: each module is sized before it is changed
blocked_by:
  - REF-151
---

# REF-152 — The other walks handle namedtuples and fixed tuples apart

After REF-151, construction builds both fixed-length kinds with one walk and tries union variants as a table of rungs.
Five other places also walk the two kinds with separate code: default layering, typed merge, serialization, the CLI's static flag walk and naming.
Bring the same two patterns to each of them, one module per revision, and measure each one with `footprint.py` before changing it.
The estimate for all five is 150 to 300 code lines.
Where a pair differs in what it does rather than in a few parameters, [look-alike code that behaves differently stays apart](../../architecture/design-decisions/look-alike-code-that-behaves-differently-stays-apart.md#look-alike-code-that-behaves-differently-stays-apart) keeps it apart.
Record the refusal in that note.

Step 3 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps).
