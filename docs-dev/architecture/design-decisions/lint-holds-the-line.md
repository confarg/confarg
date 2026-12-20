# A lint rule is enabled, not hand-fixed once

When lint names a pattern worth banning, the rule is enabled in `.ruff.toml` and the live sites are fixed — a hand fix without the rule means the pattern comes back.
The two rules are preview rules in the pinned ruff: `FURB118` (reimplemented-operator — `lambda ec: ec[0]` is `operator.itemgetter`) and `PLW0717` (too-many-statements-in-try-clause — what catches the multi-statement `try` bodies REF-53 split coming back).
Preview mode is scoped to `[lint]` and paired with `explicit-preview-rules = true`, the setting ruff ships for exactly this narrow opt-in: every other preview rule stays off.
Rejected: enabling preview wholesale, under which ruff 0.16.9 reports on this tree 3371 errors under full preview, against 5 under the two rules.

Cost: a deliberate oversized `try`, or a deliberate reimplementation of an operator, is a lint error.
Such a deviation carries a `# noqa` with its reason, as a test helper does when its point is to be a user-defined function with its own dotted path rather than `operator.add`: the noqa marks the deviation as a decision, not an oversight.
No `try` carries a `# noqa: PLW0717`: the dynamic-flag scan, whose point is that any failure degrades ([invariants § Fragile couplings](../invariants.md#fragile-couplings)), wraps a single call to its raising core, so each caller says how a failure is reported.
