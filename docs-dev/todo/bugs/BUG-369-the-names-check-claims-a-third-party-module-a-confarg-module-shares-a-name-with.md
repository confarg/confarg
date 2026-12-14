---
filed: 2026-12-14
where:
  - docs-dev/todo/names.py::is_ours  # takes any span whose first segment is in self.firsts
effort: S
risk: low
impact: none
severity: minor  # a false failure of the pre-commit hook; no note spells such a name today
introduced_by: [REF-127]  # the revision that added names.py
---

# BUG-369 — The names check claims a third-party module a confarg module shares a name with

`_Code.firsts` holds every trailing spelling of every module, so it holds `argparse`, `click`, `typer`, `cyclopts` and `exceptions`, the last segments of `cli.argparse`, `cli.click`, `cli.typer`, `cli.cyclopts` and `confarg.exceptions`.
`is_ours` then claims a span such as `argparse.ArgumentParser`, `resolves` finds no `ArgumentParser` in `cli.argparse`, and the hook fails a note that names the third-party class, which the module docstring says is skipped.

Fix direction: claim a span through a one-segment module spelling only when the path resolves, or when the spelling cannot be a top-level module of its own (it starts with `_`, or names no importable module); otherwise skip the span.
Add the case to `tests/tooling/test_names.py`.

Origin: REF-127 added `names.py` with `firsts` built from every trailing spelling, so the module spellings that copy a third-party name were claimed from the start.

```python
import sys

sys.path.insert(0, "docs-dev/todo")
import names

code = names._Code(names.ROOT / "src" / "confarg")
code.is_ours(["argparse", "ArgumentParser"], call=False)  # True; expected False
code.resolves(["argparse", "ArgumentParser"])  # False, so a note naming it fails the hook
```
