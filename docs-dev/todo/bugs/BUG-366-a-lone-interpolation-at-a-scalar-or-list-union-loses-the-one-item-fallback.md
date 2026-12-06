---
filed: 2026-12-06
where:
  - src/confarg/typedload/_construct.py::_construct_union_leaf  # the `_UnionSeqToken` one-element-list fallback
  - src/confarg/dictexpr/  # resolution gives back a plain `str` for a string holding an expression or an escape
effort: M  # where the token's subclass is dropped, and whether resolution keeps it or construction stops needing it
risk: medium
impact: behavior  # a refused value starts building a one-item list
severity: minor  # refused loudly; `--p '["a-${name}"]'` spells the list
introduced_by: [PR-78]  # the fallback reads the token's subclass, which resolution never kept
---

# BUG-366 — A lone interpolation or escape at a scalar-or-list union loses the one-item fallback

`--p hello` builds `['hello']` at a `bool | list[str]` field, through the fallback `_UnionSeqToken` grants a lone token no scalar variant takes ([unions with sequence variants](../../architecture/cli-parsing/token-consumption.md#unions-with-sequence-variants)).
`--p 'a-${name}'` and `--p '$${x}'` are refused instead (`Cannot coerce str 'a-n' to bool | list[str]`), and `APP_P` reads them the same way now that a variable is a run of one token.
Resolution gives back a plain `str` for a string holding an expression or an escape, so construction no longer sees the `_UnionSeqToken` that allows the fallback (observed: `type(resolve(C, merge(C, argv=["--p", "a-${name}"]))["p"])` is `str`, where it stays `_UnionSeqToken` for `hello`).
Fix direction: keep the token's subclass across interpolation and unescaping, as `dictexpr._map_strings` keeps it across a rewrite, or check that a plain `_StrToken` read from text loses nothing else the same way.

Origin: introduced by PR-78, which added the fallback and keyed it on the token's subclass; interpolation already built a plain `str`, so a lone token holding an expression never reached it.

```python
from dataclasses import dataclass

import confarg


@dataclass
class C:
    p: bool | list[str] = False
    name: str = "n"


for token in ("hello", "a-${name}", "$${x}"):
    try:
        print(confarg.load(C, argv=["--p", token], env={}).p)
    except confarg.exceptions.ConfargError as e:
        print(str(e).splitlines()[0])
# expected: ['hello'], ['a-n'], ['${x}']
# actual:   ['hello']
#           Cannot coerce str 'a-n' to bool | list[str] at 'p'
#           Cannot coerce str '${x}' to bool | list[str] at 'p'
```
