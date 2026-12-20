---
filed: 2026-12-15
where:
  - src/confarg/_files.py::_resolve_node
  - src/confarg/_files.py::_resolve_dict
effort: S
risk: low
impact: none
severity: trivial
---

# REF-157 — The file walk threads its state by hand

The walk that resolves includes and mounts carries seven values: `base`, `seen`, `root`, `mount`, `read_ops`, `relative` and `reads`.
It passes them as nine to eleven keyword arguments through `_resolve_node`, `_resolve_dict` (three recursive calls of about ten lines each), `_load_includes`, `_load_any` and `_load_mount_value`.
The file carries five `PLR0913` waivers as a result.
Put the seven values in one frozen dataclass with a `.child(path)` method.

Step 8 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): about 60 code lines.
