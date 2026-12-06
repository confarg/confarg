# A named tag is imported before registration

Whatever the configuration names by its class key — on argv, or in a layer below it: a `--config` file argv points at, a `files=` file, the environment — is imported before anything walks the target type (`_tags.import_tagged_classes`, called from `_parse_cli` and `build_static_flags`, each given the layers below argv).
The scan walks the data, so it stops where the data does: descending into a key the data lacks recursed forever on a type that holds itself.
A subclass exists, as far as `__subclasses__()` is concerned, only once its module has run, and five separate readers depend on that answer: the CLI selector spec, the subclass field specs, the completer paths, vanilla's `_subclass_field_type` path resolution, and completion's parser pre-extension.
Each of them was import-order-dependent; making the import happen first fixes all five at once.

The rejected alternative was to make registration independent of `__subclasses__()` — register `--<field>.class` on every struct field, since `build()` accepts the tag on any struct.
It closes the CLI half and nothing else: vanilla still cannot resolve `--handler.path` for a subclass nobody imported, so it buys a `--help` entry per nested struct and leaves the parity gap open one channel over.
`_construct_struct_dispatch` already checks `class in data` *before* `tp.__subclasses__()`; this makes the CLI agree with it rather than inventing a second rule.

- Cost: a `populate_*` call imports modules the command line names, so a class path is side-effecting at registration time and not only at construction time. confarg already imported `--<field>.class` targets there for callables, so the exposure is not new.
  A failed import is swallowed — it is a visibility hint, not a decision point, and `construct` raises the authoritative `SymbolImportError` naming the path a moment later.
  A `RecursionError` or a `MemoryError` is not, as it is not out of the import itself ([dotted imports](../types/dotted-imports.md#a-path-names-nothing-or-a-module-fails)): swallowed by `_tags.class_named`, it could hide the unbounded recursion of BUG-358 wherever the stack ran out inside the import, and did in a plain run of the suite, a covered one's deeper stack running out elsewhere (`_import.ignoring_failures`, which the reads of the `--config` files argv names and `_naming`'s readers of what an opener names share).
  It imports only a tag construction imports, one where the type at its path reads it as selecting a class (`typedload._construct.tag_selects_a_class`): a struct, a registered leaf a tag opens, a Callable or an `Any`, or a union holding one; a dict's `class` entry, a dict variant's included, is data, and a leaf's tag, or a tag no variant is selected by, is refused unimported ([types](../types/construction.md#where-no-tag-selects-a-variant-that-reads-a-dict-holds-the-key-as-data)).
  A layer below argv is read at the positions `_tags.config_positions` walks in step with the target, each asked that one question of its own type, so a Callable's or an `Any`'s spec a file or the environment names imports its class as the same spec on argv does (BUG-341).
  The walk is the parse's, each node typed by what the data names there, so a list item, a dict entry, a key below the variant or the subclass a node names and a union root are read as argv's flags are (BUG-343).
  The argv scan is lexical, so it asks the type walk of each flag's path (`_tags._argv_tag_may_select_a_class`), below the `cli_prefix`, which it strips first.
  Each way the walk reaches the path is asked apart, never their common type: `x: A | B` whose `A.f` is a struct and `B.f` an `int` builds `A` when the data picks it, so `--x.f.class` may select a subclass there, and folding the two types into one dropped that subclass's flags on every adapter.
  A path no way reaches, which a subclass nobody imported yet may declare, and one below a spec the walk does not type, keep the import (BUG-286).
- Cost: a subclass that nobody imported *and* nobody names is still absent from `--help` ([limitations](../limitations.md)).

A class implementing a Protocol by its shape alone inherits nothing, so no `__subclasses__()` scan ever lists it, imported or not ([a class conforms to a Protocol by its members](a-class-conforms-to-a-protocol-by-its-members.md#a-protocol-is-an-abstract-base-its-implementers-are-named-into)).
So the import returns the classes it named, every one argv names at a path, and registration lists the class named at that field when the field's type takes its tag (`cli._build._tag_registered_classes`, asking `_naming.tag_named_class`, which binds it by `_types._tagged_struct`, the one predicate construction asks), in place of the field's subclasses ([a named node registers its class alone](a-named-node-registers-its-class-alone.md#what-a-tag-names)).
Without it, `--g.class pkg.Structural --help` listed no `--g.name` on argparse, click, typer and cyclopts, though vanilla built the value through its dynamic pass.
A tag naming the field's own class registers no class below it, since that class's flags are the ones being registered: listed beside the subclasses, `--task.class pkg.Task` registered `Task` again below itself, without end, and every adapter raised `RecursionError` (BUG-358).
It is compared by equality, never identity: a generic base `Box` named at a `Box[int]` field binds to a fresh `Box[int]`.
Leaving it out is the only stop needed: a subclass is never its base, and the class hierarchy below a named class ends, so the subclass walk returns to a struct it is registering only through the named class; a named class is walked with the tags naming it alone, which name it itself there, so no class below it registers.
Rejected: a guard in `_collect_struct_specs` returning nothing for a struct it is already registering at the same place.
It stops no cycle that exists, and it would turn one a later change opens into flags silently missing, where the `RecursionError` names it.

This completes [no implicit subclass inference](no-implicit-subclass-inference.md#no-implicit-subclass-inference) rather than reopening it: confarg still never *searches* for a subclass.
It imports exactly the one class the user named, which is what the tag is for.

Precedent: jsonargparse resolves a `class_path` by importing it during `parse_args`, and its help reports `known subclasses:` from whatever is loaded — naming a class earlier on the same command line grows the list (verified, jsonargparse 4.52.0).
It accepts the same import-dependent help this decision accepts, and answers discovery with a separate on-demand `--<field>.help CLASS_PATH` action instead of pre-registering anything ([FEAT-15](../../todo/features/FEAT-15-inspect-flags-of-unnamed-class.md)).
