# A lint rule is enabled, not hand-fixed once

When lint names a pattern worth banning, the rule is enabled in `.ruff.toml` and the live sites are fixed — a hand fix without the rule means the pattern comes back.
The two rules so far are preview rules in the pinned ruff (0.16.9): `FURB118` (reimplemented-operator — `lambda ec: ec[0]` is `operator.itemgetter`) and `PLW0717` (too-many-statements-in-try-clause — what would catch the multi-statement `try` bodies [REF-53](../../todo/refactors/) closed coming back).
Preview mode is scoped to `[lint]` and paired with `explicit-preview-rules = true`, the setting ruff ships for exactly this narrow opt-in: every other preview rule stays off.
Enabling preview wholesale was measured and rejected: at ruff 0.16.9 this tree reports 3371 errors under full preview, against 5 under the two rules.

Cost: a deliberate oversized `try`, or a deliberate reimplementation of an operator, is now a lint error.
No `try` carries a `# noqa: PLW0717` today: `cli/_build.py`'s dynamic-flag scan, whose whole point is that any failure degrades ([invariants § Fragile couplings](../invariants.md#fragile-couplings)), wraps a single call to its raising core, `_dynamic_flags`, so each caller says how a failure is reported (a warning on a run, a debug log while completing).
Two of `tests/test_callables.py`'s helpers carry a permanent `# noqa: FURB118` with their reason: `_add`, whose point is to be a user-defined function with its own dotted path rather than `operator.add`, and the `handler` in `test_a_declared_self_is_an_ordinary_parameter`, whose point is its declared `self`.
The noqa is the marker that the deviation is a decision, not an oversight; a `try` body that grows statements without one fails lint.
