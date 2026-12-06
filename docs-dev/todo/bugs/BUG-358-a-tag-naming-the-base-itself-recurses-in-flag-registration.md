---
filed: 2026-12-01
where:
  - src/confarg/cli/_build.py::_tag_registered_classes
  - src/confarg/cli/_build.py::_collect_struct_specs
effort: S
risk: medium  # the contract suite meets it only under --cov; nothing fails it in a plain run
impact: behavior
severity: major  # a raw RecursionError on every adapter; naming the base is how its fields are set on argv
introduced_by: [FEAT-57, FEAT-2]  # oztlultk, the named-tag branch of _tag_registered_classes
---

# BUG-358 — A tag naming the base itself recurses in flag registration

`--task.class pkg.Task`, where `Task` is the field's own class and has subclasses, makes every CLI adapter's registration raise `RecursionError`; `confarg.load()` builds the same argv.
`_tag_registered_classes` returns the direct subclasses plus the class the tag names when it is not among them.
The base itself never is, so `_collect_struct_specs(Task, "task")` calls itself with the same key, which `descent.registered` records only once the call returns.
The fix direction: leave out a named class that is *tp* itself ([a named tag is imported before registration](../../architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration)).

`tests/cli/test_backend_contract.py::TestARestatedOpenerStartsAfreshContract::test_a_restated_tag_drops_the_fields` meets it on all four adapters under `pytest --cov=confarg`, and passes in a plain run; why the plain run escapes is not known.

Origin: regression from FEAT-57 and FEAT-2, which registered the flags of the class a tag names below a struct demanding its tag, so a structural Protocol implementer, which no subclass scan finds, gets its flags.
The branch appends the named class whenever no direct subclass is it, and the base naming itself is not a subclass of itself; the revision before builds the reproduction.

```python
from dataclasses import dataclass, field

import confarg
from confarg.cli.argparse import from_namespace, make_parser


@dataclass
class Task:
    retries: int = 0


@dataclass
class SubTask(Task):
    extra: int = 0


@dataclass
class App:
    task: Task = field(default_factory=Task)


argv = ["--task.class", f"{__name__}.Task", "--task.retries", "3"]
print(confarg.load(App, argv=argv, env={}))
parser = make_parser(App, argv=argv)
print(from_namespace(App, parser.parse_args(argv), argv=argv))
# expected: App(task=Task(retries=3)), twice
# actual:   App(task=Task(retries=3)), then RecursionError: maximum recursion depth exceeded
```
