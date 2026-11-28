# Type introspection

All type knowledge is derived at runtime from ordinary annotations (`_types.py`), because confarg requires no base class, decorator or field marker ([design decisions](../design-decisions/no-custom-types-required.md#no-custom-types-required)).

- `TypeAliasType`, `Annotated`, `Final`, `NewType` and a TypedDict key's `Required`, `NotRequired` and `ReadOnly` are unwrapped everywhere (`_resolve_type`; see [wrappers are transparent](#wrappers-are-transparent)), and a union variant that unwraps to a union is spread into its variants (`_union_args`; see [a union is read flat](#a-union-is-read-flat)).
- Abstract collection types map to concrete ones: `Sequence`/`Iterable`/`Collection` → list, `AbstractSet`/`MutableSet` → set, `Mapping`/`MutableMapping` → dict, bare or parameterized ([design decisions](../design-decisions/a-builtins-subclass-is-that-builtin.md#a-builtins-subclass-is-that-builtin)).
- A subclass of `dict`, `list`, `set`, `frozenset`, `tuple`, `str`, `int` or `float` reads as that builtin and is built as the subclass, unless it is a dataclass, a namedtuple, an `Enum` or registered (`_builtin_read_as`); its item types are the ones a type checker gives it (`_builtin_args`, [design decisions](../design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-typed-as-a-type-checker-types-it)).
- A bare collection annotation (`dict`, `list`, `set`, `frozenset`, `tuple`) reads as its `Any`-parameterized form, PEP 484's reading of it: `dict` is `dict[Any, Any]` — `_dict_kv`'s default for the unparameterized form — and `tuple` is `tuple[Any, ...]`, variadic (`_is_varlen_collection`, `_tuple_types`).
  `get_origin` of a bare class is `None`, so each shape predicate names the class itself before asking the origin (BUG-187, BUG-211). pydantic and msgspec read a bare collection the same way.
- A **struct** is a dataclass, a TypedDict or a *plain class*, a class whose constructor signature reads; one taking nothing is a struct with no fields, unless its instances hold C storage ([design decisions](../design-decisions/a-structs-members-are-its-constructors-parameters.md#a-class-taking-nothing-that-holds-c-storage-is-no-struct)).
  Its members are its constructor's parameters, a dataclass's too ([design decisions](../design-decisions/a-structs-members-are-its-constructors-parameters.md#a-structs-members-are-its-constructors-parameters)), and a TypedDict's are its keys, the keyword constructor a type checker reads off it, built as a plain dict ([design decisions](../design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-typeddict-is-a-struct-of-its-keys)).
  Builtins, a builtin's subclass, a bare abstract collection, `Enum`, `PurePath` and tuple subclasses are never plain classes.
  `*args` becomes `list[T]`, `**kwargs` becomes `dict[str, T]`, both with empty defaults (never required); `**kwargs: Unpack[TD]` is a `TD` ([design decisions](../design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it)).
- A parameterized generic class (`Box[int]`) is a struct, a namedtuple or a builtin's subclass as its class is, its members read with its type parameters bound ([a generic class reads its parameters bound](#a-generic-class-reads-its-parameters-bound)).
- Since Python 3.11 `typing.Any` is a subclassable class and would pass the plain-class test; `_is_plain_class` guards it explicitly, and `_type_kind` names it `ANY` before any shape test runs.
- `_unwrap_optional` returns Python `None` (not `NoneType`) to mean "multi-variant union"; callers must handle that sentinel.

## Wrappers are transparent

`_resolve_type` unwraps `TypeAliasType`, `Annotated`, `Final` and `NewType` in a loop, so they nest in any order (`Annotated[Final[X], …]`, an alias of `Final[X]`, a `NewType` over an alias), and a bare `Final` reads as `Any`.
What each wrapper adds — an alias name, metadata, "not reassigned", a distinct name for the type checker — is nothing a channel, the merge, construction or serialization acts on, so every walk asks the type underneath.
A TypedDict key's `Required`, `NotRequired` and `ReadOnly` are unwrapped the same way, told by name so `typing_extensions`' read alike (`_key_qualifier`): whether a key may be left out is read once, off the class, by `_typeddict_optional_keys` ([design decisions](../design-decisions/a-typeddict-is-a-struct-of-its-keys.md#an-absent-key-stays-absent)).
`None` in an annotation is `NoneType`, as PEP 484 reads it: `get_type_hints` converts a field's `None`, but `type N = None` keeps the value `None`, which `_resolve_type` converts, so `N | int` reads the none word as `None | int` does.
A `NewType`'s values are its supertype's at runtime, so it is its supertype to every walk, and no registration keys on it ([a NewType is its supertype](../design-decisions/a-registration-is-one-construction-reaches.md#a-newtype-is-its-supertype)).

An alias is told by its class's name (`_types._is_type_alias`), not by `isinstance`: `typing_extensions.TypeAliasType` is a class of its own before 3.15, distinct from `typing.TypeAliasType`, and an alias a library builds through it is a wrapper all the same.

A class is none of the wrappers, so `_resolve_type` returns a class unchanged before it tests for any of them.
Every struct question passes through `_resolve_type`, so this early return saves time on every subclass scan (REF-92).
A parameterized generic is not a class and still goes through the loop.

`Final` used to be unwrapped only at the sites that remembered to: flag registration, the argparse completion and `_coerce_leaf`.
`_type_kind` did not, so a `Final[Struct]` field registered `--inner.x` that the CLI walk then refused on every front-end, `build()` refused its dict as an unsupported leaf, `dump()` passed the object through, and a `Final[int]` token stayed text in the merged dict where an `int` one is coerced.
A wrapper is unwrapped in the one function every walk already calls, never at a site.

`--help` is the one reader of what a wrapper adds: a field's `FieldMeta` is read through the same wrappers (`cli/_spec._get_field_meta`), the outermost winning, so `Final[Annotated[int, FieldMeta(...)]]` and an alias of `Annotated[int, FieldMeta(...)]` keep their help and metavar (BUG-271).

Precedents: the standard library's `dataclasses` makes a `Final`-annotated class attribute an ordinary instance field, and msgspec and cattrs both decode and encode `Final[T]` as `T`.
pydantic instead reads a `Final` attribute with a default as a class variable, which suits a model with validation-time defaults but not a library whose targets are plain dataclasses.

## A union is read flat

Typing spreads a union written inline into its own variants (`int | float | bool`), but it cannot see behind a lazy `TypeAliasType`: with `type IntOrFloat = int | float`, `IntOrFloat | bool` has the two variants `IntOrFloat` and `bool`.
`_types._union_args` reads a union's variants for every walk, and it spreads a variant that resolves to a union — an alias, an `Annotated` around a union — into that union's variants, in its place, so `IntOrFloat | bool` is `int | float | bool` to construction, the CLI walk, registration, completion, `--help`, the typed merge and serialization alike.
Before (BUG-278), the alias was a variant no leaf rung read, so every value was refused; behind `| None` it made the union a one-variant `Optional` whose struct variants registered no flag and dumped with a tag the inline union leaves out.

A variant that resolves to the type an earlier variant does is left out, the first kept as written: `MyInt | int` is `int`, as `int | int` is to typing, and `type MaybeInt = int | None` makes `MaybeInt | int` the `Optional[int]` that `int | None | int` is.
A variant reading as `None` is kept as `NoneType` whatever wraps it, `Annotated[None, …]` or an alias, since every walk asks for `NoneType` by identity: kept as written, `Annotated[None, "m"] | None` would have read as a union allowing no `None`.
Equality is the resolved types', since a wrapper is nothing a walk acts on; typing compares the variants as written, so it keeps both of `MyInt | int`, which would register a cast flag `--x.int` beside `--x` and refuse a token "to int | int".
`_union_args_no_none` and `_union_branches` read through it; no walk reads a union's `get_args` itself.

An alias whose union holds the alias, `type A = B | int` with `type B = A | str`, has no variants to read, and is refused, as mypy ("Invalid recursive alias: a union item of itself") and pyright refuse it; it recursed without end before.
The refusal is a `TypeError`, as `register_leaf_type`'s is for a key no value reaches ([a registration is one construction reaches](../design-decisions/a-registration-is-one-construction-reaches.md#a-registration-is-one-construction-reaches)): an annotation no type checker accepts is a programming mistake, which an `except ConfargError` meant for configuration input must not catch.
It lives in the reader, `_union_args`, so no walk can read a union without it and none has to remember a check of its own: registration, construction, the dump and completion all refuse alike.
An alias recurring below a collection, `type Json = int | list[Json]`, is a type, and is read: the variants spread stop at `list[Json]`, and a walk descending into item types stops at an alias it is already inside (`_forbidden_literal_member`).
The refusal names the alias the walk met again, which may be the cycle's other alias, since a field's own alias is resolved before its variants are read.

Rejected: rebuilding the flat union in `_resolve_type`, so that every `get_args` saw it.
`_resolve_type` unwraps and never builds; building a union per call costs on the path that returns a class at once, could not be cached under an `Annotated` holding unhashable metadata, and would change the identity of the field types the merge and the caches compare.

Precedents: mypy spreads an alias's union when it expands it, and names `IntOrFloat | bool` as `int | float | bool`; pydantic validates the alias as a nested union, its error path reading `x.union[int,float].int`; cattrs refuses the annotation (`Unsupported type: IntOrFloat | bool`).

## A union's order is the one typing hands back

Declaration order decides only where nothing else does: two variants of one rank that both take a value, such as two `Enum`s sharing a value ([stealing rule](stealing-rule.md#stealing-rule)), the struct fallback and the list variants ([construction](construction.md)), the first binding a tag names ([a tag binds the class it names](#a-tag-binds-the-class-it-names-through-its-bases)), and `_variant_holds` in a dump ([serialization](serialization.md)).
The order these read is the one `get_args` returns through `_union_args`, and that is not always the order written.
typing caches a subscript by its arguments, and a union equals any reordering of itself (`Union[Color, Paint] == Union[Paint, Color]`), so a union that is an argument of a cached subscript (`Optional[...]`, a nested `Union[...]`, `Annotated[...]`, `typing.List[...]`, a generic class's `Box[...]`, whether the union inside is spelled `Union[A, B]` or `A | B`) comes back in the order of the first equal spelling the process created:

```python
class Color(Enum):
    RED = "red"


class Paint(Enum):
    RED = "red"


@dataclass
class Other:  # anywhere in the process, imported first
    x: Optional[Union[Color, Paint]] = None


@dataclass
class Mine:
    x: Optional[Union[Paint, Color]] = None


confarg.build(Mine, {"x": "red"})  # Mine(x=<Color.RED: 'red'>); Mine(x=<Paint.RED: 'red'>) without Other
```

`--x red` reads the same, so the channels agree within a process; two processes that import different annotations can read one configuration apart, and a dump that leaves out the cast of the variant one process ranked first can read back as the other in the next (*inferred*: not run across two processes).
A union written at the top of an annotation keeps its order, PEP 604's `Paint | Color | None` included, as does one inside a builtin generic (`list[Paint | Color]`), which typing does not cache.
Observed on 3.12 to 3.15.

The order is accepted as typing gives it (BUG-355): a union is a set to the type system, which compares it regardless of order, so confarg cannot recover what was written once typing has cached an equal spelling, and reaching the difference takes a tie the rank cannot break and one union spelled both ways in one process.
Rejected: refusing a tie the rank cannot break instead of reading its order, which reaches every union that relies on declaration order today (and for the struct variants the maintainer kept the status quo, [a union offers a mapping to every variant](../design-decisions/a-union-offers-a-mapping-to-every-variant.md#a-union-offers-a-mapping-to-every-variant)).
Precedents: pydantic and jsonargparse read the same `get_args` order and meet the same cache.
On the example's `Optional[Union[Paint, Color]]`, pydantic 2.14 (smart and `left_to_right` modes) reads `'red'` and jsonargparse 4.53 reads `--x RED` as `Paint.RED`, and both as `Color.RED` once `Optional[Union[Color, Paint]]` was written first.

## Shape dispatch

Every walk over a type tree branches on the same question — what shape is this node?
— and five of them branch on all of it: construction (`_construct_typed`), serialization (`_serialize_by_type`), the union-variant test (`_variant_holds`), the CLI type walk (`_advance_field_type`, with `_is_collection_patch_path` asking the same walk a narrower question) and flag registration (`cli._build._specs_for_field`, an `Optional` unwrapped first, REF-83).
Registration had asked the predicates in an order of its own (a Callable before a namedtuple, a registered leaf before a struct), harmless only while they stayed disjoint; a `Final[Struct]` it unwrapped where the table did not once registered sub-flags the walk refused.
`typedload._coerce._type_kind` is the one answer: it asks the shape predicates in one ordered table, `_KIND_ORDER`, and returns a `_TypeKind`; each walk is a `match` on it (REF-47).

- **The predicates stay canonical; the table owns their order.**
  `_types.py` still answers each shape question, and `_is_struct_variant` / `_is_taggable_leaf` still answer the struct one.
  What used to be repeated was the order they were asked in, kept in step across four sites by a comment, and a fifth, registration, kept an order of its own until REF-83.
  Most of the predicates are disjoint, so the order matters only where they are not — `Any` would pass the plain-class test, and a registered leaf with `__init__` parameters is a struct to `_is_struct` — but nothing outside the table may rely on that remaining so.
- **The function lives beside the leaf registry, not in `_types.py`.**
  Splitting a struct into `STRUCT` and `TAGGABLE_LEAF` needs the registry `register_leaf_type` writes, which lives in `typedload/_coerce.py`, and `_coerce` already imports `_types`, so `_types` cannot ask it back.
  The CLI walk imports it from there as it already imports `_try_coerce`.
- **`TAGGABLE_LEAF` is its own kind** because the walks disagree about it on purpose: construction and serialization treat it as a leaf, while the CLI walk enters its members, because an explicit class tag may still build it from its fields; registration lists it as a leaf, its members registered once argv's tag opens it ([design decisions](../design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in)).
  A single `STRUCT` kind would have forced one of them to re-ask the registry at its own site.
- **`CALLABLE` is a kind too**, so `construct()` and `_serialize()` no longer test for a callable before handing over to the dispatch: every shape is decided in one place.
  A Protocol is a struct with no members of its own that demands its tag, unless `__call__` is its only member: `_is_plain_class` answers `False` for such a callback Protocol and `_is_callable` `True`, so the table's order, `STRUCT` before `CALLABLE`, is not what decides it ([a callback Protocol reads as a Callable](../design-decisions/a-callback-protocol-reads-as-a-callable.md#a-callback-protocol-reads-as-a-callable)).
- **Each `match` lists every kind.**
  A walk that adds no branch for a new kind fails `ty` wherever the function's return type is not `Any` (an implicit `None` return), so a new shape is added in `_KIND_ORDER` and then in each walk, never in a walk alone.
  `_construct_typed` and `_serialize_by_type` return `Any`, so for them the list is kept by review and by `TestTypeKind`.

Precedents point the same way. msgspec classifies a type once — `msgspec.inspect.type_info` and the `TypeNode` its encoder and decoder share — rather than letting each direction re-derive it. typedload, the other way round, keeps a separate ordered `handlers` list in its `Loader` and its `Dumper`, which is the duplication this table removes; cattrs registers predicate hooks per direction, in an order each converter holds on its own.

## Introspection is cached per class

Every channel and front-end asks the same few questions of a struct, and asks them again for each field, each union variant and each subclass: one union disambiguation used to call `_struct_fields` at least twice per variant before construction called it again.
Each call re-ran `get_type_hints`, and a plain class's `__init__` signature was walked by five functions, each collecting a different attribute of the same parameters (REF-48).
Two changes answer that:

- **One signature walk.**
  `_init_params(tp)` reads the constructor's signature once (`_constructor_parameters`: `__init__`, else `__new__`, [which signature is read](../design-decisions/a-structs-members-are-its-constructors-parameters.md#which-signature-is-read)) into an `_InitParams` record: the parameter names, the declared defaults, the call shape (`_CallShape`: the names a positional argument fills, the `*args` / `**kwargs` names, `_VarParams`, read as `var`, and the names a keyword fills) and the function whose annotations type them.
  `_is_plain_class`, `_init_fields`, `_init_defaults`, `_var_params`, `_struct_required`, `_struct_declared_defaults` and construction's call of a struct are views of it, for a dataclass as for a plain class.
  The record holds nothing the annotations decide, so it stays valid whatever the annotations resolve to.
  `typing`'s synthetic `__init__`, which a Protocol and a nominal implementer with no `__init__` of its own inherit, is read as `object.__init__`'s (`_conformance.is_synthetic_constructor`, which knows `typing_extensions`' own on 3.12): it replaces itself with `object.__init__` on the class's first call, so reading it as itself would cache `*args, **kwargs` members that a later call no longer takes.
- **The answers are cached per class, for as long as the class lives.**
  `_init_params`, `_dc_fields`, `_init_fields`, `_namedtuple_fields`, the struct test (`_is_struct`, through `_is_struct_class`) and `cli._spec._get_field_docstrings` all go through `_types._per_class_cache`, which keys a `weakref.WeakKeyDictionary` on the class.
  A class nothing else references — one `make_dataclass` built, or a test defined in a function — is collected, its answers with it.
  REF-48 had used an unbounded `functools.cache`, which kept every class it was asked about alive for the life of the process (REF-92).
  One limit remains: an answer that names its own class, such as the fields of a dataclass with a `next: Node | None` field, holds a strong reference to it, so that class stays alive as every class did before.
  A cached mapping is shared, so it is returned as a read-only `MappingProxyType`: a caller that mutates it fails at once rather than corrupting every later answer.
  `inspect.Signature.parameters` hands out the same read-only view, for the same reason.

What is never cached, and why:

- **Defaults are built per call.**
  `_dc_defaults` calls each `default_factory`, and `_init_defaults` gives `*args` and `**kwargs` a fresh `[]` and `{}`: a cached default would be one mutable object shared by every constructed instance.
  The declared defaults of a plain class are cached, because Python itself evaluates them once, when `__init__` is defined.
  A question that only needs to know *whether* a field has a default asks `_struct_required`, which builds none.
- **Nothing that reads the leaf registry.**
  `register_leaf_type` writes `_LEAF_COERCIONS` at runtime ([leaf coercion](leaf-coercion.md#leaf-coercion)), so `_is_registered_leaf`, `_is_struct_variant`, `_is_taggable_leaf`, `_is_eagerly_coercible` and `_type_kind` would keep answering for the registry as it was.
  In `_types.py` only `_builtin_read_as` reads the registry, since a registered subclass of a builtin is a leaf; nothing caches it, and the cached struct test asks `_subclassed_builtin`, which reads none ([design decisions](../design-decisions/a-builtins-subclass-is-that-builtin.md#a-registration-wins)).
- **An annotation that does not resolve.**
  A plain class's or a namedtuple's annotation that `get_type_hints` cannot resolve reads as `Any`, but that answer is not cached: a forward reference to a name the module defines later resolves on a later call.
  A dataclass's unresolvable annotation raises, and an exception is never cached. pydantic does the same with a model whose forward references are not yet defined: it stays incomplete, and is rebuilt on use rather than frozen with the missing type.
- **Nothing that reads `__subclasses__()`.**
  `_struct_subclasses`, and everything that answers through it — `_subclass_field_type`, `_struct_member_type`, `_struct_member_names` and so `_parse_cli._locals_keys` — read the subclass tree on every call.
  A subclass appears whenever a module that defines one is imported: by `import_tagged_classes`, by a `class:` path during `build()`, or by the user's own code between two calls.
  Python tells only a base that defines `__init_subclass__` about a new subclass, and confarg owns none of the bases it walks, so a cached subclass list could not know it was out of date.
  `functools.singledispatch` can cache per class because the ABC registry gives it `abc.get_cache_token()` to invalidate on; nothing equivalent exists for `__subclasses__()`.
  Reading it is cheap once each subclass's struct test is cached.
  On kitzen's example config, with its ~200 albumentations transform subclasses, `merge` + `build` took ~0.15 s; caching the struct test per class brought that to ~0.11 s, and returning a class unchanged from `_resolve_type` to ~0.095 s.
  Caching the subclass list and `_locals_keys` as well gained nothing measurable (REF-92).

**Positional parameters are reached by position, through the record.**
Neither a positional-only parameter nor the parameters before a `*args` can be passed by keyword, so construction calls every struct (`_construct._call_struct`) with the arguments split by the record's `shape`, `_CallShape.arguments`, as a `bind:` or `call:` target's are: the longest run of positional parameters it has a value for, from the first, goes by position, the rest by keyword, the `*args` values follow and the `**kwargs` mapping joins the keywords.
It is the one split `bind:` and `call:` ask too ([callables](../callables.md#arguments-go-by-position-where-they-can)).
A dataclass's generated `__init__` declares neither, but a handwritten one may, so a dataclass takes the same split.
Before BUG-152 only a class taking `*args` went through the split, so a positional-only parameter of any other class was passed by keyword and refused.
`inspect.Signature.bind_partial` would give the same split with its `BoundArguments.args`, but it binds every value it is given by keyword first and so refuses a positional-only parameter, which the record serves as well as any other.
A gap before a non-empty `*args` takes the parameter's declared default, since no call reaches `*args` past an unfilled positional parameter; one with no default raises (`_PositionalGapError`), as filling it with the first element would build the wrong object silently.
A struct's construction fills every declared field before the call, so only a `bind:` or `call:` reaches the refusal, where `args` sets no more than it names.

Precedents: the standard library's `dataclasses` computes a class's fields once and stores them on the class (`__dataclass_fields__`), and msgspec and pydantic cache the type information they share on the class it describes.
A cache stored on the class lives exactly as long as the class, which is what the weak key reproduces without writing to user classes.
The standard library caches by class weakly as well: `functools.singledispatch` keeps its dispatch cache in a `WeakKeyDictionary`, and `abc` keeps its subclass caches in `WeakSet`s.
Each of these caches a structure that is fixed once the class exists, never one that a registry or a later subclass can change.

## A generic class reads its parameters bound

A struct's members are read with the type parameters of the class declaring each one bound as the annotation binds them, as a type checker reads them (FEAT-13): `b: Box[int]` types `Box`'s `item: T` as an `int` on every channel, in flags and `--help`, in the default layer, for construction, for the reading an expression takes and for `dump()`.

- `_ancestor_args` gives the arguments each class in the MRO reads with: the annotation's for its own class, and for a base, the ones a class subscripts it with in its bases, its own parameters substituted (`class IntCell(Cell[int])`, `class Listed[T](Tagged[list[T]])`).
  The first subscript the MRO meets wins.
- `_bind_hints` substitutes them into each annotation by the class that declares it: the first in the MRO annotating a dataclass field, the class defining a handwritten `__init__`.
  A TypeVar one class reuses for a parameter of its own (`class LegacyWrap(LegacyBase[list[T]])` with the same legacy `T`) is bound apart in each.
- A method names its class's PEP 695 parameters in a postponed annotation (`from __future__ import annotations`) that `get_type_hints` resolves in no namespace it reads, on 3.12 to 3.15 alike, so `_type_hints` hands it the defining class's `__type_params__`; a handwritten `__init__(self, item: T)` read `T` as `Any` before.
- `_substitute` lets Python's own subscription do it (`list[T][int]`), so a TypeVarTuple splices its arguments and a ParamSpec takes its list.
- A parameter nothing binds — a bare `Box`, a base a class does not subscript — reads its PEP 696 default where it declares one, else `Any`: what mypy, pyright and ty read it as (`_param_default`).
  A bound is not read, as none of them reads it: a `T: Locator` reads `Any`, and its words stay as written.
  An unbound TypeVarTuple reads as `tuple[Any, ...]`.
- `_builtin_args` binds a builtin's subclass with the same defaults, so `class Scores[V = int](dict[str, V])` reads as `dict[str, int]` bare.

`_class_of` gives the class a parameterized generic builds, which every class-level read goes through: the alias forwards no `__init__`, `__mro__`, `__subclasses__` or `__dataclass_fields__`.
Construction calls the class, not the alias, which would set `__orig_class__` on the instance.
Every per-class cache keys on the alias as on a class: `typing` caches `Box[int]`, and it is weakly referenced.

The class alone does not tell `Box[int]` from `Box[str]`, so where a union holds both, `dump()` asks what the instance holds as well (`typedload._holding._holds_members`).
An instance of a subclass is asked by the binding its class is read as there, as a tag naming the class binds it ([below](#a-tag-binds-the-class-it-names-through-its-bases), `typedload._holding.read_as`), its own members included: `Extended(item=1, extra='x')`, with `class Extended[T](Tagged[T])` declaring `extra: T | None`, is no `Tagged[int]`, as `{class: Extended, item: 1, extra: x}` is refused there, and a subclass whose bases fix another argument is no value of it at all.
Until BUG-330 only the declared class's members were asked, so construction took that instance under `Tagged[int]` and a base declaring no member (`Src[int]`) held any subclass instance whatever it held; latent since FEAT-13, which bound a tag through the bases and asked the instance by the declared class alone.

Before, a parameterized generic was no struct: `Box[int]` was an `Unsupported leaf type` on every channel, and a bare `Box` held its `T` as an unsupported leaf.

## A tag binds the class it names through its bases

A tag names a class, never its arguments: `class: Box[int]` is no dotted path, as Hydra's `_target_` and jsonargparse's `class_path` take none either.
Under a parameterized field the declared type binds the class the tag names: `_tagged_struct` unifies what the class's bases make of the field's class with the field's arguments, as a type checker infers `Labeled(item=...)` where a `Tagged[int]` is expected, so `class: Labeled` builds `Labeled[int]` and a tag never loosens the field's type.
A subclass whose bases fix another argument is none of the field's subclasses there: `Listed[T](Tagged[list[T]])` and `IntTagged(Tagged[int])` are refused under `Tagged[str]`, the refusal naming `Tagged[str]`, left out of its subclass flags and of the scan for its subclass-only fields.
A parameter its bases do not reach reads its default.
Under a Protocol the class must implement it rather than subclass it (`_conformance.class_conforms`): a structural implementer has no base reaching the Protocol, so all its parameters read their defaults ([a class conforms to a Protocol by its members](../design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-tag-under-a-parameterized-protocol-binds-through-the-bases)).

Every site deciding which struct a tag builds asks it: construction (`_construct_by_class_path`, `_construct_union_by_tag`), the default layer, the type walk's `_naming.named_child` and `named_variant`, `_struct_subclasses` and the dump of a subclass.

A union holding one generic parameterized apiece (`Box[int] | Box[str]`) takes a tag naming the class once per binding: construction builds the first that takes the value, in declaration order (`_construct_bound_tag`), the type walk types the keys by the first, and the default layer lays nothing below, since no binding is certain.
Untagged, the variants are told apart by the value as any two struct variants are, and a value both take is ambiguous ([limitations](../limitations.md#subclasses)).

## A descriptor-typed field takes what its `__set__` takes

A dataclass field annotated by a data descriptor class — one whose instances define `__set__`, bare or parameterized — is a member typed by what `__set__` takes as its value, and state typed by what `__get__` gives on an instance, as mypy, pyright and ty type them (FEAT-40):

```python
class LocatorField:
    def __get__(self, obj, objtype=None) -> Locator: ...
    def __set__(self, obj, value: Locator | str) -> None: ...


@dataclass
class PartSpec:
    locate: LocatorField = LocatorField()  # a member of type Locator | str, state of type Locator
```

- `_types._as_member` reads it in `_dc_member_hints`, the one reader of a dataclass member's annotation, so every channel, flag registration, `--help`, the default layer, construction and an expression's reading take `Locator | str`; `_as_state` reads it in `_dc_fields`, so `dump()` writes what the instance holds as a `Locator`.
- The rule reads the annotation alone, installed descriptor or not, as pyright and ty do: `locate: LocatorField` converted in `__post_init__` reads the same (mypy reads that one as the descriptor class).
  `Annotated` metadata stays on the input type, under `Final` or a type alias too, and an `InitVar[LocatorField]` takes `Locator | str` too.
  A union naming the class (`LocatorField | None = None`) installs no descriptor and is read literally, as all three checkers read it.
- An overloaded `__set__` takes the union of its overloads' values; `__get__`'s overload for class access (its instance parameter `None`) is no state.
  An unannotated value is `Any` within that union, as a type checker joins it: overloads taking `int` and an unannotated value take `int | Any`, read as a field written `int | Any` is.
  A lone unannotated value, no `__get__`, or methods whose hints cannot be read — `property`'s are C code — read as `Any`.
  The overloads are `typing.get_overloads`'s, keyed by module and qualified name: a class redefined in the same module (a notebook re-running a cell) joins its earlier definitions' overloads too, until `typing.clear_overloads()`.
- A generic descriptor is bound as a generic class is ([above](#a-generic-class-reads-its-parameters-bound)): `Converted[tuple[int, int], int]` takes `tuple[int, int] | int`, and inside `Wrapped[T]`, `Converted[T, str]` is bound by the field first.
- A plain class needs none of it: its handwritten `__init__` already names what it takes.

The conversion is the descriptor's, inside `__init__`, after resolution: a reference reads the value as confarg constructs it under the input type, `${locate}` the text `'foo*'`, as it reads a value a `__post_init__` normalizes ([limitations](../limitations.md#expressions)).
A held value the input type does not take — a handle-only `__set__(value: str)` holding the `Transform` it looked up — dumps as that state and does not read back, as an `init=False` field does ([limitations](../limitations.md#callables-and-serialization)).
A descriptor with no `__get__` leaves the attribute reading back the descriptor itself: `dump()` refuses the field, naming the missing `__get__` ([limitations](../limitations.md#callables-and-serialization)).

## A descriptor returning itself on class access is no default

`dataclasses` takes a field's default from the descriptor's class access, `__get__(None, cls)`: a value is the default, an `AttributeError` makes the field required.
A descriptor returning itself there, the descriptor HOWTO's idiom, hands `dataclasses` the descriptor as the default, which Python then passes to `__set__` and stores, a value of no type the field takes.
`_init_params` reads it as no default (`_types._defaults_to_its_descriptor`), so the field is required everywhere — construction, `--help`, the default layer — and the `MissingFieldError` says why, naming the descriptor (`_self_defaulting_descriptor`).
That is stricter than Python's own `PartSpec()`, which builds holding the descriptor; it surfaces the mistake at the first missing value rather than at a dump or at the attribute's first use.
