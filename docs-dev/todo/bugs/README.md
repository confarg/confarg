# Bugs

Defects, unapproved divergences between front-ends or channels, and code that deviates from the documented intent.
One ticket per file; see [../README.md](../README.md) for the format, including the [reproduction](../README.md#reproduction) every entry here carries.

Cross-channel parity is mandatory ([invariants.md#cross-channel-parity](../../architecture/invariants.md#cross-channel-parity)), so a parity entry here is a violation nobody has approved, not a design choice.

<!-- tickets:start -->

| Ticket | Severity | Blocked by | Effort | Risk | Impact | Introduced by |
|---|---|---|---|---|---|---|
| [BUG-358 — A tag naming the base itself recurses in flag registration](BUG-358-a-tag-naming-the-base-itself-recurses-in-flag-registration.md) | major |  | S | medium | behavior | FEAT-57, FEAT-2 |
| [BUG-287 — An append at the top of a root file for a list-or-struct union crashes](BUG-287-an-append-at-the-top-of-a-root-file-for-a-list-or-struct-union-crashes.md) | minor, exotic |  | S | medium | behavior | PR-458 |
| [BUG-344 — A cast word a dict variant holds as a key is described as a cast](BUG-344-a-cast-word-a-dict-variant-holds-as-a-key-is-described-as-a-cast.md) | minor, exotic |  | S | low | behavior | PR-91, BUG-94 |
| [BUG-356 — A `*args` annotated with an unpacked tuple is read as a list of it](BUG-356-a-var-positional-annotated-with-an-unpacked-tuple-is-read-as-a-list-of-it.md) | minor, exotic |  | S | low | behavior | PR-5 |
| [BUG-361 — A file's int does not match a float field when two structs are told apart](BUG-361-a-files-int-does-not-match-a-float-field-when-two-structs-are-told-apart.md) | minor |  | S | high | behavior | BUG-154 |
| [BUG-257 — A lone expression token on a list flag is one item, where the environment reads it as the whole list](BUG-257-a-lone-expression-token-on-a-list-flag-is-one-item.md) | minor |  | M | medium | behavior | PR-5 |
| [BUG-300 — A tag matching variants of two classes is refused as ambiguous](BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md) | minor, exotic |  | M | high | behavior | PR-5, FEAT-13 |
| [BUG-315 — A node anchor below a key no path spells reports a false cycle](BUG-315-a-node-anchor-below-a-key-no-path-spells-reports-a-false-cycle.md) | minor, exotic |  | M | high | behavior | BUG-127 |
| [BUG-325 — A lone variable value is no one-item list](BUG-325-a-lone-variable-value-is-no-one-item-list.md) | minor |  | M | medium | behavior | PR-5 |
| [BUG-331 — A tag's later binding reads a key as the first binding types it](BUG-331-a-tags-later-binding-reads-a-key-as-the-first-binding-types-it.md) | minor, exotic |  | M | high | config | FEAT-13 |
| [BUG-335 — A call returning `None` under an optional Callable is refused](BUG-335-a-call-returning-none-under-an-optional-callable-is-refused.md) | minor, exotic |  | M | medium | behavior | FEAT-61 |
| [BUG-337 — An index key fills every position below it, without a bound](BUG-337-an-index-key-fills-every-position-below-it-without-a-bound.md) | minor, exotic |  | M | medium | behavior | PR-5 |
| [BUG-343 — A class key a lower layer holds where the config walk does not reach is not imported before registration](BUG-343-a-class-key-a-lower-layer-holds-where-the-config-walk-does-not-reach-is-not-pre-imported.md) | minor, exotic |  | M | medium | behavior | BUG-6 |
| [BUG-351 — A sub-path below a union of two structs a file builds is refused on argv and the environment](BUG-351-a-sub-path-below-a-union-of-two-structs-a-file-builds-is-refused-on-argv-and-the-environment.md) | minor |  | M | high | behavior | PR-5 |
| [BUG-357 — A reference below a union a structural match decides misses a default](BUG-357-a-reference-below-a-union-a-structural-match-decides-misses-a-default.md) | minor |  | M | high | behavior | FEAT-37 |
| [BUG-359 — Completion never registers flags from the line being completed](BUG-359-completion-never-registers-flags-from-the-line-being-completed.md) | minor |  | M | medium | behavior | PR-5, PR-13 |
| [BUG-281 — A method a module publishes off its own instance does not dump as its path](BUG-281-a-method-a-module-publishes-off-its-own-instance-does-not-dump-as-its-path.md) | minor, exotic | FEAT-77 | S | medium | behavior | PR-5 |
| [BUG-113 — A path below a field the subclasses type differently is refused by vanilla and accepted by the adapters](BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) | minor, exotic | BUG-360 | M | medium | behavior | PR-38 |
| [BUG-360 — A tagged node lists the flags of its sibling classes](BUG-360-a-tagged-node-lists-the-flags-of-its-sibling-classes.md) | minor | BUG-358 | M | medium | behavior | PR-38, PR-59 |
| [BUG-320 — Console examples fail on Windows, decoding their output as the locale](BUG-320-console-examples-fail-on-windows-decoding-their-output-as-the-locale.md) | trivial |  | S | low | none | PR-35 |
| [BUG-348 — `.gitignore`'s `parts/` pattern hides `examples/readme/parts/`, which the README quotes](BUG-348-gitignore-parts-pattern-hides-the-readme-parts-example.md) | trivial |  | S | low | none | BUG-322 |

<!-- tickets:end -->
