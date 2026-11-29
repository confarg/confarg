---
filed: 2026-10-03
where:
  - docs/reference.md  # the language reference FEAT-66 adds beside it holds the section
  - docs/how-to/derived-values.md  # says `len` "is part of the expression whitelist" and links nowhere
effort: S
risk: low
impact: none
severity: minor
---

# FEAT-26 — The expression whitelist is not documented for users

No user-facing page says what a `${...}` may contain.
The README and Tutorial 22 show `int(...)` and arithmetic, and the derived-values how-to says `len` "is part of the expression whitelist", but the whitelist itself appears nowhere.
A user learns each rule from an `UnsafeExpressionError`.
The content exists, for maintainers, in [safety-model.md](../../architecture/expressions/safety-model.md#safety-model).

Placement: the recorded plan makes this ticket the expressions section of the one-page language reference ([the value-proposition plan], item 2, and [FEAT-66]).
That supersedes the earlier "README's expressions section or Tutorial 22".
Precedents: Jinja2, CEL and simpleeval each document their callable set in their user docs.

## The whitelist as the code defines it

Read from `src/confarg/dictexpr/_expressions.py` (`_SAFE_FUNCTIONS`, `_PATH_FUNCTIONS`, `_SAFE_METHODS`, `_ALLOWED_NODES`, `_BINOP_MAP`, `_UNARYOP_MAP`) and run with `confarg.load` on `s: str = "  Hello, World "`, `n: float = -2.5`, `k: int = 3`, `names: list[str] = ["a", "b"]`, each expression given as the value of a field of type `Any`.

Free functions, `_SAFE_FUNCTIONS`, only as a callee (a bare `${max}` reads a key named `max`, BUG-120):

| Entry | Expression | Value |
|---|---|---|
| `abs` | `abs(n)` | `2.5` |
| `min` | `min(k, 5)` | `3` |
| `max` | `max(k, 5)` | `5` |
| `round` | `round(2.567, 1)` | `2.6` |
| `ceil` | `ceil(n)` | `-2` |
| `floor` | `floor(n)` | `-3` |
| `str` | `str(k)` | `'3'` |
| `int` | `int(n)` | `-2` |
| `float` | `float(k)` | `3.0` |
| `bool` | `bool(k)` | `True` |
| `len` | `len(names)` | `2` |

Path function, `_PATH_FUNCTIONS`, called on the path its argument spells, never on a value (one positional argument that is a name, a dot run, a root marker or a chain of dots and constant subscripts):

| Entry | Expression | Value |
|---|---|---|
| `key` | `name: ${key(.)}` under `hosts.web` and `hosts.db` | `name='web'` and `name='db'` |

String methods, `_SAFE_METHODS`, only on a string receiver (`${n.upper()}` on a float is refused: `Method 'upper' is called on float -2.5; it is allowed only on a string`, BUG-122):

| Entry | Expression | Value |
|---|---|---|
| `upper` | `s.upper()` | `'  HELLO, WORLD '` |
| `lower` | `s.lower()` | `'  hello, world '` |
| `strip` | `s.strip()` | `'Hello, World'` |
| `split` | `s.split(',')` | `['  Hello', ' World ']` |
| `replace` | `s.replace('l', 'L')` | `'  HeLLo, WorLd '` |
| `startswith` | `s.startswith('  H')` | `True` |
| `endswith` | `s.endswith('x')` | `False` |
| `join` | `','.join(names)` | `'a,b'` |

Operators and nodes, `_ALLOWED_NODES`: constants (`None` included), names, `.attr` and `[...]` reading a key or an index, `+ - * / // % **` (`k + 1` is `4`, `k / 2` is `1.5`, `k // 2` is `1`, `k % 2` is `1`, `k ** 2` is `9`), unary `+ - not` (`-k` is `-3`, `not k` is `False`), `== != < <= > >=` (`k >= 3` is `True`), `and`, `or` (`k < 1 or k > 2` is `True`), and `a if c else b` (`k if k > 2 else 0` is `3`); a subscript reads a key or an index (`names[-1]` is `'b'`, `s[0]` is `' '`).

Refused as `UnsafeExpressionError`, each run: keyword arguments (`max(k, key=1)`: `Disallowed construct: keyword`), list, dict and tuple literals (`[1,2]`, `{'a':1}`, `(1,2)`), slices (`names[0:1]`), comprehensions (`[x for x in names]`), lambdas, f-strings, `in` and `is` (`'a' in names`), bit operators and `~` (`k & 1`, `~k`), any other function (`sum(names)`: `Function 'sum' is not allowed`), any other method (`(k).bit_length()`), a call on a call (`abs(1)(2)`: `Indirect function calls are not allowed`), an attribute starting with `__` (`s.__class__`), and a name Python would normalize (BUG-132).
A function name outside a call is a key: `${len.a}` and `${max}` raise `MissingReferenceError: Field 'max' not found: 'max' is a function only when called, as in max(...)`.

Not on the ticket's first list: `key`, which Tutorial 23 and the glossary already teach.

## The path spelling

The path spelling is just as undocumented: no user page shows a subscript (`${svc['web-1']}`, `${servers[0].host}`, `${::['web-1']}`), though it is the only way to read a key that is no identifier, and the `UnsafeExpressionError` for a name Python would normalize (`${ﬁle}`, BUG-132) points the user at it ([values-and-references.md#spelling-a-path](../../architecture/expressions/values-and-references.md#spelling-a-path)).
Run: `${svc.web-1.host}` is `UnsafeExpressionError: ... Invalid syntax`, where `${svc['web-1'].host}` reads the key.
