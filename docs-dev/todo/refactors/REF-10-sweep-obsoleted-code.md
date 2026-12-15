---
filed: 2026-09-12
where:
  - src/confarg/
effort: M
risk: high
impact: none
severity: trivial
blocked_by:  # the sweep runs last: every restructuring step moves its input
  - REF-98
  - REF-151
  - REF-152
  - REF-153
  - REF-154
  - REF-156
  - REF-157
  - REF-158
  - REF-159
---

# REF-10 — Sweep for code obsoleted by past refactors

Helpers, branches and parameters kept alive by a single caller that a later refactor made redundant.
Worth one deliberate pass with coverage data rather than opportunistic deletions.

"One caller" is not the signal.
202 of the 390 private functions in `src/` are referenced once, and sampling them — `_construct_namedtuple`, `_specs_for_field`, `_resolve_fn_spec` — shows deliberate decomposition of long functions and dispatch-table entries, not dead weight.
Inlining them would make the code worse.
Score candidates by reachability instead, which is what the audit of 2026-09-24 did.
Its zero-caller helpers (`_types._is_collection`, `_types._callable_return_type`) and its unreachable evaluator branches in `_dictexpr` went with REF-52, and the argparse adapter's ignored parameter and test-only path with its completion walk (BUG-359).

What is left for this ticket is the part that needs coverage data rather than reading: branches reachable in principle but exercised by no test and no documented behavior.
Note the pattern REF-52 found — a coverage test that calls a private function directly, bypassing the validation that makes the branch unreachable, keeps that branch alive and hides it from exactly this sweep.
`tests/test_coverage_gaps.py` is where to look first: three such tests kept the evaluator's `op_func is None` branches alive until REF-52.

The sweep is step 10 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps).
A measurement on 2026-12-14 shows its method and its size:

1. Run coverage over the whole suite with `--cov-context=test`, so that each line records which tests reached it.
2. Label each test by the `confarg` names it reaches, following imports and the module's own helpers.
   A test is public when every name it reaches is in `confarg.__all__`, an adapter's `__all__` or `confarg.exceptions`, and when it uses only the shared loader fixtures.
   Any other test is internal.
3. List the lines that only internal tests reach, and the lines that no test reaches, grouped by function.

That run found 388 statements reached only by internal tests, 1,362 reached by none, and 32 functions with 143 statements that no public test reaches.
In `_dictexpr`, `_eval_boolop`, `_eval_ifexp` and `_eval_method` are part of the language even though no public test reaches them: give them a public test rather than deleting them.

Noticed in the review of BUG-197/BUG-250: `cli._build._match_opener_suffix` loops on `str.endswith` to split an opener off a flag, where `str.removesuffix` per opener says the same in less.
