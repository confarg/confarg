# Optionality does not change what a whole value accepts

`--env '{"a": "b"}'` and `MYAPP_ENV='{"a": "b"}'` decode the same for `dict[str, str]` and for `dict[str, str] | None`.
Optionality says what a field may be unset to; it is not a statement about its syntax, so making `| None` the difference between a decoded mapping and a raw string would be a spelling trap.
Both channels ask one predicate, `_types._json_shape_readers` (through `_parse_cli._accepts_object_value` and `_parse_cli._takes_json`), which asks the union arm about every type the bare arm accepts: structs, namedtuples, dicts and callables.
It is literally one test, `_types._reads_json_shape`, applied to the type and then to each non-`None` union variant; nothing may answer only for the bare arm.

A rule for one channel alone would create a divergence, which [invariants](../invariants.md#cross-channel-parity) forbids.
Collections follow the same rule: `list[str] | None` takes a JSON array in the environment, and the CLI's `_union_has_seq_variant` reaches it.

Callables do too: `_is_callable` sits inside `accepts()`, not beside the union walk, so `Callable[…] | None` decodes the blob as `Callable[…]` does, and no second place decides a whole value.
A namedtuple is read as a sequence everywhere ([a namedtuple is a fixed-length sequence](namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence)).
A class named inside the blob registers the callable's argument flags on the adapters, as a `--<field>.class` opener on argv does, through the same walk rather than a scan of its own.

Cost: a token at an `Any`-tolerant `| None` arm decodes, so a target relying on its raw text sees a mapping; nothing in the channel model promises that text.
