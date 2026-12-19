# A configuration nests at most 64 levels

Every walker over the data recurses in Python: loading a document, reading its ops, the merge, the default layer, resolution, construction and `dump()`.
Each one recurses at least once per level, so, unbounded, data a JSON parser reads gives a raw `RecursionError`: from an empty stack, construction of a recursive struct (`child: Node | None`) gives up at 124 levels, of `Any` dicts at 245, the merge and the file walk at about 490, and PyYAML's and `tomllib`'s own parsers at about 491 and 496 (BUG-248).
A YAML anchor holding its own alias, or a Python dict holding itself, recurses until the same error.
How deep a configuration could go would also depend on the caller's stack: 150 levels would build from an empty stack and fail from 500 frames down.

A configuration nests at most 64 levels, counted from its root; deeper data is refused with a confarg error before any walker recurses through it.
A position is one key, list index or struct field below the root, so `{"d": {"a": 1}}` holds `1` at depth 2, and a position more than 64 segments from the root is refused.
A key confarg reserves (a file's op key, a cast pin's `__value__`, `__root__`) and a pending `ListOp` are no level: their value is held at the dict's own position, so a configuration measures the same whether it is written with `__base__` or plainly, and the refusal names a path a flag could spell.

The count is from the configuration root, not from each source's own: a fragment 32 deep mounted 32 deep holds its leaves at 64, which is what the walkers recurse through after the mount.
So a mount path, a flag's or a variable's path and the position a decoded JSON value lands at all count.

## Why 64

