# No untyped rewriter

confarg types no env or argv override from the values a document holds, so it offers no command or function that composes files, overrides a few values and writes one file back.
Decided on Q-6, which dropped the plan of a `confarg merge base.yaml prod.yaml -o out.yaml -- --db.port 5433` command.

Why: the override half would need a second env and argv parser, which take from the composed document the key casing, the arity and the types the first pair takes from the target, and a second pipeline, which loads the files before it reads the overrides.
[One merge pipeline](one-merge-pipeline.md) exists so that no reading of the sources drifts from another.
confarg's user is an application whose configuration is nested and typed, and whoever only edits a file has tools made for that.

What works without it, for a document with no target:

- Composing files: `merge(dict, argv=[], files=[...])`, then `resolve(dict, merged)`, then `dump_file()`.
  Includes, references and the reserved keys apply; an argv path over a bare `dict` root is refused, and a variable below it is ignored with a warning.
- Overrides: a dataclass with one `Any` field, the files mounted on it by `--config.doc base.yaml`.
  A leaf is read as text (`--doc.port 5433` gives `'5433'`), a misspelled path adds a key, and `--doc.tags+` is refused since `Any` is not a list.
  `--doc.port.int 5433` stays a cast in the resolved dict.
  An argument that fits none of this is declared as a typed field.

Cost: `dump_file()` keeps no comment or quoting and writes YAML keys sorted, and an untyped override has no type to be read by.

Rejected:

- **The plan as drafted on 2026-09-26**, `confarg.untyped` inside this distribution: coerce an override to the type of the value the file holds, refuse a path the files do not hold, write through ruamel.yaml or tomlkit.
  The typed env and argv parsers it would mirror have about doubled since, and its own parity suite was there to catch the drift a second pipeline brings.
- **A ticket that keeps the want open**: it would have no planned start, and it serves a user confarg is not for.

Precedents: `yq` and `dasel` edit a document with no schema, and that is all they do (not run).
OmegaConf 2.4.0 does it since none of its containers needs a schema: `merge(create(text), from_dotlist(["port=5433"]))` gives the integer by YAML's rules rather than by the value it replaces, `db.prot=1` and `maxconnections=9` each add a key, and `to_yaml()` drops the comments.
