# Casts and reserved words

## Force casts

`.str`, `.int`, `.float`, `.bool` and `.json` suffixes pin how a value is interpreted, bypassing the type-directed coercion (notably the stealing rule among the variants the field holds, [types](../types/stealing-rule.md#stealing-rule)) — never the field's type itself.

- A cast names a type the field's annotation holds — its own type for a leaf, a variant for a union, anything for `Any` — and a cast naming anything else is refused, on every channel and front-end alike (BUG-210): an int where the config asked for a `tuple[int, int]`, a `str`, a list or a struct is a value the field does not accept ([design decisions](../design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds)).
  `_cast.holds_the_cast` owns the admission; `detect_force_cast` asks it, so vanilla's parse and the adapters' registration refuse the same spellings, and `construct()` asks it of every `__cast__` pin, whichever channel stored it.
- `_cast.py` owns **what** the cast names are and **what value** each produces, so vanilla, adapters and env produce byte-identical results.
  `detect_force_cast` owns **whether** a trailing segment is a cast, because that needs the type walk.
  The environment asks it of every cast name, `MYAPP_VALUE__STR=true` as `--value.str true`, after spelling the segment case-insensitively ([environment parsing](../environment-parsing.md#a-variable-spells-every-cast-its-flag-spells)); until BUG-324 it asked about `json` alone, and every scalar cast variable was refused as naming no field.
- Below an `Any`, which names no member, a trailing cast word is a cast on every channel: `--a.str 5` and `APP_A__STR=5` both build `'5'`, where until BUG-324 the variable built `{'str': '5'}`, the key `str` of a dict.
  A configuration meaning that key spells it in a file, or through the `json` cast of the node (`APP_A__JSON='{"str": "5"}'`).
- Below an `Any` or a Callable that names a class, by its opener on argv, in the environment or in a lower layer, a cast word that class's constructor takes is that parameter, as the file spelling reads it and the walk types it: `--x.class C --x.int 5` builds `C(int='5')`, where until BUG-340 it built `x=5`, the class dropped, the variable `APP_X__INT=5` was lost, and `--f.class C --f.json '{"k": 1}'` on a Callable was refused.
  `detect_force_cast` asks the real-field rule with the naming at the parent (`_parse_cli._names_at`, the names the environment's spelling already matched), and argv's scan of the nodes it names (`_argv_named_nodes`) asks `detect_force_cast` with the lower layers' naming before it marks a cast word's node as written whole.
- Scalar casts store the file's `{__cast__, __value__}` dict, the value the token the channel carried (deferred single-type coercion), so every walker of the merged dict reads the three channels' casts alike: the value's expression resolves and its escape unescapes before the cast applies, and the cast parses the text an expression computes as written text, `--f.int '1${x}'` building `17` ([design decisions](../design-decisions/a-cast-resolves-its-value-before-it-applies.md#a-cast-resolves-its-value-before-it-applies)).
  Until BUG-327 they stored a `_Pinned`, which no walker but construction entered, so `--f.str 'at ${x}'` built the text `at ${x}`.
  `.json` decodes eagerly and hard-errors on invalid JSON: an explicit request deserves a loud failure, not a fallback.
- Occurrences write sequentially, so of the plain flag and its cast spellings at one field the last typed wins — and the pinning being deferred, only the survivor's coercion runs, so a cast a later occurrence replaced never errors.
  The adapters' CLI channel is the same loop ([CLI adapters](../cli-adapters/model.md#argv-is-the-only-writer)), so the order holds there too (BUG-95 was the read-back that once stood in for it, missing a union's cast).
- JSON-decoded values are stored raw (not tokens), so their elements are exempt from the stealing rule (`"yes"` stays a string) and `null` becomes expressible inside a list.
- A decoded value is data, as every JSON value argv and the environment decode is (`_cast.decode_json`): `{"a-": null}` is the key `a-`, never a delete, and a reserved key in it is refused, as on a flag's path.
  It gives a dict a key ending in `+` or `-`, as a file does ([design decisions](../design-decisions/a-decoded-value-is-data.md#a-decoded-value-is-data), Q-7).
  Until then the merge read a decoded object's keys as a file's, so a delete in one deleted the layers below in some positions and not in others (BUG-228).
- Root `--json` injects a whole config.
  It is folded in **under** the per-field flags (field flags refine it); with several `--json`, the later wins.
  At the root only `--json` is a cast; scalar casts have nothing to attach to.
  The environment has the same root form, `<PREFIX>JSON` ([environment parsing](../environment-parsing.md#environment-parsing)).
  The fold is one function, `_cast.fold_root_json`, that all three channels call (REF-44).
  A field delete beside the root cast deletes in the decoded object and in the layers below alike, as it does without the cast ([pipeline](../pipeline/deep-merge.md#a-delete-within-one-source-deletes-below-it-too), BUG-186).
- On a **scalar** root there are no fields to fold under: `--<prefix>` and `--<prefix>.json` are two spellings of one value, so the rule above for a field and its casts applies, and the last one typed wins, on the adapters too, whose CLI channel is the same loop.
  That is also how argparse and click treat a dest given twice.
  Letting the plain value always win was rejected: it borrows the struct root's "fields refine the object" rule where there is nothing to refine, and it contradicts the per-field rule.

## Real field wins

A reserved word never shadows a real member: a field named `json` beats the `.json` cast, a field named `locals` beats the locals namespace.
One predicate decides it everywhere, `_segment_names_real_field`, over the one listing of a node's declared names, `_member_names`, which dispatches on `_type_kind` (REF-71): structs (a subclass-only field included, as `_struct_member_type` answers it), taggable leaves, namedtuples and (recursively) union variants list their names; dicts accept any key so the name is always real there, in a union holding one too; lists, sets, tuples, callables and scalars have no named members, so the word is reserved.
The CLI asks it of the walk target, so a dict *root*, whose keys no flag addresses, leaves `json` to the root cast ([cli_prefix](cli-prefix.md#a-non-struct-root-is-set-whole)).
The environment, which cannot tell spellings apart by case, asks it of the member the segment names case-insensitively, so a field `Json` wins over `APP_N__JSON`'s cast, as a member wins over the class key there ([environment parsing](../environment-parsing.md#a-variable-spells-every-cast-its-flag-spells)).

Keep this predicate canonical: casts, the locals name derivation, the env `__json` cast, the env channel's unknown-field warning (BUG-90) and the adapters' cast-flag registration all rely on it answering identically.

The class key needs no such rule: `class` is a Python keyword, so no member can be spelled like it ([the class key is `class`](../design-decisions/the-class-key-is-class.md#the-class-key-is-class)).
When the key's spelling was configurable, a member spelled like a custom one won over it (BUG-102, BUG-103), a shadowed tag warned on use, and `dump()` wrote no tag over the member's value (BUG-302, BUG-303).
The walk asks "member first, class key fallback" (`_walk_path` advances before it falls back to the class key, and every question about a path, `_resolve_field_type`, `_addresses_callable_key` and `_is_collection_patch_path` alike, reads that one walk).
The union's structural check reads a variant's keys through one helper, `typedload._construct._field_keys`, at the variant and at a nested struct value alike (BUG-107).
The predicate is asked only of cast words and the locals names, none of which is spelled `class`, so it answers nothing about the class key: until REF-71 it counted the key as a member everywhere, a branch no caller reached.

### Every class a node may build counts

The locals names at a node are asked of every class the node may build, whatever its tag names (BUG-258): each variant of a union, each subclass of a struct, each type the walk reaches there when the data names nothing to tell them apart (`_locals_keys_nested`).
The root and a struct already answered so, since the predicate checks a union's variants and a struct's subclass-only fields; a union below the root read each variant's names apart, so `item: A | B` took `locals` as a namespace even where `class: A` named the variant owning a `locals` field.
`build()` stripped the field silently, and `--item.locals 5` was refused as a write of a whole namespace, while the walk's own step read it as the field.
So in `item: A | B`, a `B` whose sibling `A` owns `locals` spells its namespace `_locals`, as a root `A | B` and a base whose subclass owns `locals` already did.

Rejected:

- **The names of the class the node names**, the variant's own where its tag names one.
  More permissive, but which names are a namespace then turns on data a higher layer may rename (`--item.class A` over a file naming `B`), and the root's names, its graft and the `config_flag` check, all fixed before any data is read, would have to read it too.
- **Each variant's names apart**, the rule below the root before.
  It strips a field the named variant owns.

Precedents reserve their names statically: Hydra's `_target_` and `_args_`, jsonargparse's `class_path` and `init_args` are never decided by the data a node holds.
