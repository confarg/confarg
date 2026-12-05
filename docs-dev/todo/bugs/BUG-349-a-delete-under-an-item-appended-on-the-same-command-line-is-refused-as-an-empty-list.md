---
filed: 2026-11-13
where:
  - src/confarg/_parse_cli.py::_handle_delete_token  # reads the node a delete lands in by exact key
  - src/confarg/_merge.py::_peek_nested  # the read-only twin that follows the same path the writes do
effort: S
risk: medium  # no test covers a delete below an appended item, and the handler is shared by every front-end's argv loop
impact: behavior  # a refused command line builds
severity: minor  # a loud failure with a workaround: append the item whole (`--items+ '{"tags": [8]}'`) or delete in a file
introduced_by: [PR-17]  # fix: Fix appending empty objects, which taught the writes to follow `-1` into the appended item
---

# BUG-349 — A delete below an item appended on the same command line is refused as an empty list

`--items.-1.tags.0-` deletes from the list the same command line has just appended to the item `--items+` appended, and is refused as if that list were empty.
The flags before it build the list (`--items.-1.tags+ 7 8` alone gives `tags=[7, 8]`), so the delete has a list to delete from.
`_handle_delete_token` chooses where the delete is recorded, `DELETE_AFTER` (after the appends) or `DELETE` (before them), by walking `ctx.data` down `parent_path` by exact key.
The writes of the appends take `-1` into the item appended last (`_merge._descend_creating`), so the list lives in `items`' `APPEND` item, where the handler's walk, which finds no `-1` key, ends on `{}`.
It sees no append there, picks `DELETE`, and the delete runs against the empty base the item is built over, hence `the list has 0 element(s)`.
`_merge._peek_nested(ctx.data, parent_path, ctx.at)` follows append-specs as the writes do (its docstring asks callers to keep the two in step); routing the handler's walk through it builds `Cfg(items=[Item(tags=[8])])`, as a scratch patch of the handler showed on this reproduction, with the 2072 delete, patch and append tests still green.

The fix looks evident: replace the `for _p in parent_path` loop by `_peek_nested(ctx.data, parent_path, ctx.at)`, the node then read for `ListOp.APPEND`, and add the test to `tests/cli/test_backend_contract.py` (all five front-ends refuse it today: vanilla, argparse and cyclopts with the space run, click and typer with `--items.-1.tags+ 7 --items.-1.tags+ 8`).
The same routing is what REF-46 asks of this handler, which this ticket therefore blocks.

Origin: latent since PR-17, which made `--items+ '{}'` followed by `--items.-1.<field>…` patch the item just appended instead of colliding on a `-1` key.
PR-17 changed the write path (`_set_nested`'s descent) only; the delete handler's own walk, written in PR-9 ("Respect left-to-right ordering of CLI list operations") when no flag descended into an appended item, was not given the same step.
Probed by running the reproduction on the `src/` snapshot of each revision (`jj file show`): at PR-16, PR-17's parent, `--items.-1.tags+ 7 8` leaves `tags=[]` and the delete is no error, at PR-17 the appended item holds `[7, 8]` and the delete is refused as it is today.

```python
from dataclasses import dataclass, field

import confarg


@dataclass
class Item:
    tags: list[int] = field(default_factory=list)


@dataclass
class Cfg:
    items: list[Item] = field(default_factory=list)


for argv in (
    ["--items+", "{}", "--items.-1.tags+", "7", "8"],
    ["--items+", "{}", "--items.-1.tags+", "7", "8", "--items.-1.tags.0-"],
):
    try:
        print(confarg.load(Cfg, argv=argv, env={}))
    except confarg.exceptions.ConfargError as e:
        print(e)
# expected:
#   Cfg(items=[Item(tags=[7, 8])])
#   Cfg(items=[Item(tags=[8])])
# actual:
#   Cfg(items=[Item(tags=[7, 8])])
#   Cannot delete index 0 from 'items[0].tags': the list has 0 element(s) (the list is empty).
```
