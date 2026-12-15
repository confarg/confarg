---
filed: 2026-12-15
where:
  - src/confarg/typedload/_construct.py::_construct_namedtuple
  - src/confarg/typedload/_construct.py::_construct_tuple
  - src/confarg/typedload/_construct.py::_construct_union
  - src/confarg/typedload/_construct.py::_construct_bound_tag
  - src/confarg/typedload/_construct.py::_value_matches_type
effort: M
risk: low
impact: none
severity: trivial
blocked_by:
  - REF-150
---

# REF-151 — One walk builds namedtuples and fixed tuples

Construction walks a namedtuple and a fixed tuple with separate functions, although [a namedtuple is a fixed-length sequence](../../architecture/design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence).
The two differ in only four respects: the name a position gets, the wording of the wrong-shape refusal, whether a short list is refused, and the call that builds the result.

- One walk, `_construct_fixed`, with a single `_patched_positions`, builds both kinds.
- `_construct_union` runs a table of rungs (structs, fixed sequences filtered by arity, collections), each through one "first variant that builds" helper.
- Struct-field tags and union tags share the tag binding.
- `_value_matches_type` is asked only about `None`, struct, collection and `Any` variants, so its scalar branches are dead code and go.

A prototype of this change saved 133 of the module's 1,133 code lines, with the suite green and no test of the public API changed.
Its diff is uncommitted in the worktree `.claude/worktrees/agent-ae0edbefe2f24c859`.
One case it leaves untested: a namedtuple's `__base__` patch that holds both a key naming no field and a value the merge refuses.
Which of the two refusals is reported may change, so pin it with a test.

Step 2 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps).
