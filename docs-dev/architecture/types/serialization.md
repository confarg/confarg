# Serialization

`_serialize` is the inverse of construction for `dump()`; `_serialize_untyped` is its counterpart for the raw dict `dump_file()` accepts, walking containers and routing every leaf through the same `_serialize_leaf`, and writing what only a raw dict holds: a force-cast, already in its file spelling on every channel ([cast pinning in files](stealing-rule.md#cast-pinning-in-files)), a pending list op, written by its reserved key, and a delete, written as a file's node delete, `{__unset__: true}` for a key delete and `__unset__: true` beside the keys of a node whose base is deleted ([a file spells an op in its value](../design-decisions/a-file-spells-an-op-in-its-value.md#the-node-delete)).

`dump()` records the state the built object holds and promises no read-back ([the object dump is forensic](../design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic)).
It runs no reader: no `construct`, no registered reader and no constructor of the user's runs during a dump, so each value's form is fixed by the rules below, never by what a reload would read.
What nothing can write is a placeholder ([below](#what-nothing-can-write-is-a-placeholder)).

- A struct is written with its class key where its declared type alone does not name its class: an instance of a subclass, written as its own class (`_written_struct`, through `_tagged_struct`), and any instance of a struct that demands its tag, its own class's included, which construction builds only through the tag ([construction](construction.md#a-variant-that-demands-its-tag-takes-no-untagged-value)).
  The struct's own tag and a union's both name the instance's class ([class names the type it builds](../design-decisions/class-names-the-type-it-builds.md#class-names-the-type-it-builds)), and one function writes it, `_with_tag`, which moves a member spelled like an object opener under a placeholder key as an `Any` node's spec does.
  A union tags its struct variant beside any other variant than `None` ([below](#a-union-writes-its-struct-variant-with-its-class-key)).
- Which union variant an instance belongs to is `_variant_holds`, asked once per variant in declaration order, `Any` last: it holds every instance, so it is asked after every other variant, as construction offers it a value only after every other variant refused it ([construction](construction.md#an-any-variant-is-tried-last)).
  It dispatches on the same `_type_kind` as `_serialize_by_type` ([shape dispatch](introspection.md#shape-dispatch)), so the variant it picks is the one that then serializes the value, and each shape answers with the concrete class construction builds for it (`list` for `Sequence[X]`, `dict` for `Mapping[K, V]`) before a second pass widens it to what a type checker accepts ([below](#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it)), and among the variants those two passes name, the first holding the value whole is taken ([below](#a-collection-variant-is-picked-by-what-it-holds)).
  A bare `isinstance` cannot ask the question: a parameterized generic and a `Literal` both refuse to be its second argument, so every union holding one (`list[str] | str`, `Literal["fast", "slow"] | str`) would raise a `TypeError` out of `dump()`.
  A `Literal` answers by membership on the member's own type, so `True` is not a value of `Literal[1]`; its members are plain values, and `_serialize_leaf` already writes them as such, reading the value rather than the declared type.
- Enums dump as values, registered leaf types through their registered serializer (`Path` being the first of them, written as `as_posix()`, so a relative path dumped on Windows reads back on any OS; an absolute one still names its drive, `C:/Users/x`, which no POSIX system resolves), types as their dotted paths, sets sorted by `(type name, str)` so output is deterministic.
  A class is written by its dotted path (`_class_path`, unchecked), as a `type[X]` value, a dict key and a class key alike, whether or not that path imports back as it: `builtins.int`, and a class defined in a function as `pkg.make.<locals>.Local` ([dotted imports](dotted-imports.md#a-dotted-path-is-written-only-when-it-imports-back) says where a configuration's path must import back).
  These rules read the value, not the declared type, which is why the untyped path can share them; only widening an `int` to a `float` needs a type, so it never happens on a raw dict ([pipeline](../pipeline/api-seams.md#round-trips)).
  An instance of a builtin's subclass is written as the builtin, whatever the field's type, since PyYAML's writer refuses a subclass, and it reads back as the subclass where the field is one ([design decisions](../design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor)).
  The `_StrToken` unwrap comes before the registry lookup, so a token cannot be captured by a serializer registered for `str`.
  A registered leaf is written by the serializer of its most specific registered type (`_coerce._registered_leaf_of`), so a `datetime` by `datetime.isoformat`, not `date`'s ([design decisions](../design-decisions/the-date-and-time-types-are-built-in-leaves.md#an-instance-is-its-most-specific-registered-type)).
- A registered leaf whose type `native_types` names is written as the object it is, for a writer that holds it: `dump_file()` passes its format's set, a `date` and a `datetime` for YAML and TOML, none for JSON.
  `_DumpOptions` carries the set down every serializer, and `_serialize_untyped` takes the set too ([design decisions](../design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-writer-may-hold-a-date-natively)).
- A dataclass is written as the fields it stores, an `init=False` one included, read from the class attribute it reads when the instance never assigned it, and an `InitVar` never; a plain class as its constructor's parameters, each read from the same-named attribute, slot or property the instance holds, never from a plain class attribute ([the object dump is forensic](../design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic)).
  A member the instance does not hold is a placeholder ([below](#what-nothing-can-write-is-a-placeholder)).
- `_serialize` writes the state of the built object: resolved values, and never the `call:` that produced one ([design decision](../design-decisions/the-object-dump-writes-state.md#the-object-dump-writes-state)).
  Callables dump as what they are ([callables](../callables.md#round-trip)).
  A callable instance and a bound method's owner are serialized as structs, their fields typed ([callables](../callables.md#an-object-dumps-the-state-it-holds)), and a partial's arguments as the parameters they fill are typed, an unannotated one as an `Any` node ([callables](../callables.md#an-argument-dumps-as-its-parameter-is-typed)).
  `_callable._serialize_callable` decides the spec's shape and hands each value back to the serializer (`_serialize._spec_writer`), at the position the spec writes it, `bind` and `args` included.

## Text spelling an expression is written escaped

`dump()` returns a configuration, which `build()` and `load()` resolve, so a string value the object holds that spells `${...}` would read back as an expression: `C(f='${x}')` would reload as whatever `x` holds, or be refused naming a missing `x`.
`dump()` therefore writes its result through `_dictexpr._expressions.escape_data`, which spells every string value with `escape_expressions`, `'${x}'` as `'$${x}'` and `'$${x}'` as `'$$${x}'`, and resolution gives each back byte for byte (maintainer-chosen).
Every string value is escaped, whatever wrote it (a `str` field, a list item, an `Any` node's text, a partial's keyword, a registered leaf's text form such as `Path('${x}/data')`), since resolution reads them all; a class tag, a `bind:` path and a cast name are dotted names, which the escape leaves as they are.
A key is written as it stands: resolution reads no key, so `{'${x}': 1}` already reads back, and an escaped key would read back as `'$${x}'`.
The escape records the text the object holds; it is no read-back check.

The escape runs once, over the finished dump.
`left_form`, which leaves a whole expression's value in the resolved dict, writes no escape into it ([below](#the-resolved-dict-reads-back-what-it-leaves)).

The dump is read back by `build()` and `load()`, as the text the default layer lays is ([a default string stays text](../design-decisions/a-field-default-is-the-base-layer.md#a-default-string-stays-text)), and by `from_dict()`, which evaluates nothing but reads an escape as its text: `from_dict(C, dump(C(f='${x}')))` builds `f='${x}'` ([a configuration dict is spelled for resolution](../design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution)).
`construct()`, below the expressions, reads the escape as written.
A raw dict is written as it stands, `dump_file(merge(...))` keeping its expressions and `dump_file(resolve(...))` the escapes `resolve()` wrote ([the object dump writes state](../design-decisions/the-object-dump-writes-state.md#the-object-dump-writes-state)).

Rejected: escaping in `dump_file()` alone, which leaves `build(C, dump(obj))` evaluating the text; and writing the text as it stands with a warning, which leaves every reload evaluating it.
Precedents: OmegaConf's `to_yaml` writes `\${x}`, which reloads as the text; its `to_yaml(resolve=True)` and `OmegaConf.structured(OmegaConf.to_object(cfg))` write `${x}` and read it back as the value of `x` (run).

## What nothing can write is a placeholder

A value no configuration can hold is written as a placeholder at the narrowest path, with one `ConfargWarning` naming the path and the reason, and the rest of the object is written (`_serialize._unwritten`, `_unwritten.unwritten_text`):

| Held | Written | Why |
|---|---|---|
| `complex`, `bytes`, a lock, `object()` | `'<unwritten: complex>'` | a leaf construction does not build, no struct and none of the leaves `_coerce._is_coercible_leaf` names; the warning names `register_leaf_type` |
| a callable instance taking arguments that is no struct, `operator.itemgetter(1)` | `'<unwritten: operator.itemgetter>'` | its arguments sit under no attribute a spec could name |
| a member the instance does not hold: an `init=False` field never set, a descriptor with no `__get__`, a parameter only a class attribute spells | `'<unwritten: not held>'` beside the class key and the members it holds | the class and the rest of its state are still recorded |
| a value inside itself, or past 64 levels | `'<unwritten: pkg.Node>'` | the walk stops there ([a configuration nests at most 64 levels](../design-decisions/a-configuration-nests-at-most-64-levels.md#a-configuration-nests-at-most-64-levels)) |

The placeholder names the value's class by module and qualified name, `builtins.` dropped; a key's placeholder carries the key's `repr` ([below](#a-key-written-as-another-is-a-placeholder-key)), and a partial's positional arguments no parameter names sit under `'<unwritten key: positional>'` ([callables](../callables.md#an-argument-no-parameter-names-is-written-under-a-placeholder-key)).
It is decided by the value, not by the writer: a `complex` is a placeholder for every format, and an object `native_types` names is written as itself.
A typed field refuses the placeholder at a reload; a `str` or an `Any` field reads it back as text, which the notice a file carries covers ([the file says what it is](../design-decisions/the-object-dump-writes-state.md#the-file-says-what-it-is)).

`dump_file()` of an object writes a placeholder too where its format holds no value the dump returned (`_files._writable`, `_files._writable_key`): a `None` in TOML as `'<unwritten: None>'`, a key with no text, and the second of two keys the format spells alike.
`dump_file()` of a dict refuses each of them, naming the path, before anything is written ([a written file holds what its reader reads back](../design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back)).

Construction refuses an unsupported leaf type as `Unsupported leaf type`, taking only an instance of its class from a caller's data or a call's value, the one reading it has, so `{call: threading.Lock}` builds a lock as a default factory does ([construction](construction.md#a-built-instance-is-taken-as-it-is)).
A dict's key type is read by `_coerce._reads_as_a_key`, every variant of it a type reference or a leaf `_is_coercible_leaf` names (`_is_read_from_text`); `dump()` writes the keys of a `dict[tuple[int, int], V]` as the tuples they are, which no file holds as a key.
A `Literal` holding a member PEP 586 forbids is refused by construction ([design decisions](../design-decisions/a-literal-member-is-what-pep-586-allows.md#a-literal-member-is-what-pep-586-allows)).

## An `Any` node dumps the spec of what it holds

An `Any` node reads every opener ([callables](../callables.md#an-any-node-reads-every-opener)), so `_serialize._serialize_any` writes what one holds by its runtime type, as the spec of what it holds: a dict and a list walked, each item an `Any` node in turn, a tuple or a set as the list a file holds; any other value by `_held_object_form`, the one place that picks the form of a value that is no container:

- a registered leaf of its own registered class as its form, a `UUID` as its text and a registered `Point` as `'3'`, though an `Any` node reads that form back as text;
- a struct, an unregistered subclass of a registered leaf among them, as `{class: <its path>, <fields>}`, its fields serialized as their types say;
- a callable as a Callable field writes it ([callables](../callables.md#round-trip)), with a bare path opened into `{bind: <path>}`, since an `Any` node reads a bare string as text; a class too, `{bind: builtins.int}`;
- a scalar and an `Enum` member as their forms, a `Path` as its text and an `Enum` as its value;
- anything else as a placeholder ([above](#what-nothing-can-write-is-a-placeholder)).

A struct holding a member spelled like an object opener, `class` or `classfn`, keeps its own opener: a spec would read the member as a second one, so it is written under `"<unwritten key: 'classfn'>"`, with a warning (`_unwritten.spec_beside_fields`).
A dict holding an opener key is written as the dict it is.

## A value its type does not hold dumps as an `Any` node holds it

A value its declared type does not hold (a `Bar` in a field typed `Empty`, a `3` in a struct field, `'abc'` in an `int` field, a `None` in a field that lists no `None`, a three-item tuple in a `tuple[int, int]`, the class `int` in a `type[Base]`) is written as an `Any` node writes it, by its runtime type ([above](#an-any-node-dumps-the-spec-of-what-it-holds)), with no warning.
The dump records what the object holds rather than refusing it ([the object dump is forensic](../design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic)).

Whether the type holds the value is `_typedload._holding._holds`, the predicate construction asks of a built instance too ([construction](construction.md#a-built-instance-is-taken-as-it-is)), asked before anything else of the value, and answered by the predicate that already picks a union's variant (`_variant_holds`), widened to what a type checker accepts for the annotation: an abstract collection holds any instance of its abstract class (a tuple in a `Sequence[int]`, a `frozenset` in an `AbstractSet[int]`, a `MappingProxyType` in a `Mapping[str, int]`), a str or bytes apart for a sequence, and a `float` holds an int, PEP 484's numeric tower.
A `type[X]` holds a class its bound admits, by the predicate construction reads it with ([leaf coercion](leaf-coercion.md#a-type-reference-takes-a-subclass-of-its-bound)).
A union holds what one of its variants holds, an exact holder preferred over a widened one, so `float | int` writes `1` as the int it is.

A plain class's `*args` member is typed as the tuple Python hands the constructor, `tuple[T, ...]`, when the dump reads what the instance holds, where it is a `list[T]` as a member every channel sets (`_types._struct_state_fields`): `self.items = items` keeps that tuple.

Read by its declared type alone, a field-less struct would write `{}` for any value, and a `tuple[int, int]` holding three items two.

## A leaf is written as its form, a struct of another class as its spec

A value at a leaf type is written as its form (`_serialize._serialize_typed_leaf`), whatever its field reads that form back as: a `True` in an `int` field as `true`, a `datetime` in a `date` field as its own text, `10**400` in a `float` field as the int, since no float holds it, and a registered leaf as the form its serializer gives, even one that drops what the value holds.

A struct of another class than the declared leaf type is written as its class key beside its fields: an unregistered subclass of a registered leaf, `SubPoint(3, 4)` in a `Point` field as `{class: pkg.SubPoint, x: 3, y: 4}`, and a registered subclass in its parent's field.
The parent's form would drop its class and its own fields, and a subclass with no state of its own is tagged too, the class being what the form would lose.
A class defined in a function is named by its qualified path, which does not import back.
A subclass that is no struct, of `date` or `Path`, is written as its form; a class held as a value is never written as a struct, though its metaclass may introspect as one.

Precedents: pydantic drops a subclass's fields (`serialize_as_any` writes them, with no class); msgspec writes the fields, reading back as the parent; cattrs writes a hooked subclass by the parent's hook.
None writes a class tag for a leaf.

## A union writes its struct variant with its class key

`_serialize_union` writes the variant that holds the value ([above](#serialization)):

- a struct variant beside any other variant than `None` with its class key, `Rate | int` holding `Rate(5)` as `{class: pkg.Rate, percent: 0.05}`, whatever its fields would tell apart;
- a struct variant alone beside `None`, `Rate | None`, as a field of its type writes it, untagged unless it is a subclass or demands its tag;
- a leaf variant bare, never with a cast: `int | str` holding `'1'` as `'1'`, `datetime | date` holding a date as its text, `Path | None` as the path's text.

A leaf's type is visible from its value and its field; a struct's class is what a reader of the dump needs to tell variants apart.

## A collection variant is picked by what it holds

A collection's class does not tell `list[int]` from `list[str]`, so among the variants holding a value by its class, `first_holding_variant` takes the first holding it whole (`_holding._holds_whole`), and otherwise the first by its class.
So `list[int] | list[str]` writes `['a']` by its `list[str]`.
The answer covers every container kind at every depth: items, a dict's keys and values, a tuple's positions, a generic struct's members (maintainer-chosen).
Every variant holding the value by its class competes, a widened one and `Any` included, in the order they are asked, so `tuple[int, ...] | Sequence[str]` writes `('a',)` by the `Sequence` and `list[int] | Any` writes `['a']` by the `Any`.
An int counts as held by a `float` item, as a type checker reads it, so `list[float] | list[int]` writes `[1]` as `[1.0]`: preferring the exact item would need a second predicate (maintainer-chosen).

`_holds` stays by the class, and construction of a built instance asks it by the class too ([a built instance is taken as it is](construction.md#a-built-instance-is-taken-as-it-is)).
The walk runs only where two variants hold the value, so `type Json = int | str | list[Json] | dict[str, Json]` costs nothing.
It treats a value it is already inside, or one past `MAX_DEPTH`, as held, so the dump's own placeholder is what such a value meets, and it does not walk a one-shot iterator, whose items the dump still has to write.

Precedents: pydantic's union serializer tries each variant strictly over the whole value before warning, and writes `['a']` silently; msgspec refuses such a union at definition (`Type unions may not contain more than one array-like`).

## A key is written as its form

A key is written as `_serialize_leaf` writes it, whatever its key type reads that back as: the text `'1'` of a `dict[int | str, V]`, which reads back as the int; `1` of a bare `dict`, which every file writes as its text; a `Color.RED` as `'red'`; a `type[X]` key by its class's path, as a `type[X]` value is.
A file writer spells each key as its format holds it ([a key is written as the text it is met by](../design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-key-is-written-as-the-text-it-is-met-by)).

## A key written as another is a placeholder key

Two keys of one dict that `dump()` writes alike, `Path('a')` and `'a'` of a `dict[Path, V]`, or `Color.RED` and `'red'`, keep both values: the first key is written, and the second under `"<unwritten key: 'red'>"`, its `repr`, with a warning naming both (`_serialize._written_dict`).
A dict's own two keys that stay apart in Python, `1` and `'1'`, are kept by `dump()`; a file spells them alike, so `dump_file()` of an object writes the second under its placeholder key, and `dump_file()` of a dict refuses them ([above](#what-nothing-can-write-is-a-placeholder)).

## The resolved dict reads back what it leaves

`left_form` writes what a whole expression leaves in the resolved dict, which `build()` reads back right away, so it keeps a read-back the object dump does not ([values and references](../expressions/values-and-references.md#a-whole-expression-leaves-a-subclass-as-its-tag)).
An unregistered subclass of a registered leaf is left as its class tag when the position reads that tag back as the value (`_reading_tag`), and otherwise as its parent's form with a `ConfargWarning` saying what comes back (`_what_reading_answers`); a reader that raises answers no, run under `_read_quietly`.
It walks the value with a strict `_DumpOptions`, so where `dump()` writes a placeholder it raises a `ConfargError`: a resolved configuration holds no value its reader would refuse.
`dump()` never reaches it.
