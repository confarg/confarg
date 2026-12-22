---
filed: 2026-12-23
where:
  - src/confarg/_files.py::_writable_key
  - src/confarg/_serialize.py::_written_dict
effort: S
risk: low
impact: behavior  # the second value is written too
severity: minor  # capped by reach; a value is lost from a record not meant to load back
exotic: true  # a value construction cannot produce from a source: two keys with no text form sharing one repr
introduced_by: [FEAT-77]  # latent: the placeholder key was never checked against the keys already written
---

# BUG-373 — Two keys sharing a placeholder lose the first one's value

`dump_file()` of an object writes a key with no text, or one spelled like a key before it, under a placeholder carrying its `repr`, so its value is kept ([a key written as another is a placeholder key](../../architecture/types/serialization.md#a-key-written-as-another-is-a-placeholder-key)).
Two such keys with one `repr` get one placeholder, and the second value overwrites the first, while the warnings say both are written.
`dump()` builds its placeholder the same way in `_serialize._written_dict`, for two keys written alike *(inferred)*.
Fix direction: one helper makes the placeholder for both, numbering it when the dict already holds it.

Origin: FEAT-77 replaced the refusal of such keys by a placeholder key, and did not check the placeholder against the keys already written; the bug dates from it.

```python
import os
import tempfile
from dataclasses import dataclass, field
from typing import Any

import confarg


class R:
    def __repr__(self) -> str:
        return "R"


@dataclass
class A:
    d: Any = field(default_factory=lambda: {R(): 1, R(): 2})


path = os.path.join(tempfile.mkdtemp(), "o.yaml")
confarg.dump_file(A(), path)
with open(path) as f:
    print(f.read())
# expected: two entries under d, holding 1 and 2
# actual:
# d:
#   '<unwritten key: R>': 2
```
