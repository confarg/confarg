# Plan — The object dump is forensic

**Drafted:** 2026-12-01 · **Status:** approved · **Ticket:** [FEAT-77](../features/FEAT-77-the-object-dump-is-forensic-with-no-read-back-promise.md)

Settled with the maintainer on 2026-12-01, answering Q-14 ("What does `dump()` promise, and for which values?") with its option D2.

## What was decided

**`dump()` of an object records the state the object holds, best effort, and promises no read-back.**
A dump may not load back, or may load back as other values with no warning.
The faithful artifact is the configuration: `dump_file(merge(...))` and `dump_file(resolve(...))` keep their promise ([a written file holds what its reader reads back](../../architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back)), and nothing here changes them.

This is [the object dump is forensic](../../architecture/design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic) taken at its word.
It ends the third promise [serialization](../../architecture/types/serialization.md) practises today, "reads back as an equal object, or warns, or refuses", which the bug stream breached one value at a time: 26 dump bug headlines in two months, 10 of them critical, each "the dump reads back as another value, with no warning".

### 1. The dump no longer runs the reader

Every read-back check goes: no `construct()` runs at dump time, so no constructor of the user's runs either.
Where a read-back today picks the form, a fixed rule replaces it, and the rule is the **most informative form**:

- **An `Any` node** writes the spec of what it holds, always: `rate: Any = Rate(5)`, where `Rate` keeps `percent / 100`, dumps `{class: __main__.Rate, percent: 0.05}`.
  Today the check rebuilds it, sees `percent == 0.0005`, and writes the raw object instead, which `dump_file()` then refuses: the forensic record is lost to protect a reload nobody is promised.
- **A subclass of a registered leaf** (`Point3` of a registered `Point`) writes its `class` key beside its fields, always, not the parent leaf's text when that would not read back.
- **A union's struct variant** carries its `class` key, always (today's `tag_policy="always"`).
  `tag_policy` is removed from `dump()` and `dump_file()`: confarg has not shipped, so no deprecation.
- **A union's leaf variant** is written bare, never with a cast: `n: int | str = "a"` dumps `n: a`, `out: Path | None` dumps `out: runs`.
  The class is what a reader of a forensic dump needs; a leaf's type is visible from its value and its field.

### 2. Read-back warnings go

Every `ConfargWarning` saying a value "will not read back" is removed: a tuple in a `list[str]`, a value its type does not hold (written as an `Any` node holds it, with no warning), a `True` in an `int`, a subclass defined in a function, a dict holding an opener key in an `Any` node, a key that does not read back.
The escape of text spelling `${...}` stays: it writes the text the object holds, and is not a read-back check.

### 3. What nothing can write becomes a placeholder

The refusals of the object dump become a placeholder at the narrowest path, a `ConfargWarning` naming the path and the reason, and the rest of the object written:

- a value of an unsupported leaf (`complex`, `bytes`, a lock, `object()`) or an object no spec spells (a closure, a lambda, a C method bound to an instance);
- a plain-class parameter the instance does not hold: the placeholder sits at the parameter, `{class: pkg.Client, url: "<unwritten: …>"}`, so the class and the parameters it does hold are still recorded;
- in `dump_file()` of an object, what the format does not hold: a `None` in TOML, two keys of one dict written alike (the second one), a key with no text.

The placeholder is the text `"<unwritten: <qualified type name>>"`, jsonargparse's form (it writes `Unable to serialize instance …` and warns).
A typed field refuses it at the reload; a `str` or an `Any` field reads it back as text, which the notice of § 4 covers.
`dump_file()` of a dict keeps every refusal: a configuration still holds what its reader reads back.

