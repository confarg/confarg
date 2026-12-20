# confarg architecture notes

Internal notes for contributors and coding agents, part of [`docs-dev/`](../README.md).
They are deliberately **not** published: they name private symbols, carry *(inferred)* rationale, open questions and known deviations from the intended behavior.
Publishing them (for instance as an "Internals" section copied into the site at build time, the way `examples/` is) is to be reconsidered once the library ships.

These documents are the **single source of truth for the "why"**: design choices, rationale, rejected alternatives, trade-offs and limitations.
The code and its docstrings describe *what* things do; they must not repeat the reasoning kept here.
When a rationale changes, change it here.

Work that is still *open* — bugs, missing features, refactors, questions for the maintainer — lives on the boards in [`../todo/`](../todo/README.md), not in these notes.
A ticket describes work to do; closing it usually leaves a decision, and the decision comes back here.

## Conventions

Rationale marked *(inferred)* was reconstructed from the code, not stated by the maintainer.
It is a hypothesis, not a fact: confirm it before relying on it, and correct it once you know.

Docstrings point here through a `Dev Notes:` section, e.g.

```python
def _try_coerce(ft, token):
    """Coerce a string token to the target type if unambiguous.

    Dev Notes:
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
    """
```

The section is hidden on the documentation site by `docs/assets/stylesheets/extra.css` (mkdocstrings renders it as `<details class="dev-notes">`), so it is written for whoever works on confarg rather than for whoever uses it.
A citation names one document and one heading anchor; headings in these files are kept stable for that reason, and renaming one means fixing the citations that name it — `uv run python docs-dev/todo/anchors.py` lists every citation whose anchor no longer resolves.

A citation in `src/` or `tests/` is spelled from the repository root, `docs-dev/architecture/<note>.md#<anchor>`, whatever folder holds the file citing it.
That one spelling is what lets a plain `grep -rn "<note>.md#<anchor>"` list everything that relies on a section before it is changed, and what lets the sweep check every citation: it reports a note's bare file name or a short-form `<name>.md#<anchor>` as an error rather than skipping it, since a numbered short form is how twelve citations went stale unseen when these notes lost their numbers.
A citation without an anchor names the whole note.

