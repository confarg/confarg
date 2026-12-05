# A TypedDict is a struct of its keys

A `TypedDict` reads as a struct whose members are its keys, as a type checker reads its constructor: `TD(*, a: int, b: str = ...)`, a keyword per key (PEP 589).
Every walk a struct takes serves it unchanged: argv, the environment, `--help`, the typed merge, the union's structural match.
Construction calls the class, and a TypedDict's call returns a plain `dict`, so the built value is that dict (maintainer's choice, FEAT-45).

```python
class Limits(TypedDict):
    cpu: int
    mem: NotRequired[str]


@dataclass
class Job:
    limits: Limits
```

| Spelling | Builds |
|---|---|
| `--limits.cpu 2`, `APP_LIMITS__CPU=2`, `limits: {cpu: 2}`, `--limits '{"cpu": 2}'` | `{'cpu': 2}` |
| `--limits.cpu 2 --limits.mem 2G` | `{'cpu': 2, 'mem': '2G'}` |
| nothing | `Missing required field 'limits' … (--limits)` |
| `limits: {mem: 2G}` | `Missing required field 'limits.cpu' … (--limits.cpu)` |
| `limits: {cpu: 2, gpu: 1}`, `--limits.gpu 1` | refused: `Unknown field(s) ['gpu'] for Limits at 'limits'. Valid fields: ['cpu', 'mem']`, an unknown argument |
| `confarg.load(Limits, argv=["--cpu", "2"])` | `{'cpu': 2}` |

`_types._is_typeddict` tells one by its metaclass's name, so a `typing_extensions` TypedDict, a class of its own before 3.15, reads alike, as `_is_type_alias` tells an alias.
`_types._typeddict_keys` gives its constructor parameters, inherited keys first, and its annotations type them, a generic one's bound as a generic struct's are.
`Required`, `NotRequired` and `ReadOnly` are wrappers every walk unwraps (`_types._resolve_type`): `ReadOnly` says the built dict is not reassigned, which nothing here reads.

Why: until FEAT-45 a TypedDict was a plain class read through `dict.__init__`, so its members were `args` and `kwargs`, and every key was refused.
A struct reading is what the walk already has for a mapping whose keys are named and typed; a new type kind would have grown an arm in every shape dispatch to answer as the struct arm does.

Precedents (run): pydantic 2.14, msgspec and cattrs build a `dict` from a TypedDict field and refuse a missing required key; jsonargparse 4.53 reads `--td.a 3` as a nested key, as here.

## A key is a Python name

A key that is no Python name or is a keyword refuses the TypedDict wherever it is read, naming the key (`ConfargError.typeddict_key_is_no_name`): `TypedDict("T", {"class": str})`, `{"Content-Type": str}`, `{"x.y": int}`.
Every other struct's members are parameter names, which are Python names and no keyword, so the rule is theirs.
It keeps the class key out of every struct ([the class key is `class`](the-class-key-is-class.md#the-class-key-is-class)), and a key's flag out of the grammar of a path: `--headers.x.y` would walk two segments, `--headers.tags+` append to `tags`.

Rejected:

- **The member wins over the class key** inside a TypedDict declaring `class`: it brings back the real-field-wins rule REF-121 deleted, for one kind of struct.
- **Refuse `class` only**, other keys reachable where their spelling is: a file and a whole JSON value reach `Content-Type`, a flag only where its path spells it, so each odd spelling becomes a cell against the suffix and dot grammar.
  Hydra and jsonargparse reserve their key everywhere.

## An absent key stays absent

A key a TypedDict does not require (`NotRequired`, or any key of a `total=False` one but a `Required` one) is no required member and has no default either: a value that leaves it out builds a dict without it, even where its type builds from nothing, as an all-defaulted dataclass does (`_types._struct_omissible`, which construction skips).
`dump()` writes only the keys a value holds.
A TypedDict field whose keys are all optional builds `{}` when nothing sets it, as a struct field whose members all have defaults is built from nothing ([construction](../types/construction.md#a-missing-field-built-from-nothing)).

Which keys are optional is read off the resolved annotations, `__optional_keys__` corrected by the qualifier each one spells (`_types._typeddict_optional_keys`): the class reads an annotation postponed as a string as unqualified, so under `from __future__ import annotations` it lists every key as required, on every version from 3.12 to 3.15 (run).
The answer is cached per class once the annotations resolve, as every struct question is ([introspection is cached per class](../types/introspection.md#introspection-is-cached-per-class)): construction and the holding test ask it of every value.

## A value is one by the keys it holds

A TypedDict is no class `isinstance` answers for, so a value is one by what it holds (`typedload._holding._typeddict_holds`): a dict holding every required key, no undeclared one, each value of its key's type.
Construction refuses an undeclared key as a typo, so the reading is closed, where the typing specification's TypedDict is open: a dict holding more keys is assignable to it, but would not read back, so `dump()` writes it as an `Any` field holds it, with the `ConfargWarning` it gives any value its type does not hold ([serialization](../types/serialization.md#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it)).
A dict met again inside itself counts as held, for the dump to refuse by itself.

A dict carries no class, so in a union of two TypedDicts both holding a value, `dump()` writes the class key of the first: it reads back as an equal dict.

Rejected: **dropping an undeclared key**, pydantic's and msgspec's reading, which lets a typo in a file go unnoticed; **keeping it untyped**, cattrs' default, which would also need a flag for a name nothing declares.

## A class key names the TypedDict itself

A class key at a node a TypedDict types names that TypedDict, or nothing (`_types._tagged_struct`): TypedDict inheritance is structural, `class Sub(Base)` having `(Sub, dict, object)` as its MRO, and `issubclass` refuses to test one.
So `{class: pkg.Sub, …}` at a `Base` field is refused, a TypedDict never demands a class key, and every value round-trips.
The refusal says why (`TypeCoercionError.tag_names_another_than_the_typeddict`), since `Sub(Base)` reads as a subclass to whoever wrote it: "not a subclass of Base" would contradict the source.
In a union, the class key selects the TypedDict variant it names, and naming a subclass of a dataclass variant beside one builds that subclass, where `issubclass` once raised a raw `TypeError`.

Rejected: **a TypedDict extending the declared one** builds its keys: a dict carries no class, so `dump()` could not write the class key back, and the undeclared keys would make the value one the field does not hold.

## Not read yet

PEP 728's `extra_items=X` is not read: such a TypedDict refuses an undeclared key as any other does, which never breaks its annotation (FEAT-72).
`closed=True` is the reading every TypedDict has here.
