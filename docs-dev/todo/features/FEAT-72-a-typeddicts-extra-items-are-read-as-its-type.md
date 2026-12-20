---
filed: 2026-11-25
where:
  - src/confarg/_types.py::_typeddict_keys
  - src/confarg/_typedload/_holding.py::_typeddict_holds
  - src/confarg/_typedload/_construct.py::_construct_struct  # an undeclared key refused
  - src/confarg/_parse_cli.py::_member_names  # a name below the node no struct member lists
effort: M
needs_design: true  # a struct node taking any name as a dict does: the walk, registration and the merge
risk: medium
impact: behavior
severity: minor  # refused loudly, never against the annotation; a dict[str, X] field beside it is the workaround
---

# FEAT-72 — A TypedDict's `extra_items` are read as its type

PEP 728 (`typing` from 3.15, `typing_extensions` before) lets `class Labels(TypedDict, extra_items=str)` say that any key it does not declare holds a `str`.
confarg reads every TypedDict closed ([a TypedDict is a struct of its keys](../../architecture/design-decisions/a-typeddict-is-a-struct-of-its-keys.md#every-typeddict-reads-closed)), so `labels: {team: core, tier: gold}` and `--labels.tier gold` are refused as an unknown key, where the annotation accepts them.
Reading them means a struct node that also takes any name as a `dict[str, X]` does: the walk and the environment accept the name, `--help` lists only the declared keys, construction types the extra by `__extra_items__`, the holding test and `dump()` accept and write it.
Precedents: pydantic reads `extra_items` since 2.11 (inferred).
Deferred from FEAT-45 by the maintainer's choice.
