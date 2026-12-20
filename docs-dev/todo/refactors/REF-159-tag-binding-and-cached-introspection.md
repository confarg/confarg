---
filed: 2026-12-15
where:
  - src/confarg/_naming.py::named_variant
  - src/confarg/_default_layer.py::_tagged_variant
  - src/confarg/_default_layer.py::_struct_built_from
  - src/confarg/_types.py::_init_fields
  - src/confarg/_types.py::_namedtuple_fields
  - src/confarg/_types.py::_typeddict_optional_keys
effort: S
risk: low
impact: none
severity: trivial
---

# REF-159 — Which struct a tag binds, and cached introspection, are spelled several times

The change has two parts.

- Several places decide which struct a class tag binds: `_naming.named_variant`, `_naming._reading`, `_default_layer._tagged_variant`, `_default_layer._struct_built_from` (its docstring calls it a mirror of construction's dispatch) and construction's union by tag.
  Construction decides it once, in `_construct._tagged_class` and `_construct._build_tagged`; the others call them.
  They differ only in which refusal they report, so each keeps that part.
- `_namedtuple_fields`, `_init_fields` and `_typeddict_optional_keys` each come as three functions: a public reader, a cached annotated reader and a fallback.
  One decorator replaces the three `try`/`except` wrappers, and [introspection is cached per class](../../architecture/types/introspection.md#introspection-is-cached-per-class) still holds.

Step 9 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps), together with REF-98: 32 to 47 code lines.
