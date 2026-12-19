---
filed: 2026-11-14
where:
  - docs/  # a new docs/limitations.md, linked from docs/index.md and docs/reference.md
  - docs-dev/architecture/limitations.md  # the internal list it is drawn from
  - zensical.toml  # the site's navigation
effort: M  # a selection and a rewrite for a reader who has not seen the code, not a copy
risk: low
impact: none
severity: minor  # a user meets a limit as a refusal, or as a surprise, with nothing to read beforehand
---

# FEAT-69 — Users have no page saying what confarg does not support

[limitations.md](../../architecture/limitations.md) holds about a hundred accepted limits, in nine areas, and all of them are internal: the user documentation under `docs/` names none, except one "caveats" line in `docs/how-to/derived-values.md`.
A user learns a limit by meeting it.
It is also what keeps a limit from being accepted: closing a ticket by documenting a limit needs a place a user reads ([todo/README.md § Reach](../README.md#reach)), and the [release gate](../README.md#release-gate) asks for that place.

Write `docs/limitations.md`: what confarg does not support and does not intend to, by area, each as one sentence a user of the library can act on, with the spelling that works instead where there is one.
Select rather than copy: a bullet of the internal list that describes a refusal with a clear message of its own needs no entry, one that describes a silent or surprising reading does.
Comparable libraries keep such a page in their user documentation: Hydra's "Structured Configs Limitations", tyro's "What's not supported", and the limits jsonargparse states beside each feature (unvalidated Callable argument types, which dumped values round-trip).

[Front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#spelling-and-refusal) gives the page its section on what a host framework refuses in its own words.
Some limits were accepted with their user-documentation sentence left to this page, and the page must carry them: a union's tie-break following the order of an earlier equal spelling typing cached (BUG-355, [types](../../architecture/types/introspection.md#a-unions-order-is-the-one-typing-hands-back)).
Q-13's answer, the status quo ([a union offers a mapping to every variant](../../architecture/design-decisions/a-union-offers-a-mapping-to-every-variant.md#a-union-offers-a-mapping-to-every-variant)), adds no section; Q-14's answer makes the object dump forensic with no read-back promise ([the object dump is forensic](../../architecture/design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic)), which the page states once in place of the per-value dump limits.
