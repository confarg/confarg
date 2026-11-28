# A class conforms to a Protocol by its members

A field annotated with a `typing.Protocol` takes a class that implements it, named by the class key; a class implements it by having every member the Protocol declares, each method callable the way the Protocol calls it, annotations ignored (FEAT-57).
The rule lives in one leaf module, `confarg._conformance`, and nothing else in the package calls `isinstance` or `issubclass` with a Protocol: `isinstance` raises for a Protocol that is not `@runtime_checkable`, and checks only member names for one that is.

The examples use these classes:

```python
class Greeter(Protocol):
    def greet(self) -> str: ...


class Named(Protocol):
    name: str

    def greet(self) -> str: ...


@dataclass
class Nominal(Greeter):  # inherits the Protocol
    name: str = "n"

    def greet(self) -> str: ...


@dataclass
class Structural:  # matches by shape only
    name: str = "s"

    def greet(self) -> str: ...


class BadSig:  # right name, wrong call shape
    def greet(self, loud: bool) -> str: ...


class LaxSig:  # an extra optional keyword: still conforms
    def greet(self, *, other: int = 1) -> str: ...
```

## A Protocol is an abstract base its implementers are named into

A Protocol field takes its value through the class key only: `{class: pkg.Structural, name: x}` builds `Structural(name="x")`, as any named class is built ([class names the type it builds](class-names-the-type-it-builds.md#class-names-the-type-it-builds)).
An untagged value is refused, whatever it holds and however many classes inherit the Protocol, as an ABC with subclasses is refused (`_types._demands_tag`); the message names the class key at the field's path and offers the classes known to inherit the Protocol as examples only, since `__subclasses__()` never lists a structural implementer.
A Protocol has no members of its own: its `__init__` is `typing`'s synthetic one, which `_types._constructor_parameters` reads as `object.__init__`'s, so a nominal implementer with no `__init__` of its own takes no key, before and after `typing` replaces that constructor on the first call.
Nothing infers an implementer from the keys given, for the reason subclass inference went ([no implicit subclass inference](no-implicit-subclass-inference.md#no-implicit-subclass-inference)): the candidates would be whatever happens to be imported.
`--help` registers `--<field>.class`, the flags of each conforming nominal implementer, and those of a structural implementer the configuration names at that path ([a named tag is imported before registration](a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration)).

Precedent: jsonargparse 4.53 refuses an untagged Protocol (`Expected an instantiatable class, but protomod.Greeter is a protocol`) and takes any implementer under `class_path`; pydantic 2.14 refuses a Protocol field at model definition (`PydanticSchemaGenerationError`).

## A class implements a Protocol by its members and its methods' call shapes

`class: pkg.X` under a Protocol is accepted when `X` has every member the Protocol declares and each method can be called the way the Protocol calls it: parameter kinds, names and required-ness, by [the call-shape rule a Callable is checked by](../callables.md#a-callable-is-checked-by-its-call-shape), annotations ignored.
The rule is the same for every Protocol, `@runtime_checkable` or not, and is asked of a class that inherits the Protocol too: inheriting it only binds type parameters.

| `g: {class: pkg.<X>}` under `Greeter` | Nominal | Structural | BadSig | LaxSig |
|---|---|---|---|---|
| chosen: names and call shape | ✓ | ✓ | refused | ✓ |

A member is looked up in the class's `__mro__`, as an instance sees it, never on its metaclass: `type.__call__` does not make a class without `__call__` an implementer of a Protocol declaring one.
A method the class provides as a non-callable (`greet = 3`, a `property`) or only on the instance (`self.greet = …` in `__init__`, which ty refuses and mypy accepts) is refused.
A Protocol `staticmethod` or `classmethod` is called on the class too, so an instance method implementing one keeps its receiver and is refused, as ty and mypy refuse it; a Protocol method's own receiver, and a `classmethod`'s `cls`, are dropped from the expected call.
A parameter the Protocol lets a call pass by name keeps its name: `def __eq__(self, x)` does not implement a Protocol declaring `def __eq__(self, other)`, as ty reads it (mypy ignores the names); typeshed's own protocols spell such parameters positional-only.
The members are walked sorted, so the one a refusal names never varies, and each answer is cached per pair of classes, held weakly on both sides.

Rejected:

- **Nominal only**, what `issubclass` would answer if it could: it refuses `Structural`, which is the reason Protocols exist.
- **Member names only**, `isinstance`'s rule for a `@runtime_checkable` Protocol: `BadSig` builds and fails the first time `greet()` is called.
- **Names, call shape and annotations**, jsonargparse's rule (`implements_protocol`, comparing annotations by equality): it refuses what a type checker accepts — a parameter widened from `list[int]` to `Sequence[int]`, a string annotation — and a false refusal leaves no workaround, where a false acceptance is still caught by the type checker.

Precedent: ty refuses `a: Greeter = BadSig()`; jsonargparse 4.53 refuses it (`does not implement protocol Greeter`) and accepts `LaxSig`.

## A stub inherited from a Protocol does not count

A member a class finds only on a Protocol class of its MRO counts unless that definition is a stub: a body of `...`, `pass`, a docstring or `raise NotImplementedError` alone, mypy's rule for an implicitly abstract Protocol member, or any member marked `@abstractmethod`, whatever its body (`_conformance.is_stub`, reading the source with `ast`; a definition whose source cannot be read counts).
An `@overload`ed Protocol method is judged by its last `def`, the one bound, so a nominal implementer leaving it to the stub is refused and a structural one defining it is not.

```python
class WithDefault(Protocol):
    def greet(self) -> str:
        return "hi"  # a default implementation


class Partial(Greeter):  # inherits Greeter's stub
    pass


class Inherits(WithDefault):  # inherits the default
    pass
```

| | Partial | Inherits |
|---|---|---|
| ty, mypy | `Cannot instantiate abstract class` | ✓ |
| at runtime | `Partial().greet()` is `None` | `'hi'` |
| chosen | refused | ✓ |

confarg instantiates the class itself, so no type checker ever sees the `Partial()` call: accepting it would build a value whose method silently returns `None`.
Rejected: **counting it**, the runtime view, for that reason; **never counting a member found on a Protocol class**, which refuses `Inherits`; **excluding only `@abstractmethod` members**, which still accepts `Partial`.

A class whose constructor is a Protocol's stub `__init__` cannot be built at all, which [class names the type it builds](class-names-the-type-it-builds.md#a-protocol-class-is-refused-before-it-is-called) records.
A Protocol with no members is implemented by every class, as type checkers read it.

## A member inherited from object counts only where object declares it

`object` defines `__lt__`, `__le__`, `__gt__` and `__ge__` at runtime only to return `NotImplemented`, so `hasattr(Bare, "__lt__")` is `True` while `Bare() < Bare()` raises; typeshed's `object` declares none of the four, and ty refuses `lt: SupportsLT = Bare()`.
A member found only on `object` therefore implements a Protocol unless it is one of those four.
The list is typeshed's declaration of `object`, not a fact about Python: a typeshed change to `object` touches this rule.
Rejected: **any attribute found**, `hasattr`'s answer, which takes `Bare` for `SupportsLT`.

## Data members are checked on the built instance

A data member — an annotation-only member, a property, any member that is no function — often exists only once the instance is built, so it is checked with `hasattr` on the instance after construction (`_conformance.instance_conforms`); methods are checked on the class, at the tag.
The refusal comes at `build()`, never at `merge()`: `--g.class pkg.NoAttr` merges, as an unrelated class under an ABC merges.
The same predicate answers whether a built instance — a default, a `call:` result — holds the Protocol, for construction and for the dump (`typedload._holding._holds`).

| `g: {class: pkg.<X>, ...}` under `Named` | DcAttr (`name: str` field, no default) | InitAttr (`self.name = name`) | Computed (`self.name = first.title()`) | NoAttr |
|---|---|---|---|---|
| `hasattr(cls, "name")` | False | False | False | False |
| ty | ✓ | ✓ | ✓ | refused |
| chosen: on the instance | ✓ | ✓ | ✓ | refused at `build()` |

Rejected: **ignoring data members** (jsonargparse), which accepts `NoAttr`; **checking them on the class**, which refuses `Computed` though every type checker accepts it.
A method where a data member is declared passes `hasattr`, and is accepted: refusing it would refuse `@property handler -> Callable[[int], int]` implemented by a method, which type checkers accept, and telling the cases apart would read annotations.

## A tag under a parameterized Protocol binds through the bases

Under `s: Source[str]`, a nominal implementer `class NominalBox[T](Source[T])` binds `NominalBox[str]` through its bases ([a tag binds the class it names through its bases](../types/introspection.md#a-tag-binds-the-class-it-names-through-its-bases)); a structural `Box[T]` has no base reaching `Source`, so its parameters read their defaults, `Box[Any]`, as a tag under `Any` reads them.
A non-generic implementer is accepted under any binding: annotations are the type checker's.
Rejected: **unifying member annotations** (`Box.get -> T` against `-> str`), the only place annotations would matter; **refusing a generic structural implementer**, which refuses valid code.

## A `type[P]` field takes a concrete class whose methods conform

`t: type[Greeter]` takes a class by the method half of the rule, as does a key of `dict[type[Greeter], V]` and a bare class path under `Callable[..., Greeter]`, used as a factory: there is no instance, so data members go unchecked.
A Protocol class itself is refused, as PEP 544 rules and mypy enforces (`Can only assign concrete classes`).
The dump writes a class the read-back would refuse as a foreign value, with its warning, through the one predicate both ask (`_types._type_ref_admits`).
Rejected: **checking data members by declaration**, which refuses `Computed`.

## A conforming class that is no struct is built as under Any

Structural conformance reaches classes inheritance never would: `builtins.str` implements a Protocol declaring `upper`, and so can an `Enum` or a registered leaf.
A tag naming one builds it as an `Any` node builds it: `{class: uuid.UUID, hex: ...}` builds the UUID, `{class: builtins.str}` is refused as under `Any`.
Its dump is written as an `Any` node writes it, with the foreign-value warning, since a Protocol field reads nothing but a class key back (`_serialize._untaggable_implementer`).

## A Protocol takes no plain value, for now

`ratio: SupportsFloat` takes `{class: ...}` only, so `--ratio 3.5` is refused; jsonargparse 4.53 answers `Expected a dot import path string` the same way.
Reading a Protocol a scalar satisfies as the union of those scalars is [FEAT-59](../../todo/features/FEAT-59-a-protocol-scalars-satisfy-reads-as-their-union.md).
