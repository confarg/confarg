---
filed: 2026-12-07
where:
  - src/confarg/_tags.py::_ArgvNaming
  - src/confarg/_tags.py::collect_tags
  - src/confarg/_parse_cli.py::_argv_named_nodes
effort: S
risk: low
impact: none  # no output found to change; inferred, see the body
severity: trivial
inferred: true  # no end-to-end output was found wrong: the doc _ArgvNaming writes rescues the typing of a plain tag
---

# REF-125 — The naming scan ahead of the loop reads argv un-normalized

`_parse_cli._argv_named_nodes` is handed argv as vanilla's loop reads it by `_parse_cli` (`_normalize_eq_args` first), and raw by `_tags._ArgvNaming.__init__`, the naming the registration and completion scans read.
Its own lexical scan splits no `=`, so the two callers answer apart on an `=`-spelled naming:

```text
argv = ['--f.class=some.Mod']
_argv_named_nodes(_normalize_eq_args(argv), ...)  -> frozenset({('f',)})
_argv_named_nodes(argv, ...)                      -> frozenset()
```

An `=`-spelled class key names the node to the loop and not to the scans ahead of it, so a lower layer's naming may type a flag below that node for registration where the loop does not.
No wrong registration or merge was built from it: the doc `_ArgvNaming` writes as it reads argv names the node too, and is read first (*(inferred)* that this covers every case).

Normalizing in `_ArgvNaming.__init__`, or once in `collect_tags` for every scan it runs, closes it; the scans already take `_EqValue` tokens, as the loop's call proves.
Normalizing once in `collect_tags` would also stop it splitting argv up to three times per call (`_strip_argv_prefix`, `argv_key_values`, and here), the "one walk" REF-26 left: [token consumption](../../architecture/cli-parsing/token-consumption.md#token-consumption).
