# Collection patch parity

Frameworks own whole-field spellings (so click keeps its repeated-flag list syntax), but no static walk can list the flags of an open-ended path: argv-ordered, interleaved patches such as `--dbs+ {} --dbs.-1.dbpath db1 --dbs+ {} --dbs.-1.dbpath db2` name list indices, appends, deletes and dict keys only argv knows.
`build_dynamic_flags` therefore registers exactly the patch flags present in argv (value-less for deletes), so the framework accepts them.
What they write is not the framework's to say: the adapters' CLI channel is vanilla's loop over argv ([argv is the only writer](model.md#argv-is-the-only-writer)), which applies every patch in command order exactly as vanilla does.

Registration asks `_parse_cli._registered_when_typed`: a collection patch (`_is_collection_patch_path`, so `--input.1.str yes`, a cast on an element, is a patch), or a class key the walk reaches by its fallback ([a tag is a replayed write](#a-tag-is-a-replayed-write)).
A key below an `Any` naming no class is a patch too, since a keyed `Any` is a `dict[Any, Any]`, one token each, and so is one below a Protocol, read as below an `Any`; below one that names a class, the key is that class's, typed and registered as vanilla's loop types it ([callables](../callables.md#an-any-node-reads-every-opener)).

A subkey or element flag registers the shape of the type it addresses, as a field flag of that type does, through the one decision both ask (`_build._shaped`): a run for a multi-token type, the exact count and the whole value for a fixed-arity one, one token elsewhere.
It is greedy for argparse and cyclopts exactly where that shape is a run or a fixed count.
The loop reads the flag by the count registration recorded for that shape ([a flag is read by what the host bound to it](model.md#a-flag-is-read-by-what-the-host-bound-to-it)), so the two answer together: `--d.a 2 1` on a `dict[str, int]` leaves `1` to the host's parser, which refuses it, as vanilla does.
Registered `nargs="*"` whatever its type, argparse and cyclopts would bind the `1` to the flag while the loop, told the host binds no run to an `int`, skips it as the host's own, and the token would be dropped in silence.
An append is registered `nargs="*"` whatever it appends to, and the loop asks the host about the token after its run under its `+` spelling, which registration records: in `--xs+ '[1,2]' 3` the array is the append's one token, so the `3` argparse and cyclopts bound to the flag is refused as vanilla refuses it.
Registered one token, a cyclopts parameter needs its repeat allowed ([cyclopts repeated one-token flags](framework-specifics.md#cyclopts-repeated-one-token-flags)).
A fixed-arity element registers the field flag's exact count and `whole_value`, so it shares the field flag's [approved divergence](whole-value-flags.md#fixed-arity-flags); registered `nargs="*"`, click and typer would read one token per occurrence, refusing `--pairs.a 1 2` and taking `--pairs.a '[1, 2]'`, the reverse.

One family of patch flags needs more than registering: a patch flag that may legally carry no token at all, whose occurrence a framework cannot be handed as typed: [a flag that stands bare](a-flag-that-stands-bare.md#a-flag-that-stands-bare).

A value-less delete also repeats: a delete spelled twice is the same delete, and the whole-field one is idempotent anyway.
Every front-end but cyclopts takes the repeat in stride; a value-less cyclopts parameter refuses the second occurrence with a usage error, as a one-token one does ([cyclopts repeated one-token flags](framework-specifics.md#cyclopts-repeated-one-token-flags)), where its appends accumulate (`consume_multiple`).
Since a delete's value is read off argv, never off the parse result, the registration itself tells cyclopts to allow the repeat (`allow_repeating=True`) and cyclopts keeps only the last occurrence, indistinguishable from the first for a flag with no value.

## A tag is a replayed write

Vanilla's tag rule answers the tag segment whatever the parent: `--leaf.class X` on an `int` field, `--pt.class X` on a namedtuple, `--v.class X` on a scalar root all merge as `{<path>: {'class': 'X'}}`, and `build()` judges the result.
The question "is this segment the tag?" is the walk's own: `_parse_cli._names_class_key_by_fallback` holds when the path resolves with the tag rule and does not without it (`_resolve_field_type(..., tag_fallback=False)`).
A member spelled like the tag, such as a field, a subclass-only field or a callable's directive, never passes.

Such a tag is registered like a collection patch, only when typed, on the help-noise ground of the other dynamic flags ([static and dynamic flags](static-and-dynamic-flags.md#static-and-dynamic-flags)), and written by the loop in argv order: `--leaf 5 --leaf.class X` is the tag, and `--leaf.class X --leaf 5` is `5`.

Rejected: an argv scan registering the tag only at a struct path the static walk gave none, admitting it by its own rule ("a struct parent, no struct subclasses, tag not shadowed") instead of asking the walk.
That rule copies the static walk's registration decision, and leaves the non-struct parents refused at parse time.
