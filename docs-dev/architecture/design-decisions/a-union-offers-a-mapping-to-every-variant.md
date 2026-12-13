# A union offers a mapping to every variant

A union keeps reading a mapping the way it has since PR-5: every value is offered to every variant, the class key first, then structural matching (keys, then value types), then a fallback trying each struct, then the leaf rungs.
No union is made tagged-only, and no untagged mapping is refused for the sole reason that two variants could read a mapping.
A cell of this matrix that misbehaves is fixed on its own, as a bug against this rule, never by narrowing what a union reads (maintainer's choice, Q-13, 2026-11-28).

The cases the question ran, with what they build:

| Value | Union | Builds |
|---|---|---|
| `db: {host: db1}`, `--db.host db1` | `Sqlite \| Postgres` | `Postgres(host='db1', port=5432)` |
| `job: {name: build}`; `job: {owner: ops}` | `Job \| dict[str, str]` | `Job(name='build', retries=0)`; `{'owner': 'ops'}` |
| `store: {path: x.db}`; `store: memory` | `Sqlite \| str` | `Sqlite(path='x.db')`; `'memory'` |
| `db: {}` | `Sqlite \| Postgres` | `AmbiguousUnionError … Sqlite, Postgres` |
| `ab: {class: AB, a: 1}`, `AB(A, B)` | `A \| B` | `AmbiguousUnionError`, [BUG-300](../../todo/bugs/BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md) |

## Why

- **No configuration changes.**
  The README's Unions section, tutorial 6 (`--dbpath` builds `SQLiteConfig`) and tutorial 8's discriminator pattern (a `Literal` field) keep working, and so does `Job | dict[str, str]`, which a tagged-only rule would have to refuse or redefine.
- **The cells the question counted are fixed one by one.**
  Each has, or gets, its ticket: a reference missing a default below a union a structural match decides (BUG-357, fixed: [a field default is the base layer](a-field-default-is-the-base-layer.md#tier-1-defaults-read-without-running-code)), a token matching two struct variants a file's value tells apart (BUG-351, fixed: [a struct match reads a value as the union of its field types](a-struct-match-reads-a-value-as-its-field-types-union.md#a-struct-match-reads-a-value-as-the-union-of-its-field-types)), a tag's later binding typed by the first ([BUG-331](../../todo/bugs/BUG-331-a-tags-later-binding-reads-a-key-as-the-first-binding-types-it.md)), and a tag two variant classes admit (BUG-300).

Precedent: pydantic's default "smart" union mode and jsonargparse 4.53 offer the value to every variant too; msgspec, cattrs, OmegaConf and tyro refuse an untagged union of structs, at the type or at the value (run for the question, on 3.12).

## Rejected

- **Untagged only where the shapes are disjoint** (Q-13's B): two variants reading a mapping need the class key.
  It removes the structural match and the fallback, about 170 lines, and the default layer would always know the variant; but it stops loading the README's first union example and both tutorials, and leaves `Job | dict` and `Box[bool] | Box[int]` with no value that builds them.
- **B's refusals with a keys-only match kept** (Q-13's C): keeps the README and the tutorials, drops the value-type refinement and the fallback, about 90 lines.
  Rejected with B: every cell it closes can be fixed under the status quo without changing what any configuration builds.
- **Tagged unions only** (Q-13's D): B, plus a struct beside a scalar needs the key, as tyro's subcommands do.

## What it costs

Each new cell is decided on its own, which is the stream of union tickets the question set out to stop; the [generated differential suite](../testing.md#the-differential-suite) is what searches for them now, rather than the next fix beside them.
