# The object dump writes state

The dumps serialize different things, for different uses (maintainer-chosen):

| | Writes | For |
|---|---|---|
| `dump_file(merge(...))` | the configuration as written: every `${...}`, every `call:`, `class:`, `bind:` and `classfn:` spec, kept verbatim | understanding what was passed to the program, and reusing it: its dependency logic is all there. It does not replay: a `call:` reruns whatever its target does by then |
| `dump_file(resolve(...))` | the configuration with its expressions resolved, text that spells `${...}` escaped ([a configuration dict is spelled for resolution](a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution)) | replaying a run; relaunching with other settings is not its use, since the dependencies between values are gone. It falls short of a replay: it keeps each `call:` as written, which reruns on reload, and leaves out every default nothing touched |
| `dump(obj)`, `dump_file(obj)` | the state of the built object: the values the program ran with | forensics: how the inputs were interpreted and what the program effectively used, changes made after `build()` included |

So an object dump holds no expression and no `call:`: text the object holds that spells `${...}` is written escaped, so it reads back as that text ([serialization](../types/serialization.md#text-spelling-an-expression-is-written-escaped)).
A `call:` result is dumped as what it produced, as any other value of its type would be: on a typed field, the value it built; on a Callable field, the callable it returned, through the callable rules ([callables](../callables.md#round-trip)).
A closure or a lambda a factory returned is written by its path, which does not import back, and the merged dict is where its `call:` survives.

Why: a dump that holds a `call:` re-runs the function when it is read back, and so reproduces whatever the function returns then.
If the function changed in between, nothing in the dump leads back to the values that were used, and recording them is the whole point of dumping the object.
Plain classes follow the same rule: confarg reads the attributes, it does not replay the constructor call ([limitations](../limitations.md#callables-and-serialization)).

A reference to code is state too: a function, a class or a `type[X]` value is dumped as its dotted path, since naming that code is all a field holding it holds.
The arguments a `bind:` partial holds are dumped as values, and a callable instance or a bound method's owner as the fields it holds ([callables](../callables.md#an-object-dumps-the-state-it-holds)), never as the spec it was built from.

Rejected:

- Stamping a typed `call:` result with its spec and dumping the spec (FEAT-33).
  A value that takes an attribute would dump as the call, and one that does not, an `int`, a `tuple` or a frozen dataclass, as its value.
  The dump would then re-run the function on read-back.
  It would also lose any change made to the value after `build()`, and an object a factory shares with other configurations would carry the spec of whichever configuration stamped it last, as a module function a Callable field's factory returns would (BUG-191).
- Dumping the stamp only while it describes the value, by re-running the call at dump time or by comparing with a snapshot taken at build time.
  That fixes the stale spec, but the dump holds a call whose result depends on the code that runs at reload.

## The object dump is forensic

`dump(obj)` writes what the object holds, as far as it can read it, and promises no read-back: a dump may not load back, or may load back as other values, with no warning (maintainer-chosen, Q-14).
The object does not know the arguments it was built from, so where its state mirrors the constructor's parameters the dump round-trips, and where it does not, a dump that does not load back as it stands is the price of recording the state.
The configuration is the faithful artifact: `dump_file(merge(...))` and `dump_file(resolve(...))` keep their promise ([a written file holds what its reader reads back](a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back)).

### The dump runs no reader

No `construct`, no registered reader and no constructor of the user's runs during `dump()`, so each value's form is fixed by a rule, never by what a reload would read ([serialization](../types/serialization.md#serialization)).
The dump once promised that it read back as an equal object, or warned, or refused, and checked it by reading each leaf, key and `Any` node back; the bug stream breached that promise one value at a time, 26 dump bug headlines in two months, 10 of them critical, each "the dump reads back as another value, with no warning".
Where the check picked a form, the rule now writes the most informative one: `rate: Any = Rate(5)`, where `Rate` keeps `percent / 100`, dumps `{class: pkg.Rate, percent: 0.05}`, where the check rebuilt it, saw `percent == 0.0005`, and wrote the raw object, which `dump_file()` then refused.
`left_form` keeps a read-back, since the resolved dict it writes is read back right away; it is walked strictly, and `dump()` never reaches it ([serialization](../types/serialization.md#the-resolved-dict-reads-back-what-it-leaves)).

Rejected:

- Keeping the promise and fixing each unwarned value as it is found: a stream rising instead of drying up.
- A closed domain refused outside it, as pydantic, msgspec and OmegaConf refuse at construction: it loses partials, bound methods, a leaf's subclass and plain classes, which the callable grammar exists to spell, and still needs the reader's verdict inside the domain.
- The domain plus best effort with a warning outside it: it warns at every dump on values that read back.
- Dropping the object dump: it removes the only save of an object changed after `build()`.
- One read-back of the whole dump at the root: it ends the silent class within one process, but runs every constructor of the user's at each dump, so a constructor's side effects and allocations repeat, and, as the per-node check showed, a reload's verdict deciding the form writes a value the reload computes differently as a raw object no file holds.

Precedents: Hydra's run directory keeps the composed configuration, `instantiate` being one-way; jsonargparse writes placeholder text and warns; cattrs' `unstructure` passes objects through, with no promise.
None promises a human-edited dump that reads back as any built object.

### A union tags its struct variant and writes its leaf variant bare

A union's struct variant carries its class key wherever another variant than `None` stands beside it, and `X | None` writes its `X` as an `X` field does, untagged unless a subclass or a struct demanding its tag (maintainer-chosen).
A leaf variant is written bare, never with a cast: `n: int | str = "a"` dumps `n: a`, and `Color | str` holding `"FOO"` dumps `FOO`, which reads back as `Color.FOO`.
The class is what a reader of a forensic dump needs; a leaf's type is visible from its value and its field.
`tag_policy` is gone with the choice it offered.

Rejected:

- Tagging a struct variant only where structural disambiguation would read another variant back, the former `tag_policy="auto"`: it needs a model of the reader at dump time.
- Tagging `X | None` too: `None` takes no struct, so the tag tells nothing apart.
- Casting a leaf variant whose bare form another variant takes, `{__cast__: str, __value__: FOO}` (BUG-15): it ran the reader for every leaf union value, and pinned a reload nobody is promised.

### A registered leaf is written as its form

A registered leaf of its own registered class is written as its form wherever it sits, in an `Any` node too, a `UUID` as its text and a registered `Point` as `'3'`, though an `Any` node reads that form back as text (maintainer-chosen).
A struct of another class than its declared leaf type, an unregistered subclass of a registered leaf among them, is written as its class key beside its fields, since the parent's form drops its class and fields.
A `True` in an `int` field, a `datetime` in a `date` field and a registered serializer's lossy form are written as they are, with no warning.

Rejected: tagging a registered leaf an `Any` node holds, `{class: pkg.Point, x: 3}`, so it reads back as the leaf: the author registered the form, and the dump writes it.

### What nothing can write is a placeholder

A value no configuration holds is written as `'<unwritten: <module.qualname>>'` at the narrowest path, `builtins.` dropped, with one `ConfargWarning` per placeholder naming the path and the reason, and the rest of the object written (maintainer-chosen): an unsupported leaf (`complex`, `bytes`, a lock), a callable instance that is no struct and takes arguments (`operator.itemgetter(1)`), a member the instance does not hold or whose reading raises (`'<unwritten: not held>'`, the warning naming the exception), a value inside itself or past 64 levels.
`dump_file()` of an object writes a placeholder too where its format holds no value the dump returned: a TOML `None` as `'<unwritten: None>'`, a key with no text, the second of two keys spelled alike.
A key `dump()` writes alike to one before it keeps its value under `"<unwritten key: <repr>>"`, and a partial's positional arguments no parameter names sit as a list under `'<unwritten key: positional>'` ([callables](../callables.md#an-argument-no-parameter-names-is-written-under-a-placeholder-key)).
The placeholder is decided by the value, not by the writer, and is the text jsonargparse's form writes (`Unable to serialize instance …`, with a warning).
A typed field refuses it at the reload; a `str` or an `Any` field reads it back as text, which the file's notice covers ([below](#the-file-says-what-it-is)).
`dump_file()` of a dict keeps every refusal: a configuration still holds what its reader reads back.

Rejected: keeping the refusals, which leaves a configuration holding one stateful object, a metric counting into a tensor, with no dump at all; a key every reader refuses, `{unwritten: …}`, loud at the reload but a new in-band spelling the forensic promise does not need; leaving the key out, as PyTorch Lightning's `save_hparams_to_yaml` does, which reloads the field's default with no sign; raising at a cycle or past the depth bound, which loses the rest of the object; the class's short name in the placeholder, which two modules' classes share.

### A class is written by its path, imported or not

A class key, a `type[X]` value, a class keying a dict, a function, a closure and a lambda are written by their dotted path whether or not it imports back as them, with no warning: `pkg.make.<locals>.Local`, `pkg.make_hook.<locals>.shifted` (maintainer-chosen).
The path names the code the field holds, which is what the dump records; `dump_file()` of a dict and `left_form` still refuse a class path that does not import back ([dotted imports](../types/dotted-imports.md#a-dotted-path-is-written-only-when-it-imports-back)).

Rejected: a closure as `'<unwritten: function>'`, which drops the one thing the field holds that a reader can use.

### The file says what it is

`dump_file()` of an object heads a YAML or TOML file with a comment naming the object's class and saying what the file is (maintainer-chosen):

```text
# The state of a pkg.Train object, written by confarg.dump_file() for inspection.
# It may not load back, or may load back as other values, without warning.
# confarg.dump_file(confarg.merge(...)) saves a configuration that loads back.
```

JSON has no comment syntax and gets none; the docstrings of `dump()` and `dump_file()` carry the same statement for every format.
`dump_file()` of a dict writes no header.

Rejected: a `ConfargWarning` on every object dump, which users would filter out; refusing JSON for an object, which loses JSON dumps for a notice.

### A dataclass dumps the fields it stores

A dataclass is written as `dataclasses.fields()`, its declared state (`_types._struct_state_fields`), not as its members ([a struct's members are its constructor's parameters](a-structs-members-are-its-constructors-parameters.md#a-structs-members-are-its-constructors-parameters)).
So an `init=False` field is written, though no channel sets it, and an `InitVar` never is, though every channel does: `Derived(n=2)` dumps as `{n: 2, derived: 20}`, which reloads as `Unknown field(s) ['derived']`, and `Seeded(seed=5)` as `{n: 6}`.
Writing `seed` would be wrong as well as impossible: the object stores no `seed`, and its effect is in `n`, so `Seeded(n=6, seed=5)` would build `n=11`.
A `HandInit(7)` dumps its fields, `{a: 5, b: 2}`, which no channel sets either.
A field is read as the dataclass reads it: `last: float = field(init=False, default=0.0)`, which the generated `__init__` never assigns, keeps its default on the class only, yet `gate.last`, `asdict()`, `repr()` and `==` all see `0.0`, so `Gate()` dumps `{period: 1.0, last: 0.0}` (BUG-354).
The plain-class rule below, that a class attribute is the class's value, does not reach a declared field, which reads a class attribute as the instance's value, its default or a subclass's override (`_serialize._reads_as_field`); a descriptor with a `__set__` and no `__get__` is what the field is set through, not a value, and is written as `'<unwritten: not held>'`.
So is a field the instance really does not hold, an `init=False` one with no default never assigned.

Rejected: writing the members instead, `{n: 2}` for `Derived`, which reloads, but records a computed value only by recomputing it, and cannot write `HandInit`'s `total` or `Seeded`'s `seed` at all.
Also rejected: writing `fields()` and having every loader check an `init=False` key against the value construction computes, which keeps such a dump loadable but makes `--derived.derived` a flag that only checks.
Also rejected: refusing a field read from a class attribute and asking for a `default_factory` or a `__post_init__` assignment instead, which refuses an object `asdict()` writes and blames a field the instance reads; and counting only the declared default object, which refuses a subclass overriding it though the field reads the override.

### A plain class dumps the parameters it holds

A plain class declares no state but its constructor, so it is written as its constructor's parameters, each read from the attribute of the same name (`_serialize._held_attribute`).
An instance attribute, a slot, a property and what `__getattr__` answers count as held; a plain class attribute does not, since it is the class's value, not the instance's: `class P: seed = 0` with an `__init__(self, n, seed)` that never stores `seed` writes `seed: '<unwritten: not held>'` rather than `seed: 0`, the value nobody passed.
A parameter the instance does not hold is a placeholder at that parameter, so the class and the parameters it holds are still recorded; `dump_file(merge(...))` keeps the arguments as given.

What an instance holds beyond its parameters is not written, and not warned about: a `queue.Queue` dumps as `{maxsize: 0}` whatever it holds, a set `threading.Event`, which takes nothing, as `{}`, and both read back fresh.
Rejected: warning on attributes beyond the parameters (BUG-268), since nearly every class keeps some, a derived value, a cache, a `Logger`'s `handlers` and `parent`, so it would warn on almost every plain class, and on a class taking nothing that fills a cache in its `__init__` even when the instance is fresh.
State no attribute reaches at all, a C type's own storage, is another matter: a class taking nothing that holds it is no struct ([a struct's members are its constructor's parameters](a-structs-members-are-its-constructors-parameters.md#a-class-taking-nothing-that-holds-c-storage-is-no-struct)).

Rejected: the public instance attributes (`vars()`), the plain-class equivalent of `fields()`, which walks the implementation rather than the configuration: a `logging.Logger` would write its `parent`, `manager` and `handlers`, a cycle through `manager.loggerDict` among them, where its parameters write `{class: logging.Logger, name: app, level: 0}`; and every class holding a lock or a socket would reach the writer with it.
Also rejected: the class-body annotations when there are some, the parameters otherwise, which reads two declarations for one kind; and leaving a parameter the instance does not hold out of the dump, which makes a dump that is incomplete with no sign of it.
Correct serialization of a custom class is its author's to provide.

A plain-class root dumps as a plain class in a field does.

Precedents: pydantic's `model_dump` and cattrs' `unstructure` serialize the state of an object.
Every dataclass-based library run against `Seeded(seed=5)` — stdlib `asdict()`, pydantic, cattrs, msgspec — writes `{n: 6}`, and none of them reads it back when the `InitVar` has no default.
cattrs alone leaves an `init=False` field out; `asdict()`, pydantic and msgspec write it, and their loaders drop it silently on the way back in, which a loader refusing unknown keys cannot do.
Hydra (OmegaConf with `_target_`) and jsonargparse (`class_path`) save the configuration and never serialize the instantiated object back. confarg keeps its dumps apart, and does not let one stand in for another.

Cost: a configuration whose `call:` returns something that has no configuration spelling can be saved only from the merged dict.
A value changed after `build()` is saved only from the object.
An object whose state does not mirror its constructor, a dataclass with an `init=False` field or a required `InitVar`, dumps as a file that does not load back as it stands ([limitations](../limitations.md#callables-and-serialization)).
