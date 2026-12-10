# The board and anchor checks run as always-on pre-commit hooks

`uv run python docs-dev/todo/index.py` — the boards' tables, the front matter and every `where` against the working tree — and `uv run python docs-dev/todo/anchors.py` — every architecture anchor cited in `src/` and `tests/`, and every link between the notes — run as two `language: system` hooks in `.pre-commit-config.yaml`: `ticket-boards` and `architecture-anchors`.
`uv run python docs-dev/todo/names.py`, every name of the code `invariants.md` spells, runs beside them as `architecture-names`.
All three carry `pass_filenames: false` and no `files:` scope, so they run on every commit; since `ci-lint.yml` runs pre-commit, they gate CI too.

Run by hand, the sweeps depend on a contributor remembering the scripts exist: a renamed heading (`## The triad` → `## The quartet`) breaks every citation of it, and nothing fails.
Rejected: a CI step (maintainer's choice, FEAT-25).
A hook fails at commit time, where the fix is one `uv run python docs-dev/todo/index.py` away, and this repository keeps its validity gates inside the tooling that runs every time (pre-commit, actionlint) rather than in CI-only steps.
The hooks are unscoped deliberately: a `files:` filter would spare commits that cannot touch the pattern, but the boards check also catches a commit that deletes or renames a file an open ticket's `where` names, and no fixed pattern can express "anything any ticket points at".

`ticket-boards` runs `index.py` without `--check`, so a stale table is rewritten in place and the run still fails: pre-commit fails any hook that modifies a tracked file, whatever its exit code.
A contributor gets the fix along with the failure, and CI, whose checkout then differs from the commit, fails as under `--check`.
The script needs no flag of its own to exit non-zero after a rewrite, and exits 0 for whoever runs it by hand; a validation error exits 1 and writes nothing.
`end-of-file-fixer`, `ruff-check --fix`, `codespell --write-changes` and `rumdl --fix` in the same config rely on the same contract.

Precedents: the line-endings and actionlint hooks are the same shape, a validity gate that lives in pre-commit, because that is the one tool every contributor runs ([line endings](line-endings-pinned-in-gitattributes.md), [lint holds the line](lint-holds-the-line.md)).

Cost: every commit pays three `uv run` startups on a Windows laptop: about seven seconds for the first two, most of it uv's own rather than the scripts', and about four for `names.py`, most of it parsing `src/`.
A bare checkout pays no more: none of the scripts needs the `.gitignore`d agent protocols, so they run on a fresh clone unchanged.
