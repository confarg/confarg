# A named node registers its class alone

**A node that names a class registers that class's fields and no sibling's; a node nothing names registers only what vanilla's walk accepts there.**
It holds for a base with subclasses and for a union of structs alike, and the naming is argv's, or a layer's below argv that registration reads.
The maintainer's answer to Q-10.
Not built yet: [BUG-359](../../todo/bugs/BUG-359-completion-never-registers-flags-from-the-line-being-completed.md) hands the line being completed to registration, [BUG-360](../../todo/bugs/BUG-360-a-tagged-node-lists-the-flags-of-its-sibling-classes.md) narrows a named node, [BUG-113](../../todo/bugs/BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) filters an unnamed one.

Completion is what the rule serves: it must be reliable, so once a class is named its fields are offered, and nothing is offered that is then refused ([what is a defect](front-ends-converge-in-three-layers.md#what-is-a-defect)).
`--help` is not held to list every option in advance, which no listing of an open set of classes can do.
What help shows on a filled argv follows from the same registration and is no goal of its own.

With `S1(inner: A, one)` and `S2(inner: B, two)` below a base-typed `item`, where `A` holds `a` and `B` holds `a` and `b`:

| Named | Registered below `--item` |
|---|---|
| nothing | `inner`, `one`, `two` |
| `S1` | `inner`, `inner.a`, `one` |
| `S2` | `inner`, `inner.a`, `inner.b`, `two` |

Untagged, `--item.inner.a` is refused by the walk, the subclasses typing `inner` apart, and is no longer listed.
An untagged union of structs stays as it is: its walk goes variant by variant, and `--u.inner.b x` builds the variant holding it.
The naming types the keys by [the class it names](a-node-types-its-keys-by-the-class-it-names.md#a-node-types-its-keys-by-the-class-it-names), so registration and the parse read one rule.

Rejected:

- **Register nothing below such a field, tagged or not**, the first fix direction of BUG-113.
  It hides `--item.inner.a` after `--item.class S1`, where it is accepted.
- **A tag adds its class's fields beside its siblings'.**
  Help changes less, but `--item.two` stays offered after `S1` and is refused.
- **The base and its subclasses only, unions left alone.**
  It leaves two rules side by side for one question.

Cost: what `--help` lists depends on the classes argv names, and an untagged `--help` no longer lists the members of a field the subclasses type apart.
BUG-114's regression test asserts those flags register untagged; the maintainer allows it to be rewritten, to assert that the app builds and neither flag registers.

Precedent: jsonargparse lists no subclass field in its top-level help, refuses a subclass's field untagged, and refuses a sibling's field under a tag (run, jsonargparse 4.53.0).
