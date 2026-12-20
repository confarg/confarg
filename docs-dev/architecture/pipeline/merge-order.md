# Merge order

## Source precedence

```text
config files  <  environment variables  <  command-line arguments
```

All config files share the lowest level.
Within it, later files win:

1. `files=` in the order given;
2. `env_config`, the one file named by that environment variable;
3. `<PREFIX>CONFIG[__SUBPATH]` pointers, sorted by variable name, which sorts by subpath depth: the global file first, then `CONFIG__DB`, then `CONFIG__DB__HOST`, so a more specific file overrides a broader one whatever the environment's iteration order;
4. CLI `--config[.subpath][+]` in left-to-right argv order.

Environment variables are parsed inside the pipeline, not before it, because they can name config files that must be loaded at step 3, before inline env values are applied.

## The single merge pipeline

`_pipeline._merge_sources` is the only implementation of source priority, file-loading order, locals checks and final reference canonicalization.
`confarg.merge()` and the adapters' `merge_*` functions all delegate to it, the adapters writing the CLI channel with vanilla's own loop over argv ([CLI adapters](../cli-adapters/model.md#argv-is-the-only-writer)).
A fix to merge order or file loading goes in this module, and lands in every front-end at once.

The layers are read lowest first, each over what lies below it (`_lower_layers`): the environment's `CONFIG__*` pointers and argv's `--config` pairs, read before any value is typed, then the config level, the environment over it, and argv over both, so a class a lower layer names types the keys a higher one writes below it.
`below_argv` is the same read for an adapter's registration ([design decisions](../design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key)).

`TestPipelineParity` in `tests/cli/test_backend_contract.py` pins, one test each, the cases where front-ends implementing parts of the pipeline themselves would diverge: a custom `config_flag` ignored for env pointers, a trailing `+` ignored, `env_config` unsupported, env config files unsorted, `construct()` called without `__root__` unwrapping.