Between the notes themselves, a citation is a relative Markdown link to a heading, `[merge order](../pipeline/merge-order.md#source-precedence)`, and the same sweep follows every link in `docs-dev/` and in the agent protocols to a file and a heading.
A note is never cited by line number (`merge-order.md:<line>`): no edit of the note leaves the number pointing at the same text, so the sweep reports one as an error.
Paths written as code (`src/confarg/_api.py`) are not checked: a plan names the modules it will create and a rejected alternative names the file that was deleted, so a code-span path legitimately names nothing, and the link checkers this copies (remark-validate-links, mkdocs' `validation.links`, lychee) all follow links only.
The sweep also reports a link from `docs-dev/` into the protocols, which this folder never depends on ([docs-dev/README.md](../README.md#reference-here-protocol-elsewhere)).

## Layout

A topic is one file while it stays cohesive, and a folder of subtopic files once it does not: splitting is what keeps a note small enough to be read whole.
A folder's `README.md` routes to its subtopics and holds nothing else, so the rationale always lives in exactly one place.

The notes are **not numbered**.
Order is not part of what they say — a reader arrives from a `Dev Notes:` citation or from the reading guide below, never at "the first one".

Open the topics that match the code you are touching; the reading guide maps source modules to notes.

## Reading guide

| If you touch… | Read |
|---|---|
| `_api.py`, `_pipeline.py`, `_merge.py`, `_listops.py` | [pipeline](pipeline/README.md) |
| `_files.py`, `_sources.py` | [config files](config-files/README.md) |
| `_parse_env.py` | [environment parsing](environment-parsing.md) |
| `_parse_cli.py`, `_cast.py` | [CLI parsing](cli-parsing/README.md) |
| `cli/**` | [CLI adapters](cli-adapters/README.md), and [CLI parsing](cli-parsing/README.md) |
| `_types.py`, `typedload/**`, `_serialize.py`, `_import.py` | [types](types/README.md) |
| `_callable.py`, `_conformance.py`, anything `Callable`-typed | [callables](callables.md) |
| `dictexpr/**`, any value gate that runs before `build()` | [expressions](expressions/README.md) |
| anything mentioning `locals` / `_locals` | [locals](locals.md) |
| a new feature or public behavior | [design decisions](design-decisions/README.md), [limitations](limitations.md), and the boards in [../todo/](../todo/README.md) |
| tests | [testing](testing.md) |

## Vocabulary

- **Channel** (or input type): config files, environment variables, command-line arguments.
- **Front-end**: vanilla `confarg.load()`/`merge()`, and the argparse, click, typer and cyclopts adapters.
  Five front-ends × three channels must behave identically.
  Vanilla has a second entry, `load_known()`/`merge_known()`, which reads its flags by vanilla's own grammar beside a host and hands the rest back: it is vanilla for the parity invariant, and the contract and differential suites run it as the `known` loader ([reading beside a host](cli-parsing/reading-beside-a-host.md#reading-beside-a-host)).
- **Foreground / background configuration**: a foreground configuration is tweaked run by run from the command line, where `--help` and completion decide, so its flags are registered with the host through an adapter; a background one is always loaded, rarely changed and the same across an application's commands, and is read ahead of the host's parser by `load_known()` ([front-ends converge in three layers](design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).
- **Merged dict / raw dict**: the plain nested `dict` produced by `merge()`, expressions still literal.
- **Token**: a string from a channel that carries no types (`_StrToken`), eligible for coercion to the target type.
- **Lone token's shape**: what the parser decided a single token stands for, apart from what type it is: the one-item fallback of a scalar-or-list union (`_UnionSeqText`) or the one-item run of an optional sequence (`_LoneRunText`); computed text keeps it and loses its typing ([token consumption](cli-parsing/token-consumption.md#a-lone-computed-token-keeps-its-shape)).
  Not a type's shape (`_type_kind`), nor a flag's token shape.
- **Leaf**: a scalar-like value (bool, int, float, str, None, Literal, Enum, `type[X]`, or a registered leaf type such as `Path`, `Decimal`, `UUID` or `datetime`).
  **Struct**: a dataclass, a TypedDict or a plain class: a class whose constructor signature reads, set through its constructor's parameters; a TypedDict's are its keys, built as a plain dict.
- **Nominal / structural implementer** (of a Protocol): a class that inherits the Protocol, or one that only has its members, each method callable as the Protocol calls it; both are built under a Protocol field, and only a nominal one is found by a scan of subclasses ([a class conforms to a Protocol by its members](design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members)).
- **Mounting**: placing a configuration file's root at some path of the merged document (`__include__`, `--config.<path>`, `CONFIG__<PATH>`).
- **Value gate**: any code that inspects or converts a value before `build()` runs.
- **Positions** (of a fixed-arity flag): the tokens a host bound to one occurrence of a `tuple[X, Y]` or namedtuple flag by an exact count of several (click, typer), read one per element, never as a whole JSON value (`HostBound.positions`, [CLI adapters](cli-adapters/model.md#a-flag-is-read-by-what-the-host-bound-to-it)).

## Source map

Dependencies flow downwards: the public API uses the pipeline, the pipeline uses the parsers and the merge core, and the two engines at the bottom (`typedload`, `dictexpr`) know nothing about channels.
`dictexpr` imports only the standard library, `confarg.exceptions` and three leaves below it: the list-op markers and `MergeDict` of `confarg._listops`, a position in the data crossing a pending op, the reserved key names of `confarg._defaults`, and the copy budget of `confarg._depth`, which imports nothing else; what the merge means stays with callers, handed in as hooks (`read`, `write`, `leave`, `keep`, `settle`).

```text
confarg/
├── __init__.py        public surface; register_leaf_type
├── _api.py            load / merge / build / from_dict / resolve / dump / dump_file
├── _defaults.py       shared keyword defaults and reserved key names
├── exceptions.py      ConfargError hierarchy, ConfargWarning
│
│   channels
├── _parse_cli.py      argv → nested dict (type-guided); --config scan; patch-only mode
├── _parse_env.py      env → nested dict; CONFIG__* pointers
├── _files.py          load/dump by extension; __include__; CSV/TSV
├── _sources.py        what a location string implies: scheme, bytes, suffix, join, identity
├── _cast.py           force-cast table (.str/.int/.float/.bool/.json)
│
│   merge core
├── _pipeline.py       _merge_sources: the one merge-order implementation; locals checks
├── _listops.py        leaf: ListOp, MergeDict, the one reading of an index segment (imports only _defaults)
├── _merge.py          _deep_merge and the patch sentinels
│
│   type machinery
├── _types.py          type introspection; _StrToken, _UnionSeqToken
├── _callable.py       Callable specs (bind/call/class/classfn), serialization of callables
├── _conformance.py    whether a callable can be called as a signature calls it
├── _import.py         dotted-path import with builtins fallback
├── _serialize.py      typed object → dict (inverse of construction)
├── typedload/         resolved dict → typed object; leaf coercion and registry
├── dictexpr/          ${...} parsing, safety check, evaluation, reference anchoring
│
│   CLI adapters
└── cli/
    ├── _spec.py       FlagSpec, FieldMeta: the framework-neutral flag model
    ├── _build.py      target type → FlagSpec lists (shared by all adapters)
    ├── _merge_tail.py the adapters' shared merge tail: the parse result checked against argv, the CLI channel read off argv
    ├── _prefix.py     cli_prefix recording, reconciliation and stripping
    ├── _clicklike/    what the click and typer adapters share (imports neither)
    ├── argparse/      _register, _namespace, _completion
    ├── click/         _register, _context
    ├── typer/         _register, _context
    └── cyclopts/      _register, _context
```

## Public surface

What `src/confarg/__init__.py` exports: `load`, `merge`, `build`, `resolve`, `from_dict`, `dump`, `dump_file`, `TagPolicy`, `register_leaf_type`, `exceptions`.

The CLI adapters export a matching triple each — populate the framework's own object, merge from it, build from it:

| Module | Functions |
|---|---|
| `confarg.cli` | `FlagSpec`, `FieldMeta`, `build_static_flags`, `build_dynamic_flags` — the neutral model every adapter shares |
| `confarg.cli.argparse` | `populate_parser` / `merge_namespace` / `from_namespace`, plus `make_parser` |
| `confarg.cli.click` | `populate_command` / `merge_context` / `from_context` |
| `confarg.cli.typer` | `populate_command` / `merge_context` / `from_context` |
| `confarg.cli.cyclopts` | `populate_app` / `merge_app` / `from_app` |

Defaults for the keywords those functions share live in `_defaults.py`, together with the reserved key names every front-end must spell alike (`ROOT_KEY`, `LOCALS_KEYS`).
Reference them; never repeat the literals ([invariants](invariants.md)).
