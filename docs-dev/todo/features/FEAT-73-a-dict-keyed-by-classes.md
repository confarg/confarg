---
filed: 2026-11-25
where:
  - src/confarg/typedload/_coerce.py::_is_coercible_leaf  # `type[X]` is no key type
  - src/confarg/typedload/_construct.py::read_key
  - src/confarg/_typed_merge.py  # `key_identity`: two paths to one class are one key
  - src/confarg/_serialize.py::_serialize_dict  # the key written by `dotted_name`
effort: L
needs_design: true  # a key that is a dotted path, against argv's and the environment's `.` and `__` separators
risk: medium
impact: behavior
severity: minor  # refused loudly at build; a `dict[str, V]` imported by the application, or a list of pairs, is the workaround
---

# FEAT-73 — A dict keyed by classes: `dict[type[X], V]`

A `type[X]` field reads a class from its dotted path ([leaf coercion](../../architecture/types/leaf-coercion.md)), but a `type[X]` key does not: `dict[type[Number], int]` and bare `dict[type, int]` are refused with `Unsupported leaf type type[Number] at 'w'`, whatever the value, even an empty dict.
Met in kitzen, whose sinks might take a table from a measure's class to its writer, `writers: {mypkg.Text: {bind: mypkg.write_text}}`.

Reading one means a key read as a `type[X]` value is, the class checked against the bound, through every route a key takes:

- construction's `read_key`, and `key_identity` in the merge, so that two paths to one class, `pkg.Text` and its re-export `pkg.kinds.Text`, are one key;
- `dump()`, which writes the key with `dotted_name` and refuses one that does not import back, as it does for a `type[X]` value ([dotted imports](../../architecture/types/dotted-imports.md#a-dotted-path-is-written-only-when-it-imports-back));
- argv and the environment, where the open design is: the key is a dotted path, so `--w.mypkg.Text` reads as three segments, where a file's `w: {mypkg.Text: …}` is one ([a position is a sequence of segments](../../architecture/expressions/values-and-references.md#a-position-is-a-sequence-of-segments)).
  Whether argv can address a key holding a dot at all today is unchecked *(inferred)*.

Precedents: none found for reading such a key from text *(inferred)*; in code, `functools.singledispatch`'s registry and `copyreg.dispatch_table` are mappings keyed by classes.
It adds a key kind to what confarg reads, so it stays on the board under the surface freeze unless the maintainer names it.
