---
filed: 2026-12-09
where:
  - src/confarg/_default_layer.py::settle_pending
  - src/confarg/_default_layer.py::refusal_below
  - src/confarg/_api.py
effort: S
risk: low
impact: none  # an error is worded as the one construction raises; nothing that builds changes
severity: minor  # an error is raised either way, the miss naming the field; the class key is the workaround
exotic: true  # three advanced features meeting: a union set by an expression, patched on top, and a reference below it
introduced_by: [BUG-357]  # a gap the fix left: the settle walk records the union, and nothing reads the record
---

# BUG-367 — A union undecided once settled hides its refusal behind a miss

[A reference below an undecided union reports its refusal](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#a-reference-below-an-undecided-union-reports-its-refusal): `${db.port}` beside `db: {}` under `Sqlite | Postgres` raises the `AmbiguousUnionError` construction raises, the miss as its cause.
A union whose node is an expression with a patch over it, `db: '${src}'` and `--db.path-`, holds an expression when the defaults are laid, so it is not recorded then, by the deferral rule.
Resolution settles it into `{}` (`settle_pending`), and the settle walk's `_matched_variant` does record it as undecided, but into a `_Walk` that `settle_pending` creates and nothing reads.
So the miss below it stays a bare `MissingReferenceError`.
Fix direction: let `refusal_below` see the unions the settle walk records, for example by having `settle_pending` return its walk's `undecided` beside the settler.
If it is not fixed, the dead list should go: `settle_pending` can run its walk without recording.

Origin: BUG-357 added `_Walk.undecided` and `refusal_below`, reading only `lay_defaults`' record.
`settle_pending` already built its own `_Walk` for `_node`, and the new recording ran there too, unread.
Before BUG-357 every reference below an undecided union missed, so this is a gap the fix left, not a regression.

```python
import dataclasses
import tempfile
from pathlib import Path

import confarg


@dataclasses.dataclass
class Sqlite:
    path: str = "db.sqlite"


@dataclasses.dataclass
class Postgres:
    host: str = "localhost"
    port: int = 5432


@dataclasses.dataclass
class Cfg:
    src: dict[str, str] = dataclasses.field(default_factory=dict)
    db: Sqlite | Postgres = dataclasses.field(default_factory=Sqlite)
    label: str = ""


d = Path(tempfile.mkdtemp())
for name, yaml, argv in [
    ("settled", "src: {}\ndb: '${src}'\nlabel: '${db.port}'\n", ["--db.path-"]),
    ("plain", "db: {}\nlabel: '${db.port}'\n", []),
]:
    f = d / f"{name}.yaml"
    f.write_text(yaml, encoding="utf-8")
    try:
        confarg.load(Cfg, files=[f], argv=argv, env={})
    except Exception as e:
        print(name, "->", type(e).__name__, ":", str(e).splitlines()[0])
# expected: settled -> AmbiguousUnionError, as plain
# actual:
# settled -> MissingReferenceError : Field 'db.port' not found in configuration
# plain -> AmbiguousUnionError : Ambiguous union at 'db': cannot distinguish between Sqlite, Postgres.
```
