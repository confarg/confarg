# Reading beside a host

`load_known()` and `merge_known()` read a background configuration, always loaded, rarely changed and the same across an application's commands, off argv ahead of the application's own parser, on whatever framework, and hand every other token back ([front-ends converge in three layers](../design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).
A foreground configuration, tweaked run by run, needs help and completion, which need the flags registered with the host: that is the adapters' use, and these entries do not replace them.

```python
config, rest = confarg.load_known(Config, cli_prefix="cfg")
args = parser.parse_args(rest)  # argparse, click, typer, cyclopts or the application's own
```

## One loop, in the mode an adapter's argv is read in

Nothing new reads argv.
`_api._merge_known` runs vanilla's loop in its `host_parsed` mode, the one the adapters' CLI channel is written in ([argv is the only writer](../cli-adapters/model.md#argv-is-the-only-writer)), with no `host_binds`: no host has parsed argv yet, so every confarg flag is read by vanilla's own count, a run ended by `ends_run` too ([below](#what-is-settled)).
That mode already tells the host's tokens from confarg's, a positional or subcommand token no flag consumes and a flag outside the prefix; the loop records the index of each one it skips (`handed_back`), and `_parse_cli.tokens_as_typed` maps them back to the tokens as typed, so that a `--name=value` of the host's comes back as one token, never split.

So a flag under the prefix means on `load_known()` what it means on `load()`, and the contract and differential suites hold it: their `known` loader reads every contract argv through `_merge_known` and refuses what comes back as `load()` refuses a stray ([testing](../testing.md#contract-suite)).
Two tokens differ.
A token `load()` refuses as a stray, past a fixed-length flag's last position (`--cfg.pair 1 2 3`) or after a one-token flag, is the host's positional here, and comes back: refusing it would refuse `--cfg.db.port 6000 build`, the use the entry is for.
A short option inside a run, which `load()` reads as an item, is the host's too ([below](#what-is-settled)).

## What is settled

- The prefix is required, and an empty one is refused with a `ValueError`, as a malformed one is on every entry ([cli_prefix](cli-prefix.md#a-prefix-is-dotted-identifiers)).
  On an adapter, a field named like one of the host's options collides at registration; here nothing registers the flags, so without a prefix `Config.verbose` would read the application's own `--verbose` without a word.
  The signature says it: `cli_prefix: str` is a keyword of each entry's own, and the other options are `KnownOptions`, `MergeOptions` but the prefix ([one option set](../pipeline/api-seams.md#one-option-set)).
- A run ends at the next `--flag`, as vanilla's does, or at a short option, a `-` then a letter (`_parse_cli.looks_like_short_option`, which `_merge_known` hands the loop and `_config_pairs_in` as `ends_run`, and `_value_run`, the one reader of a run, asks).
  `build --cfg.tags a -v` gives `['a']` to `tags` and hands `-v` back, where `load()` reads `['a', '-v']`: vanilla has no short option, so on `load()` the token has nothing else to be, while beside a host it is the application's own, and taking it would drop it without a word.
  A number stays an item, `-inf` and `-nan` included (any token `float()` reads, as cyclopts asks, where argparse hands `-inf` back), and so do a lone `-` and `-_x`.
  A `=` does not end a run, so `--cfg.tags=-O2` carries a dash-led item, the escape for a dashed value everywhere ([the `=` form](../design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value)).
  A flag that takes one value or a fixed count still takes the token, as on `load()`: `--cfg.name -v` sets `name`, since the flag needs a value and the token can be nothing else.
  A short option first leaves a bare occurrence: `--cfg.tags -v` clears `tags`, as argparse's `nargs="*"` reads it.
  argparse's `parse_known_args`, the parsers built on it (tyro, jsonargparse) and cyclopts end a run at such a token, and so does the argparse adapter, by the parser's own test.
  The config flag's run of paths is one too ([config-file flags](config-file-flags.md#config-file-flags)): `--cfg.config prod.yaml -v` loads one file, but `--cfg.config prod.yaml build` loads `build` as a second file, where loading one file ahead of a subcommand is this entry's most common use.
  The remedy is placement, a list flag after the positionals, or a `--` after it.
  Rejected: *one path per occurrence beside a host*, the clicklike adapters' registration, for the reason a `=` does not end a run; `myapp build --cfg.config prod.yaml` and `--cfg.config prod.yaml -- build` are the spellings.
- A bare `--` ends the reading, as on the adapters (`_parse_cli.before_separator`, the one reader of the rule): it and every token after it come back, after the host's tokens met before it, so the host still honours it.
  argparse's own `parse_known_args(["--v", "--", "x"])` keeps the `--` in its extras the same way.
  `load()` refuses the token.
- A merge suffix on the bare prefix, `--cfg+` or `--cfg-`, is refused in `load()`'s words (`_parse_cli._suffixes_the_prefix`), as the bare `--cfg` on a struct root is: the namespace is confarg's alone, and the host could only call the token unknown.
  On an adapter the host refuses it first, as a flag it never registered.
- A host option whose value looks like a confarg flag needs the `=` form: in `--name --cfg.verbose true` the flag is confarg's, and the host meets `--name` with no value, which it refuses; `--name=--cfg.verbose` is one token, and the host's.
  No token is read twice, which the adapters' two readers accept in this one case ([meaning](../design-decisions/front-ends-converge-in-three-layers.md#meaning)).
- No help and no completion: the `--help` token is the host's, and comes back.

## Rejected

- *A `return_unknown_args=True` keyword on `load()` and `merge()`*, tyro's spelling (`tyro.cli(..., return_unknown_args=True)`): the return type would flip on a flag, and `MergeOptions`, which the adapters' `merge_*` and `from_*` take too, would carry a key that means nothing there.
- *A splitter alone*, `own, rest = split_argv(Config, cli_prefix=...)` then `load(Config, argv=own, ...)`: two calls with the prefix given twice, and the files read twice, since a `--cfg.config` file types the flags after it, so the splitter has to load it to split.
  argparse (`parse_known_args`), simple-parsing and typed-argument-parser return the value and the rest from one call, as these entries do.
- *An optional prefix*, `load()`'s default: the theft above, which no refusal would catch.
  absl's `FLAGS(argv, known_only=True)` needs none because its flags are registered globally and collide at definition; Hydra's needs none because a `key=value` override is no option; pydantic-settings leaves it optional because it registers with the parser.
- *`=` ends a run*, the argparse adapter's reading (`equals_ends_a_run`): `--tags=a b` would build `['a', 'b']` on `load()` and `['a']` on `load_known()`.
- *A run ends where vanilla's does*: the how-to's own placement, `myapp build --cfg.tags x -v`, would put `-v` in `tags`, and the application would never see it.
- *A run ends at any dash-led token*: it would hand back the negative numbers vanilla reads, `--xs -1 -2`.
- *argparse's own test of an option*: no parser is at hand to ask, and its negative-number rule changes with the Python version (`-1e3` ends a run up to 3.13, not from 3.14).
- *Refusing a short option inside a run*: no token would be lost, but `myapp build --cfg.tags x -v` would fail, and the one remedy would be moving `-v`, since a `--` ends confarg's whole reading.
- *Answering `--cfg.help` itself*: a new in-band spelling, and an exit from a library call where `load()` raises.
