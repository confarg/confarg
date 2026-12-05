---
filed: 2026-11-14
where:
  - src/confarg/_serialize.py  # every per-value read-back check, warning and refusal of the object dump
  - src/confarg/_callable.py::_serialize_callable  # the callable half: paths, bind:, classfn: and class: specs
  - src/confarg/typedload/_holding.py::_holds  # what the dump asks of a value before writing it
  - src/confarg/_api.py::dump
  - docs-dev/architecture/types/serialization.md
  - docs-dev/architecture/design-decisions/the-object-dump-writes-state.md
---

# Q-14 — What does `dump()` promise, and for which values?

`dump()` is a bug stream that rises instead of drying up: 26 of 305 bug headlines in two months, 10 of them critical, 5 then 10 then 11 per period (from a review of the boards' history, not recounted here).
Each fix added a warning or a refusal for one more value the dump cannot write faithfully, and exposed the next unwarned one: BUG-267 (a value its type does not hold) → BUG-294, BUG-307, BUG-314, BUG-317; BUG-309 (a registered leaf's subclass); BUG-279 (a platform module's callable) → BUG-282; BUG-318 (text spelling `${...}`) → BUG-326; open: BUG-281.
Every critical one has the same shape: "the dump reads back as another value, with no warning".

## What the record says

Two notes disagree on what is promised.
[The object dump is forensic](../../architecture/design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic): "reading it back is not its goal […] where it does not, a dump that does not load back as it stands is the price of recording the state".
[A stolen leaf dumps with its cast](../../architecture/design-decisions/a-stolen-leaf-dumps-with-its-cast.md#a-stolen-leaf-dumps-with-its-cast) calls the dump's read-back "the one round trip the library promises", citing [round trips](../../architecture/pipeline/api-seams.md#round-trips).
[Serialization](../../architecture/types/serialization.md) practises a third promise, over every value construction builds: the dump reads back as an equal object, **or warns, or refuses** (refused: an unsupported leaf, an unheld parameter, a callable no spec spells, two keys written alike); "staying silent was rejected too: a value that really cannot be read back would go unreported" ([a failing read-back](../../architecture/types/serialization.md#a-failing-read-back-leaves-the-dump-whole)).
That "or warns" over an open set of values is what the stream breaches, one value at a time.

Recorded rulings an answer must reopen or keep:

- R1, refusing a value its type does not hold: "Refusing at `dump()` was rejected for the forensic reason" ([serialization](../../architecture/types/serialization.md#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it)); refusing a key that does not read back, "weighed and not taken" (same note).
- R2, `dump()` of a working object must not start raising ([a stolen leaf](../../architecture/design-decisions/a-stolen-leaf-dumps-with-its-cast.md#a-stolen-leaf-dumps-with-its-cast); "a value that dumps today would start crashing it", [a failing read-back](../../architecture/types/serialization.md#a-failing-read-back-leaves-the-dump-whole)).
- R3, deciding read-back by a model rather than by running the reader: "a second model of the reader" ([a leaf is asked whether it reads back](../../architecture/types/serialization.md#a-leaf-is-asked-whether-it-reads-back)).
- R4, a reference to code is state, a `bind:` partial dumps its arguments, a bound method its owner's fields ([the object dump writes state](../../architecture/design-decisions/the-object-dump-writes-state.md#the-object-dump-writes-state)); "A value changed after `build()` is saved only from the object" (its cost line).
- R5, building an object at dump time to compare with was rejected once, for a method's owner: "the path check builds nothing" ([callables](../../architecture/callables.md#an-object-dumps-the-state-it-holds)); yet `_reads_back` already builds an `Any` node's objects to decide its form.

## Six values today

```python
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

import confarg


@dataclass
class Circle:
    r: float = 1.0


@dataclass
class Disc:
    r: float = 1.0


class Point:  # registered below, written "x,y"
    def __init__(self, x: int, y: int) -> None:
        self.x, self.y = x, y

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and vars(other) == vars(self)


class Point3(Point):  # not registered
    def __init__(self, x: int, y: int, z: int) -> None:
        super().__init__(x, y)
        self.z = z


confarg.register_leaf_type(Point, lambda s: Point(*map(int, s.split(","))), serialize=lambda p: f"{p.x},{p.y}")


class Greeter:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix

    def greet(self, name: str) -> str:
        return f"{self.prefix} {name}"


class Rate:  # keeps its argument transformed
    def __init__(self, percent: float) -> None:
        self.percent = percent / 100


def scale(v: float, factor: float = 1.0) -> float:
    return v * factor


@dataclass
class Cfg:
    tags: list[str] = field(default_factory=list)
    shape: Circle | Disc = field(default_factory=Circle)
    fn: Callable[..., object] = scale
    at: Point = field(default_factory=lambda: Point(0, 0))
    rate: Rate = field(default_factory=lambda: Rate(5))
```

Each value dumped with `confarg.dump`, then read back with `confarg.build(Cfg, d)` (run on the current tree; the loop that prints each row is left out, its output is pasted).
"Same state" is the dump's own test for a value with no `__eq__`: what came back dumps back alike.
Column E is a scratch prototype of option E, not confarg code.

| Value | Dumped as | Today | A | B | C | D | E |
|---|---|---|---|---|---|---|---|
| 1 `Cfg(tags=["p"])` | `tags: [p]` | round-trips | same | same | same | written, no promise | same |
| 2 `Cfg(shape=Disc(2.0))` | `shape: {r: 2.0, class: __main__.Disc}` | round-trips | same | same | same | written, no promise | same |
| 3 `fn=partial(scale, factor=2.0)` | `{bind: __main__.scale, args: {factor: 2.0}}` | round-trips, same state | same | **refused** | written, warns | written, no promise | same |
| 4 `fn=Greeter("hi").greet` | `{classfn: __main__.Greeter.greet, prefix: hi}` | round-trips, same state | same | **refused** | written, warns | written, no promise | same |
| 5 `cfg.tags = ("a", "b")` after `build()` | `tags: [a, b]` | warns `Value at 'tags' will not read back: its tuple is no value of list[str]…`, reads back a list | same | **refused** (R1) | warns | written, silent | warns, `tags: tuple read back as list` |
| 6 `at=Point3(1, 2, 3)` | `{class: __main__.Point3, x: 1, y: 2, z: 3}` (BUG-309) | round-trips; a subclass defined in a function warns `will not read back as Local` | same | **refused** | written, warns | written, no promise | same; the local one warns |
| 7 `Rate(5)`, in every row | `rate: {percent: 0.05}` | **silently differs**: reads back `percent == 0.0005` (a [recorded limitation](../../architecture/limitations.md#callables-and-serialization)) | same | **refused** until FEAT-49 | written, warns | written, no promise | warns, `rate.percent: 0.05 read back as 0.0005` |

A dataclass with an `init=False` field is row 7's sibling: `Derived(3)` dumps `{n: 3, double: 6}` silently and the reload refuses `Unknown field(s) ['double']`; E warns of it.

## The options

- **A, status quo.**
  Exact read-back, or a warning, or a refusal, for everything construction builds; each unwarned value is found and fixed one at a time.
  Tickets: all stand as fixed; the stream continues, with FEAT-49, FEAT-57 and FEAT-62 each widening what the dump writes.
  Loses nothing.
  Keeps all of `_serialize.py` (1265 lines, 52 of them naming a warning), `_callable.py`'s serializing half (`_serialize_callable` to `_object_spec`, about 190 lines), `_holding.py`, `_import.py`'s public-path walk.
- **B, a closed domain, refused outside it.**
  `dump()` writes plain data: scalars, enums, registered leaves of their registered class, containers, dataclass and namedtuple structs and their tagged variants, and (a sub-choice) dotted paths to code; anything else, a partial, a bound method, a callable instance, a plain-class instance, a leaf's unregistered subclass, a value its type does not hold, is refused by one predicate with one message, and is a documented limitation.
  Reopens R1, R2 and R4.
  Does not escape R3: in-domain values still need the reader's verdict (BUG-317's `True` in an `int`, BUG-318's text, BUG-314's keys).
  Tickets: BUG-279/282 could not have existed if callables are out; BUG-267, BUG-294, BUG-309, BUG-314 close as refused; BUG-281 closes as refused; BUG-307, BUG-317, BUG-318 unchanged.
  Loses rows 3, 4, 6, 7, which round-trip or are written today: `{fn: {bind: pkg.scale, args: {factor: 2.0}}}` builds and then refuses to dump.
  Removes `_callable.py`'s serializing half, `_serialize_any`/`_held_object_form`, `_reading_tag`, `_serialize_foreign`'s writing path; keeps the tags, casts, escape and leaf read-back.
- **C, B's domain, best effort outside it.**
  Outside the domain, write the best form known and warn once per value, whether it reads back or not; no read-back check runs there.
  Keeps R1 and R2, but sounds a warning on rows 3, 4 and 6, which read back, at every dump.
  Tickets: BUG-267 and BUG-294 as today; BUG-309 and BUG-314 written with a warning; BUG-279 a warning on every callable; BUG-281 closes as accepted; BUG-307, BUG-317, BUG-318 unchanged.
  Removes the read-back of `Any` objects (`_reads_back` with `dumps_as`) and `_reading_tag`; keeps the writers.
- **D, dump the configuration, not the object.**
  The faithful artifacts are `dump_file(merge(...))` and `dump_file(resolve(...))`; the object dump is dropped (D1) or kept with no read-back promise, its checks and warnings removed (D2).
  D2 is the forensic note taken at its word; it reverses most of the 14 maintainer-chosen rulings in serialization.md, which are about what to warn of.
  D1 loses R4's cost line: `cfg = build(...); cfg.lr = 0.01; dump_file(cfg, "next.yaml")` has no replacement, and the replay artifact is FEAT-48, not built yet.
  Tickets: BUG-267, 294, 307, 309, 314, 317, 318 and BUG-279/282 could not have existed for the object dump; BUG-281 closes as moot; BUG-326 unchanged, since the configuration dumps then carry the whole promise.
  Removes most of `_serialize.py` and `_callable.py`'s serializing half (D1), or every read-back check (D2); keeps `_serialize_untyped`, `_serialize_leaf`, the escape, `_files._writable`.
- **E, A checked once at the root.**
  Keep A's writing rules, and have `dump()` read its whole result back once with `build()` and compare it with the object (`==` where the class defines it, otherwise type and attributes, a partial by its function and arguments), warning with the first path that differs.
  The reader decides, as R3 asks, for every value at once; R1, R2 and R4 stand.
  A silent loss is then possible only where one process cannot see it: another platform (BUG-279), another version of the code, a `__main__` tag read by another script.
  Tickets (inferred from the prototype, not replayed at each ticket's parent): BUG-267, 294, 309, 314, 317, 318 would have been warnings from the start, minor not critical; BUG-279/282, BUG-281, BUG-326 unchanged.
  Loses nothing; rows 7 and `Derived` start warning.
  Costs one `build()` per dump, which runs the user's constructors (`Greeter`, `Rate`) against R5, and a comparison walk; keeps everything A keeps, and lets later per-value warnings be retired where the backstop says the same.

Open features: FEAT-48 is D's prerequisite and unaffected elsewhere.
FEAT-49 (registering how a class dumps) is B's only way to bring a plain class into the domain, C's way to silence its warning, moot under D1, and under A and E one more writer whose form E checks.
FEAT-55 (a non-struct root) is in every domain; under D it is already met, `merge()` holding `__root__`.
FEAT-62 (a cast naming a collection variant) is in-domain under B and C, and replaces a warning under A and E.

## Beside the options: a partial dump instead of a refusal

Added on 2026-11-22 by the maintainer, from kitzen, where a configuration holding one stateful object, a metric counting into a tensor or a registry keeping its argument under another name, cannot be dumped at all.
Every option above keeps the refusals for what nothing can write, the four listed under § What the record says (an unsupported leaf, an unheld parameter, a callable no spec spells, two keys written alike), and E's recommendation says so.
The proposal is orthogonal to A to E: in the object dump, each of those refusals becomes a placeholder at the value's path and a `ConfargWarning` naming the path and the reason, and the rest of the object is written.
A partial dump records more than none, which is the forensic note's reason for R1 ("records what the object holds rather than refusing it") carried to the values nothing can write, and R2 then holds for every object, not only for those that dump today.
`dump_file()` refuses a live object before writing anything ([a written file holds what its reader reads back](../../architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back)); a placeholder is plain data, so the file is written, and the failure moves to the reload, where it must be loud.

What the placeholder is decides that:

- **The key left out.**
  The reload takes the field's default with no sign, so a partial dump reads as a complete one.
- **Text**, `"<unwritten: torch.Tensor>"`, jsonargparse's form (§ Precedents).
  A typed field refuses it at the reload; a `str` or `Any` position reads it as text, silently.
- **A key the reader refuses wherever it meets it**, `{unwritten: torch.Tensor}`.
  Every reload fails at that path and names it.
  It is a new in-band spelling.

Under E, the root read-back meets the placeholder and warns once more at the same path; under B, the outside of the domain is written as placeholders, which brings B close to C; under D2 it is one more value written with no promise.
Precedents: jsonargparse, below, writes the text and warns; PyTorch Lightning's `save_hparams_to_yaml` skips a hyperparameter it cannot dump, warns, and writes the rest (recalled, not run); pydantic and msgspec, below, raise.

## Precedents

- jsonargparse 4.53.0 (run): `parser.dump(cfg)` writes the parsed configuration, `fn: __main__.scale` and `greeter: {class_path: __main__.Greeter, init_args: {prefix: yo}}`; a partial, a lambda or an instantiated object set on the namespace is written as the text `Unable to serialize instance functools.partial(...)` with a `JsonargparseWarning`; a tuple in `list[str]` is written as a list silently; `[1, 2]` in `list[str]` raises `TypeError` (validation).
  C's shape, at the configuration, D's level.
- Hydra (recalled, not run): `instantiate` is one-way, and the run directory's `.hydra/config.yaml` is the composed configuration with its `_target_` specs.
  D.
- OmegaConf 2.4.0 (run): `OmegaConf.structured` refuses a function, partial, bound method or plain instance (`UnsupportedValueType: Value 'partial' is not a supported primitive type`), so no object reaches `to_yaml`, which keeps `${y}` as written.
  B, enforced at construction.
- pydantic 2.14.3 (run): `model_dump(mode="json")` raises `PydanticSerializationError: Unable to serialize unknown type` for each of the four objects, `arbitrary_types_allowed` or not; a tuple or an int put in `list[str]` after validation is written with a serializer warning.
  B outside the domain, A inside.
- msgspec 0.22.0 (run): `to_builtins` raises `TypeError: Encoding objects of type functools.partial is unsupported` for all four until an `enc_hook` handles them.
  B.
- cattrs 26.2.1 (run): `unstructure` passes all four through untouched, no hook and no error; it is `structure` that refuses an unknown type.
  Neither refusal nor warning: D2 without the file.
- tyro 1.0.17 (docstring read, run): `tyro.extras.to_yaml` round-trips any object through PyYAML's `!!python/object` tags, and is "stable but deprecated.
  It may be removed in a future version".

No precedent promises what A promises: a safe, human-edited format that reads back to any built object or says why not.

## Recommendation

E, with the promise written down in serialization.md and the stolen-leaf note made to agree with the forensic one: `dump()` writes the object's state, warns where it will not read back as an equal object and refuses where nothing can be written, and the warning is guaranteed by one read-back of the whole dump, not by a model per kind of value.
It keeps every recorded ruling but R5, which it trades for the end of the silent class: the next ticket in the chain would be a warning naming the wrong path, not a reload computing another value.
B and C give up values confarg's callable grammar exists to spell (rows 3, 4, 6) or warn on them at every dump; D1 removes the only save of a changed object before FEAT-48 exists.
If building the user's objects at dump time is not acceptable, D2 is the honest second choice: it is what the forensic note already says.

Answering this unblocks BUG-281 (refused under B, accepted under C and D, its own question under A and E; its ticket now marks it `exotic`) and sets the triage of every future dump finding: under E a silent difference one process can see is a bug in the backstop, anything else a limitation.
