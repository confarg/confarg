---
filed: 2026-12-02
where:
  - src/confarg/cli/_build.py::_tag_registered_classes  # a base's subclasses
  - src/confarg/cli/_build.py::_union_field_specs  # a union's variants
  - src/confarg/cli/_build.py::_collect_union_root_specs  # a root union's variants
effort: M
risk: medium  # nothing asserts what a tagged node leaves out
impact: behavior
severity: minor  # an offered flag is refused with an error naming it
introduced_by: [PR-38, PR-59]  # PR-38 subclasses, PR-59 union variants
---

# BUG-360 — A tagged node lists the flags of its sibling classes

After `--item.class S1`, the adapters still register, list and complete the flags of `S2`, which the parse then refuses.
The same holds for a union of structs, `u: S1 | S2` after `--u.class S1`.
Help or completion offering what is then refused is [a defect](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#what-is-a-defect).

Fix direction, the maintainer's answer to Q-10: [a named node registers its class alone](../../architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone).
Below a base, `_tag_registered_classes` already receives the class the tag names (`_Descent.named_tags`), and returning it alone was run as a plugin: the suite passes unchanged (14059 passed).
The union half, `_union_field_specs` and the root union, was not prototyped.
A tag naming the base itself must then register no class below it, the base's own flags being already registered ([a named tag is imported before registration](../../architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration)): `--task.class pkg.Task` still lists the subclasses' flags today.
Completion sees the rule only once it reads the line being completed ([BUG-359](BUG-359-completion-never-registers-flags-from-the-line-being-completed.md)).

Origin: latent.
PR-38 registered every subclass's fields and PR-59 a union's, so that an untagged command line could set them, and neither asked whether a tag had chosen one class.
Before BUG-233 the parse merged a sibling's flag and `build()` refused it.

```python
from dataclasses import dataclass, field

import confarg
from confarg.exceptions import ConfargError
from confarg.cli.argparse import make_parser


@dataclass
class Base: ...


@dataclass
class S1(Base):
    one: int = 1


@dataclass
class S2(Base):
    two: int = 2


@dataclass
class Cfg:
    item: Base = field(default_factory=Base)
    u: S1 | S2 = field(default_factory=S1)


for node in ("item", "u"):
    tag = [f"--{node}.class", "__main__.S1"]
    parser = make_parser(Cfg, argv=tag)
    print(node, [a.dest for a in parser._actions if a.dest.startswith(f"{node}.")])
    try:
        confarg.load(Cfg, argv=[*tag, f"--{node}.two", "5"], env={})
    except ConfargError as e:
        print(e)

# expected: ['item.class', 'item.one'] and ['u.class', 'u.one']
# actual:
#   item ['item.class', 'item.one', 'item.two']
#   Unknown argument: '--item.two' (field 'item.two' not found)
#   u ['u.class', 'u.one', 'u.two']
#   Unknown argument: '--u.two' (field 'u.two' not found)
```
