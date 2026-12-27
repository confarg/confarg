# Values and references

## Value typing

A string that is exactly one `${expr}` keeps the expression's Python type (int, list, …).
Anything with surrounding text, including surrounding whitespace, is string interpolation.
`$${...}` is an escape producing the literal `${...}`.

A field default the target declares is a value a reference reads, laid below the data before resolution; a default string is laid escaped, so it reads as the text the class declared and is never evaluated ([design decisions](../design-decisions/a-field-default-is-the-base-layer.md#a-default-string-stays-text)).

Whitespace inside the braces is layout: `${ a }` is `${a}`, as `{ a }` is in an f-string and `" a "` is to `eval()`.
Every parse goes through `_parse_body`, which strips it, because `ast.parse` alone reads a leading blank as an indent.

## A typed leaf reads as its object

The merged dict holds an `Enum` or registered leaf as it was written, on every channel ([token model](../types/token-model.md#a-leaf-reaches-the-merged-dict-as-written)).
`build()` and `resolve()` hand `resolve_expressions` a reader and writers, and an expression reads such a leaf as its object wherever one type is certain:

| Expression, `c: Color` (`RED = "red"`) set by `RED`, `red` or the default | Value |
|---|---|
| `${c}` into a `str` field, `"${c}@x"` | `'red'`, `'red@x'`: the dump form, never `str()` |
| `${c == other}`, `${lvl == 1}` on an `IntEnum` spelled `LOW` | `True` |
| `${p / 'sub'}`, `p: Path` | `Path('…/sub')`, left in the data as `'…/sub'` |
| `${svc[c]}`, `svc` keyed by `red` | the entry `red`: a computed key is spelled in its dump form |
| `${c == 'red'}` on a plain `Enum` | `False`: a member equals no text |

- The reader (`_typed_read.TypedReading`) steps from the root to the position read by the typed merge's own walk (`TypedAt`, which reads the tag or spec each node holds), and coerces the value there with `_coerce.read_as_object` where that type, an optional included, is one `Enum`, registered or `Literal`-over-`Enum` type, or a number, a bool or `None`: a file's `1` at a `float` reads `1.0`, as construction builds it.
  A union of several variants reads as the variant construction picks (`_construct.read_union_leaf`), every variant but a Callable tried: `str | Color` reads `red` as the member, `hello` as written, and `int | str` reads the token `5` as the number it builds.
  `Any` and a base with untagged subclasses read as written, as do a value the type refuses and a pending op's items.
  A dict whose class key names a registered leaf reads as the leaf construction builds from it, wherever construction takes the tag — at the leaf, a struct it subclasses, a union, an `Any` or a Callable — so `{class: pkg.Point, x: 3}` reads as `"3"` does; [a tagged leaf reads as the leaf it builds](#a-tagged-leaf-reads-as-the-leaf-it-builds) says where it does not.
  It applies to every read, a source's value, an earlier expression's result and each leaf of a subtree alike, so an expression never sees one leaf as text and another as the object.
- Every value a read reaches has resolved.
  The dependency graph orders before a read every expression it reaches ([a reference reads everything its path reaches](resolution.md#a-reference-reads-everything-its-path-reaches)), and a subscript indexes no base the graph did not order ([spelling a path](#spelling-a-path)), so text spelling `${...}` that a read meets is the literal an escape resolves to: `$${HOME}`, resolved to the literal `${HOME}`, reads as `Path('${HOME}')` at a `Path` field, as construction builds it, and so does the same text an expression computes.
  `contains_expression`, the predicate of every gate before `build()` ([deferral rule](deferral-rule.md#deferral-rule)), matches the literal as well as the expression, so it cannot tell them apart once resolution has started; asking it, the reader would read every literal as text.
- The writers (`_serialize.written_form` for an interpolated piece and a computed subscript key, `_serialize.left_form` for a pure result) give what an expression leaves behind in the form `dump()` writes: an `Enum` member's value, a registered type's serializer, and, for a pure result only, the [tag of a registered leaf's subclass](#a-whole-expression-leaves-a-subclass-as-its-tag).
  Beside what expressions produced, `resolve()` rewrites numbers alone ([a resolved number has its field's type](../design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type)), so a source's `RED` comes out as `RED`.
- Without them, `resolve_expressions` reads and writes values as they are: the engine knows no type ([resolution](resolution.md#resolution-algorithm)).

Why objects inside and the dump form at the edges, and what was rejected: [design decisions](../design-decisions/an-expression-reads-a-typed-leaf-as-its-object.md#an-expression-reads-a-typed-leaf-as-its-object).

### A whole expression leaves a subclass as its tag

A reference reads the built value, so a pure `${origin}` holding an unregistered subclass of a registered leaf cannot leave its parent's form, which rebuilds the parent and drops the subclass's own fields: `_serialize.left_form` leaves the class tag, which reads back as the subclass (maintainer-chosen).

| `origin: Point`, default `SubPoint(3, 4)`, `Point` registered and dumped as its `x` | Result |
|---|---|
| `other: Point \| None = "${origin}"` | `SubPoint(x=3, y=4)` |
| `a: Any = "${origin}"` | `SubPoint(x=3, y=4)` |
| `"at ${origin}"` | `'at 3'` |
| `${table[origin]}` | the entry `3` |

Text and a computed key keep the parent's form (`written_form`): a dict inside a sentence or as a key helps nobody, so a pure expression and an interpolation go through two writers (maintainer-chosen).
Rejected: writing the tag in all three.
A subclass no tag spells keeps its parent's form, with the warning a dump gives, naming the expression's position.
A registered leaf, a subclass registered in its own right included, leaves its dump form as any typed leaf does ([below](#a-tagged-leaf-reads-as-the-leaf-it-builds)): the tag the dump writes for one is for what the position reads, which an expression does not know.

### A tagged leaf reads as the leaf it builds

[An explicit tag opts a leaf back in](../design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in): a dict whose class key names a registered leaf builds it from its fields.
The reader (`_typed_read._read_tagged_leaf`) reads such a dict as what `construct` builds at the position, before walking it as a struct's fields, so a reference reads the built value whichever spelling the leaf was written in:

| `origin: Point \| None`, `Point` registered and dumped as its `x` | `"at ${origin}"` | `other: Point = "${origin}"` | `a: Any = "${origin}"` |
|---|---|---|---|
| `origin: "3"` | `'at 3'` | `Point(x=3)` | `'3'` |
| `origin: {class: pkg.Point, x: 3}` | `'at 3'` | `Point(x=3)` | `'3'` |

- The class the tag names decides, not the field's type: a tag naming a registered `Leafy` under a `Base` struct field it subclasses, an `Any` or a Callable builds `Leafy`, which the reference reads.
  The decision is construction's own, so the reader spells no variant choice of its own beside construction's.
- A tag naming a subclass of a registered leaf reads as the object it builds too, though that class is a struct ([a registration is one construction reaches](../design-decisions/a-registration-is-one-construction-reaches.md#a-registration-is-one-construction-reaches)), so an object and its tag read alike wherever the value came from, along a chain of references too: a whole expression leaves [its tag](#a-whole-expression-leaves-a-subclass-as-its-tag) again, and `"at ${origin}"` is `'at 3'` (maintainer-chosen).
  Read as its dict, it could leave only its parent's form, so `other: Point = "${origin}"` would rebuild a `Point` and drop the subclass's own fields.
- What an expression leaves is the dump form, as for any typed leaf: a pure `${origin}` leaves `'3'`, which an `Any` holds as text, whichever spelling it was read from.
  Rejected: writing back the tagged dict a leaf was read from, which needs the reader to hand the writer its source spelling, and writes one object two ways.
- A dict construction refuses reads as written, the constructor's own exception included, for construction to raise.
- A dict holding what is yet to be computed reads as written: a `call:` or `bind:` at any depth below the tag (`_typed_read._computes`).
  An expression below the tag has resolved before the read, so the literal an escape resolves to is a field's text: `{class: pkg.Note, text: $${n}}` reads as the `Note('${n}')` it builds.
  An expression cannot read a call's result before construction ([calls and expressions share one graph](resolution.md#calls-and-expressions-share-one-graph)), and reading through construction would run the call once more per read; letting an expression read a call result would lift both together.
- A field below the tag reads as the member the tagged dict holds: `${origin.x}` is the built `origin.x`.
- A subscript below the tag is a key of the dict (`${pair[0]}`), missing as any key the dict lacks, never an index into the leaf it builds: no subscript of a dict answers what the walk missed ([spelling a path](#spelling-a-path)), and indexing the leaf would read the dict whole, before an expression below the tag that the reference's dependencies never named has resolved, so the result would hang on key order.
  The spelling that holds no dict, `pair: "1,2"`, is indexed as its leaf ([limitations](../limitations.md#expressions)).

### A cast reads as the value it pins

A cast, `{__cast__, __value__}`, is a value, so the reader (`_typed_read._read_cast`) reads it as what `construct` pins at the position, on every channel, argv and the environment storing their casts in the file's form ([a cast resolves its value before it applies](../design-decisions/a-cast-resolves-its-value-before-it-applies.md#a-cast-resolves-its-value-before-it-applies)): with `f: int | str` set by `--f.int 5` or `{__cast__: int, __value__: '5'}`, `"v${f + 1}"` is `'v6'`, and `"v${f}"` set by a `str` cast of `5` is `'v5'`.
Its value has resolved before the read, as every value a read reaches has.
A cast construction refuses reads as written, for construction to raise at its own position, as a refused tagged leaf does.
The reading never warns, as a tagged leaf's never does, both building through `_typed_read._read_built`: construction warns of what it builds at the cast's own position, so `--g.float 1e999 --r 'v${g}'` warns of the `inf` once, at `g`, not a second time "at the root" from the read.

## Delimiting an expression

An expression ends at the first `}` that is neither inside a string literal nor closing a brace the body opened itself, so `${root + "{city}/{city}_{idx}.png"}` is one expression.
That is the rule every host of embedded expressions applies: Python's f-string replacement fields (the hand-written scanner CPython used before 3.12, then the tokenizer of PEP 701), ECMAScript template literals, and OmegaConf, whose 2.1 interpolation grammar replaced a regex.
A regex such as `\$\{([^}]+)\}` ends at any `}`, which cuts a `str.format`-style template in half.

`_find_expressions` is the one place that answers "where are the expressions in this string?": the predicate, the scan, validation, evaluation, prefixing and the anchor-depth check all iterate its spans, so no two of them can disagree on where an expression stops.

- A dedicated scanner, not `tokenize`.
  Delimiting only has to know where a string literal ends: on its opening quote, single or triple, with a backslash escaping the next character whatever the prefix (`r'\''` is one literal).
  Python's tokenizer knows that too, but it tokenizes every other character as well, so where a malformed body ends would hang on how a given Python version's tokenizer fails (pure Python up to 3.11, C since 3.12) instead of the body reaching `ast.parse` and being reported with its text.
  This is the CPython pre-3.12 f-string design.
- Escapes are delimited the same way, so `$${a + '}'}` unescapes to `${a + '}'}`.
- An unclosed body is literal text: a `${` with no closing brace, or one whose string literal never closes (`${'a}`), is not an expression and passes through unchanged. f-strings and template literals reject it instead; confarg treats a stray `${` in a value as text.
- An f-string inside an expression is scanned as an ordinary literal, which PEP 701's nested same-quote form (`f'{'a'}'`) defeats.
  That is moot: f-strings are outside the whitelist ([safety model](safety-model.md#safety-model)), and the mis-delimited body still fails to parse or to validate.

## Spelling a path

A dot and a constant subscript each spell one path segment: `${svc.web.host}`, `${svc['web']['host']}` and `${svc["web"].host}` read the same key and are the same dependency.
An integer subscript is a list index, `${servers[0].host}` or `${servers[-1].host}`.
The subscript is the only way to write a key that is no identifier: `${svc['web-1'].port}`, `${hosts['example.com']}`.
Precedents agree: in JavaScript `a.b` is `a['b']`, in jq `.foo` is shorthand for `.["foo"]`, and Jinja2 documents `foo.bar` and `foo['bar']` as the same lookup.
An anchor marker takes either spelling too, so `${.['web-1']}`, `${.[0]}` and `${::['web-1']}` read a sibling key, a sibling element and a root key ([reference anchoring](reference-anchoring.md#implementation-constraints)).

A list index has one spelling.
A segment is a string, so a string subscript reads an element too: `${xs['1']}` is `${xs[1]}`.
But only the spelling `str()` gives an integer is an index — `0`, `1`, `-1` — and `_list_index` is the one answer to "does this segment spell an index?".
`${xs['+1']}`, `${xs[' 1']}`, `${xs['1_0']}`, `${xs['01']}` and `${xs['-0']}` are `'+1' is not a valid index`, however the key is spelled, constant or computed, though `int()` parses each one.
`_step`, the one walk, asks it on a list, and `_segment_link` asks it to write an index as the integer subscript (`xs[-1]`, not `xs['-1']`).
The CLI's namedtuple positions draw the same line.
Precedents: JSON Pointer (RFC 6901) takes only `0|[1-9][0-9]*` as an array index, and jq refuses any string index into an array.

A name reads the key it is written as, or is refused.
Python NFKC-normalizes every identifier it parses (PEP 3131), so `${ﬁle}` (with the `ﬁ` ligature) or `${svc.ﬁle}` would read the key `file`, silently, even when the configuration holds both; a string is never normalized, so `${::['ﬁle']}` and `${svc['ﬁle']}` read the key as written.
`_parse_expression` therefore refuses a body that writes a name Python would read as another, as a body that does not parse: reference extraction skips it, mounting leaves it as written (it would otherwise unparse `ﬁle` as `file`), and validation reports it, naming both spellings and the subscript.
The rule covers every name, a callee (`ｍax(...)`) or a method (`.ｕpper()`) included, since the tokenizer sees them all the same way.
`_reads_as_written` is its one predicate, and the converse asks it too: `_path_to_ast` never spells such a segment with a dot.

Rejected: reading the name as written, recovering each identifier's token text after parsing.
JavaScript compares identifiers as written and JSONPath (RFC 9535) compares member names by code point, with no normalization, so `${ﬁle}` would read `ﬁle` there.
But the expression language would stop being Python exactly where a reader cannot see it: `ｍax(a, b)` would name no function, and every node carrying a name, a dot's included, would need its token found again by offset.
A refusal changes no answer Python gives, only declines one. jq makes the same call from the other side: its bare identifiers are ASCII, so any other key takes `.["ﬁle"]`.

`_expressions._attribute_chain` is the one answer to "which config path does this node read?".
Reference collection asks it for the dependency graph and evaluation asks it for the value, so a spelling can never be a dependency on one path and read another.
`_expressions._path_to_ast` is the converse, "which expression reads this path?": a dot where the segment is a name, a constant subscript elsewhere, and a first segment that is no name off the root marker (`::['web-1']`).
It spells the prefix of a mounted file and the path a dot run stands for ([reference anchoring](reference-anchoring.md#a-document-is-prefixed-once-by-its-whole-mount-path)).

A computed subscript (`${svc[k]}`) spells no path to the dependency graph: its key is only known once `k` is evaluated, so it is no dependency beyond the names it is computed from.
Evaluation knows the key, and reads it as the segment its constant spelling would be (`_key_segment`): a string is the key, an integer the list index, so with `k: web`, `${svc[k]}` is `${svc['web']}` — the same value, the same `Field 'svc.nope' not found` when it misses, the same `index 5 out of range`.
Evaluation asks `_attribute_chain` with its namespace, and the dependency graph without, so the two differ only in what syntax alone cannot know.
A key that spells no segment (a bool, a float) is Python's subscript alone.

Evaluation reads the path first and falls back on Python's subscript only where the walk stops at a value that is no dict or list (`_eval_path_or`): that is what lets `${name[0]}` index a string, and a value read as an object be indexed.
A dot falls back the same way, as the subscript of the name it spells, so `${svc[k].host}` reads what `${svc[k]['host']}` reads; it never reaches a Python attribute ([safety model](safety-model.md#a-dot-reads-a-key-never-an-attribute)).
A walk that misses inside a dict or a list reports its miss — `Field 'svc.nope' not found`, or `index 5 out of range` — rather than a `KeyError`, and indexes nothing: the walk answers every key their subscript does (next paragraph), and the base read whole would hold expressions the reference's dependencies never named.
The miss is named at the segment that missed, so `${a.nope.x}` reports `a.nope`; when the fallback fails too, the path's own miss is reported the same way.

An integer key is reached by its digits.
A dict key no string spells — `{0: x}`, which a caller's data or a YAML `!!int` tag can produce — is reached by a segment spelling that integer (`_list_index`) where the dict holds no key that is the text itself: `${m[0]}`, `${m['0']}`, and `${m[k]}` with `k` either `0` or `'0'`, all read it, as `${xs['1']}` reads a list element.
The path model's segments stay strings, as everywhere else in `_dictexpr` and on every channel: a flag, an env var and a file all write a `dict[int, …]` key as its text.
`_step`, the one walk, reaches the key, so the dependency graph names the position the scan names (`m.0` as `("m", 0)`) and the reference waits for exactly the expressions it reads; `key(m[0])`, a node anchor (`${.[0]}`) and the root (`${::[0]}`, which no fallback could index) reach it the same way.
A key equal to the integer is reached as Python's subscript reaches it, so `${m[1]}` reads a key `True` or `1.0`.

A dict holding both the text and such a key is refused, whichever way the segment is spelled: `Field 'm.0' is ambiguous: '0' could be either the key '0' or the key 0`.
The segment could name either entry, and construction refuses the dict too, under a `dict[int, …]` and an untyped node alike ([one value holds each key once](../pipeline/deep-merge.md#one-value-holds-each-key-once)), so no answer would be a built value.
A position the scan names is its key exactly, so an expression held under the key `'0'` of such a dict resolves: only what an expression spells is refused (`_step`'s `spelled`).

Precedent: OmegaConf's interpolation segments are text too, `${m.0}` reaches an integer key `0`, and it refuses a dict holding both `'0'` and `0` when the configuration is created; jq and JSON Pointer have text keys only.

Rejected:

- Waiting for the whole base a fallback reads: a reference whose path misses would wait for every expression below where its walk stopped.
  `${a[0].p}` inside `a` would be a cycle, two such references in one dict a false one (`q` waiting on `s`, `s` on `q`), and a typo inside its own struct (`${.name}`) a `CircularReferenceError` in place of `Field 'svc.name' not found`.
- Typed segments, `[0]` the integer key and `['0']` the text one (maintainer-chosen against).
  Every text channel writes a `dict[int, …]` key as text, so `${m[0]}` would miss whatever a file or a flag set and the spelling would depend on the channel; positions would also turn `str | int | ListOp` across the scan, the write-back, the typed reader and the typed merge's walk, which the CLI shares.
- The text key first: `${m[0]}` would read `'0'` of a dict holding both, and no path would reach the integer key.
- Only a key of type `int`: `${m[1]}` would not reach `True` and `1.0`, which Python's subscript reaches.

Some nodes spell no path at all: a base not rooted at a name (`${(a if c else b)['x']}`), or a key that is no segment (`${m[flag]}` with `flag: false`).
Their miss has no field to name, so it stays an `ExpressionEvalError`, worded the way a path's detail is: `Error in expression "${(a if c else b)['x']}": key 'x' not found`, or `index 5 out of range`, rather than Python's bare `KeyError` repr, `'x'` or `False`.
The expression is quoted as written, by `_eval_expr`, rather than by unparsing the base, whose tree has had its anchors resolved to absolute paths ([reference anchoring](reference-anchoring.md#implementation-constraints)).
Only a miss is reworded: a value that cannot be indexed keeps Python's own message (`'int' object is not subscriptable`), which says what went wrong.

The callee of a method call is no path at all: `${name.upper()}` evaluates `name` and calls the method on it, never reading a key `name.upper` ([safety model](safety-model.md#a-method-is-a-string-method)).

Rejected: runtime subscript first, path second.
`${m[0]}` would then mean the integer key while the dependency graph, which only sees syntax, recorded the path `m.0` — two answers to one spelling.
Path-first is also the order a dot follows.

Rejected, for a computed key: Python's subscript first, the path only to word its miss.
It gives one segment two answers: `${xs[k]}` with `k: "1"` would fail on an element `${xs['1']}` reads, a miss reported as `Field 'xs.1' not found` on a path that exists.
Precedents give a key one meaning however it is written: jq's `.[$k]` is `.["web"]` once `$k` is `"web"`, JavaScript's `a[k]` is `a["web"]`, and Jinja2's `StrictUndefined` raises the same `UndefinedError` for `foo[k]` as for `foo.bar`.

## A segment reads the key it means

A segment the node holds under no key it spells reaches the key the merge reads as one key with it (`MergeAt.key_identity`, [which keys are one key](../pipeline/deep-merge.md#which-keys-are-one-key)), so a reference reads what the type makes of a key, never the form one source left the node in.
With `class Pt(NamedTuple): x: int = 1; y: int = 2`, `pt: Pt = Pt(5, 6)` and `d: dict[Color, int]` (`RED = "red"`):

| Data | `${pt.y}` | `${pt[1]}`, `${pt[-1]}` | `${d.red}` |
|---|---|---|---|
| untouched default, laid `[5, 6]` | 6 | 6 | |
| `--pt.x 3`, keyed `{x: 3, y: 6}` | 6 | 6 | |
| `--d.RED 2` | | | 2 |

The engine knows no type, so its caller gives it a key reading (`KeyReading`, implemented by `_typed_read.TypedReading`), which `_step` asks only for a segment it found under no spelling of its own: one value holds each key once ([deep merge](../pipeline/deep-merge.md#one-value-holds-each-key-once)), so a key the segment spells is the one it means.
The reading steps to the node by the typed merge, as the value reader does: at a fixed-length list it gives the position `_types._fixed_position` reads, at a dict the one key of the same identity.
`_step` is the one walk, so the dependency graph names the key the data holds, and a reference waits for the expression it reads: `${pt[0]}` over `pt: {x: '${k}'}` depends on `pt.x`.
A key no type reads is matched by JSON's spelling, as the merge matches it; a key the merge keeps apart, `!!int 1` under a `dict[str, V]` and `'1'`, stays apart.

Rejected:

- Keying every fixed-length node in one form before resolution (the default layer laying `Pt(5, 6)` as `{x: 5, y: 6}`, a source's index re-keyed by name).
  A type-blind walk reads one spelling of the form it holds: `${pt[1]}` would still miss.
- Reading a fixed-length position by either spelling and a dict key by its spelling alone (maintainer's choice): the merge and a reference would read keys by two rules.
Precedents: Python's namedtuple reads `pt.y` and `pt[1]`, and Jinja reads both on it; OmegaConf reads a `Dict[Color, int]` entry as `${d.RED}` and `${d.red}`.

`${key(p)}` at a fixed-length position names it by its type, whatever spelled it in the data (`KeyReading.named`): a namedtuple position by its field name, `'r'` for `pair.r` set by `--pair.1.name`, and a fixed tuple's by its index, an `int` as a list element's.
A dict entry keeps the key the data holds: `--d.RED.name '${key(.)}'` gives `'RED'`, and `--d.red.name` `'red'`.
Rejected (maintainer's choice): the dump form of the key it reads as, `'red'` for both, which drops the spelling the source chose for a text no application is sure to want.

## A fixed-length node reads as its positions

A namedtuple or a fixed tuple read whole is the list of its positions, the form a file writes, whatever keys the data holds it by (`_typed_read._positions`): `${pt}` is `[3, 6]` under `--pt.x 3` as under `--pt.0 3`, and `v=${pt}` is `v=[3, 6]`.
A subtree read whole reads each such node below it the same way.
A node holding a pending op, a delete or a key naming no position, or leaving a position unset, is read as it stands, for construction to read or refuse.

Rejected (maintainer's choice):

- Reading it as it stands, a list or a dict by the spelling a source used.
- Reading it as the namedtuple object, as Jinja's `{{ pt }}` does: no other node that is no leaf is read as its object, a struct being read as its dict.

## A position is a sequence of segments

Inside resolution a position — where an expression sits, what a reference reads, how far a dot run climbs — is a tuple of segments (`_Path`), never a dotted string.
The scan names each expression by one, the dependency graph keys its nodes by them, `_anchor_prefix` drops segments from one, and the write-back walks one with `_step`, the walk evaluation reads with.
The file loader holds a node's position within its file the same way, for the clamp on dot runs ([reference anchoring](reference-anchoring.md#dots-are-clamped-at-the-file-root)).
A key holding a dot (`example.com`, which every format can spell as a quoted key) is then one segment like any other: `{"a.b": …}` and `{"a": {"b": …}}` are `("a.b",)` and `("a", "b")`, two nodes that cannot collide.
Joined to a dotted string and split again, they would be one node, a result would be written back to the wrong key, and a dot run would climb one level too many from inside such a key.

A segment is a key or an index, or a pending list op: an expression inside an item a list op still holds sits at `("servers", ListOp.APPEND, "0", "url")`, the op being the key the merged dict holds the item under ([deep merge](../pipeline/deep-merge.md#no-channel-types-an-op)).
`build()` applies most such ops before resolution, so the item is at `("servers", "0", "url")` by then ([below](#a-pending-list-op-is-read-as-its-list)); the op segment remains for an op left pending, and for `resolve_expressions` called on a merged dict directly.
The walk takes it as any dict key, so a node anchor reads through it (`${.host}` beside `url` reads `host` in the same item), and `_spell_path`, the one spelling of a position in a message, writes it as a file does (`servers.__append__.0.url`).
It is never a list index, and a path spells it as a constant subscript, which no source expression can write.

A dict key is a segment as the data holds it, so a segment is typed `Hashable`, in `_Path` as in the default layer's `DataPath`.
A YAML `!!int 0:` or a caller's `{0: …}` puts the integer in a position, a caller's dict a date or a tuple, and the walk reaches each as itself.
Typed as text, a segment would have the type checker vouch for what the code never guarantees, and a cast would hide each place a key is used as text: only text spells a list index (`_list_index`), which the type makes every caller ask.
A segment an expression spells (`_attribute_chain`) is text or an op, which a position's type holds.

The dotted form survives only in messages, `Field 'a.b' not found`, which a person reads and nothing parses back.
Precedents keep paths structured for the same reason: jq's `path()`, `getpath` and `setpath` work on arrays of keys (`["a.b"]`), and JSON Pointer (RFC 6901) escapes its separator inside a segment rather than let a key hold it.

## A pending list op is read as its list

An expression reads the list a pending op makes, never the op dict ([design decisions](../design-decisions/a-pending-list-op-is-applied-before-resolution.md#a-pending-list-op-is-applied-before-resolution)).
The default layer applies the ops over what lies below them before resolution wherever the type settles the node is a variable-length sequence (`_default_layer._over_nothing`), so most reach resolution as a list.
Two kinds hold ops while expressions resolve:

- A node whose base is an expression, which settles into its list once that expression has resolved (`resolve_expressions`' `settle` hook, [deep merge](../pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value)).
  A reference that crosses it by a data key, or reads it whole, depends on every expression below it (`_pending_prefixes` with `crossed`), so it is evaluated after the node settled.
  A path stepping through the op itself, which only an anchor spells from inside an item the op holds, reads that item and depends on nothing more.
- A node no type settles, an `Any` or a union with a fixed-length variant, which construction applies or refuses.
  A read crossing or reaching it is refused (`_read_through`, `MissingReferenceError.pending_list_ops`): the op dict is never handed out as the value, so `${len(a)}` is an error rather than the count of its keys.

## Referencing a whole subtree

A reference is a path, not a leaf selector: `_get_nested` returns whatever sits at that path, so `${db}` is as valid as `${db.port}` and substitutes the entire node — dict, list or scalar.
Every expression inside the node resolves first, so what is substituted holds no `${...}`; a node that holds the referencing expression itself is therefore a cycle ([resolution](resolution.md#a-reference-reads-everything-its-path-reaches)).

Value semantics, not identity.
Resolution finishes before construction begins ([pipeline](../pipeline/stages.md#the-pipeline)), so what a site references is raw data, never an object.
Construction then walks the resolved dict with no memo keyed by node identity, and two sites referencing one node yield two objects that are equal and not identical. confarg builds a value, not an object graph: sharing one instance between two fields is a dependency-injection concern and stays out of scope, which is the same boundary that keeps the library free of a container ([design decisions](../design-decisions/no-custom-types-required.md#no-custom-types-required)).

The substituted node is the live sub-dict, not a copy, unless it holds a leaf read as its object ([above](#a-typed-leaf-reads-as-its-object)), which is substituted as a copy.
`_get_nested` hands back the node itself, so after `resolve()` the referencing path and the referenced path are one dict.
`build()` hides that — it constructs from the dict and drops it — but the three-step seam ([pipeline](../pipeline/api-seams.md#public-api-seams)) exposes it: mutating `resolved["db"]` in place also mutates every path that referenced it, and, when no expression is written in `db`, the caller's own `data["db"]`, which resolution does not copy ([resolution](resolution.md#resolution-copies-only-what-it-writes)).
Copying on substitution would pay a deep copy per reference to protect a caller the seam does not invite (its documented use is to inspect and dump), so the aliasing stands as a limitation ([limitations](../limitations.md#expressions)) rather than a defect.

The class key travels with the node.
A referenced struct carries its `class` key along, and `_construct_struct_dispatch` honors a tag even on a non-union field ([types](../types/construction.md#union-construction)).
The referencing field's declared type therefore governs what is built: annotated with the tagged class it constructs, annotated with a leaf type it is a coercion error — `${db.port}` is the reference for a single field.
