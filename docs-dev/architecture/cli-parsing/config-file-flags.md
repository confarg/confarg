# Config file flags

`--<config_flag>[.subpath][+] FILE…` is intercepted before field lookup, so a field named like `config_flag` could never be set; `_check_reserved_key_conflict`, the one shadow check for reserved top-level names, refuses that field up front.
`_addresses_key` is the one test for "this token belongs to a reserved namespace", shared by the config flag and the locals namespace across CLI and env.

The adapters read `--config` files off argv with vanilla's loop, in command order ([CLI adapters](../cli-adapters/model.md#argv-is-the-only-writer)).
`_config_pairs_in`, the scan that reads the `--config` pairs before any value is typed, is also cyclopts' pre-parse refusal of a bare occurrence, which cyclopts would otherwise read as an implicit value and assert on.

The first path may carry the `=` spelling (`--config=a.yaml b.yaml` reads both) on vanilla and cyclopts; argparse's `=` binds the one path after it and its parser exits on the rest, an approved divergence ([whole-value flags](../cli-adapters/whole-value-flags.md#whole-value-flags)).

The multi-file run is spelled space-separated on vanilla, argparse and cyclopts (`--config a.yaml b.yaml`) and by repetition on click and typer, an approved divergence: a click `Option` cannot vary its token count, so the flag registers `multiple=True`, which binds one path per occurrence and lets the framework's parser exit on the tokens of a space-separated run before any confarg code runs.
It is the config flag's half of the [list syntax divergence](../cli-adapters/list-syntax-divergence.md#list-syntax-divergence), which approves only the multi-token field flags and leaves this one here; the `--<config_flag>.<subpath>` scoped flags and the locals flag are runs too, and decline the same way.
Repetition is the spelling the two frameworks teach their own users, the lean [design decisions](../design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom) settles, and the contract suite pins the decline beside the argparse `=` tests ([testing](../testing.md#list-syntax-split)).
