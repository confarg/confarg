# A call's value is read by construction

Every value a `call:` computes on a typed field, an `Any` or a Callable is handed to construction, which reads it as it reads a dict a caller passes to `build()` or `from_dict()`: containers are rebuilt item by item, each item coerced or refused at its own position, a union ranked as any union is (BUG-293).
Nothing takes a value "as it is" before construction has looked at it.

An `isinstance` of the annotation's origin alone would take a value whose outer class matches unchecked at every depth below it, and disagree with the dump's answer to the same question, `_holds`: it would take `(1, 2, 3)` as a `tuple[int, int]`, which `_holds` does not, and refuse `1` as a `float`, which `_holds` takes.

| a `call:` on | returns | taken as it is | read by construction |
|---|---|---|---|
| `ms: list[Model]` | `[Model(1), {'x': 2}]` | `[Model(1), {'x': 2}]`, silently | `[Model(1), Model(2)]` |
| `fs: list[float]` | `[1, 2]` | `[1, 2]` | `[1.0, 2.0]`, as [a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md) reads a native int |
| `n: int` | `True` | `True` | refused, as `from_dict({"n": True})` is |
| `t: tuple[int, int]` | `(1, 2, 3)` | `(1, 2, 3)`, silently | refused: `expected 2 elements, got 3` |
| `xs: list[int]` | `['a', 'b']` | `['a', 'b']`, silently | refused at `xs[0]` |
| `seq: Sequence[int]` | `(1, 2)` | `(1, 2)` | `[1, 2]`, what a file builds for the field ([a tuple reads where a list reads](../types/construction.md#a-tuple-reads-where-a-list-reads)) |
| `ms: list[Model]` | the module-level list `SHARED` | `SHARED` itself | a new list holding the same `Model` objects |

The leaf rows follow the rules recorded for a Python value: a `datetime` under `date` is refused ([the date and time types](the-date-and-time-types-are-built-in-leaves.md) rejected the subclass rule), a `StrEnum` member under `str` reads as its text, a `Port(int)` stays a `Port`.

Rejected:

- A deep hold, else construct: take the value unchanged when it holds at every depth as a type checker reads it, otherwise construct all of it.
  A mixed `[Model(1), {'x': 2}]` would be refused (`expected dict, got Model` at `ms[0]`), and the predicate could not be `_holds`: `_holds(float, 1)` is `True`, so a top-level `1` under `float`, which construction turns into `1.0`, would stay an int.
  It also walks the value twice, once to check and once to build.
- A top-level struct instance only: take an instance of the struct the annotation names, construct every other value, with no instance taken below.
  `list[Model]` given `[Model(1)]`, the commonest shape of a factory's value, would fail.

Precedent (run): pydantic, lax and strict, and msgspec's `convert` rebuild containers, take a model instance as it is (pydantic's `revalidate_instances='never'`, its default), turn `[1, 2]` under `list[float]` into `[1.0, 2.0]` and return a new list; msgspec and pydantic's strict mode refuse `True` as an `int`.
cattrs refuses the mixed list.

## Construction takes a built instance of what its node names

A node takes a value that is what it names as it is, through the reading its kind has ([construction](../types/construction.md#a-built-instance-is-taken-as-it-is)):

| node | takes as it is | by |
|---|---|---|
| a struct (`Model`, a plain class) | an instance of the class or of a subclass; for a generic struct, one whose members hold their bound types | `_holds`, the dump's predicate |
| a leaf with a coercion (built-in or registered) | what the coercion takes as it is | the coercion, unchanged: `True` under `int` and a `datetime` under `date` stay refused |
| an unsupported leaf (`threading.Lock` on 3.13+, `complex`, an unregistered `re.Pattern`) | an instance of the class | `_holds`, whose answer for such a leaf is `isinstance`, the only reading the kind has |
| a namedtuple, a tuple, a set, a Callable, a `type[X]` | unchanged: each reads a built value | — |

The rule is not gated: a struct instance in `build()` or `from_dict()` data is taken too.
The merge never meets one, since a file, a variable and a flag cannot spell one, so only a caller's own data and a call's value carry one.

| `build(…)` | builds |
|---|---|
| `m: Model`, call returns `Sub(4)` | `Sub(4)`: an instance needs no tag, its class is the tag's answer |
| `box: Box[int]`, call returns `Box('s')` | refused, naming the member: `it holds 's' at 'box.item', which is no int` |
| `m: Model`, call returns `Model(x='a')` | `Model(x='a')`: a non-generic class's constructor is its own contract |
| `build(D, {"a": Model(1)})` | `D(a=Model(x=1))` |
| `build(D, {"a": Model(1), "n": "${a.x}"})` | refused: `MissingReferenceError: … cannot traverse into Model` |
| `lock: threading.Lock`, `{call: threading.Lock}` | a fresh lock |
| `m: Model`, call returns `Other(3)` | refused: `got Other Other(x=3), which is no Model; an instance of Model, or a dict of its fields, builds one` |

So `_holds` answers "is this value one of that type?" for both directions, construction and the dump, from `_typedload._holding`, which both import.
A reference cannot read inside an instance a caller's data holds: it refuses with `cannot traverse into Model` rather than reading a wrong value, so `${a.b}` == built `a.b` is never broken silently ([limitations](../limitations.md#callables-and-serialization)).

An unsupported leaf takes an instance because a recorded decision says it does: `{call: threading.Lock}` and a `default_factory` give a field a fresh lock ([a class taking nothing that holds C storage is no struct](a-structs-members-are-its-constructors-parameters.md#a-class-taking-nothing-that-holds-c-storage-is-no-struct), BUG-268).
The type stays refused for anything read from text, and `dump()` writes such a value as a placeholder ([what nothing can write is a placeholder](../types/serialization.md#what-nothing-can-write-is-a-placeholder)); a value that builds and does not dump exists in the default factory's lock, and `{call: threading.Lock}` is its configuration-side twin.

Rejected:

- Gating the rule to a call's value, a flag threaded through every `_construct_*` function or a `ContextVar` set by `resolve_typed_call`: state construction has nowhere else, and the same `Model(1)` would build or not depending on whether a function or the caller's dict carried it.
- `isinstance` alone at a struct node: `Box('s')` under `Box[int]` would stay unchecked.
- Revalidating every field of an instance (pydantic's `revalidate_instances='always'`, off by default): it reads state off arbitrary objects, and refuses every class whose state does not mirror its constructor, the plain classes `dump()` writes with placeholders.
- `isinstance` at every node, leaves included: `True` under `int`, a `datetime` under `date` and a `StrEnum` member under `str` would be kept as they are, against the recorded rules that refuse or read them.
- An unsupported leaf refused both ways, the `call:` route closed: it removes the route, for an asymmetry its default factory has.
- Reading an unrelated instance by its attributes (pydantic's `from_attributes=True`, off by default in pydantic and msgspec): `Other(3)` would silently become `Model(3)`, and a `Model` field would take any object with an `x`, against [class names the type it builds](class-names-the-type-it-builds.md) and [no implicit subclass inference](no-implicit-subclass-inference.md).

Precedent (run): pydantic's `model_validate` and msgspec's `convert` take an instance anywhere in the Python data; OmegaConf refuses an object in a configuration unless `allow_objects` is set.

## A call's value is configuration written in its place

A dict or a list in a call's value is read as the same value written in the configuration where the `call:` stands: a tag selects a class, a nested opener is read, a cast pin is read, on a typed field, on an `Any` and on a Callable alike.

| `build(…)` | builds |
|---|---|
| `m: Model`, call returns `{'class': 'pkg.Sub', 'x': 1}` | `Sub(x=1)` |
| `n: int`, call returns `{'call': 'pkg.nine'}` | `9`, the chain bounded ([a chain of calls is bounded on its own](a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own)) |
| `n: int`, call returns `{'__cast__': 'int', '__value__': '5'}` | `5` |
| `a: Any`, call returns `{'call': 'pkg.nine'}` | `9`: an `Any` node reads every opener |
| `a: Any`, call returns `'pkg.nine'` | `'pkg.nine'`: a bare string under `Any` stays text |
| `f: Callable[[int], int]`, call returns `'pkg.inc'` | `inc`, read as a Callable's path, its call shape checked (FEAT-61) |
| `f: Callable[[int], int]`, call returns `{'bind': 'pkg.add', 'args': {'k': 5}}` | `partial(add, k=5)` |
| `f: Callable[[int], int]`, call returns `'pkg.two'`, which takes two arguments | refused by the call-shape check, as `f: pkg.two` in a file is |
| `f: Callable[[int], int]`, call returns `3` | `Cannot construct Callable at 'f': expected a callable, str or dict, got int 3`, as a file's `f: 3` |

A Callable beside another variant reads it so too, since the union takes the call's value: `f: Callable[[int], int] | int` given a call returning `'pkg.inc'` builds `inc`.
A callable `dict` or `str` subclass instance is read the same way: a call returning `CallableDict(bind='pkg.inc')` gives `inc`, as `build()` given the same object does.

Two consequences of the rule, each the rule applied rather than a choice:

- A chain of calls on a Callable is bounded as on a typed field.
  A call whose value is a call again at the node is made in its place; `_typedload._construct.is_a_call_at` answers whether it is, a typed call or a Callable's own, so `_callable._call_value` makes the chain in its loop and `{call: pkg.loop}` under a Callable is refused as a cycle rather than recursing to Python's limit ([a chain of calls is bounded on its own](a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own)).
- A call at a target position reads its value as a bare `Callable`.
  In `{bind: {call: pkg.path_of_two}, args: {y: 10}}` the call's value is the target, not the field: a target position takes a dotted path or a spec, so the value is read as one, with no call shape checked, and the outer `args` are the target's own (`partial(two, y=10)`).
  Read as the field's `Callable[[int], int]`, it would be refused for the parameter `y` the outer `args` fills.
  `{call: {call: f}, args: …}` and an `Any`'s `{bind: {call: f}}` read it so too.

`build(G, json.load(untrusted))` runs any `call:` the data holds, so a function returning untrusted data adds no new kind of risk: its value is trusted as a configuration file is.
[An `Any` node reads every opener](an-any-node-reads-every-opener.md) argues for reading openers rather than keeping them as data, and its recorded cost points this way: a dict a program puts in an `Any` with an opener key reads back as the spec it spells.

Rejected:

- A call's value as data (Hydra, which never instantiates a target's return value again): no tag, opener or pin read in it.
  It needs a data mode threaded through construction (the tag, `_is_typed_call`, the pin, `_construct_any`), the same dict would build or not depending on who carried it, and `m: {call: tagged}` would stop building.
- Typed fields reading it and `Any` keeping it: one exception to explain.
- A Callable's call value that must be callable: the Callable would be the one node where a call's value is not configuration, and a lone Callable would refuse what the same Callable beside an `int` variant takes.

## `${…}` in a call's value is text

Expressions resolve before construction, and a call's value is computed during it, so a call's value is never searched for expressions: `${…}` in it is the text it is.
`greeting: str`, given `'Hello ${name}'` by a call (text for `string.Template`), is that text; `n: int` given `'${n}'` is refused, `Cannot coerce str '${n}' to int`.
A function's text is data, as a channel's decoded value is ([a decoded value is data](a-decoded-value-is-data.md)).
The asymmetry with `build()` data, where `${…}` resolves, is a [limitation](../limitations.md#callables-and-serialization).

Rejected: refusing it until expressions can read a call's value, which breaks legitimate template or shell text (`${HOME}`); resolving it, which needs expressions to read call results and breaks the same text.
