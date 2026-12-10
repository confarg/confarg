# Documentation leaning

Make every piece of documentation in the repository say the same with fewer words: the architecture notes, the docstrings and comments, the user docs and examples, the boards.

## What is decided

The documentation describes the present.
It does not explain a change by contrast with what the code did before; the commit message does that, and the history keeps it.

History stays only in `docs-dev/architecture/design-decisions/`, written as the alternative and the reason it fails, and only where a reader would otherwise ask whether the choice was conscious.

No ticket ID appears outside `design-decisions/`, `tests/`, the boards and commit messages.
A closed ticket names a deleted file, and an open one will.
In `design-decisions/`, a closed ticket's ID may stay, cited once beside the decision it settled: it points at the commit where the decision was made.
In `tests/`, a test may name the ticket it guards against, for the same reason.

The tracked documentation names no version-control tool and gives none of its commands: it speaks of commits, their messages and the history.

What is said once is not said again: a docstring keeps the contract and points at its note, a note links to another note rather than restating it, an example is not followed by a second one showing the same rule.

The style is sober: no bold, no meta-text announcing what follows, plain present-tense sentences, no hard wraps.

What is kept: contracts, examples with real outputs, rationale, invariants, trade-offs, limitations, precedents, headings (they are cited by `Dev Notes:` sections), and every fact.
A claim the code contradicts is a finding, not an edit to make quietly.

What is not kept: a list of the sites that call a function.
A reference search answers it, whole and current, and the list goes stale; a clause saying which channels or front-ends a function keeps in agreement stays, since that is the invariant, not a list of callers.

## Size at the start

Measured on 2026-12-10.

| Area | Size |
|---|---|
| `docs-dev/architecture/` | 192 600 words in 172 files, of which `design-decisions/` 82 300 in 117 |
| `src/` | 11 300 docstring lines and 1 100 comment lines in 30 000 lines; 143 ticket IDs |
| `tests/` | 1 262 ticket IDs in 63 800 lines |
| `docs-dev/todo/` | 37 200 words |
| `examples/` | 27 300 words |
| `docs/` | 11 200 words |
| `README.md` | 3 700 words |

Across `docs-dev/architecture/` there are 1 072 ticket IDs and 900 bold spans.

Words of a unit's Markdown: `cat <files> | wc -w`.
Docstring and comment lines of a unit's modules:

```bash
uv run python -c "import ast,io,sys,tokenize,pathlib as p;[print(f,sum((ast.get_docstring(n,clean=False) or '').count(chr(10))+bool(ast.get_docstring(n)) for n in ast.walk(ast.parse(s)) if isinstance(n,(ast.Module,ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))),sum(t.type==tokenize.COMMENT for t in tokenize.generate_tokens(io.StringIO(s).readline))) for f in sys.argv[1:] for s in [p.Path(f).read_text(encoding='utf-8')]]" <files>
```

## Order

One step is one session, one commit and one ticket: steps 1 to 24 are REF-126 to REF-149, and their `blocked_by` fields carry the order below.
The agent-facing files are leaned in a session of their own, under REF-91.
The architecture notes go first, because they are where a docstring's dropped rationale and a topic note's history move to; within them the topic notes go before `design-decisions/`, because a topic note's history moves into a decision file.
The docstrings follow the notes they cite.
The user docs depend on nothing and can run at any point.

The topic-note steps run one after the other: each may write into decision files, and two of them in parallel would conflict there.
The source steps touch disjoint modules and can run in parallel once step 12 has landed.

### Conventions and calibration

1. `docs-dev/README.md`, `docs-dev/architecture/README.md`, `docs-dev/todo/README.md`, `docs-dev/todo/plans/README.md`.
   The architecture README states the writing rules above in its Writing section, so that a reader of `docs-dev/` finds them there.
   This step is the calibration: the maintainer reads its diff, and the rules are amended before step 2.

### Topic notes

2. `invariants.md`, `limitations.md` (18 600 words).
3. `pipeline/`, `config-files/`, `environment-parsing.md`, `locals.md`, `testing.md` (18 000).
4. `cli-parsing/` (10 700).
5. `cli-adapters/` (15 500).
6. `types/` (24 500).
7. `expressions/`, `callables.md` (21 400).

### Design decisions

By the sections of `design-decisions/README.md`.

8. Shape of the library, Parity, Where a document comes from, Expressions, Internals (24 files, 13 400 words).
9. How each channel spells things (25 files, 17 100).
10. Types and construction, its first 20 entries (about 17 000).
11. Types and construction, its last 20 entries (about 17 000).
12. Dumping, CLI front-ends, Repository, and the folder's `README.md` (27 files, 16 800).

### Docstrings and comments

13. The public surface, rendered by mkdocstrings: `__init__.py`, `_api.py`, `exceptions.py`.
14. `_types.py`, `_cast.py`, `_naming.py`, `_tags.py`, `_defaults.py`, `_depth.py`, `_registry.py`, `_json.py`.
15. `_parse_cli.py`, `_parse_env.py`.
16. `typedload/`.
17. `dictexpr/`, `_callable.py`, `_import.py`, `_default_layer.py`.
18. `_files.py`, `_sources.py`, `_serialize.py`, `_merge.py`, `_listops.py`, `_pipeline.py`, `_conformance.py`, `_typed_merge.py`, `_typed_read.py`.
19. `cli/`.

### User docs

20. `README.md`, `docs/`.
    The fenced console blocks are tests: run them.
21. `examples/`.

### The rest

22. `tests/`: docstrings and comments.
    Ticket IDs stay; the narration around them goes.
23. The boards: bold and padding in the tickets.
    A bug's `Origin` paragraph and `introduced_by` field are history the bug protocol asks for, and stay.

### Gate

24. A pre-commit hook that fails on a ticket ID in `src/`, `docs/`, `examples/`, `README.md` or `docs-dev/architecture/` outside `design-decisions/`, on bold in the Markdown of those folders, and on a version-control command anywhere in tracked documentation.
    It lands last, when the tree passes it, and keeps the leaning from eroding.

## How to tell it worked

Each step reports its unit's size before and after, what it moved and where, and the false claims it found.
The tree passes the step 24 hook.
`anchors.py` reports no broken citation, `names.py` no name the code lacks, and the test suite, console blocks included, passes.
