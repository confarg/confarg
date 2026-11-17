# Questions

Points only the maintainer can settle: missing rationale, undecided trade-offs, anything where guessing would bake in a choice nobody made.
Ask, then record the answer in [../../architecture/](../../architecture/README.md) and delete the file.

One ticket per file, named `Q-<n>-<slug>.md`; see [../README.md](../README.md) for the format.
Questions carry no effort, risk or impact — a question is answered, not implemented.

<!-- tickets:start -->

| Ticket | Severity | Blocked by |
|---|---|---|
| [Q-10 — What should `--help` and completion list below a field the subclasses type differently?](Q-10-what-should-help-and-completion-list-below-a-field-the-subclasses-type-differently.md) | minor (via BUG-113) |  |
| [Q-13 — Where should a union stop picking a variant and refuse?](Q-13-where-should-a-union-stop-picking-a-variant-and-refuse.md) | minor (via BUG-300) |  |
| [Q-14 — What does `dump()` promise, and for which values?](Q-14-what-does-dump-promise-and-for-which-values.md) | minor (via BUG-281) |  |
| [Q-2 — Should a varlen collection's element index flags be hidden from help too?](Q-2-should-a-varlen-collections-element-index-flags-be-hidden-from-help-too.md) |  |  |
| [Q-6 — The untyped-config-rewriter plan is an unapproved proposal no ticket cites — where does it belong?](Q-6-the-untyped-config-rewriter-plan-is-uncited-and-unsettled.md) |  |  |
| [Q-8 — Should a delete on an untyped node be read by its content?](Q-8-should-a-delete-on-an-untyped-node-be-read-by-its-content.md) |  |  |
| [Q-9 — Should a struct-owned opener beside `args` reach the Callable?](Q-9-should-a-struct-owned-opener-beside-args-reach-the-callable.md) |  |  |
| [Q-11 — Should a list read an index key with `int()`, or as `str()` writes one?](Q-11-should-a-list-read-an-index-key-with-int-or-as-str-writes-it.md) |  |  |
| [Q-15 — At v0.0.16, do the adapters keep two readers of argv?](Q-15-at-v0-0-16-do-the-adapters-keep-two-readers-of-argv.md) |  |  |

<!-- tickets:end -->
