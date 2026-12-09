---
filed: 2026-09-12
where:
  - src/confarg/cli/cyclopts/_register.py::populate_app
  - docs-dev/architecture/cli-adapters/completion.md
effort: L
risk: low
impact: behavior
severity: minor
---

# FEAT-1 — Uneven shell-completion coverage

argparse (argcomplete), click and typer complete confarg's flags, registering from the line being completed, on every shell their framework supports; cyclopts has no confarg completion.
Completion is the one place where per-framework divergence may turn out to be acceptable — decide that explicitly rather than by omission.
See [cli-adapters/README.md](../../architecture/cli-adapters/README.md).
