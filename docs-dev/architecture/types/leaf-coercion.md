# Leaf coercion

`_coerce_leaf` converts to bool, int, float, str, None, `Literal`, `Enum`, registered leaf types (`Final[T]` reaches it as `T`, [introspection](introspection.md#wrappers-are-transparent)) and `Any`.
Policies:

- bool words: true/1/yes/on, false/0/no/off (case-insensitive); None words: none/null, and the empty string for a `None` target;
- `int(text, 0)`: `0x10`, `0o7`, `0b1`, `1_000` accepted (so `08` is rejected); `_int_from_text` is that one reading, an `int` token's and a `Flag`'s text alike;
- a real `bool` is never accepted as an int or float;
- a `float` token is read by `float()`, then as an `int` token (`0x10`, `_float_from_text`); a struct variant's field matches a token by the same two readings (`_int_matches_value`, `_float_matches_value`), so `0x10` matches an `int` field and `017` does not;
- a `float` reads a native `int` as its digits read, and a finite number too large for a float as the infinity of its sign, with a `FloatOverflowWarning`; an `int` never reads a native `float` ([design decisions](../design-decisions/a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits));
- Enum: member name first, an alias's included, then `str(value)`; a `Flag` reads a combination of its members ([below](#a-flag-reads-a-combination-of-its-members));
- a subclass of `str`, `int` or `float`: coerced as that builtin, then given to the class, which may refuse it; it ranks as the builtin, and a token is coerced eagerly to the plain builtin, which the merged dict holds as a file would ([design decisions](../design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor));
- Literal: the members a value spells, an int, str, bool, `Enum` member or `None` (`_types._literal_values`); a `bytes` member reads as nothing, and any other member PEP 586 forbids makes the annotation invalid, refused wherever a value reaches it ([design decisions](../design-decisions/a-literal-member-is-what-pep-586-allows.md#a-literal-member-is-what-pep-586-allows));
- `Path`: any text but the empty string, which is refused on every channel ([below](#an-empty-value-is-no-path));
- tokens only: any other native value from a file must already have the right type.

`Any` holds every value: a leaf passes through, a token as the plain `str` it spells, CSV keys included ([tokens never leak](token-model.md#token-model)).
`_coerce._held_by_any` is that leaf pass-through, and the only one: `construct()`'s `ANY` branch asks it of every leaf it reaches, and so does `_coerce_leaf`, which a dict's key coercion asks of an `Any` key annotation directly, without the shape dispatch that handles `ANY` everywhere else (BUG-212).
A container is no leaf: `_construct._construct_any` reads a dict holding an opener as a spec and walks any other dict or list as `dict[Any, Any]` or `list[Any]` ([callables](../callables.md#an-any-node-reads-every-opener)).
A container in which nothing changed is returned as the very object given, so a caller's dict passed to `from_dict()` stays that dict.

**Registry**: `_LEAF_COERCIONS` maps a type to a coerce function and `_LEAF_SERIALIZERS` maps it to the inverse; `register_leaf_type` writes both, and `Path`, `Decimal`, `UUID` and the date and time types are simply entries of each ([Decimal and UUID](../design-decisions/decimal-and-uuid-are-built-in-leaves.md#decimal-and-uuid-are-built-in-leaves), [the date and time types](../design-decisions/the-date-and-time-types-are-built-in-leaves.md#the-date-and-time-types-are-built-in-leaves)), so built-in and user leaf types are one mechanism.
`register_leaf_type` refuses, with a `TypeError`, a key construction never asks the registry for — no class, a class a shape or a built-in leaf claims first, or `object` — so no registration is accepted and then ignored (`_registration_refusal`, [design decisions](../design-decisions/a-registration-is-one-construction-reaches.md#a-registration-is-one-construction-reaches)).
A value is an instance of one registered type, its most specific: `_registered_leaf_of` answers with the first registered class of its MRO, so a `datetime` is a `datetime`, not the `date` it subclasses.
`_coerce_registered` passes a value through only when that type is the target, and `_serialize._object_form` writes it with that type's serializer ([design decisions](../design-decisions/the-date-and-time-types-are-built-in-leaves.md#an-instance-is-its-most-specific-registered-type)).
A registered type is treated as a leaf even if it looks like a struct, in **both** directions: construction skips the struct branch for it (`_construct_typed`) and so does serialization (`_serialize_by_type`).
The one way back in is an explicit class tag: `_is_taggable_leaf` marks a struct-shaped registered type, and `_construct_scalar` hands a dict carrying the tag to `_construct_struct_dispatch` and rejects one without it ([design decisions](../design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in)).
`_is_struct_variant` is the one function that answers "does this type get taken apart into fields?" — `_is_struct` minus the registry — and both dispatchers (through `_type_kind`, which names such a type `TAGGABLE_LEAF`, see [shape dispatch](introspection.md#shape-dispatch)) and both union-variant filters (`_construct_union`'s `dc_vars` and its complement in `_construct_union_leaf`, `_serialize._needs_tag`) go through it ([invariants](../invariants.md#delegate-to-the-canonical-function)).
Asking `_is_struct` directly is the mistake: a registered leaf may have an `__init__` — `UUID` has one with a default for every parameter — so a `Release | UUID` field otherwise looks like a union of two structs and is neither ambiguous on the way in nor in need of a tag on the way out ([design decisions](../design-decisions/registered-leaf-is-never-a-struct-variant.md#a-registered-leaf-is-never-a-struct-variant)).
`_construct_union_leaf` then splits what is left three ways, each bucket decided by a canonical function rather than by a type test spelled out in place: **fixed-arity sequences** (`_fixed_seq_types(...) is not None` — `tuple[X, Y]` *and* a namedtuple), tried first and filtered on the arity that same function reports; **variable-length collections and dicts** (`_is_varlen_collection` or `_is_dict`, which is where `tuple[X, ...]` belongs, not with the fixed ones); and the **scalar leaves**, whatever is left.
Asking `_is_tuple` for the first bucket is the mistake it used to make: a namedtuple is a tuple subclass, not a `tuple[...]` generic alias, so `str | Point` landed among the scalars and refused the list `str | tuple[int, int]` accepts — in every channel, since this is below the parsers ([design decisions](../design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence)).

Coerce functions may raise `ValueError`, `TypeError` or `OSError`; a built-in one raises `_LeafRefusal`, a `ValueError` whose hint, the form the type reads, ends the `TypeCoercionError`; `serialize` defaults to `str` (`Path`'s is `as_posix`, so a dump is portable) and must return something a config writer accepts and `coerce` reads back ([design decisions](../design-decisions/registered-leaf-serializer.md#registered-leaf-types-dump-through-a-registered-serializer)).

`_try_coerce` (eager, used by parsers) never raises: it coerces only unambiguous targets and returns the token unchanged otherwise, leaving the decision to `construct`.
`_coerce_leaf` raises.
Pick deliberately: overrides of locals use `_coerce_leaf` because a failure must be an error there ([locals](../locals.md#declare-in-files-modify-anywhere)).
Expression tokens are skipped by rule ([expressions](../expressions/deferral-rule.md#deferral-rule)).
The two share one predicate for "is this leaf type coerced eagerly?" — `_is_eagerly_coercible`, the eager subset of `_coerce_leaf`'s domain: the types whose value a file holds natively, so `str` and every type `_reads_as_object` names are excluded — and diverge only on raise-vs-return ([invariants](../invariants.md#delegate-to-the-canonical-function)).

`read_as_object` is the third reader: what an expression reads of a leaf, the value construction builds where one `_reads_as_object` or `_is_eagerly_coercible` type is certain — the object, or a file's `1` as the `1.0` a `float` holds — the value as written anywhere else and wherever the type refuses it.
`resolve()` types the numbers of its dict through the same coercion (`_typed_read.type_numbers`, [design decisions](../design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type)).
`read_as_object` never raises either, and never warns ([design decisions](../design-decisions/an-expression-reads-a-typed-leaf-as-its-object.md#an-expression-reads-a-typed-leaf-as-its-object)).

## An empty value is no path

A `Path` refuses the empty string on every channel, `--out ''`, `APP_OUT=` and a file's `out: ""` alike, as an `int`, a `Decimal`, a `UUID` and the date and time types do (`_coerce._coerce_path`, BUG-365, maintainer-chosen): `Cannot coerce str '' to Path at 'out': an empty value names no path; '.' is the current directory`.
At `Path | None` the refusal is the variant's and ends with the none remedy ([construction](construction.md#an-optional-field-fails-as-its-variant)); an empty item of a `list[Path]` is refused at its position.
`.` spells the working directory, and a path-like object is taken as `Path()` takes it.

Until then the registry held the bare constructor, and `Path('')` is `Path('.')`: a compose file or a script clearing the variable, which is how an empty variable reads ([design decisions](../design-decisions/a-lone-value-is-a-run-of-one-token.md#rejected)), silently sent an output path to the working directory.
pathlib is the outlier there: `open('')`, `os.stat('')` and `os.listdir('')` raise `FileNotFoundError`, and `os.path.exists('')` is `False`, so the empty string is no path to the OS.

- Precedents (run on 2026-12-06): argparse's `type=Path`, click 8's `click.Path(path_type=Path)`, typer, cyclopts and pydantic 2.14, an optional `Path` included, build `Path('.')`, each by handing the text to the constructor rather than by a documented choice.
  The libraries that decided something about an empty value decided it of the variable: click reads `OUT=` as unset, so the default applies, and pydantic-settings offers `env_ignore_empty`, off by default.
- Rejected: **keeping `Path('.')`**, every precedent's reading, documented as a limitation: the one leaf confarg converts that takes the empty string, and its mistake is the silent one.
- Rejected: **refusing on the text channels only**, a file's native `""` kept as `Path('.')`: the registry entry would have to tell a token from a native string, two readings for one type.
- Rejected: **an empty variable as unset**, click's reading: it changes what every empty variable is, `''` at a `str` included, and the environment would read an empty value differently from argv.
- Cost: an application that meant "here" by an empty value writes `.`.

## A Flag reads a combination of its members

An `enum.Flag` (`IntFlag` included) holds every combination of its members, `Perm.R | Perm.W` as much as `Perm.R`, and `_coerce._read_flag` reads one from any channel, a file's string, a token and a variable alike:

- an int, by the class itself (`Perm(3)`), so the class's boundary decides which bits it takes: a `Flag` (STRICT) refuses a bit no member has, an `IntFlag` (KEEP) keeps it; `0` is the empty combination; a negative int is its complement, as the class reads it, so `-1` is every member (pydantic reads it the same way); a `bool` and a `float` are no int here, as for an `int` field;
- a member's name, an alias's included, as for any `Enum`;
- member names joined by `|` with nothing around them (`R|W`, `RW|X` with an alias `RW`), the name the class itself gives a combination since 3.11;
- an int's text, read by `_int_from_text` as an `int` token is (`3`, `0b11`, `0o7`, `0x3`), so the int `dump()` writes reads back from a variable too.

A refusal lists the members, aliases included, and says how a combination is spelled: `Valid members: 'R' ('1'), 'W' ('2'), 'X' ('4'), combined as 'R|W' or by their sum`.
`dump()` writes the value, an int, as for every `Enum`, and it now reads back, so it warns of nothing ([serialization](serialization.md#a-leaf-is-asked-whether-it-reads-back)).
A `Literal` over `Flag` members needs nothing of its own: `_match_literal_member` reads the text through the class and compares, so `Literal[Perm.RW]` reads `R|W` and `3`, and `Literal[Perm.R, Perm.W]` refuses both.
The stealing rule ranks a `Flag` as an `Enum`, before `int` ([stealing rule](stealing-rule.md#stealing-rule)): in `Perm | int` the token `3` is a `Perm`, and in `IntFlag | int` an `IntFlag` whose boundary keeps every bit takes every int.

The front-ends gate no `Flag` value, since no list holds its spellings ([choice gates](../cli-adapters/parity.md#a-choice-gate-admits-every-member-construction-reads)).

Before (BUG-319), `_coerce_enum_value` looked up a name, then walked `for member in tp`, which yields single-bit members only: `3`, `R|W` and `Perm(0)` were refused on every channel, and `dump()` warned that what it wrote would not read back.

Rejected, by the maintainer:

- **the int alone**, as pydantic reads it: a command line or a variable would spell `R|W` as `3`, which the help cannot list;
- **names alone**: the int `dump()` writes would read back from a file's int but not from a variable's text;
- **spaces around `|`, and int parts among the names** (`R | 4`), as Rust's `bitflags` text format takes them: no other confarg name is read with spaces around it, and the mixed spelling is one no Python library reads;
- **decimal text only**, as an `IntEnum`'s value is matched: a bit mask is often written in hex, octal or binary, and an `int` token reads them.

Precedents, run: pydantic reads the int `3` and `0`, and refuses `'3'`, `'R|W'` and even `'R'`; cyclopts reads one name per flag and combines members through a boolean flag per member (`--perm.r --perm.w`), which the surface freeze leaves out; jsonargparse reads one name only; msgspec and cattrs dump `3` and read it back, as the ticket recorded.

## A type reference takes a subclass of its bound

A `type[X]` field takes a class, a class object or the dotted path of one, that subclasses its bound, read as a type checker reads it (`_types._type_ref_bounds`): `type[A | B]` is `type[A] | type[B]` and takes a subclass of either, `type[Box[int]]` takes a subclass of `Box`, a class carrying no runtime trace of its arguments, and bare `type`, `type[object]` and `type[Any]` take every class, as PEP 484 reads `type[Any]` as `type`.
A bound that names anything else, a `TypeVar` included, takes every class.
A refusal names every class of the bound: "is not a subclass of `mod.A | mod.B`".
A `type[X]` key of a dict is read the same way, as a key of the dict, and two paths to one class are one key ([design decisions](../design-decisions/a-dict-keyed-by-classes-is-set-whole.md#a-dict-keyed-by-classes-is-set-whole-on-argv-and-in-the-environment)).

One predicate answers it, `_types._type_ref_admits`, which `_coerce_type_ref` reads a value by and `typedload._holding._variant_holds` asks of a class a `type[X]` field holds, so the dump writes a class the bound does not admit as a foreign value, with its warning ([serialization](serialization.md#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it)), rather than a path its read-back refuses (BUG-294).
Before, the dump answered `isinstance(value, type)`, held by any class; and the read side took the bound's first argument only when it was a class, so `type[A | B]` and `type[Box[int]]` took every class, and `type[Any]` none, `typing.Any` being a class since 3.11 that no other class subclasses.

Precedent, run: pydantic and typeguard both read `type[A | B]` as either bound and `type[Any]` as any class; typeguard checks `type[Box[int]]` against `Box`, where pydantic refuses to build a schema for it.
