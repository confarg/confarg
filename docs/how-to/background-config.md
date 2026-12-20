---
icon: lucide/layers
---

# Read a configuration ahead of your own parser

Some configuration is always loaded, rarely changed and the same whatever command the application runs: a database to connect to, a cache directory, a log level.
It still wants an override on the command line now and then, but it has no place in the application's own options, its help or its completion.

`confarg.load_known()` reads that configuration off the command line first, whatever parser the application uses, and hands back every token it did not read:

```python
import argparse
from dataclasses import dataclass, field

import confarg


@dataclass
class Db:
    host: str = "localhost"
    port: int = 5432


@dataclass
class Settings:
    db: Db = field(default_factory=Db)
    cache_dir: str = "~/.cache/myapp"
    tags: list[str] = field(default_factory=list)


settings, rest = confarg.load_known(Settings, cli_prefix="cfg", env_prefix="MYAPP_")

parser = argparse.ArgumentParser()
parser.add_argument("command")
parser.add_argument("-v", "--verbose", action="store_true")
args = parser.parse_args(rest)
```

```bash
myapp --cfg.db.port 6000 build -v
# settings.db.port == 6000, and argparse parses ['build', '-v']
```

The application's parser can be argparse, click, typer, cyclopts or one of its own: `rest` is a list of strings, in the order they were typed, ready for it.
Every other source reads as with `confarg.load()`: files, environment variables, `--cfg.config path.yaml`, and `${...}` expressions.
`confarg.merge_known()` returns the merged dictionary instead of the built object, as `confarg.merge()` does.

## When to use it, and when an adapter

Use `load_known()` for a *background* configuration, the one described above.
For a *foreground* one, tweaked run by run, use an [adapter](https://confarg.github.io/confarg/examples/) instead: it registers every flag with your parser, so that `--help` lists them and the shell completes them.
`load_known()` registers nothing: your parser's help does not mention the `--cfg.*` flags, and it does not complete them.

## How the command line is split

- Every flag of confarg's lives under the prefix, `--cfg.<field>`, and the prefix is required.
  Nothing tells your parser about confarg's flags, so nothing else would stop a field named `verbose` from reading your own `--verbose`.
  A prefix is one or more identifiers joined by dots, `cfg` or `app.db`; any other raises a `ValueError`.
- A flag under the prefix is read by `confarg.load()`'s rules, and refused in its words: `--cfg.db.prot 1` is an unknown field, not a token handed back.
- Everything else comes back, as typed: your positionals, your options and their values, a `--name=value` token unsplit.
- A list takes every token up to the next `--flag` or short option (`-v`, a `-` then a letter, that is no number like `-inf`), and so does `--cfg.config`.
  `--cfg.tags a b build` gives `build` to `tags`, and `--cfg.config prod.yaml build` loads `build` as a second configuration file.
  Write such a flag after your positionals (`myapp build --cfg.config prod.yaml -v`), or end it with `--`.
  An item that starts with a `-` and a letter needs the `=` form, one item per flag: `--cfg.tags=-O2 --cfg.tags+=-Wall`.
- A bare `--` ends the reading.
  It comes back with everything after it, so that your parser still sees it: `--cfg.tags a -- -x.txt` hands back `['--', '-x.txt']`.
- An option of yours whose value looks like a confarg flag needs the `=` form.
  In `--name --cfg.db.port 1` the flag is confarg's, and your parser meets `--name` with no value; `--name=--cfg.db.port` is one token, and yours.

## Where `confarg` stops

- No help text for the `--cfg.*` flags, and no completion; document them in your own help, or use an adapter.
- The split happens once, ahead of your parser: a subcommand of yours cannot change what confarg reads.
