---
filed: 2026-12-01
where:
  - src/confarg/_serialize.py  # every read-back check, warning and refusal of the object dump
  - src/confarg/_callable.py::_serialize_callable  # the callable half: refusals become placeholders
  - src/confarg/_api.py::dump  # tag_policy removed
  - src/confarg/_api.py::dump_file  # tag_policy removed, the header written on the object branch
  - src/confarg/_files.py::_writable  # placeholders on the object path only
  - docs-dev/architecture/types/serialization.md
  - docs-dev/architecture/design-decisions/the-object-dump-writes-state.md
effort: L
risk: medium  # every object dump changes form or loses a warning; the configuration dumps must not move
impact: api  # tag_policy removed; dump() writes placeholders where it refused
severity: minor  # the dump works today; what changes is what it promises and what it can write
---

# FEAT-77 — The object dump is forensic, with no read-back promise

`dump()` of an object promises today that it reads back as an equal object, or warns, or refuses, and each fix of that promise has exposed the next value it silently breaks (Q-14, answered with its option D2).
The maintainer settled it: the object dump records the state the object holds, best effort, with no read-back promise; it runs no reader, writes the most informative form (every union struct variant tagged, `tag_policy` removed, a union leaf bare), drops every "will not read back" warning, writes a placeholder text where it refused, and `dump_file()` of an object says so in a YAML or TOML header comment.

It cuts about 140 code lines, as [`footprint.py`](../footprint.py) counts them.

The design, its rejections and the order of the work: [plans/feat-77-the-object-dump-is-forensic.md](../plans/feat-77-the-object-dump-is-forensic.md).
