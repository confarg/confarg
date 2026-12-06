# Index spellings are hidden from help

A flag whose own segment is a bare index — `--pt.0`, `--pt.-1`, `--pair.1` — is accepted by every front-end but kept out of its `--help` listing.
One `FlagSpec.hidden` field, honoured by each adapter through its framework's own mechanism (argparse: `help=argparse.SUPPRESS`; click and typer: `hidden=True`; cyclopts: `show=False`), so the flag parses and completes exactly as before and only the listing changes.

Two rules set it.
A namedtuple's per-index sub-flags, positive and negative (BUG-80), are registered statically and hidden by the namedtuple walk.
Every collection-patch flag is registered only when argv spells it, and is hidden whatever it patches ([below](#a-flag-argv-registers-is-hidden-from-help)).

Why hide at all: the index spellings are patch syntax, not a discoverable interface.
`--pt.x` names the field; `--pt.0` and `--pt.-1` name the same field another way, and a namedtuple registers all three statically, so an n-field namedtuple was showing 2n index lines before the negative spelling doubled them again.
The whole-value flag and the name spellings are the interface `--help` should advertise; the patch spellings are for the user who already knows them.

The cost is discoverability: a reader of `--help` no longer sees that `--pair.0` exists.
That is the same trade every framework's own `hidden`/`SUPPRESS` mechanism takes, and the name spelling is always visible beside it.

The name spelling therefore carries the position the hidden ones would have shown.
A namedtuple field's help is the help any struct field gets — its `FieldMeta.help` or attribute docstring, its default, the none hint — with `(index <i>)` before the default (`_spec._build_help`'s *position*): `--pt.tags` reads `Labels. (index 1) (default: [])`.
The namedtuple's own arity flag is its field's whole-value flag, so it reads like one, followed by the order its positions take (`(positional order: x, y)`).
Until BUG-112 the leaf fields read `Field 'x' of Pt (index 0)` instead, which dropped the docstring and the default, while the struct-shaped fields read like a struct's field and dropped the position.
One help for every field is what one per-field registration gives.
Precedent: tyro documents a `NamedTuple`'s fields with the docstrings and defaults it shows for a dataclass's.

Precedent: argparse's `SUPPRESS`, click's `hidden=True` and cyclopts's `show=False` all exist precisely for flags a tool accepts but declines to advertise; using the mechanisms the frameworks ship means completion and parsing keep their native behavior, and only the rendering is confarg's to decide.

## A flag argv registers is hidden from help

The collection-patch flags — an element or a subkey set (`--items.3`, `--tags.k`), a delete (`--items.1-`), an append (`--items+`), and the `.json`, scalar-cast and class-key spellings the same scan registers — exist in the parser only when the argv it is built from spells them (`_build._collect_patch_argv_specs`).
Every one of them is hidden, whatever the node it patches (Q-2).

Such a help line is never a way to discover the flag: it appears only once the user has typed it, so all it can do is echo their own argv back, and `Set the collection element at 'items.3'` tells them nothing the flag does not.
Hiding all of them also leaves `--help` the same whatever argv precedes it, which is how argparse, click and cyclopts render help everywhere else: from what the parser declares, not from what was typed.

The rule asks nothing of the type, which is why it replaced the narrower one BUG-80 landed: a patch flag was hidden only when its parent node was a fixed-length sequence, so `--pair.0` was hidden and `--items.0` listed, and the decision resolved the parent's type for every flag.

Not covered: the field flags `_collect_loop_typed_specs` registers below a node whose class argv names, which are fields rather than patches; what registers there is [a named node's class alone](a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone).

### Rejected

- **Hide only the fixed-length sequence's index flags** (the BUG-80 rule).
  Defended on the ground that the element flag is a list's discoverable patch spelling and `--field+` is advertised beside it; neither holds, since both are registered from argv and listed only once typed.
- **Hide every index spelling below any sequence.**
  One rule by the segment's shape, keeping a dict key spelled in digits and `--items+` listed; it still resolves the parent's type per flag, and still echoes the append and the dict keys.
