---
filed: 2026-12-19
where:
  - src/confarg/cli/_spec.py::_get_field_docstrings
  - src/confarg/cli/_spec.py::_struct_doc
  - docs-dev/architecture/cli-adapters/framework-specifics.md
effort: M
risk: low  # help text only; nothing it reads reaches a merged value
impact: behavior
severity: minor  # no error; the field's prose is missing from its flag and misplaced in the group's description
needs_design: true  # which docstring styles, whether the section leaves the group text, and whether a parser becomes a dependency
---

# FEAT-79 — A Google-style `Attributes:` section gives its fields no flag help

A flag's help is `FieldMeta.help`, else the attribute docstring, the string literal after the field ([help text is format-neutral](../../architecture/cli-adapters/framework-specifics.md#help-text-is-format-neutral)).
A class documenting its fields in a Google-style `Attributes:` section, as the integration example's `Resources` does, gives its flags no help, and the section is flattened into the group's description:

```text
resources:
  Server resources. Attributes: cpu_count: CPU count. memory_gb: Memory (in
  GB) max_heap_size_mb: Maximum heap size (in MB)

  --resources.cpu_count INT
  --resources.memory_gb INT
  --resources.max_heap_size_mb INT
```

The user documentation never says which docstring form is read, so the example is the only guidance an application gets, and it shows the form that does not work.

The design pass decides which styles are read (Google `Attributes:`, NumPy, reST `:ivar:`), whether the section is cut from the group's description once its entries move to the flags, which source wins when a field has both, and whether to parse by hand or take a dependency, confarg having none at runtime (comparison.md).
Precedents: jsonargparse and tyro read a class docstring's field sections through docstring-parser _(inferred)_; simple-parsing reads attribute docstrings and comments _(inferred)_.
If the answer is to read attribute docstrings alone, the example is rewritten with them and the user documentation says so.
