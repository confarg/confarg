# Framework-neutral flag model

`FlagSpec` is the contract between spec generation and the adapters.
`nargs`: `None` = one value, `"*"` = zero or more, `int` = exact count, `0` = value-less switch (deletes).
The classification is read off the spec (`FlagSpec.value_less`, `FlagSpec.takes_a_run`), once; each adapter only re-expresses it (argparse `nargs`/`store_true`; click `multiple=True`/`is_flag`; cyclopts `consume_multiple`/`n_tokens`/`bool`).
Three flags qualify what `nargs` alone cannot say: `whole_value` ([whole-value flags](whole-value-flags.md#fixed-arity-flags)), `stands_bare` ([a flag that stands bare](a-flag-that-stands-bare.md#a-flag-that-stands-bare)) and `refuses_bare` (a bare occurrence is a missing value, refused before a framework that would assert on it parses, [whole-value flags](whole-value-flags.md#fixed-arity-flags)), each honored by the adapters whose framework can.

`FieldMeta` (via `Annotated`) adds help and metavar without a custom field type.
Help text priority: `FieldMeta.help` > attribute docstring (read from source with `ast`; unavailable for dynamically created classes) > empty.
That prose is `FlagSpec.help`; what confarg adds to it, the default, the positional order, the none hint, is `FlagSpec.note`, kept apart so an adapter can escape confarg's text for its framework's help format without escaping the author's ([framework specifics](framework-specifics.md#help-text-is-format-neutral)).

Which shape a flag takes is one decision, `_build._shaped`, asked of the type the flag sets as resolved: a run that stands bare, a fixed count that takes a whole value and refuses its bare occurrence, or one token.
Every flag that sets a value goes through it, a field, a namedtuple's arity flag, a subkey or element, a class's field or a target's argument, and a non-struct root's bare flag, since vanilla's loop consumes the root's value as it consumes a field of its type ([CLI parsing](../cli-parsing/cli-prefix.md#cli_prefix)).
So a type has one shape wherever it is addressed; a site deciding apart would register one token where vanilla's loop takes a run.

`_spec.py` (the model) and `_build.py` (spec generation) live in `cli/`, beside the other modules every adapter shares; each `cli/<framework>/` holds only what speaks its framework.
`confarg.cli` is the only export path for the four neutral names (`FlagSpec`, `FieldMeta`, `build_static_flags`, `build_dynamic_flags`), and `confarg.cli.argparse` does not alias them, so `import confarg.cli.click` leaves `confarg.cli.argparse` out of `sys.modules`.
`_build.py` must not import argparse.
It imports `_parse_cli` at module level, which holds because no module outside `confarg.cli` imports `confarg.cli`.
