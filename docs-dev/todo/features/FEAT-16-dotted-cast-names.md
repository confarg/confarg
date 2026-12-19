---
filed: 2026-09-17
where:
  - src/confarg/_typedload/_construct.py::_try_pinned_dict
  - src/confarg/_cast.py
effort: M
risk: medium
impact: behavior
severity: minor  # the first Enum takes the value, and only a configuration naming the other one meets it
---

# FEAT-16 — Let `__cast__` name a leaf type by dotted path

`__cast__` accepts a scalar cast name or a registered leaf's `__name__`, so it cannot name an unregistered `Enum`.
That is the one variant kind a configuration cannot pin when a sibling steals its scalar.
Since a union ranks every value ([a union ranks every value](../../architecture/design-decisions/a-union-ranks-every-value.md#a-union-ranks-every-value)), a `str` sibling does not steal it — `debug` under `str | LogLevel` builds the member — so the case left is another `Enum` of the same rank that shares the value: under `Color | Paint`, `red` builds `Color.RED`, and no file, flag or variable can ask for `Paint.RED` ([cast pinning in files](../../architecture/types/stealing-rule.md#cast-pinning-in-files)).
Accepting `{__cast__: "mymod.LogLevel"}` would close it: `_coerce_leaf` already builds any `Enum`, and a dotted path in a file is what the `class` tag and a callable `bind:` already are.

What the design pass has to settle:

- Only a leaf may be named.
  An unrestricted dotted cast becomes a second, weaker spelling of the class tag, against [an explicit tag opts a leaf back in](../../architecture/design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in).
  Restrict it to what `_coerce_leaf` accepts — `Enum` and registered leaves — and point the error at `class:` otherwise.
- Typo detection.
  Keep the closed-list "Unknown `__cast__` type" message for a bare name; only a dotted name is an import.
- Parity.
  `--value.mymod.Color debug` is not expressible: dotted suffixes collide with nested paths and with `detect_force_cast`'s closed suffix set.
  This widens the approved file-only divergence ([invariants.md#cross-channel-parity](../../architecture/invariants.md#cross-channel-parity)) and needs the maintainer's explicit approval as such.
- Scope.
  It does not remove the warning: a `Literal` over `Enum` members has no dotted name, and a collection variant is not a leaf coercion target at all.
