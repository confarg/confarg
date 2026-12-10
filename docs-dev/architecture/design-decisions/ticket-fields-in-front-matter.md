# A ticket's fields live in YAML front matter

A board ticket opens with YAML front matter holding the fields a script reads — `filed`, `where`, `effort`, `risk`, `impact`, `severity`, `introduced_by` on a bug, and `needs_design`, `inferred` and `blocked_by` when they apply — and only those ([todo/README.md § Front matter](../../todo/README.md#front-matter)).
A preamble of `Where: … · Filed: …` lines read with patterns would carry effort, risk and impact as well, and an agent reads either form equally well; what it cannot do is everything past that:

- A value and its qualifier would be one string.
  A recurring qualifier, "design pass; implementation not sized", is a fact about the ticket and not about the size, so it is a key (`needs_design`), and a one-off qualifier is a YAML comment on the same line: dropped by the parser, kept for the reader.
- `where` would be prose, mixing paths, symbols, globs and phrases.
  As a list of repository-root paths with optional `::symbol` (pytest's node-id spelling), it answers "which open tickets touch the file I am about to edit?" (`index.py --where`), and it is checked against the tree, so a rename that orphans a ticket is reported by the next run.
- Dependencies in prose let a closed blocker go unnoticed.
  `blocked_by` names open tickets, and an entry whose ticket closed is an error.

Precedents: PEPs carry an RFC 822 header block that a script parses into the PEP index, the same role as `index.py`'s tables.
Kubernetes KEPs keep their metadata in a validated `kep.yaml` beside the prose.
Backlog.md, a Markdown task tracker built for coding agents, and MADR put it in YAML front matter.
Rust RFCs keep loose header bullets nothing validates.

YAML rather than TOML: YAML front matter is the convention across Jekyll, MkDocs, Obsidian, MADR and Backlog.md, and GitHub renders it as a table at the top of the file, where a TOML `+++` block (Hugo's spelling) shows as raw text.
TOML's edges — `tomllib` in the standard library, no implicit typing — matter little for eight keys whose values are dates, booleans, lists and enums chosen to avoid YAML's surprises (`none` stays a string; nothing is spelled `no` or `null`), and `pyyaml` is a development dependency.

Left out: no `id` or `title`, since the filename and the heading hold them, and a third copy would drift from both.
No `status`: a ticket is open until its file is deleted.
No `priority`: it is derived from `severity`, `blocked_by` and `effort` ([ticket-severity-and-work-order.md](ticket-severity-and-work-order.md)), so a written one would drift.
No `board` or `type`: the folder says it.
No `component` or `labels`: `where` says where the work is.
No `author` or `updated`: the history knows.
No `related`: a "see also" is a link in the body, and no query needs it.

Cost: filing a ticket means writing YAML, and a `where` must name what exists, so a ticket filed against a module that is about to be created says so in a comment (`where: []  # a new console script`).
A code change that renames a file or a function a ticket names fails the `ticket-boards` pre-commit hook ([board-and-anchor-checks-run-in-pre-commit.md](board-and-anchor-checks-run-in-pre-commit.md)) — by design, and on the author of the change, not on whoever runs `index.py` next.
