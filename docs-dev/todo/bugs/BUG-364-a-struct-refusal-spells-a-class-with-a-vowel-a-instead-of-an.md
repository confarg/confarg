---
filed: 2026-12-06
where:
  - src/confarg/exceptions.py::no_instance_of  # `f" a {what}, or a dict of its fields, builds one."`
effort: S
risk: low
impact: none
severity: minor  # a wrongly worded refusal
introduced_by: [BUG-293]  # PR-532, which wrote the message
---

# BUG-364 — A struct refusal spells a class with a vowel "a Inner" instead of "an Inner"

The refusal of a value that is no instance of a struct reads `…; a Inner, or a dict of its fields, builds one.` whatever the class is named, so every class whose name starts with a vowel sound gets the wrong article.
Fix direction: choose the article from the name, or rephrase so that none is needed (`an instance of Inner, or a dict of its fields`).

Origin: introduced by the fix for BUG-293 (PR-532), which wrote the message with a fixed `a` before the class name.

```python
from dataclasses import dataclass, field

import confarg


@dataclass
class Inner:
    q: int = 0


@dataclass
class C:
    p: Inner = field(default_factory=Inner)


try:
    confarg.load(C, argv=["--p", "abc"], env={})
except confarg.exceptions.ConfargError as e:
    print(e)
# expected: … which is no Inner; an Inner, or a dict of its fields, builds one.
# actual:   … which is no Inner; a Inner, or a dict of its fields, builds one.
```
