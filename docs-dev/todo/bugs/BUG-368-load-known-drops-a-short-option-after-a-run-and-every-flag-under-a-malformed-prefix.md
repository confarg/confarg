---
filed: 2026-12-14
where:
  - src/confarg/_api.py::_known_options  # refuses an empty prefix only
  - src/confarg/_api.py::_merge_known  # calls _parse_cli with no ends_run
  - src/confarg/cli/_sources.py::host_binds  # the argparse adapter's ends_run, the shape to reuse
  - docs/how-to/background-config.md  # § How the command line is split
effort: S
risk: medium
impact: config
severity: critical  # a token or an override dropped with no error
introduced_by: [FEAT-70]
---

# BUG-368 — load_known drops a short option after a run, and every flag under a malformed prefix

`load_known` and `merge_known` lose a token or an override with no error in two ways.

A run of values, a list flag's or `--cfg.config`'s, ends only at the next `--flag`, so a short option of the application's after it is read as a value: `--cfg.tags x -v` puts `-v` in `tags`, and the application's parser never sees it.
`--cfg.config prod.yaml -v` loads `-v` as a configuration file.
The argparse adapter ends a run at a token argparse reads as an option (`ends_run`, from `host_binds`), so the two read the same argv apart.
The how-to advises writing such a flag after the positionals, which is where a trailing `-v` meets it.

`_known_options` refuses an empty `cli_prefix` only.
Under `'cfg.'` or `'--cfg'`, no flag of the user's carries the prefix, `host_parsed` mode hands every one back, and the override is lost; `load()` refuses the same prefix with an `UnknownArgumentError` (`_parse_cli._strip_cli_prefix`).

Fix direction: end a run at a token shaped like a short option, `-` then a letter, as `ends_run` does for argparse; refuse a prefix with a leading `-`, an empty segment or a segment that is no identifier, in `_known_options`; and update the how-to's paragraph on runs.
See [reading beside a host](../../architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host).

Origin: latent since FEAT-70, which added `load_known` and `merge_known` on vanilla's loop in `host_parsed` mode.
The adapters pass the loop the host's `ends_run`; FEAT-70 passed none, and validated the prefix for emptiness only.

```python
from dataclasses import dataclass, field

import confarg


@dataclass
class C:
    port: int = 1
    tags: list[str] = field(default_factory=list)


confarg.load_known(C, cli_prefix="cfg", argv=["build", "--cfg.tags", "x", "-v"])
# expected: (C(port=1, tags=['x']), ['build', '-v'])
# actual:   (C(port=1, tags=['x', '-v']), ['build'])

confarg.load_known(C, cli_prefix="cfg.", argv=["--cfg.port", "2"])
# expected: an error naming the malformed prefix, as load() raises one
# actual:   (C(port=1, tags=[]), ['--cfg.port', '2'])
```
