# Renovate proposes aged upgrades, and only security fixes for Python dependencies

`.renovaterc.json` holds every proposed upgrade until its release is at least 4 days old, security fixes included, which Renovate otherwise raises at once: a malicious release is most often caught and yanked within days, and a fix that waits 4 days costs less than a compromised one taken on day one.

The Python dependencies (the `pep621` manager, which also updates `uv.lock`) and the Python version (`pyenv`, reading `.python-version`) get security fixes only, the shape of Renovate's `security:only-security-updates` preset scoped to those two managers, with vulnerabilities read from GitHub's alerts and from osv.dev.
The library has zero runtime dependencies and declares its extras and dev tools with lower bounds, so a routine bump buys nothing a user meets, while each one is a lock churn to review.
Pre-commit hooks and GitHub Actions get regular upgrades: no vulnerability feed covers them, so security-only would mean never bumped.

A tool pinned twice, as a hook rev and as an `==` dev dependency, is re-enabled on both and grouped into one PR, so the pins move together ([one ruff pin](one-ruff-pin.md#the-ruff-hook-and-the-dev-dependency-carry-one-pin)): `ruff` and `markdown-code-snippet`.

The hook revs are commit SHAs followed by `# frozen: <tag>`, the format `pre-commit autoupdate --freeze` writes; Renovate reads the tag from that comment and keeps the format when it bumps a rev.
Renovate runs daily in `schedule-update-deps.yml` as a GitHub App private to the repository, whose token expires within the hour and whose commits GitHub signs; a personal access token would act as a maintainer, and the workflow's own `GITHUB_TOKEN` can neither edit workflow files nor open a PR that triggers CI without approval.
The `renovate-config-validator` hook validates `.renovaterc.json` with `--strict`, which also fails a config that needs migration.

Cost: a security fix waits 4 days after its release, and a Renovate PR for a security fix in `uv.lock` may also move transitive dependencies the resolver picks, which no age check covers.
