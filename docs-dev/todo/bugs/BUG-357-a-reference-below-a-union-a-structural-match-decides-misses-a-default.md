---
filed: 2026-11-28
where:
  - src/confarg/_default_layer.py::_union  # lays nothing below a union a structural match decides
effort: M  # the default layer must follow the variant construction picks, whose match today also reads value types
risk: high  # the default layer is the base every pending patch applies over
impact: behavior  # a refusal becomes a build
severity: minor  # a loud MissingReferenceError, worked around by the class key
introduced_by: [FEAT-37]  # the base layer left out "a union a structural match decides" from its first version
---

# BUG-357 — A reference below a union a structural match decides misses a default

Under `db: Sqlite | Postgres`, `--db.host db1` builds `Postgres(host='db1', port=5432)`, but `${db.port}` beside it is a `MissingReferenceError`: the default layer lays nothing below a union a structural match decides ([a field default is the base layer](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer)), so the reference finds no `port` where the built value holds `5432`.
With the class key, `--db.class …Postgres`, the default layer lays `Postgres`'s defaults and the reference reads `'port 5432'`.
A reference reads the built value ([a typed leaf reads as its object](../../architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object)), so the two must agree.

This is row 2 of the question answered in [a union offers a mapping to every variant](../../architecture/design-decisions/a-union-offers-a-mapping-to-every-variant.md#a-union-offers-a-mapping-to-every-variant): under the status quo it stays a cell to fix on its own.
Fix direction *(not prototyped)*: the default layer lays the variant construction selects; the match reads the values too, ranked at the candidates' field types ([a struct match reads a value as the union of its field types](../../architecture/design-decisions/a-struct-match-reads-a-value-as-its-field-types-union.md#a-struct-match-reads-a-value-as-the-union-of-its-field-types)), so the layer must ask the same decision-maker construction asks, over the merged data.

Origin: latent since FEAT-37, which introduced the base layer and listed "a union a structural match decides" among the nodes where the class to build is not certain, so nothing is laid below.

```python
from dataclasses import dataclass, field

import confarg
import confarg.exceptions


@dataclass
class Sqlite:
    path: str = "db.sqlite"


@dataclass
class Postgres:
    host: str = "localhost"
    port: int = 5432


@dataclass
class C:
    db: Sqlite | Postgres = field(default_factory=Sqlite)
    label: str = ""


for argv in (
    ["--db.host", "db1", "--label", "port ${db.port}"],
    ["--db.class", "__main__.Postgres", "--db.host", "db1", "--label", "port ${db.port}"],
):
    try:
        c = confarg.load(C, argv=argv, env={})
        print(argv[:2], "->", c.db, repr(c.label))
    except confarg.exceptions.ConfargError as e:
        print(argv[:2], "->", type(e).__name__, e)

print(confarg.load(C, argv=["--db.host", "db1"], env={}).db)

# expected: both builds give label 'port 5432', as the built db.port is 5432
# actual:   ['--db.host', 'db1'] -> MissingReferenceError Field 'db.port' not found in configuration
#           ['--db.class', '__main__.Postgres'] -> Postgres(host='db1', port=5432) 'port 5432'
#           Postgres(host='db1', port=5432)
```
