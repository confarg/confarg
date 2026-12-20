# Plans

How a settled design is going to be built, one file per design, for work too large to describe on a board and not yet built.

A plan holds what was decided, what was rejected and why, the order to build it in, and how to tell it worked: material with nowhere else to live while the code does not exist, since [`../../architecture/`](../../architecture/README.md) documents why the code is the way it is, not why it is going to be.
Open work stays on the boards in [`../`](../README.md); a plan is cited by the ticket it serves and carries no work items of its own.

When the work lands, its rationale moves to `../../architecture/` and the plan file is deleted, as a ticket's file is when it closes.
A plan cited for a feature that already exists is a move that never happened.
Plans are the one place here allowed to go stale, until the work lands or is abandoned.
Two plans for the same ticket are a contradiction: reconcile them into one before building anything.
