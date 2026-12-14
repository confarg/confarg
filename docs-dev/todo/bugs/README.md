# Bugs

Defects, unapproved divergences between front-ends or channels, and code that deviates from the documented intent.
One ticket per file; see [../README.md](../README.md) for the format, including the [reproduction](../README.md#reproduction) every entry here carries.

Cross-channel parity is mandatory ([invariants.md#cross-channel-parity](../../architecture/invariants.md#cross-channel-parity)), so a parity entry here is a violation nobody has approved, not a design choice.

<!-- tickets:start -->

| Ticket | Severity | Blocked by | Effort | Risk | Impact | Introduced by |
|---|---|---|---|---|---|---|
| [BUG-368 — load_known drops a short option after a run, and every flag under a malformed prefix](BUG-368-load-known-drops-a-short-option-after-a-run-and-every-flag-under-a-malformed-prefix.md) | critical |  | S | medium | config | FEAT-70 |
| [BUG-367 — A union undecided once settled hides its refusal behind a miss](BUG-367-a-union-undecided-once-settled-hides-its-refusal-behind-a-miss.md) | minor, exotic |  | S | low | none | BUG-357 |
| [BUG-369 — The names check claims a third-party module a confarg module shares a name with](BUG-369-the-names-check-claims-a-third-party-module-a-confarg-module-shares-a-name-with.md) | minor |  | S | low | none | REF-127 |
| [BUG-113 — A path below a field the subclasses type differently is refused by vanilla and accepted by the adapters](BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) | minor, exotic |  | M | medium | behavior | PR-38 |
| [BUG-300 — A tag matching variants of two classes is refused as ambiguous](BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md) | minor, exotic |  | M | high | behavior | PR-5, FEAT-13 |
| [BUG-315 — A node anchor below a key no path spells reports a false cycle](BUG-315-a-node-anchor-below-a-key-no-path-spells-reports-a-false-cycle.md) | minor, exotic |  | M | high | behavior | BUG-127 |
| [BUG-331 — A tag's later binding reads a key as the first binding types it](BUG-331-a-tags-later-binding-reads-a-key-as-the-first-binding-types-it.md) | minor, exotic |  | M | high | config | FEAT-13 |
| [BUG-335 — A call returning `None` under an optional Callable is refused](BUG-335-a-call-returning-none-under-an-optional-callable-is-refused.md) | minor, exotic |  | M | medium | behavior | FEAT-61 |
| [BUG-337 — An index key fills every position below it, without a bound](BUG-337-an-index-key-fills-every-position-below-it-without-a-bound.md) | minor, exotic |  | M | medium | behavior | PR-5 |
| [BUG-281 — A method a module publishes off its own instance does not dump as its path](BUG-281-a-method-a-module-publishes-off-its-own-instance-does-not-dump-as-its-path.md) | minor, exotic | FEAT-77 | S | medium | behavior | PR-5 |
| [BUG-320 — Console examples fail on Windows, decoding their output as the locale](BUG-320-console-examples-fail-on-windows-decoding-their-output-as-the-locale.md) | trivial |  | S | low | none | PR-35 |

<!-- tickets:end -->
