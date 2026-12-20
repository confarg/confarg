# The ruff hook and the dev dependency carry one pin

`ruff` rides in the dev dependency group, pinned `==` to the exact version the `ruff-pre-commit` hook's rev names, and a bump moves both in one revision.
`uv run <tool>` falls through to `PATH` for a tool the project does not carry, so with the hook alone pinning ruff, `uv run ruff check .` would answer to whatever ruff the machine has installed, and report hits and Markdown reformats the hook's version knows nothing of on a clean tree (REF-66).

Rejected: a `repo: local` hook running `uv run ruff`, which would single-source the version as `ticket-boards` and `architecture-anchors` do; ruff-pre-commit gives the hook an isolated install of its own, so linting a revision never depends on the working copy's venv being synced, and `pre-commit autoupdate` names the next rev.
Renovate bumps both in one grouped PR ([Renovate](renovate-proposes-aged-upgrades.md#renovate-proposes-aged-upgrades-and-only-security-fixes-for-python-dependencies)).
Cost: two pins that must move together, and a bump that wants its new lint sites and Markdown reformats settled in the same revision, since the `ruff-format` hook covers Markdown.
