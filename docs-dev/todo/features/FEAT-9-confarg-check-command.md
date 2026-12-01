---
filed: 2026-09-12
where: []  # new console script (no `[project.scripts]` entry exists yet)
effort: L
risk: low
impact: behavior
severity: minor
---

# FEAT-9 — A `confarg check` command to validate a configuration against a target

In a project environment, `confarg check module.Config -- --config app.yaml --db.port 5433` should run the same pipeline `confarg.load()` runs — every channel, not a single file — resolve the `${...}` expressions, construct the target, then report each error with its key path and exit non-zero.
A lint step for CI and editors, without writing a throwaway script.
It must take the whole argument vector because a configuration file is allowed to be partial: the keys it omits may be supplied by the environment or on the command line, so checking the file alone would report failures that never occur in the real run.
`_import_dotted` already resolves `module.Config` and `load()` already does the work, so the command is mostly argument plumbing plus error formatting.

The command runs `merge()` then `confarg.check()`, which reports every error at once and calls no constructor ([no constructor runs before every error is found](../../architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found)); a `ConfargErrorGroup` gives one line per error.
Open before this becomes work: how the command learns the `load()` keywords the calling program passes in code — `env_prefix` above all, see FEAT-10, which has the same problem; and that importing `module.Config` executes user code, so the command is not safe on untrusted input.
See [pipeline/merge-build-contract.md#merge-build-contract](../../architecture/pipeline/merge-build-contract.md#merge-build-contract).
