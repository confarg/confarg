---
filed: 2026-12-15
where:
  - src/confarg/dictexpr/_expressions.py::_Prefixer
  - src/confarg/dictexpr/_expressions.py::prefix_references
  - src/confarg/dictexpr/_expressions.py::relative_references
effort: S
risk: medium  # the anchoring rules are subtle; a wrong rewrite of a reference may pass the existing tests
impact: none
severity: trivial
blocked_by:
  - REF-150
---

# REF-158 — Five functions rewrite references

The expression engine rewrites `${...}` references in five places: `_Prefixer` and `_DotRunPrefixer`, `_prefix_content`, `_rewrite_content`, `prefix_references`, `relative_references`, `canonicalize_references` and `_strip_anchor`.
`_map_strings`, `_map_expressions` and `_map_text` also map over the same strings.
Replace them with one `_map_references(data, rewrite)` and keep inside the rules of [reference anchoring](../../architecture/expressions/reference-anchoring.md).
Its rejected options (stand-in names, rewriting text instead of the tree) still apply.

Step 8 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): about 25 code lines.
