# A callback Protocol reads as a Callable

A Protocol whose only member is a `__call__` method is a Callable whose expected signature is `__call__`'s without its receiver (FEAT-2): every Callable spec reaches it, and each resolved value — a function, a partial, an instance — goes through the [call-shape check](../callables.md#a-callable-is-checked-by-its-call-shape).

```python
class Scorer(Protocol):
    def __call__(self, x: int, *, scale: float = 1.0) -> float: ...
```

| `f: Scorer` | value |
|---|---|
| `pkg.linear` | the function |
| `pkg.unary`, taking no `scale` | refused: `keyword 'scale' is passed, and no parameter takes it` |
| `{bind: pkg.linear, args: {scale: 3}}` | `partial(linear, scale=3.0)` |
| `{class: pkg.Weighted, w: 3}` | the instance, which defines a conforming `__call__` |
| a bare class path `pkg.Weighted` | a factory, refused where `__call__`'s return annotation says its instances are not what it returns |
| dump of a function value | its dotted path |

A Protocol with any other member beside `__call__` stays struct-like ([a class conforms to a Protocol by its members](a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members)): a function has no `label`.
So does one declaring `__call__` as data — annotated (`__call__: int`), a property, `None` — since it declares no call to check a value against: a class key builds it, as any struct-like Protocol.

Two predicates move together, since `_KIND_ORDER` asks `STRUCT` before `CALLABLE`: `_types._is_plain_class` answers `False` for a callback Protocol, and `_types._is_callable` answers `True`, both reading `_conformance.protocol_members(...).is_callback`.
`_types._expected_call_signature` answers `__call__`'s signature, and `_callable._unproducible_return` reads `__call__`'s return annotation.
A callback Protocol holds what a Callable holds, anything callable.

Rejected: **struct-like only**, which refuses a function a type checker accepts, so the more precise annotation would be the harder one to configure.
Precedent: jsonargparse takes a function for a Protocol only when `__call__` is its single member; PEP 544 presents callback Protocols as `Callable`'s richer spelling.
