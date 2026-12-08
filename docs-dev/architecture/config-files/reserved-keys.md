# Reserved file-only keys

`__include__`, `__root__` (a non-struct target's value at a document root, and a fragment's whole content when mounted -- see [include semantics](include-semantics.md#include-semantics)), `__cast__`/`__value__` ([types](../types/stealing-rule.md#cast-pinning-in-files)), the four list ops `__append__`, `__delete__`, `__delete_after__` and `__base__` ([deep merge](../pipeline/deep-merge.md#no-channel-types-an-op)) and the node delete `__unset__` ([design decisions](../design-decisions/a-file-spells-an-op-in-its-value.md#a-file-spells-an-op-in-its-value)) are dunder keys, and only a configuration file writes one.
`_defaults.RESERVED_KEYS` lists them, and `_parse_cli._reserved_segment` is the one test the other routes are put to: a flag (`--d.__cast__`), an environment variable and a mount point (`--config.d.__base__`, `<PREFIX>CONFIG__…`) whose path spells one is refused, and so is a JSON value that holds one at any depth, on argv or in the environment (`_cast.decode_json`, [a decoded value is data](../design-decisions/a-decoded-value-is-data.md#a-decoded-value-is-data)), and a CSV/TSV header naming one where the name becomes a dict key (`_files._load_csv_table`).
The default env separator is also `__`, so with it a variable cannot spell a dunder at all; a custom separator can, and is refused the same way.

The refusal is what makes the keys mean the same thing wherever they reach the merge.
Until FEAT-3 the CLI could type them below a dict, and `--d.__cast__ int --d.__value__ 5` built a `dict[str, int]` field as the integer 5.
Anything that must work in every channel (such as the locals namespace) therefore avoids the dunder form.
A field named like a reserved key cannot be set, which [real field wins](../design-decisions/real-field-wins.md) does not rescue: a file always read the key as its own ([design decisions](../design-decisions/merge-ops-are-markers-no-channel-types.md#merge-ops-are-markers-no-channel-types)).

`dump()` refuses a dict key named like one, at any depth, naming its path (`_serialize._data_key`, asked by a typed dict's writer and an `Any` node's), and so does `dump_file` of an instance, which goes through it: a file would read the key back as its own, the op or the include, rather than as data.
Until BUG-241 it wrote the key, and the reload failed or meant something else.
A raw dict passed to `dump_file` is a document, so it is never refused: its `__append__` is the op and its `xs+` a key, as a file reads them.
Precedent: `tomli_w` refuses a value TOML cannot represent rather than writing an approximation of it.

## Why a root value sits under `__root__`

The top level of a configuration layer is always a mapping; for a root that isn't a struct, that mapping holds more than the value, so the value needs a key of its own, and `__root__` is that key.
Every stage before construction reads nested dicts keyed by path ([plain dicts](../pipeline/stages.md#plain-dicts-as-the-intermediate-representation)), so the key gives a list or a scalar root a path as a field has one, and `build()` unwraps it.
Beside the value stand what is no part of it: the [locals namespace](../locals.md#derived-name), `__include__` and the list ops; and at a [mixed root](../cli-parsing/cli-prefix.md#a-mixed-root-is-set-whole-or-by-field) (`dict[str, int] | A`) a top-level `a: 3` is a field of `A`, so only `__root__` says the value is the whole root.
A document whose top level is a list or a scalar is refused at the root (`InvalidConfigFileError`, "one value rather than a configuration layer"), and TOML has no such top level at all; below the root, a [mounted fragment](include-semantics.md#include-semantics) may be one.
Precedent: pydantic v1 spelled a non-model root as a `__root__` field, and v2 kept it as `RootModel.root`; Hydra and pydantic-settings require a mapping at the root instead.
