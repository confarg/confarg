---
filed: 2026-11-13
where:
  - .gitignore  # line 19, `parts/`, from the Python template
  - README.md  # the `readme/parts` snippets and console blocks, lines 604-661
effort: S
risk: low
impact: none
severity: trivial  # no user of the library meets it; a clean checkout fails the hook (and, inferred, the replay)
inferred: true  # the replay failing on a clean checkout is read from the `cwd:` directive, only the snippet hook was run
introduced_by: [BUG-322]  # inferred: it made the README's app real under examples/readme/ (see Origin)
---

# BUG-348 — `.gitignore`'s `parts/` pattern hides `examples/readme/parts/`, which the README quotes

`.gitignore` line 19 is `parts/`, a Python-template pattern for build output, and it matches the folder `examples/readme/parts/` at any depth.
The folder holds `db.py`, `db_config.yaml`, `myapp.py`, `named_db_config.yaml` and `servers.yaml`, and `README.md` annotates blocks with `<!-- snippet: /examples/readme/parts/... -->` and replays console blocks with `cwd:examples/readme/parts`.
None of its files is tracked, so a clean checkout has no such folder: the `markdown-code-snippet` hook fails on the first annotation and the console blocks have no working directory to run in *(inferred, the replay was not run on a clean tree)*.
On a developer's tree the files exist untracked, so every local run is green.
Fix direction: anchor the pattern (`/parts/`, which is what the template means) or add `!examples/readme/parts/`, then track the five files; check the other template patterns (`lib/`, `var/`, `build/`, `share/`) against `examples/` and `docs/` the same way.

Origin: latent since the folder was created.
Line 19 entered with the first `.gitignore` (2026-06-14) as the standard Python template.
The README's `parts` section is from the README's own history (the `wip` revisions, no ticket), and BUG-322 moved the README's apps into `examples/readme/` *(inferred: the folder's creation is not in any tracked revision, since it was never tracked, so no revision can be named)*.

```console
$ git ls-files examples/readme/parts | wc -l
0
$ git check-ignore -v examples/readme/parts/myapp.py
.gitignore:19:parts/	examples/readme/parts/myapp.py
$ # a copy of the tracked README.md and examples/readme/ only, as a clean checkout has them
$ markdown-code-snippet --check --root . README.md
README.md:604: no such file: .../clean/examples/readme/parts/db_config.yaml
```
