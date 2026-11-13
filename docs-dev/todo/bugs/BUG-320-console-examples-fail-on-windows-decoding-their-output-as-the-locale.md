---
filed: 2026-11-09
where:
  - pyproject.toml  # pins pytest-markdown-console, whose runner.py calls subprocess.run(..., text=True)
effort: S
risk: low
impact: none
severity: trivial  # only a test run on Windows whose children write UTF-8 meets it
needs_design: true  # awaits the maintainer's choice between the plugin fix and the in-repo shim below
introduced_by: [PR-35]  # the earliest revision found naming the plugin
---

# BUG-320 — Console examples fail on Windows, decoding their output as the locale

Five console blocks fail on Windows when the examples' child processes write UTF-8: `examples/12_collections/README.md` block 22, `examples/3_scalar_types/README.md` blocks 35 and 36, and `examples/5_generics/README.md` blocks 3 and 4.
`pytest_markdown_console/runner.py` runs each command with `subprocess.run(..., capture_output=True, text=True)` and no encoding, so Windows decodes its output as the locale's cp1252.
The typer and cyclopts error boxes use `┐`, whose UTF-8 bytes include `0x90`, which cp1252 does not map: the reader thread dies, `result.stderr` is `None`, and the runner's `.rstrip` raises `AttributeError`.
CI runs on Ubuntu and does not meet it.

The trigger is the child's encoding, not Windows alone.
Rich draws ASCII boxes when the child's stderr is cp1252, so a plain `uv run pytest` on a default Windows console passes all five blocks (run, 2026-11-13, Python 3.12, `PYTHONUTF8`, `PYTHONIOENCODING` and `LANG` unset).
With `PYTHONIOENCODING=utf-8` in the environment, which makes the children write UTF-8 while the parent still decodes cp1252, the five fail (run):

```console
$ PYTHONIOENCODING=utf-8 uv run pytest "examples/12_collections/README.md::console[22]@line212" -q
...
FAILED examples/12_collections/README.md::console[22]@line212 - AttributeError: ...
(E AttributeError: 'NoneType' object has no attribute 'rstrip', runner.py:106)
```

`PYTHONUTF8=1` passes them too, as it makes the parent decode UTF-8 (run).
It is an environment variable a contributor must remember to export, so it does not close the ticket.

## The two fixes

**(a) In the plugin.**
`pytest_markdown_console/runner.py` line 104 of the installed 0.0.1 calls `_run(command.cmd, cwd, shell=resolved_shell, capture_output=True, text=True, check=False, env=env)`; adding `encoding="utf-8"` there is the one-line fix, then a release and a bump of the pin in `pyproject.toml`.
The plugin is the maintainer's own (author `confarg`), so this is the right place and the cost is a release.

**(b) In this repository, before the plugin is fixed.**
A root `conftest.py` (outside `tests/`, so it covers `examples/`, `docs/` and the README, and outside the published `examples/` tree) whose `pytest_configure` wraps the plugin's private `runner._run` to `kw.setdefault("encoding", "utf-8")`, guarded by an `ImportError` check so `-p no:markdown-console` leaves it inert.
It was verified through an equivalent `-p` plugin: the five blocks pass under `PYTHONIOENCODING=utf-8` and in the plain environment.
A test would run `runner._run(code, cwd, shell=sys.executable, capture_output=True, check=False)` with a child writing `"┐".encode()` to `sys.stderr.buffer` and assert `stderr == "┐"`; it fails today with `None`.
The cost is that it patches a private function of a third-party plugin, and adds a root `conftest.py` whose placement is the maintainer's to choose.

Origin: latent since the plugin was adopted; the earliest revision found naming it is PR-35, and the `text=True` is in the plugin's own runner.

```python
import subprocess
import sys

CHILD = "import sys; sys.stderr.buffer.write('\\u2510'.encode('utf-8'))"
result = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True, check=False)
print(repr(result.stderr))
# expected: '┐'
# actual, on Windows under cp1252:
#           UnicodeDecodeError: 'charmap' codec can't decode byte 0x90 in position 2: character maps to <undefined>
#           None
```
