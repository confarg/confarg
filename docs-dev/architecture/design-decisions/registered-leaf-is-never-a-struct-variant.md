# A registered leaf is never a struct variant

A type in `_LEAF_COERCIONS` is not taken apart into fields by anything that infers it should be: not by the construction and serialization dispatchers, and not by the union-variant filters on either side.
Only an explicit tag opens it, and that is [an explicit tag opts a leaf back in](an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in).
The one predicate is `_is_struct_variant` ([types](../types/leaf-coercion.md#leaf-coercion)).
The exception is the whole-value predicate, which runs before construction and must ask `_is_struct` — see [an explicit tag opts a leaf back in](an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in).

The distinction has teeth because `_is_struct` is structural: a class whose constructor signature reads is a struct ([a struct's members are its constructor's parameters](a-structs-members-are-its-constructors-parameters.md#a-structs-members-are-its-constructors-parameters)), and `UUID.__init__` takes seven, all with defaults.
Asked `_is_struct`, a field typed `Release | UUID` — where `Release` is a struct with a `version` field, a name `UUID.__init__` also uses — would read as a union of two structs: `build()` would refuse `{"version": 2}` with `AmbiguousUnionError`, and `dump()` would emit a `class` tag for a union holding exactly one struct, the spurious tag keeping `load(dump(x)) == x` working ([pipeline](../pipeline/api-seams.md#round-trips)).

Registration is a promise that the type is opaque, and a promise that holds in one direction only is worse than none.
A registered leaf claims the scalar form of the same union through the leaf path, so neither variant loses its spelling.

Precedent: cattrs treats a type with a registered structure hook as opaque and never considers it in union disambiguation, which only ever looks at attrs classes.
Rejected: keeping the registry out of the union filters and requiring an explicit tag on every union with a registered leaf in it, which pushes the cost of an introspection accident onto every user of such a union, to spell out a variant the leaf path resolves on its own.
