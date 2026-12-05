# A named node registers its class alone

**A node that names a class registers that class's fields and no sibling's; a node nothing names registers only what vanilla's walk accepts there.**
It holds for a base with subclasses and for a union of structs alike, and the naming is argv's, or a layer's below argv that registration reads.
The maintainer's answer to Q-10.
A named node is narrowed (BUG-360); not built yet: [BUG-359](../../todo/bugs/BUG-359-completion-never-registers-flags-from-the-line-being-completed.md) hands the line being completed to registration, [BUG-113](../../todo/bugs/BUG-113-a-path-below-a-field-the-subclasses-type-differently-is-refused-by-vanilla-and-accepted-by-the-adapters.md) filters an unnamed one.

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

## What a tag names

Registration reads each tag as the parse does, by the same readers: `_naming.tag_named_class` below a struct or a taggable leaf, `_naming.named_variant` below a union (`cli._build._tag_registered_classes`, `cli._build._tag_registered_variants`).
The tags are the configuration's class keys at the node (`_tags.collect_tags`): argv's `--<path>.class` flags and the class keys its whole `{…}` values hold where vanilla's loop decodes them, else a lower layer's.
Both are read at the positions of the parse's own type walk, each node typed by what the configuration names there ([static and dynamic flags](../cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags)), so a class key below a named variant or subclass names the class there, whichever layer named the node: `--u.class S1 --u.inner '{"class": "InnerA1"}'`, where `S2` types `inner` apart, registers `InnerA1` alone (BUG-362).
A whole value is typed by the naming argv wrote before it, as the loop types it: one written before the tag naming its node, or below a tag naming a variant that keeps it as text, names nothing.

- **The named class alone, not its subclasses.**
  Construction builds the class the tag names, so below `--item.class S1` a member only a subclass of `S1` declares is refused, and at parse, as a sibling's is: the parse reads the named class's own members (`_naming._member`), where it folded its subclasses' in and `build()` refused them.
  A tag naming the field's own class registers no class below it.
- **A union's variant, and the named class below it.**
  `w: Base | Other` after `--w.class S1` registers `S1`'s members alone; a tag that selects the variant reading specs, a Callable or an `Any` beside the structs, registers no struct variant's.
- **No naming known: the fold.**
  A tag naming no class registration can read (no import, no subclass or variant, a `${…}` value, a class two variants hold) leaves the node unnamed, as [the parse's walk](a-node-types-its-keys-by-the-class-it-names.md#no-naming-known) leaves it: every subclass and every variant registers.
  `build()` then reports the tag on every front-end, where registering nothing turned it into an unknown member flag on the adapters alone, and a `${…}` value may build any of them.
- **argv restating the tag: each class it names.**
  `--task.class Sub --task.extra 1 --task.class Task` types `--task.extra` by `Sub` and builds `Task`, so the node registers both classes, each walked with the tags naming it; a framework registers one arity per flag, and must bind at least what vanilla takes.
  A whole value restating the tag counts as a tag flag does: `--item.class S1 --item '{"class": "S2"}' --item.two 3` builds `S2`.

Rejected:

- **Register nothing below such a field, tagged or not**, the first fix direction of BUG-113.
  It hides `--item.inner.a` after `--item.class S1`, where it is accepted.
- **A tag adds its class's fields beside its siblings'.**
  Help changes less, but `--item.two` stays offered after `S1` and is refused.
- **The base and its subclasses only, unions left alone.**
  It leaves two rules side by side for one question.
- **The named class and its subclasses.**
  Offers `--item.eleven` after `--item.class S1` where `S11(S1)` declares it, which `build()` refuses.
- **argv's last tag alone.**
  Simpler, but refuses on the adapters a flag vanilla typed by an earlier tag and built (`--task.extra` above).
- **The flags vanilla's loop types registered beside a narrowed static walk.**
  Covers a restated tag too, but `build_dynamic_flags` would need the static names, and the flag registers with no help.

Cost: what `--help` lists depends on the classes argv names, and an untagged `--help` no longer lists the members of a field the subclasses type apart.
BUG-114's regression test asserts those flags register untagged; the maintainer allows it to be rewritten, to assert that the app builds and neither flag registers.

Precedent: jsonargparse lists no subclass field in its top-level help, refuses a subclass's field untagged, and refuses a sibling's field under a tag (run, jsonargparse 4.53.0).
