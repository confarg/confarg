---
filed: 2026-12-06
where:
  - src/confarg/typedload/_coerce.py::_LEAF_COERCIONS  # `Path: Path`, and `Path("")` is `Path(".")`
effort: S
needs_design: true  # whether an empty token at a Path is refused, kept, or read as "."
risk: low
impact: behavior  # an empty value that built "." would be refused
severity: minor  # Python's own reading of an empty path; whether it is wrong is the design pass
introduced_by: [PR-5]  # the initial version coerced a token to a Path by calling Path on it
---

# BUG-365 — An empty value at a `Path` field builds the current directory

`--out ''` and `APP_OUT=` at an `out: Path` field build `Path('.')` without a word, because a token is coerced by calling `Path` on it and `Path('')` is `Path('.')`.
An empty value is how a compose file or a shell script clears a variable, so an output path silently becomes "here".
Fix direction: decide whether an empty token is refused at a `Path`, as it is at an `int`, or kept as Python reads it; compare click's `Path` type and pydantic's, and how `Path | None` reads the empty string, which leaf coercion counts as a none word for a `None` target ([leaf coercion](../../architecture/types/leaf-coercion.md#leaf-coercion)).

Origin: latent since the initial version (PR-5), whose parsers coerced a token to a `Path` by calling `Path` on it *(inferred: from the initial version's sources, which call `Path(` in their parsers; its reproduction was not re-run)*.

```python
from dataclasses import dataclass
from pathlib import Path

import confarg


@dataclass
class C:
    out: Path = Path("build")


print(confarg.load(C, argv=["--out", ""], env={}).out)
print(confarg.load(C, argv=[], env={"APP_OUT": ""}, env_prefix="APP_").out)
# expected: a refusal, or a reading the documentation states
# actual:   .
#           .
```