Rejected: keeping the refusals, which leaves a configuration holding one stateful object (kitzen's metric counting into a tensor) with no dump at all; a key every reader refuses, `{unwritten: …}`, loud at the reload but a new in-band spelling, which the forensic promise does not need; leaving the key out, as PyTorch Lightning's `save_hparams_to_yaml` does, which reloads the field's default with no sign.

### 4. The file says what it is

`dump_file()` of an object writes a header comment in YAML and TOML, saying the file records an object's state for inspection, may not load back or may load back as other values without warning, and that `dump_file(merge(...))` saves a configuration that does.
JSON has no comment syntax and gets none; the docstrings of `dump()` and `dump_file()` carry the same statement for every format.
`dump_file()` of a dict writes no header.

Rejected: a `ConfargWarning` on every object dump, which users would filter out; refusing JSON for an object, which loses JSON dumps for a notice.

## Rejected options of Q-14

- **A, the status quo**: each unwarned value found and fixed one at a time, a stream rising instead of drying up.
- **B, a closed domain refused outside it** (pydantic, msgspec, OmegaConf at construction): loses partials, bound methods, a leaf's subclass and plain classes, which confarg's callable grammar exists to spell, and still needs the reader's verdict inside the domain.
- **C, the domain plus best effort with a warning outside it**: warns at every dump on values that read back.
- **D1, dropping the object dump**: removes the only save of an object changed after `build()` before [FEAT-48](../features/FEAT-48-a-resolved-dictionary-that-replays-a-run.md) exists.
- **E, one read-back of the whole dump at the root**: ends the silent class within one process, but runs every constructor of the user's at each dump (today only an `Any` node's), so a constructor's side effects and allocations repeat; and, run on an `Any` node today, the same check already shows the cost of a read-back deciding the form: a value the reload would compute differently is written as a raw object no file holds.

Precedents: Hydra's run directory keeps the composed configuration, `instantiate` being one-way; jsonargparse writes placeholder text and warns; cattrs' `unstructure` passes objects through, no promise.
None promises a human-edited dump that reads back as any built object.

## Order of the work

1. Remove `_reads_back` and its callers in `src/confarg/_serialize.py` (`_serialize_held_object`, `_pinned_to_its_variant`, `_reading_tag`), `_read_quietly`, `_same_value`'s dump use, `_warn_unread_any` and every read-back warning; replace each form choice by § 1's rule.
2. Remove `tag_policy` from `dump()`, `dump_file()` and `_DumpOptions`, tagging every struct variant of a union.
3. Turn the refusals of § 3 into placeholders: `_held_object_form`, `_refuse_an_unsupported_leaf` on the dump side, the unheld-parameter refusal in `_serialize_struct` and `src/confarg/_callable.py`'s serializing half, and `_files._writable` on `dump_file()`'s object path only.
4. Write § 4's header in `dump_file()`'s object branch, through `_files._dump_file`.
5. Tests: `tests/test_serialize.py`, `tests/test_callables.py`, `tests/test_composite_types.py` and `tests/test_coverage_gaps.py` lose their read-back warning assertions and `tag_policy`; new tests pin each § 1 form, each § 3 placeholder and its warning, the header in YAML and TOML and its absence in JSON and for a dict, and that no constructor runs during `dump()` (a constructor that counts its calls, in an `Any` field and in a union).
6. Documentation, as the code lands: rewrite [serialization](../../architecture/types/serialization.md) around the forensic promise and delete its read-back rulings; make [a stolen leaf dumps with its cast](../../architecture/design-decisions/a-stolen-leaf-dumps-with-its-cast.md#a-stolen-leaf-dumps-with-its-cast) agree (it calls the dump's read-back "the one round trip the library promises"), with [round trips](../../architecture/pipeline/api-seams.md#round-trips) and [callables](../../architecture/callables.md#an-object-dumps-the-state-it-holds); move this plan's decisions and rejections to [the object dump writes state](../../architecture/design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic); grep `docs-dev/architecture/` for "read back" and "round trip" for the rest; update [limitations](../../architecture/limitations.md#callables-and-serialization), `docs/`, `examples/` and `README.md` wherever they show `tag_policy` or promise a dump reloads.
   Then delete this plan.

## How to tell it worked

- The Q-14 rows run with no warning and no constructor call during `dump()`: `Rate(5)` in a typed field and in an `Any` field both dump `percent: 0.05` (the `Any` one with its `class` key).
- A dataclass holding a closure dumps every other field, the closure as `"<unwritten: function>"`, with one warning naming its path; `dump_file()` of it to `.yaml` writes the file with the header.
- `dump_file(merge(...))` output is byte-identical to today's.
- No test asserts a read-back warning, and `_serialize.py` holds no `construct` call.
