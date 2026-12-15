---
filed: 2026-12-15
where:
  - src/confarg/_parse_cli.py::_looks_like_flag
  - src/confarg/_parse_cli.py::_walk_path
  - src/confarg/cli/_build.py
  - src/confarg/_tags.py
  - src/confarg/cli/_argv.py
  - src/confarg/cli/_prefix.py
effort: M
risk: low
impact: none
severity: trivial
---

# REF-155 — The argv lexing helpers move to a leaf module

`_parse_cli` sits in an import cycle with `_tags`, `_naming` and `_typed_merge`.
Modules reach its helpers through 60 imports placed inside functions, each with its own `noqa`.
`cli/_build.py` has 14 such imports, covering 36 names, and `_tags.py` has 14, covering 22, most of them repeated from one block to the next.
The lexing helpers depend on nothing in the cycle: `_looks_like_flag`, `_normalize_eq_args`, `_EqValue`, `_parse_flag_mode`, `_value_run`, the prefix strippers and `before_separator`.
Move them to a module the cycle does not reach.
If the path-walk primitives (`_walk_path`, `_walk_start`, `_names_at`, `_step_states`, `_resolve_field_type`) can follow them, move those too.
The imports then go to the top of each module, and `cli/_argv.py` and `cli/_prefix.py`, which only forward, can shrink or go.

Step 6 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): 40 to 60 code lines.
