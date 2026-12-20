# confarg architecture notes

Internal notes for contributors and coding agents, part of [`docs-dev/`](../README.md).
They are not published: they name private symbols and carry *(inferred)* rationale, open questions and known deviations from the intended behavior.
Publishing them, for instance as an "Internals" section copied into the site at build time as `examples/` is, is to be reconsidered once the library ships.

These notes are the single source of truth for why the code is the way it is: design choices, rationale, rejected alternatives, trade-offs and limitations.
The code and its docstrings describe what things do and do not repeat the reasoning; when a rationale changes, it changes here.
Open work (bugs, missing features, refactors, questions for the maintainer) lives on the boards in [`../todo/`](../todo/README.md); closing a ticket often leaves a decision, which comes back here.

## Conventions

Rationale marked *(inferred)* was reconstructed from the code, not stated by the maintainer.
It is a hypothesis: confirm it before relying on it, and correct it once you know.

Docstrings point here through a `Dev Notes:` section:

```python
def _try_coerce(ft, token):
    """Coerce a string token to the target type if unambiguous.

    Dev Notes:
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
    """
```

The documentation site hides the section (mkdocstrings renders it as `<details class="dev-notes">`, which `docs/assets/stylesheets/extra.css` hides), so it is written for whoever works on confarg rather than whoever uses it.
A citation names one document and one heading anchor, so headings here are kept stable; renaming one means fixing the citations that name it, which `uv run python docs-dev/todo/anchors.py` lists.

A citation in `src/` or `tests/` is spelled from the repository root, `docs-dev/architecture/<note>.md#<anchor>`, whatever folder holds the citing file.
One spelling lets `grep -rn "<note>.md#<anchor>"` list everything that relies on a section before it changes, and lets the sweep check every citation: it reports a bare file name or a short form `<name>.md#<anchor>` as an error rather than skipping it.
A citation without an anchor names the whole note.

