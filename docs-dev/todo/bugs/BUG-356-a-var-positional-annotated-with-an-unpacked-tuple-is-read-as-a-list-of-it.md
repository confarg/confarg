---
filed: 2026-11-25
where:
  - src/confarg/_types.py::_variadic_member_type
  - src/confarg/_types.py::_init_defaults  # a fixed-length member has no empty default
effort: S
risk: low
impact: behavior
severity: minor  # refused with a confarg error; `*xs: int | str` reads the values
exotic: true  # a typing construct (PEP 646's unpacked tuple on *args) applications rarely write
introduced_by: [PR-5]  # feat: Initial version, which read every *args as list[T]
---

# BUG-356 — A `*args` annotated with an unpacked tuple is read as a list of it

PEP 646 lets `*args: *tuple[int, str]` (or `Unpack[tuple[int, str]]`) say that `args` is itself a `tuple[int, str]`, as PEP 692's `**kwargs: Unpack[TD]` says that `kwargs` is a `TD`.
`_types._variadic_member_type` reads the second as the member `TD` since FEAT-58, but still wraps the first in a list, `list[Unpack[tuple[int, str]]]`, whose item is an unsupported leaf: the struct route and the `args` of a `bind:` or `call:` both refuse every value.
Fix direction: read an unpacked tuple as the member itself, `tuple[int, str]`; a fixed-length one is then a required member, with no `[]` default from `_init_defaults`, and `*tuple[int, ...]` keeps one.
See [a variadic parameter is a member named by it](../../architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it).

Origin: latent since the initial version (PR-5), which read every `*args` as `List[T]` from its annotation, before PEP 646 gave the annotation another reading; FEAT-58 moved the rule into `_variadic_member_type` and made the `args` route read it too, so `bind:` meets the same refusal where it refused the name before.

```python
from dataclasses import dataclass

import confarg


class Pair:
    def __init__(self, *xs: *tuple[int, str]) -> None:
        self.xs = xs


@dataclass
class Config:
    pair: Pair


print(confarg.load(Config, argv=["--pair.xs", '[1, "a"]'], env={}).pair.xs)
# expected: (1, 'a')
# actual:   TypeCoercionError: Unsupported leaf type typing.Unpack[tuple[int, str]] at 'pair.xs[0]'
```
