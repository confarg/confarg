# A ticket carries a severity; its priority is derived

Every ticket on a sized board carries a `severity` — `critical`, `major`, `minor` or `trivial` — and `docs-dev/todo/index.py` derives the order work is picked up in from it, from `blocked_by` and from `effort`.
There is no `priority` key ([todo/README.md § Severity](../../todo/README.md#severity), [§ Work order](../../todo/README.md#work-order)).

**What was missing.**
`effort`, `risk` and `impact` all describe the change: what it costs, what catches a mistake in it, and what a user migrates once it lands.
None says what a user suffers while the ticket stays open, so the boards could say how big a ticket was but not whether it mattered, and sorted by ID.

**Why these rungs.**
They are ordered as `impact`'s are, by how late the user finds out: a configuration that loads and means something else (`critical`) passes every check a user runs, a refusal (`major`) is at least loud.
For a library whose job is turning configuration into values, the silent wrong value is the worst outcome there is.
Each rung is anchored to what the reproduction shows — does the user get an error, is there a workaround — rather than to judgement or frequency, for the reason `effort` is anchored to properties of the repository rather than to hours: most tickets are filed by agents in the middle of other work, and two filers must land on the same rung.

**Why four.**
Mozilla's Bugzilla went from seven severities to four in 2020 — S1 catastrophic, S2 serious, S3 normal (a workaround exists), S4 small — because the finer rungs were used inconsistently.
Three would merge "loud, no workaround" with "loud, with one", which is the line between work that blocks a user and work that slows one; five would need anchors finer than a reproduction shows.

**Why derived, not written.**
Rust's `P-critical`…`P-low` labels, Linear's and Jira's priority fields are set by a triage role, at a triage meeting; this repository has neither, and a filer can observe a severity but cannot know the maintainer's plans.
A written priority also goes stale in silence: it changes when *another* ticket gains a blocker, which is the drift the generated tables exist to prevent.
So `index.py` computes it:

- **Effective severity** is a ticket's own, or the highest among the tickets it blocks, transitively and across boards.
  A refactor matters through what it unblocks, and a question through what waits for its answer, without anyone re-scoring either.
- **The order** reads effective severity, then unblocked before blocked, then effort smallest first, then ID.
  Severity over effort is weighted-shortest-job-first (Reinertsen's *cost of delay divided by duration*, as SAFe's WSJF spells it), in its coarsest form: among equally costly delays, the cheapest job first.

**Left out.**
`risk` says how carefully to do the work, not when.
`impact` weighs a breaking change, which before 1.0 is a release plan rather than a property of the ticket.
A maintainer override would be a written priority again; one can be added if derivation proves wrong in practice, and the cases that prompt it are the evidence for its shape.

Cost: every sized ticket needs one more field, and the tables reorder whenever a severity or a blocker changes, so a diff of a board README is no longer append-only.

## Reach caps a severity

A ticket only an exotic configuration reaches carries `exotic: true` and is `minor` at most, and what stands before a release is the bugs above `minor` ([todo/README.md § Reach](../../todo/README.md#reach), [§ Release gate](../../todo/README.md#release-gate)).
Decided 2026-11-14, after a review of the 305 bug tickets filed in two months.

**What the symptom-only scale produced.**
The scale above deliberately left frequency out, so that two filers land on the same rung.
Every ticket was filed by an agent working on another ticket, none by a user of the library, and an agent probing around its own fix has no reason to stop at what an application would write.
Of 141 tickets rated for reach, none was on a mainstream path and 85 to 90 % needed three features meeting or adversarial input, in every period; of the 52 scored `critical`, 4 were reachable by a plausible configuration.
The work order then put those first: a queue headed by criticals that never emptied, each fix surfacing the next cell of the same matrix, with about a third of the bugs filed in the last week introduced by an earlier fix.
A silent wrong value is still the worst outcome, but a scale that cannot tell the one an application meets from the one only a constructed input meets orders the work by how thoroughly the search was done.

**Why a flag and a cap, not a second scale.**
Reach is read off the reproduction as the symptom is: count the features that must meet, look for a name chosen to collide or an input only an adversary writes.
That keeps the property the scale was built for, two filers landing on the same answer, which an estimated frequency would lose.
A risk matrix scores likelihood against consequence on two graded axes; CVSS scores exploitability apart from impact *(both recalled, not re-read for this note)*.
Two graded axes would ask a filer for a judgement finer than a reproduction shows, so reach is one bit, and its effect is one rule: `minor` at most.

**Why capped rather than refused at filing.**
An exotic finding is still filed: whether to refuse the input, document the limit or support the case is a decision, and the ticket is where its evidence sits.
What changes is who picks it up, a reach review the maintainer asks for, rather than the next run reading the top of the queue.
Comparable libraries bound the same areas by statement rather than by support: jsonargparse documents that Callable argument types are not validated and that only values the format represents round-trip through a dump, Hydra and tyro each publish a list of what is not supported.

**Why a release gate.**
Open work is unbounded by construction, type kinds times channels times front-ends times the contexts a value is read in, so "the board is empty" never arrives.
The gate names a finite set instead: the bugs above `minor`, a generated differential suite that finds a divergent cell mechanically rather than by a drive-by, and the accepted limits written where a user reads them.

**Why the surface freezes until the gate is met.**
A new type kind, channel, front-end, file format or in-band spelling adds a row or a column to that product, and every existing rule must then be decided for it: the bug counts by feature rose after each such addition (generics, plain classes read by their constructor, `call:` in every typed field) while the areas where one rule was unified and nothing was added dried up.
Adding cells while the existing ones are still being found keeps the gate out of reach, so features that add one wait for it ([features/](../../todo/features/README.md)).
The freeze binds the work an agent proposes or picks, which is where the unasked additions came from; the maintainer may ask for any feature at any time.

Rejected: *lowering `critical` to mean "silent on a plausible path" with no flag*, because the exotic tickets would then be indistinguishable from ordinary minor ones and no review could find them.
Rejected: *not filing exotic findings*, because the same cell is then rediscovered by the next agent and the evidence for refusing it is lost.

Cost: one more optional key, and a judgement at filing that the clauses in § Reach bound but do not remove.
A filer who flags too freely hides an ordinary bug at `minor`; the rule "when in doubt it is ordinary" leans the other way on purpose.
