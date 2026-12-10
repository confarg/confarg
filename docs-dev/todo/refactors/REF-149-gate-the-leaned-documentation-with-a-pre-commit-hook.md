---
filed: 2026-12-10
where:
  - .pre-commit-config.yaml
effort: S
risk: low
impact: none
severity: trivial
---

# REF-149 — Gate the leaned documentation with a pre-commit hook

Step 24 of the [documentation leaning plan](../plans/documentation-leaning.md#gate): make the files under `where` say the same with fewer words, by the rules the plan states.
A hook that fails on a ticket ID in `src/`, `docs/`, `examples/`, `README.md` or `docs-dev/architecture/` outside `design-decisions/`, on bold in the Markdown of those folders, and on a version-control command anywhere in tracked documentation.
