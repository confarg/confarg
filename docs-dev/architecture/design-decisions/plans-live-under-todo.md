# Plans live under `todo/`

The plans of settled but unbuilt designs sit in `docs-dev/todo/plans/`, beside the boards whose tickets cite them, not as a third top-level folder of `docs-dev/` (maintainer's choice, BUG-207).

A plan's whole life runs through a ticket: a ticket on the boards says the work is missing, the plan says what was settled about it and in what order to build it, and landing the work deletes both — the ticket's file when it closes, the plan's when its rationale moves to `architecture/`.
Boards and plans are read together, so they live under one folder and one umbrella README; `architecture/` is the separate destination, because it holds what outlives both.

Precedents: the four boards share one `todo/` folder and one umbrella `README.md` instead of four top-level folders, and `architecture/` splits its notes into topic folders once a folder stops being readable whole, so folders here follow the reader.
The closest external analogue is Python's `peps/`: proposals of every status share one folder, grouped by who reads them rather than by lifecycle stage.

Cost: every link from a plan into the notes gains one path level (`../../architecture/`), and a ticket citing its plan pays the same from the other side (`../plans/…`).
`index.py` reads only the four board folders, so `plans/` beside them is invisible to it, and `todo/README.md` carries the pointer that keeps a plan from being mistaken for a board.
