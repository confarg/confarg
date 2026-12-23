# Bugs

Defects, unapproved divergences between front-ends or channels, and code that deviates from the documented intent.
One ticket per file; see [../README.md](../README.md) for the format, including the [reproduction](../README.md#reproduction) every entry here carries.

Cross-channel parity is mandatory ([invariants.md#cross-channel-parity](../../architecture/invariants.md#cross-channel-parity)), so a parity entry here is a violation nobody has approved, not a design choice.

<!-- tickets:start -->

| Ticket | Severity | Blocked by | Effort | Risk | Impact | Introduced by |
|---|---|---|---|---|---|---|
| [BUG-374 — A reference to a position of a set default reads another element on each run](BUG-374-a-reference-to-a-position-of-a-set-default-reads-another-element-on-each-run.md) | critical |  | M | medium | behavior | FEAT-38 |
| [BUG-281 — A method a module publishes off its own instance does not dump as its path](BUG-281-a-method-a-module-publishes-off-its-own-instance-does-not-dump-as-its-path.md) | minor, exotic |  | S | medium | behavior | PR-5 |
| [BUG-373 — Two keys sharing a placeholder lose the first one's value](BUG-373-two-keys-sharing-a-placeholder-lose-the-first-ones-value.md) | minor, exotic |  | S | low | behavior | FEAT-77 |
| [BUG-113 — A path below a field the subclasses type differently is refused by vanilla and accepted by the adapters](BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) | minor, exotic |  | M | medium | behavior | PR-38 |
| [BUG-300 — A tag matching variants of two classes is refused as ambiguous](BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md) | minor, exotic |  | M | high | behavior | PR-5, FEAT-13 |
| [BUG-315 — A node anchor below a key no path spells reports a false cycle](BUG-315-a-node-anchor-below-a-key-no-path-spells-reports-a-false-cycle.md) | minor, exotic |  | M | high | behavior | BUG-127 |
| [BUG-331 — A tag's later binding reads a key as the first binding types it](BUG-331-a-tags-later-binding-reads-a-key-as-the-first-binding-types-it.md) | minor, exotic |  | M | high | config | FEAT-13 |
| [BUG-335 — A call returning `None` under an optional Callable is refused](BUG-335-a-call-returning-none-under-an-optional-callable-is-refused.md) | minor, exotic |  | M | medium | behavior | FEAT-61 |
| [BUG-337 — An index key fills every position below it, without a bound](BUG-337-an-index-key-fills-every-position-below-it-without-a-bound.md) | minor, exotic |  | M | medium | behavior | PR-5 |
| [BUG-370 — A local in an item appended over a laid default is read at the wrong index](BUG-370-a-local-in-an-item-appended-over-a-laid-default-is-read-at-the-wrong-index.md) | minor, exotic |  | M | medium | behavior | BUG-219 |

<!-- tickets:end -->
