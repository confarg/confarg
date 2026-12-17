---
filed: 2026-11-17
where:
  - src/confarg/_parse_cli.py::_parse_cli  # the host_parsed branches; one reader would have them report what they leave to the host
  - src/confarg/cli/_merge_tail.py::_merge_from_argv
  - src/confarg/cli/argparse/_register.py  # where a wrapped parse_known_args would be installed
  - src/confarg/cli/_clicklike/_options.py::_install_bare_filter  # the parser hook click and typer would share
  - src/confarg/cli/cyclopts/_context.py::_merge_app
  - docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md
---

# Q-15 — At v0.0.16, do the adapters keep two readers of argv?

Not to be answered before the release of v0.0.16; the version was 0.0.11 when this was filed.

[Front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers) keeps the host framework parsing confarg's flags, with confarg's loop reading the same argv after it, and keeps one reader inside the host as the fallback "if double reading keeps producing tickets".
This ticket is the appointment to check that, and to settle the point for good.

## What to look at

- The bugs filed since 2026-11-17 in which a token is read twice, dropped, or read by one grammar where the host bound it by another.
  The history of `docs-dev/todo/bugs/` since that date lists them, closed ones included.
- Whether BUG-332 and BUG-346 closed by the rule the decision states, a count the loop is given before it reads, or needed a question about the host's own parameters after all.
  They closed together on 2026-11-24 by the count, each adapter reading it off the `nargs` it registers ([a flag is read by what the host bound to it](../../architecture/cli-adapters/model.md#a-flag-is-read-by-what-the-host-bound-to-it)), with one question to a host: where argparse ends a run, which its parser's `_parse_optional` answers, a tokenizer rule that depends on the Python version and on the option strings the host registered, not on any parameter's arity.
  They needed two more rules: every reader of argv stops at the first bare `--`, and a `--` click binds as an option's value is refused rather than followed.
- What the generated differential suite found on the adapters in the meantime.

## The options

- Keep the three layers.
  Nothing changes; the *Rejected for now* paragraph of the note becomes *Rejected*, with the count beside it.
- One reader inside the host.
  The flags stay registered, for help and completion; the host's parse is wrapped so that confarg's loop takes its tokens out of argv first, and the host parses the rest.

## What is known about one reader

A prototype was run on 2026-11-16 with the real `populate_*` registration and the real loop (Python 3.12, argcomplete 3.7.2, click 8.5.1, typer 0.29.1, cyclopts 5.3.3), on a target with a `str`, a `tuple[int, int]`, a `list[int]`, a `Literal` and an `int` field, beside a host `--name`, `-v` and positional `files`.

The change it needed:

- nine lines in `_parse_cli`: a list the three `host_parsed` skip branches append the skipped indices to, and a stop at a bare `--`;
- a helper of fifteen lines returning the tokens confarg takes and the tokens it leaves, with a `--key=value` put back together;
- argparse: `parse_known_args` replaced on the parser instance, a subparser's included (`_SubParsersAction` calls it);
- click and typer: the parser's `parse_args` wrapped from `make_parser`, as `_install_bare_filter` does today;
- cyclopts: the rest handed to `app.parse_args`.

Dropping the second reader would cut about 110 code lines, as [`footprint.py`](../footprint.py) counts them.

What it gave, the same on argparse, click and typer:

| argv | host | confarg |
|---|---|---|
| `--host h a.txt` | `files=['a.txt']` | `{'host': 'h'}` |
| `-- --host y` | `files=['--host', 'y']` | `{}` |
| `--name --host y` | its own refusal, `--name` requires an argument | |
| `--name=--host --n 3` | `name='--host'` | `{'n': 3}` |
| `--pair [1,2] 3` | `files=['3']` | `{'pair': [1, 2]}` |
| `--host` | | `Missing value for '--host'`, on all four |
| `--color ${host}` | | `{'color': '${host}'}`, with no choice gate involved |
| `--nope 1` | its own "no such option" | |
| `--host --help` | help is shown | |

`--help` listed the five flags on all four hosts.
Completion of a choice value, of a flag prefix and of a host flag after a list was identical with and without the wrapper on click and typer, which the wrapper leaves alone under `ctx.resilient_parsing`.
On argparse it was correct only with the wrapper standing down while `_ARGCOMPLETE` is set; left on, `--color <TAB>` offered every flag and every file.

Its costs, as run:

- a list's run swallows what follows it: `--xs 1 2 a.txt` and `--xs 1 2 -v` give `a.txt` and `-v` to `xs` on every host, since a single-dash token is a value to vanilla (`-1` must be one);
- the host checks no choice: `--color green` passes the parse and is refused at build, in confarg's words;
- click's help describes its own list spelling while vanilla's is the one read.

Not tested: cyclopts' completion; the flags registered from a scan of argv (only the static ones were registered); a class a `--config` file names changing how a flag below it is split; Python 3.13 to 3.15.
The argparse hook, an instance attribute shadowing `parse_known_args`, is no documented extension point.

Under one reader, the adapters' `bound_count`, `Registration.counts` and `ends_run`, `_sources.host_binds`, `_parse_cli`'s `host_binds` fence, `_RefusingBareAction`, `cli/_argv.py`, the choice gates and `_require_argv_spells` have no caller left (inferred from what the prototype did not need).
