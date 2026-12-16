# The argv lexing helpers stay in the CLI parser

`_looks_like_flag`, `_normalize_eq_args`, `_value_run`, `before_separator` and the other helpers that split argv into flags and values live in `_parse_cli`, beside the loop that reads argv, and are imported from there.
A leaf module holding them was declined (REF-155): it would have been worth making only to break an import cycle, and there is none left for it to break.

- No module outside `confarg.cli` imports `confarg.cli`, so the adapters' modules import `_parse_cli` at module level.
- `_tags` imports `_parse_cli` at module level, and `_parse_cli` imports `_tags` inside `_parse_cli`, the one function that calls it, to import the classes argv names before any path resolves.
  The scans in `_tags` need the path walk (`_walk_path`, `_step_states`, `_names_at`) as well as the lexing helpers, and the walk reads the whole type system, so moving the lexing helpers alone would not have removed that import.
- The reader of the class a tag names, `class_named`, lives in `_naming`, which construction-time readers import, so nothing below `_parse_cli` imports `_tags`.

The cost is the one function-level import, and that a module needing only the lexing helpers loads the whole CLI parser, which `import confarg` loads anyway.
