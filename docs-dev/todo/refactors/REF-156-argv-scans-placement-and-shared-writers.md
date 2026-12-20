---
filed: 2026-12-15
where:
  - src/confarg/cli/_build.py::_specs_for_field
  - src/confarg/cli/_build.py::_arity
  - src/confarg/_parse_cli.py::_takes_a_run
  - src/confarg/_parse_cli.py::_refuse_a_class_key
  - src/confarg/_parse_env.py::_refuse_a_class_key
  - src/confarg/_tags.py::_tags_from_argv
effort: M
risk: low
impact: none
severity: trivial
blocked_by:
  - REF-155
---

# REF-156 — Argv scans, flag placement and env writers repeat themselves

The change has three parts.

- Seven scans over argv each repeat the same opening: normalize the argv, skip anything that is not a flag, strip the dashes, read the flag's mode and skip appends and deletes.
  One generator that yields `(key, path, append, delete)` replaces all seven openings.
  It normalizes on each scan, as [token consumption](../../architecture/cli-parsing/token-consumption.md) requires: it does not cache a lexed argv.
- `cli/_build.py` threads `group`, `group_description` and `help_text` through eight functions and spells them out again in 21 `FlagSpec(...)` calls.
  One small placement value with a `.spec(...)` constructor replaces those 53 lines.
  The variant-specs loop, copied three times, becomes one function.
- The env and CLI parsers each write a typed value the same way: open a callable shorthand, restart a restated node, then set the nested key.
  Give them one writer.
  They also share one refusal of a class key, and `_build._arity` and `_parse_cli._takes_a_run` should share one rule for how many tokens a flag takes.

Step 7 of [a leaner source tree](../plans/a-leaner-source-tree.md#steps): 85 to 120 code lines.
