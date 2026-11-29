# Bugs

Defects, unapproved divergences between front-ends or channels, and code that deviates from the documented intent.
One ticket per file; see [../README.md](../README.md) for the format, including the [reproduction](../README.md#reproduction) every entry here carries.

Cross-channel parity is mandatory ([invariants.md#cross-channel-parity](../../architecture/invariants.md#cross-channel-parity)), so a parity entry here is a violation nobody has approved, not a design choice.

<!-- tickets:start -->

| Ticket | Severity | Blocked by | Effort | Risk | Impact | Introduced by |
|---|---|---|---|---|---|---|
| [BUG-345 — A token after a JSON-array append is dropped on argparse and cyclopts](BUG-345-a-token-after-a-json-array-append-is-dropped-on-argparse-and-cyclopts.md) | critical |  | S | medium | config | PR-72 |
| [BUG-347 — cyclopts accepts a delete flag with an `=` value](BUG-347-cyclopts-accepts-a-delete-flag-with-an-equals-value.md) | critical |  | S | medium | config | PR-72 |
| [BUG-327 — An argv scalar cast leaves its expression unresolved](BUG-327-an-argv-scalar-cast-leaves-its-expression-unresolved.md) | critical |  | M | high | config | PR-50 |
| [BUG-331 — A tag's later binding reads a key as the first binding types it](BUG-331-a-tags-later-binding-reads-a-key-as-the-first-binding-types-it.md) | critical |  | M | high | config | FEAT-13 |
| [BUG-332 — A token the host framework bound as a value is read again as a confarg flag](BUG-332-a-token-the-host-bound-as-a-value-is-read-again-as-a-confarg-flag.md) | critical |  | M | medium | config | PR-72, REF-72 |
| [BUG-337 — An index key fills every position below it, without a bound](BUG-337-an-index-key-fills-every-position-below-it-without-a-bound.md) | critical |  | M | medium | behavior | PR-5 |
| [BUG-346 — A token after a fixed-arity flag's JSON value is dropped on click and typer](BUG-346-a-token-after-a-fixed-arity-flags-json-value-is-dropped-on-click-and-typer.md) | critical |  | M | medium | config | BUG-87, REF-72 |
| [BUG-300 — A tag matching variants of two classes is refused as ambiguous](BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md) | major |  | M | high | behavior | PR-5, FEAT-13 |
| [BUG-315 — A node anchor below a key no path spells reports a false cycle](BUG-315-a-node-anchor-below-a-key-no-path-spells-reports-a-false-cycle.md) | major |  | M | high | behavior | BUG-127 |
| [BUG-319 — Construction refuses a combination of `enum.Flag` members](BUG-319-construction-refuses-a-combination-of-enum-flag-members.md) | major |  | M | low | behavior | PR-46 |
| [BUG-176 — A bare optional fixed-arity flag gets a one-value usage line](BUG-176-a-bare-optional-fixed-arity-flag-gets-a-one-value-usage.md) | minor |  | S | low | behavior | PR-77 |
| [BUG-281 — A method a module publishes off its own instance does not dump as its path](BUG-281-a-method-a-module-publishes-off-its-own-instance-does-not-dump-as-its-path.md) | minor |  | S | medium | behavior | PR-5 |
| [BUG-287 — An append at the top of a root file for a list-or-struct union crashes](BUG-287-an-append-at-the-top-of-a-root-file-for-a-list-or-struct-union-crashes.md) | minor |  | S | medium | behavior | PR-458 |
| [BUG-328 — The append mount naming no field echoes `--config.+` as `--config+`](BUG-328-the-append-mount-naming-no-field-echoes-config-dot-plus-as-config-plus.md) | minor |  | S | low | behavior | PR-209 |
| [BUG-334 — A class object under a Callable skips the factory check its path meets](BUG-334-a-class-object-under-a-callable-skips-the-factory-check-its-path-meets.md) | minor |  | S | low | behavior | PR-93 |
| [BUG-338 — A list keeps the last of two spellings of one index](BUG-338-a-list-keeps-the-last-of-two-spellings-of-one-index.md) | minor |  | S | low | behavior | PR-5 |
| [BUG-344 — A cast word a dict variant holds as a key is described as a cast](BUG-344-a-cast-word-a-dict-variant-holds-as-a-key-is-described-as-a-cast.md) | minor |  | S | low | behavior | PR-91, BUG-94 |
| [BUG-96 — A bare scalar flag exits with the framework's own error on all four adapters](BUG-96-a-bare-scalar-flag-exits-with-the-frameworks-own-error-on-the-adapters.md) | minor |  | M | low | behavior | PR-5, PR-13, PR-26, BUG-179 |
| [BUG-181 — An out-of-domain Literal or Enum flag exits with the framework's choice error on the adapters](BUG-181-an-out-of-domain-literal-or-enum-flag-exits-with-the-frameworks-choice-error.md) | minor |  | M | medium | behavior | PR-5, PR-13, PR-26 |
| [BUG-240 — A `*args` parameter cannot be set under the `args` of `bind:` or `call:`](BUG-240-a-var-positional-parameter-cannot-be-set-under-args.md) | minor |  | M | medium | behavior | PR-5 |
| [BUG-257 — A lone expression token on a list flag is one item, where the environment reads it as the whole list](BUG-257-a-lone-expression-token-on-a-list-flag-is-one-item.md) | minor |  | M | medium | behavior | PR-5 |
| [BUG-325 — A lone variable value is no one-item list](BUG-325-a-lone-variable-value-is-no-one-item-list.md) | minor |  | M | medium | behavior | PR-5 |
| [BUG-333 — A bare config flag is refused before an earlier bare flag on vanilla and cyclopts](BUG-333-a-bare-config-flag-is-refused-before-an-earlier-bare-flag-on-vanilla-and-cyclopts.md) | minor |  | M | medium | behavior | BUG-51, BUG-233, BUG-236, BUG-110, BUG-114 |
| [BUG-335 — A call returning `None` under an optional Callable is refused](BUG-335-a-call-returning-none-under-an-optional-callable-is-refused.md) | minor |  | M | medium | behavior | FEAT-61 |
| [BUG-343 — A class key a lower layer holds where the config walk does not reach is not imported before registration](BUG-343-a-class-key-a-lower-layer-holds-where-the-config-walk-does-not-reach-is-not-pre-imported.md) | minor |  | M | medium | behavior | BUG-6 |
| [BUG-269 — A constructor's own exception escapes construction raw, with no path](BUG-269-a-constructors-own-exception-escapes-construction-raw.md) | minor |  | L | high | api | PR-5 |
| [BUG-113 — A path below a field the subclasses type differently is refused by vanilla and accepted by the adapters](BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) | minor | Q-10 | M | medium | behavior | PR-38 |
| [BUG-320 — Console examples fail on Windows, decoding their output as the locale](BUG-320-console-examples-fail-on-windows-decoding-their-output-as-the-locale.md) | trivial |  | S | low | none | PR-35 |
| [BUG-336 — Typer's completion registers a dynamic flag with unescaped help](BUG-336-a-typer-completion-lists-a-dynamic-flag-with-unescaped-help.md) | trivial |  | S | low | behavior | BUG-226 |
| [BUG-348 — `.gitignore`'s `parts/` pattern hides `examples/readme/parts/`, which the README quotes](BUG-348-gitignore-parts-pattern-hides-the-readme-parts-example.md) | trivial |  | S | low | none | BUG-322 |

<!-- tickets:end -->
