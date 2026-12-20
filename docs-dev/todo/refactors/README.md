# Refactors

Code that works but should be cleaner: duplication, misplaced modules, dead weight, test hygiene, performance.
One ticket per file; see [../README.md](../README.md) for the format.

A refactor whose impact is anything but `none` is not really a refactor — it reaches users, and wants either a decision in [../../architecture/design-decisions/README.md](../../architecture/design-decisions/README.md) or a different board.

Working on refactoring should never modify tests, unless the ticket is about refactoring tests.

<!-- tickets:start -->

| Ticket | Severity | Blocked by | Effort | Risk | Impact |
|---|---|---|---|---|---|
| [REF-41 — Keep the click and typer docstrings literal, or assign them from a template](REF-41-click-and-typer-context-are-the-same-file.md) | trivial |  | S | low | none |
| [REF-46 — The restart handler hand-rolls the nested descent `_merge._peek_nested` was written for](REF-46-near-duplicate-helpers-in-the-merge-core.md) | trivial |  | S | medium | behavior |
| [REF-98 — `_typed_read._read` and `_serialize.written_form` are one walk spelled twice](REF-98-typed_read-read-and-written-form-are-one-walk.md) | trivial |  | S | low | none |
| [REF-117 — Two rules elide a long path](REF-117-two-rules-elide-a-long-path.md) | trivial |  | S | low | behavior |
| [REF-154 — Three formats, three refusals of a key written twice](REF-154-one-refusal-of-a-key-written-twice.md) | trivial |  | S | low | none |
| [REF-157 — The file walk threads its state by hand](REF-157-the-file-walk-threads-its-state-by-hand.md) | trivial |  | S | low | none |
| [REF-27 — Tests of the neutral flag model still live under `tests/cli/argparse/`](REF-27-neutral-flag-tests-under-argparse.md) | trivial |  | M | low | none |
| [REF-108 — The library steers by process-wide warning filters](REF-108-the-library-steers-by-process-wide-warning-filters.md) | trivial |  | M | medium | behavior |
| [REF-150 — `typedload` and `dictexpr` become internal packages](REF-150-typedload-and-dictexpr-become-internal.md) | trivial |  | M | low | none |
| [REF-155 — The argv lexing helpers move to a leaf module](REF-155-the-argv-lexing-helpers-move-to-a-leaf-module.md) | trivial |  | M | low | none |
| [REF-153 — Message factories with a single call site](REF-153-single-call-site-message-factories.md) | trivial |  | L | low | none |
| [REF-158 — Five functions rewrite references](REF-158-five-reference-rewriters.md) | trivial | REF-150 | S | medium | none |
| [REF-159 — Which struct a tag binds, and cached introspection, are spelled several times](REF-159-tag-binding-and-cached-introspection.md) | trivial | REF-151 | S | low | none |
| [REF-10 — Sweep for code obsoleted by past refactors](REF-10-sweep-obsoleted-code.md) | trivial | REF-98, REF-151, REF-152, REF-153, REF-154, REF-156, REF-157, REF-158, REF-159 | M | high | none |
| [REF-151 — One walk builds namedtuples and fixed tuples](REF-151-one-walk-builds-namedtuples-and-fixed-tuples.md) | trivial | REF-150 | M | low | none |
| [REF-156 — Argv scans, flag placement and env writers repeat themselves](REF-156-argv-scans-placement-and-shared-writers.md) | trivial | REF-155 | M | low | none |
| [REF-152 — The other walks handle namedtuples and fixed tuples apart](REF-152-the-other-walks-pair-namedtuples-and-fixed-tuples.md) | trivial | REF-151 | L | medium | none |

<!-- tickets:end -->