Between notes, a citation is a relative Markdown link to a heading, `[merge order](../pipeline/merge-order.md#source-precedence)`, and the sweep follows every link in `docs-dev/` and in the agent protocols to a file and a heading.
A note is never cited by line number (`merge-order.md:<line>`), since any edit moves the number off its text; the sweep reports one as an error.
Paths written as code (`src/confarg/_api.py`) are not checked: a plan names modules it will create and a rejected alternative names a deleted file.
Link checkers do the same (remark-validate-links, mkdocs' `validation.links`, lychee follow links only).
The sweep also reports a link from `docs-dev/` into the protocols, which this folder never depends on ([docs-dev/README.md](../README.md#reference-here-protocol-elsewhere)).

## Writing

These rules hold for every piece of documentation in the repository: the notes, the boards, the docstrings and comments under `src/`, the user docs, the examples and `README.md`.

The documentation describes the present.
It does not explain a change by contrast with what the code did before; the commit message does that, and the history keeps it.

History stays only in [design-decisions/](design-decisions/README.md), and only where a reader would otherwise ask whether a choice was conscious: a rejected alternative, stated with the reason it fails.
A closed ticket's ID may stand there once, beside the decision it settled, as a pointer to the commit that made it, whose message names the ticket.
No other note, docstring, comment, user page or example cites a ticket ID: a closed ticket names a deleted file, and an open one will.
The boards are an exception, and so is `tests/`, where a test may name the ticket it guards against.

The documentation names no version-control tool and gives none of its commands: it speaks of commits, their messages and the history, which every tool has.
A tool another project uses may still serve as a precedent.

Each thing is said once: a docstring keeps the contract and cites its note, a note links to another note rather than restating it, and one example shows one rule.
A list of the sites that call a function is not written: a reference search answers it whole and current, and the list goes stale; a clause saying which channels or front-ends a function keeps in agreement stays, since that is the invariant.
The style is sober: no bold, no sentence announcing what follows, plain present-tense sentences, one sentence per line.
Saying less never drops what a reader needs: contracts, examples with their real output, rationale, invariants, trade-offs, limitations, precedents, the headings a citation names, and every fact.
A claim the code contradicts is a finding: fix the text to match the code, or file a ticket when the code is the one in doubt.

## Layout

A topic is one file while it stays cohesive, and a folder of subtopic files once it does not, so that a note stays small enough to be read whole.
A folder's `README.md` routes to its subtopics and holds nothing else, so the rationale lives in exactly one place.

The notes are not numbered: a reader arrives from a `Dev Notes:` citation or from the reading guide, never at "the first one".

## Reading guide

| If you touch… | Read |
|---|---|
| `_api.py`, `_pipeline.py`, `_merge.py`, `_listops.py`, `_default_layer.py`, `_typed_merge.py`, `_json.py` | [pipeline](pipeline/README.md) |
| `_files.py`, `_sources.py` | [config files](config-files/README.md) |
| `_parse_env.py` | [environment parsing](environment-parsing.md) |
| `_parse_cli.py`, `_cast.py` | [CLI parsing](cli-parsing/README.md) |
| `cli/**` | [CLI adapters](cli-adapters/README.md), and [CLI parsing](cli-parsing/README.md) |
| `_types.py`, `_naming.py`, `_tags.py`, `_registry.py`, `_typedload/**`, `_serialize.py`, `_import.py` | [types](types/README.md) |
| `_callable.py`, `_conformance.py`, anything `Callable`-typed | [callables](callables.md) |
| `_dictexpr/**`, `_typed_read.py`, any value gate that runs before `build()` | [expressions](expressions/README.md) |
| anything mentioning `locals` / `_locals` | [locals](locals.md) |
| a new feature or public behavior | [design decisions](design-decisions/README.md), [limitations](limitations.md), and the boards in [../todo/](../todo/README.md) |
| tests | [testing](testing.md) |

## Vocabulary

- Channel (or input type): config files, environment variables, command-line arguments.
- Front-end: vanilla `confarg.load()`/`merge()`, and the argparse, click, typer and cyclopts adapters.
  Five front-ends × three channels must behave identically.
  Vanilla has a second entry, `load_known()`/`merge_known()`, which reads its flags by vanilla's own grammar beside a host and hands the rest back: it is vanilla for the parity invariant, and the contract and differential suites run it as the `known` loader ([reading beside a host](cli-parsing/reading-beside-a-host.md#reading-beside-a-host)).
- Foreground / background configuration: a foreground configuration is tweaked run by run from the command line, where `--help` and completion decide, so its flags are registered with the host through an adapter; a background one is always loaded, rarely changed and the same across an application's commands, and is read ahead of the host's parser by `load_known()` ([front-ends converge in three layers](design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).
- Merged dict / raw dict: the plain nested `dict` produced by `merge()`, expressions still literal.
- Token: a string from a channel that carries no types (`_StrToken`), eligible for coercion to the target type.
- Lone token's shape: what the parser decided a single token stands for, apart from its type: the one-item fallback of a scalar-or-list union (`_UnionSeqText`) or the one-item run of an optional sequence (`_LoneRunText`); computed text keeps it and loses its typing ([token consumption](cli-parsing/token-consumption.md#a-lone-computed-token-keeps-its-shape)).
  Not a type's shape (`_type_kind`), nor a flag's token shape.
- Leaf: a scalar-like value (bool, int, float, str, None, Literal, Enum, `type[X]`, or a registered leaf type such as `Path`, `Decimal`, `UUID` or `datetime`).
- Struct: a dataclass, a TypedDict or a plain class whose constructor signature reads, set through its constructor's parameters; a TypedDict's are its keys, built as a plain dict.
- Nominal / structural implementer (of a Protocol): a class that inherits the Protocol, or one that only has its members, each method callable as the Protocol calls it; both are built under a Protocol field, and only a nominal one is found by a scan of subclasses ([a class conforms to a Protocol by its members](design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members)).
- Mounting: placing a configuration file's root at some path of the merged document (`__include__`, `--config.<path>`, `CONFIG__<PATH>`).
- Value gate: any code that inspects or converts a value before `build()` runs.
- Positions (of a fixed-arity flag): the tokens a host bound to one occurrence of a `tuple[X, Y]` or namedtuple flag by an exact count of several (click, typer), read one per element, never as a whole JSON value (`HostBound.positions`, [CLI adapters](cli-adapters/model.md#a-flag-is-read-by-what-the-host-bound-to-it)).

## Source map

Dependencies flow downwards: the public API uses the pipeline, the pipeline uses the parsers and the merge core, and the two engines at the bottom (`_typedload`, `_dictexpr`) know nothing about channels.
`_dictexpr` imports only the standard library, `confarg.exceptions` and three leaves below it: the list-op markers and `MergeDict` of `confarg._listops`, a position in the data crossing a pending op, the reserved key names of `confarg._defaults`, and the copy budget of `confarg._depth`, which imports nothing else; what the merge means stays with callers, handed in as hooks (`read`, `write`, `leave`, `keep`, `settle`).

```text
confarg/
├── __init__.py          public surface
├── _api.py              load / merge / build / check / resolve / from_dict / dump / dump_file; load_known / merge_known
├── _defaults.py         shared keyword defaults and reserved key names
├── _depth.py            nesting depth and copy budget, met before any walker
├── exceptions.py        ConfargError hierarchy, ConfargWarning
│
│   channels
├── _parse_cli.py        argv → nested dict (type-guided); --config scan; host-parsed mode for the adapters
├── _parse_env.py        env → nested dict; CONFIG__* pointers
├── _files.py            load/dump by extension; __include__; CSV/TSV
├── _sources.py          what a location string implies: scheme, bytes, suffix, join, identity
├── _json.py             the one JSON decode, for a .json document and a JSON value a channel spells
├── _cast.py             force-cast table (.str/.int/.float/.bool/.json)
│
│   merge core
├── _pipeline.py         _merge_sources: the one merge-order implementation; locals checks
├── _default_layer.py    a target's field defaults, laid as the base layer every source patches
├── _listops.py          leaf: ListOp, MergeDict, the one reading of an index segment (imports only _defaults)
├── _merge.py            _deep_merge and the patch sentinels
├── _typed_merge.py      whether a value replaces or refines what lies below, by its type
│
│   type machinery
├── _types.py            type introspection; _StrToken, _UnionSeqText, _UnionSeqToken, _LoneRunText
├── _naming.py           what a node names, and the type that gives each key below it
├── _tags.py             the classes a configuration names by its class key
├── _registry.py         the leaf registry register_leaf_type writes
├── _callable.py         Callable specs (bind/call/class/classfn), serialization of callables
├── _conformance.py      whether a callable can be called as a signature calls it
├── _import.py           dotted-path import with builtins fallback
├── _typed_read.py       what an expression reads of a target's data, and its numbers
├── _serialize.py        typed object → dict (inverse of construction)
├── _typedload/           resolved dict → typed object; leaf coercion
├── _dictexpr/            ${...} parsing, safety check, evaluation, reference anchoring
│
│   CLI adapters
└── cli/
    ├── _spec.py         FlagSpec, FieldMeta: the framework-neutral flag model
    ├── _build.py        target type → FlagSpec lists (shared by all adapters)
    ├── _argv.py         the argv a host parses, when it differs from the one typed
    ├── _sources.py      what registration read, recorded for the merge
    ├── _merge_tail.py   the adapters' shared merge tail: the parse result checked against argv, the CLI channel read off argv
    ├── _prefix.py       cli_prefix recording, reconciliation and stripping
    ├── _markup.py       help text escaped for frameworks that read markup
    ├── _clicklike/      what the click and typer adapters share (imports neither)
    ├── argparse/        _register, _namespace, _completion
    ├── click/           _register, _context
    ├── typer/           _register, _context
    └── cyclopts/        _register, _context
```

## Public surface

`src/confarg/__init__.py` exports:

| Group | Names |
|---|---|
| Entry points | `load`, `merge`, `build`, `check`, `resolve`, `from_dict` |
| Beside the application's parser | `load_known`, `merge_known` |
| Dump | `dump`, `dump_file`, `JSON_NATIVE_TYPES`, `TOML_NATIVE_TYPES`, `YAML_NATIVE_TYPES` |
| Types | `KnownOptions`, `ListOp`, `MergeOptions`, `TagPolicy` |
| Extension | `register_leaf_type`, `register_scheme`, `unregister_scheme` |
| Errors | `exceptions` |

Each CLI adapter exports the same set: populate the framework's own object, merge from it, build from it, and register a list of `FlagSpec` with it.

| Module | Functions |
|---|---|
| `confarg.cli` | `FlagSpec`, `FieldMeta`, `build_static_flags`, `build_dynamic_flags`: the neutral model every adapter shares |
| `confarg.cli.argparse` | `populate_parser` / `merge_namespace` / `from_namespace` / `load_flags_into_parser`, plus `make_parser` |
| `confarg.cli.click` | `populate_command` / `merge_context` / `from_context` / `load_flags_into_command` |
| `confarg.cli.typer` | `populate_command` / `merge_context` / `from_context` / `load_flags_into_command` |
| `confarg.cli.cyclopts` | `populate_app` / `merge_app` / `from_app` / `load_flags_into_app` |

Defaults for the keywords those functions share live in `_defaults.py`, with the reserved key names every front-end must spell alike (`ROOT_KEY`, `LOCALS_KEYS`).
Reference them; never repeat the literals ([invariants](invariants.md)).
