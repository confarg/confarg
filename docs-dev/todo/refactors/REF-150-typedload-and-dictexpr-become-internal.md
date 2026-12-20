---
filed: 2026-12-15
where:
  - src/confarg/typedload/
  - src/confarg/dictexpr/
  - tests/typedload/
  - tests/dictexpr/
effort: M
risk: low
impact: none  # neither package is documented, so they are not part of the surface (decided 2026-12-14)
severity: trivial
---

# REF-150 — `typedload` and `dictexpr` become internal packages

`confarg.typedload` and `confarg.dictexpr` both declare an `__all__`, but no page documents them, and neither is a layer on its own: `typedload._construct` imports the callable, cast and merge modules, and they import it back.
Rename them `confarg._typedload` and `confarg._dictexpr`.
Delete the `__init__` wrappers (`coerce`, `construct`, `contains_expression`, `escape_expressions` and the re-exported exceptions), so that callers import the implementation modules directly.
The exception classes stay public in `confarg.exceptions`.
The tests that reach these packages become tests of internals: move them to the new layout and rewrite against `confarg.load` or `confarg.build` the ones that assert user-visible behaviour.

Step 1 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): about 35 code lines.
