---
filed: 2026-11-13
where:
  - src/confarg/cli/_build.py::_scalar_cast_types_in_union
  - src/confarg/cli/_build.py::_union_field_specs
effort: S
risk: low
impact: behavior  # the help line of --u.int changes from a cast to the dict's entry
severity: minor  # a wrong help line; every front-end writes the dict entry the flag spells
introduced_by: [PR-91, BUG-94]  # PR-91 registered casts on a union with a sequence variant, BUG-94 (PR-367) on one of a lone scalar beside a dict
---

# BUG-344 — A cast word a dict variant holds as a key is described as a cast

On a union holding a `dict` beside scalars, the adapters register a force-cast flag for each scalar the union holds, `--u.int` on `u: int | dict[str, int]` and `--w.str` on `w: str | list[str] | dict[str, str]`, and describe it as "Force 'int' type for 'u' (bypasses the stealing rule)".
Every front-end reads the word as the dict's key instead, since a real member wins over a cast word ([real field wins](../../architecture/cli-parsing/casts-and-reserved-words.md#real-field-wins), `_parse_cli._segment_names_real_field`): `--u.int 5` builds `u={'int': 5}`, on vanilla and the four adapters alike.
BUG-342 made registration ask that rule for a struct variant's member, in the struct arm of `_union_field_specs` only; the sequence arm and the leaf-union arm still register every scalar `_scalar_cast_types_in_union` lists ([union, inheritance and cast flags](../../architecture/cli-adapters/union-inheritance-and-cast-flags.md#union-inheritance-and-cast-flags)).
Fix direction: move the filter into `_scalar_cast_types_in_union`, so every arm offers only the casts the real-field rule leaves as casts; the dict's entry is then registered when typed, as any dict key is.

Origin: PR-91 added the cast flags to a union with a sequence variant (`--w.str`), and BUG-94 (PR-367) offered a union exactly the scalars it holds, which gave a lone scalar beside a dict one (`--u.int`); neither asked the real-field rule, which already read a union's dict key as a member.
Latent in each since it was written.

```python
from dataclasses import dataclass

import confarg
from confarg.cli.argparse import make_parser


@dataclass
class Cfg:
    u: int | dict[str, int] = 0
    w: str | list[str] | dict[str, str] = ""


parser = make_parser(Cfg, argv=["--help"])
for action in parser._actions:
    if action.option_strings[0] in ("--u.int", "--w.str"):
        print(action.option_strings[0], "help:", action.help)
print(confarg.load(Cfg, argv=["--u.int", "5", "--w.str", "x"]))
# expected: --u.int and --w.str described as the dict's entries 'int' and 'str', which every front-end writes
# actual:
# --u.int help: Force 'int' type for 'u' (bypasses the stealing rule).
# --w.str help: Force 'str' type for 'w' (bypasses the stealing rule).
# Cfg(u={'int': 5}, w={'str': 'x'})
```
