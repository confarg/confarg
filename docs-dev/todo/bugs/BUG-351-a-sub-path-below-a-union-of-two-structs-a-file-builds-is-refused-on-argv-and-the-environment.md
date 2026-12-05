---
filed: 2026-11-14
where:
  - src/confarg/typedload/_construct.py::_refined  # keeps the candidates whose field types take the values, all where none does
  - src/confarg/typedload/_construct.py::_value_matches_type  # a token matches `str` and `int` alike, a file's `5` only `int`
effort: M  # one predicate, but the answer is read by every channel and the dump's `_needs_tag`
risk: high  # the structural match is shared by every channel; a mistake is silent in all of them
impact: behavior  # a refusal becomes a build
severity: minor  # a loud refusal with a workaround: the `class` key, or `--v.class` beside the flag
blocked_by: [Q-13]  # options B, C and D refuse the file's spelling too, which would make a fix here the opposite of the answer
introduced_by: [PR-5]  # the initial version's `_value_matches_type`, whose `str` branch takes any string
---

# BUG-351 — A sub-path below a union of two structs a file builds is refused on argv and the environment

Under `v: Port | Name`, two dataclasses each with one field `value`, typed `int` and `str`, a file's `v: {value: 5}` builds `Port(value=5)`: the structural match keeps both variants by their keys, then refines by value types, and the integer `5` is no `str`.
The same value from argv (`--v.value 5`) or the environment (`APP_V__VALUE=5`) is a text token, which the refinement reads as an `int` and as a `str` alike, so both variants stay and the union is refused as ambiguous.
A channel disagreeing with another over the same logical value is what [cross-channel parity](../../architecture/invariants.md#cross-channel-parity) forbids, and the matching rule for a token (`a union ranks every value`) is not applied here: a token rank-picks `int` over `str` for a scalar union, but not for a struct's field.
The workaround is the class key: `--v.class` naming `Port`, or `class: …` in the environment.

A fix direction under the status quo is to let `_refined` rank a token's matches as [a union ranks every value](../../architecture/design-decisions/a-union-ranks-every-value.md#a-union-ranks-every-value) does, which makes argv and the environment build `Port(value=5)` as the file does *(not prototyped)*.
That is the opposite of what the decision in [Q-13](../questions/Q-13-where-should-a-union-stop-picking-a-variant-and-refuse.md) may settle: its row 3 is this case, and options B, C and D refuse it on every channel, the file included.
The ticket waits for the answer, then either fixes the token side or refuses the file side.
It is nowhere in [limitations.md](../../architecture/limitations.md) nor in the union notes as a recorded decision: Q-13's own text lists it as a bug to file under the status quo.

Origin: latent since the initial version (PR-5), whose `_value_matches_type` already answered `str` for any string (`isinstance(value, str)`) and `int` for a token that parses as one, to refine a structural match by value types.
It was written for files, where a value is typed, and a token (`_StrToken`, a `str`) was handled by the `bool`, `int` and `float` branches only, so a `str` field takes every token.
No later revision decided the case: BUG-107 and BUG-253 reshaped the callers and the scalar lookup, without changing what a token matches.

```python
from dataclasses import dataclass

import confarg
import confarg.exceptions


@dataclass
class Port:
    value: int


@dataclass
class Name:
    value: str


@dataclass
class Config:
    v: Port | Name


def show(label, fn):
    try:
        print(f"{label}: {fn()!r}")
    except confarg.exceptions.ConfargError as e:
        print(f"{label}: {type(e).__name__}: {str(e).splitlines()[0]}")


show("file", lambda: confarg.build(Config, {"v": {"value": 5}}))
show("argv", lambda: confarg.load(Config, argv=["--v.value", "5"], env={}))
show("env ", lambda: confarg.load(Config, argv=[], env={"APP_V__VALUE": "5"}, env_prefix="APP_"))

# expected: Config(v=Port(value=5)) on all three lines
# actual:   file: Config(v=Port(value=5))
#           argv: AmbiguousUnionError: Ambiguous union at 'v': cannot distinguish between Port, Name.
#           env : AmbiguousUnionError: Ambiguous union at 'v': cannot distinguish between Port, Name.
```