The bound is half of where the costliest walker gave up on an empty stack, construction of a recursive struct at about 8 frames per level, the rule for an expression body ([resolution](../expressions/resolution.md#resolution-algorithm)) applied to data.
At the bound that walker uses about 512 frames, leaving about 480 of the default 1000 to the caller: pytest, a framework's dispatch, the application's own code.
Real configurations rarely pass 10 to 30 levels (a Kubernetes manifest nests 10 to 15).

| Limit | Worst case at the limit | Left to the caller |
|---|---|---|
| 128 (serde_json) | about 1024 frames | none: a typed configuration still crashes |
| 100 (an expression body's) | about 800 | about 190 |
| 64 | about 512 | about 480 |
| 32 | about 256 | about 740, but a generated configuration may need more |

The bound is fixed, not derived from `sys.getrecursionlimit()` or the stack in use: whether a configuration loads depends on the configuration alone, never on who calls.
It is not configurable either: a `max_depth` keyword would be carried through the five front-ends, and above about 120 it brings back the crash it lifts the refusal for.

`tests/test_depth.py::TestHeadroom` builds, loads and dumps a tree at the bound of each costly shape with 300 frames already on the stack, so a change that makes a walker costlier per level fails there before a user meets it.
A tagged union of recursive structs is one of them, its locals walk stepping each node once (BUG-258); stepping each node once per path, it would be exponential in depth, a cost in time rather than stack.

## Where it is counted

`_depth._shape` is the one count, without recursing (`_depth.overflow` reads its answer): a dict, a list and a tuple are levels, a stored cast pin holds its value at its own position, and a container met again at no greater depth is not walked again, so a value sharing its parts (YAML aliases) is walked once per part, not once per path.
The same walk counts what those parts copy, each meeting past the first, for the bound on copies ([a configuration copies at most 100 000 positions](a-configuration-copies-at-most-100000-positions.md#what-copies)).
`_depth.refuse_overflow` raises with it, the class following the channel: `InvalidConfigFileError` for a document, as for one that does not parse, `ConfargError` elsewhere, as for a reserved key.
It is asked wherever a value enters, before the first walker meets it:

- A document, by `_files._load_any`, counted from its mount, the whole path from the configuration root: a root file, `--config.<path>`, `<PREFIX>CONFIG__<PATH>`, an `__include__` and an appended fragment, whose item index is part of its mount.
  A parser that gives up first is reported the same way, by `_files._load_document`, without a position.
- A decoded JSON value, by `_cast.decode_json`, counted from where it lands; a decoder that gives up first is reported the same way.
- A flag's, a variable's or a mount point's path, by `_depth.refuse_long_path`: before the type walk, which recurses once per segment, with one segment to spare for a trailing cast, and again, exactly, once the parse has told a cast from a key.
- The data a caller hands to `build()`, `from_dict()` and `resolve()`.
- The tree its expressions resolve to, in `_api._resolve_over_defaults`, which `build()` and `resolve()` share: an expression standing for a value copies it where it is written, so `right: ${left}` 40 levels down holds `left` 80 levels down.
  A default nothing touched is left out of the count, as construction never walks it.
- A call's value, by `_callable._call_value`, counted from the node the call fills: a function computes it during construction, after the data it stands in is counted, so unchecked, a value nesting past the bound or holding itself would reach construction (BUG-297).
  A self-holding value a field took as it is, a `list[Any]` given a list holding itself, is refused with it.
  Its copies are charged to a budget of its own, construction carrying none ([one budget per configuration](a-configuration-copies-at-most-100000-positions.md#one-budget-per-configuration)).
- What `dump()` writes: the serializer is the one walk of an instance, so it counts its own descent, `len(path)` in `_serialize._opened`, rather than a second walk re-implementing how a dataclass, a namedtuple, a plain class and a partial are descended into.
  A value past the bound, or inside itself, is written as a placeholder there, with a warning, and the rest of the object is written ([what nothing can write is a placeholder](../types/serialization.md#what-nothing-can-write-is-a-placeholder)); `left_form` and a dict `dump_file()` writes, counted whole, refuse it.
  So `dump()` never writes a file `load()` refuses as too deep.

A refusal names the first position past the bound, its middle elided past eight segments, with its length: `Cannot read config.json: it nests deeper than 64 levels, at 'd.a.a ... a.a' (65 levels).` A flag, a variable or a mount point too deep is named as the user wrote it, its middle elided past 40 characters, beside the path elided by segments: `Cannot set '--n.n.n.n.n.n.n.n.n.n.n. ... .n.n.n.n.n.v': it nests deeper than 64 levels, at 'n.n.n ... n.v' (71 levels).` The spelling is cut by characters because it is its path wrapped in what its channel adds, the `--`, a variable's prefix and `__` separators, a cast or a `+` suffix, a mount's `--config.` head.

Rejected (REF-117):

- Cutting the spelling by segments, as the path is: one rule, but a splitter per channel, three more places where a channel's spelling is decided.
- Dropping the spelling from the message, since the path already names the position: the user would no longer see the flag they typed, which every other refusal of a flag names.

## A value that holds itself is refused as one

A container met again below itself is refused naming both positions: `Cannot read cycle.yaml: 'd.x' holds 'd', a value that contains itself.` The count tracks the containers on the path it is walking, so a shared part that is no ancestor (`a: *b`, `b: *b`) is no cycle.
The serializer tracks the instances it is serializing the same way; the same instance entered again at its own position, as a union serializes it as its variant, is no cycle either.
The depth bound alone would stop a cycle at level 65, but it would name a symptom: the user wrote two lines, not 65 levels.

## A chain of calls is bounded on its own

A call whose value is another `call:` at the same node is made in its place, as that spec written in the configuration would be, and so on until a value comes.
Such a chain never deepens the position, so the depth count never meets it, and a function returning its own spec would recurse through construction until Python's limit.
`_typedload._construct.is_a_call_at` answers whether a value is a call again at its node, a typed call or a Callable's own `call:`, so a chain is one on a typed field, an `Any` and a Callable alike.
`_callable._call_value` makes the chain in a loop, off the stack, and bounds it on its own:

- A spec equal to one already made at the node is a cycle, refused naming the targets it goes round: `Cannot read the value of the call at 'n': 'pkg.loop' returns {'call': 'pkg.loop'}, a call already made there ('pkg.loop' -> 'pkg.loop').` The raw spec is configuration data, so `==` compares it; a chain whose arguments change at every link repeats no spec.
- A chain that never repeats is refused once its links and the node's depth pass 64, each link past the first a level, naming its first and last targets.
  A link is a value read in a value's place, which is what a level counts; how deep a chain may go then depends on the configuration alone, as the depth bound does.

Rejected:

- The depth bound alone, each link counted as a level and no cycle check: it stops `loop` at 65 levels and names the symptom, against [the cycle rule above](#a-value-that-holds-itself-is-refused-as-one).
- No call at the node a call fills: it contradicts reading the value as configuration written where the call stands, since a file may write `n: {call: g}`.
- The chain made through construction, with the specs made so far carried down it: a parameter threaded through every `_construct_*` function, or a `ContextVar`, for state construction has nowhere else.

## Rejected

- Iterative walkers, and no bound.
  Every walker, construction calling the user's constructors included, rewritten with an explicit stack, as msgspec's C code and Go's `encoding/json` (bounded at 10 000 levels) avoid the problem.
  A rewrite of the whole library for data no configuration holds, and PyYAML's and `tomllib`'s own parsers would still crash at about 490 levels.
- Catching `RecursionError` at the public functions.
  Cheap, but whether a configuration loads would depend on the caller's stack, and it would relabel a genuine recursion bug, such as a type walk that never ends, as data too deep.
- Counting each source from its own root.
  A fragment at a deep mount point, or a long flag path, would still reach the walkers deeper than any source.
- Counting raw nesting, op keys included.
  `d.x: {__base__: …}` would be one level deeper than `d.x: …`, and a refusal could name a position spelled with an op key.
- The same refusal for a cycle.
  See above.
- A `TooDeepError` class.
  No other rule shared by every channel has a class of its own, and a document too deep would not be an `InvalidConfigFileError`.

## Precedents

- serde_json refuses past 128 levels, "recursion limit exceeded", and offers `disable_recursion_limit` only to a caller bringing its own stack growth.
- pydantic's JSON parser (jiter) refuses past 200 levels; validating a recursive model from Python data it refuses at 99, but reports it as "cyclic reference detected", the mislabelling the cycle message above avoids.
- orjson refuses `loads` past 1024 levels ("depth limit exceeded") and `dumps` past 254 ("Recursion limit reached").
- `json.dumps` reports a cycle on its own, "Circular reference detected".
- OmegaConf, PyYAML, `tomllib` and `tomli_w` raise the raw `RecursionError`, at 98, about 491, 496 and 994 levels.
