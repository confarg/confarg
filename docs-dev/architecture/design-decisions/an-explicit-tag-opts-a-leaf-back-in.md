# An explicit tag opts a leaf back in

`register_leaf_type` may not take a spelling away.
Unregistered, a struct-shaped type is built from its fields like any other, tag included: `{"class": "uuid.UUID", "int": 5}` produces `UUID(int=5)` for a field typed `UUID` or `Release | UUID`.
Refusing that once `UUID` is registered would misapply the promise of [a registered leaf is never a struct variant](registered-leaf-is-never-a-struct-variant.md#a-registered-leaf-is-never-a-struct-variant) to a value never inferred to be a struct, and a configuration file is not wrong because a type it names is registered later.

So the rule splits by who asked.
A registered leaf is opaque to every implicit decision: struct dispatch on a bare dict, the build from `{}` of a missing struct field, structural union disambiguation, tag emission on the way out ([`_is_struct_variant`](../invariants.md#delegate-to-the-canonical-function)).
An explicit tag naming its class asks for field construction in so many words and gets it (`_is_taggable_leaf`).
Both halves meet in `_construct_scalar`, the canonical single-value constructor, so the tag works wherever a leaf is addressed — a plain field, a list element, a union variant.
A leaf that is no struct has no fields for a tag to name: one built by a `__new__` written in C, `Decimal` and the date and time types, is read from one value on every interpreter ([a class built by a C `__new__` reads no signature](a-structs-members-are-its-constructors-parameters.md#a-class-built-by-a-c-__new__-reads-no-signature)).

It reaches every channel too.
On the CLI the whole-value predicate asks `_is_struct`, the structural test and not `_is_struct_variant`, because whether the token is decoded is asked before the tag inside it can be read ([CLI adapters](../cli-adapters/whole-value-flags.md#whole-value-flags)): `--id '{"class": "uuid.UUID", …}'` opens the class, as the same text in a file or an environment variable does.
`_is_struct_variant` owns every question construction asks afterwards; the two are not in competition.

The flat spelling reaches it as well: `--id.class uuid.UUID --id.hex …`, what the environment says with `ID__CLASS` / `ID__HEX`.
Vanilla's type walk treats a registered leaf structurally, so the tag segment resolves through the class key rule and a parameter through the leaf's `__init__` fields; the adapters' registration mirrors the walk, argv-scanned, and their CLI channel is the walk's own loop ([CLI adapters](../cli-adapters/whole-value-flags.md#whole-value-flags)).
Argv-scanned rather than static, unlike the whole-value flag, is the maintainer's call: a registered leaf's ordinary spelling is its scalar, and one `--help` line per `__init__` parameter would advertise the escape hatch at the expense of the syntax actually used — the same ground a typed call's opener is registered on.
A flag naming no tag and no parameter stays unregistered, so the framework's rejection stands in for vanilla's (`_parse_cli._refuse_unreached_flag`).

An expression reads the tagged spelling as the leaf it builds, as it reads the scalar one ([a tagged leaf reads as the leaf it builds](../expressions/values-and-references.md#a-tagged-leaf-reads-as-the-leaf-it-builds)).

An untagged dict stays an error, and the message says how to ask for fields.
Rejected: letting any dict rebuild a registered leaf from its fields, as an unregistered one is rebuilt, which leaves registration meaning nothing for dict-shaped data and re-opens the introspection accident [a registered leaf is never a struct variant](registered-leaf-is-never-a-struct-variant.md#a-registered-leaf-is-never-a-struct-variant) closes: the maintainer's call is that the tag is the opt-in, and nothing else is.

Precedent: nobody else lets a tag name an opaque type, but nobody else has this tag. cattrs' `configure_tagged_union`, pydantic's discriminated unions and msgspec's tagged unions are closed-world discriminators over modeled variants, so an opaque type cannot appear in one at all. confarg's `class` is a dotted import path that names any class and fills its parameters ([no implicit subclass inference](no-implicit-subclass-inference.md#no-implicit-subclass-inference)); a registered leaf is a class like another, and refusing to import it would be the special case.
