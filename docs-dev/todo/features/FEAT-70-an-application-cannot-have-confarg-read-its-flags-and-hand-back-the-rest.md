---
filed: 2026-11-17
where:
  - src/confarg/_parse_cli.py::_parse_cli  # the host_parsed skip branches already tell the host's tokens from confarg's; they do not report them
  - src/confarg/_api.py  # a public entry beside merge() and load()
  - docs/  # a how-to page: a background configuration read ahead of the application's own parser
effort: S  # the design pass: the entry's name and return shape, and whether a cli_prefix is required
needs_design: true
risk: low  # additive; vanilla and the adapters are untouched
impact: none
severity: minor  # the adapters do it today, at the price of registering every flag with the host
---

# FEAT-70 — An application cannot have confarg read its flags and hand back the rest

confarg has two ways onto a command line: vanilla, which refuses every token it does not own, and the adapters, which register every flag with the host framework so that it lists and completes them.
A third use has no entry: a **background configuration**, always loaded, rarely changed and the same across an application's commands, which the application wants read off argv before its own parser runs, on whatever framework, with no registration.

```python
config, rest = confarg.load_known(Config, argv=sys.argv[1:], cli_prefix="cfg")  # a name to settle
cli(rest)  # the application's own argparse, click, typer or cyclopts parser
```

It is the foreground use, a configuration tweaked run by run, that needs help and completion, and so the adapters ([front-ends converge in three layers](../../architecture/design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).

The loop already makes the split: in `host_parsed` mode it skips "a positional or subcommand token of the host's own", a flag outside the `cli_prefix` and, with no prefix, a flag naming no member of the target.
A scratch run on 2026-11-16 had those three branches collect what they skip, in nine added lines, and a fifteen-line helper return the two token lists; it split every argv tried the way vanilla reads it.

What the entry promises is short, because it has no host:

- the tokens confarg takes are read by vanilla's grammar, so a list's run takes every token up to the next `--flag` (`--cfg.xs 1 2 a.txt` gives `a.txt` to `xs`);
- a bare `--` ends the reading, and it and what follows are handed back;
- no help and no completion for these flags;
- a host option's value that looks like a confarg flag needs the `=` form.

To settle in the design pass:

- the name, and whether it returns the merged dict, the built object or both forms as `merge()` and `load()` do;
- whether a `cli_prefix` is required: without one a mistyped confarg flag is handed to the host as an unknown option, which refuses it in its own words;
- whether a help text for these flags is offered as a string the application can put in its epilog.

It adds a front-end, so an agent does not pick it up while the surface is frozen ([features](README.md)); the maintainer may ask for it at any time.
