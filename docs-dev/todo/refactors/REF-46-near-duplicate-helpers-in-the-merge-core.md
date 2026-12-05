---
filed: 2026-09-24
where:
  - src/confarg/_parse_cli.py::_restart_restated_node
effort: S
risk: medium
needs_design: true  # whether reading the restated node as the writes reach it (append-specs, met keys) changes a result, unchecked
impact: behavior
severity: trivial
---

# REF-46 — The restart handler hand-rolls the nested descent `_merge._peek_nested` was written for

`_restart_restated_node` (`_parse_cli.py`, its `node.get(part)` loop) descends `ctx.data` by exact key, where `_merge._peek_nested`, whose docstring asks the caller to "keep the two in step", also navigates append-specs and reads a key by the identity the type gives it (`_met_key`).
The other pairs of the original ticket are closed: `_lookup_declared`/`_lookup_path`, the two CSV loaders, and `_handle_delete_token`, which BUG-349 routed through `_peek_nested` because its exact-key walk refused a delete below an appended item or under a differently spelled key.

`_restart_restated_node` also needs the `MergeAt` it ends on, which `_peek_nested` does not return: it would take a read-only sibling of `_merge._descend`.
That routing may change a result as the delete handler's did, which is what the design pass has to check first.

Fix direction: give the restart handler a read-only `_descend` twin that also returns `at`, once the pass has shown what, if anything, it changes.
