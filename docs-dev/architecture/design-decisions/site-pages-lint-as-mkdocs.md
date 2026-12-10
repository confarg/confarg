# Site pages lint as MkDocs

`.rumdl.toml` lints `docs/**/*.md` and `examples/**/*.md` with rumdl's `mkdocs` flavor, through `[per-file-flavor]`; every other Markdown file keeps the default flavor.

The documentation site renders those pages with Python-Markdown and the admonition and tab extensions, a dialect rumdl's default flavor does not know.
Under it, the sentence-per-line reflow reads `!!! note` and its indented body as one paragraph to rejoin, and the code under `=== "uv"` as indented code to unindent, so the site publishes both as plain text (BUG-321).
The `mkdocs` flavor reflows an admonition's body inside the admonition, leaves a tab's body alone, and reports list content indented by fewer than the 4 spaces Python-Markdown needs (MD077), which the site would render outside its list item.
GitHub renders 4-space list content the same, so the tutorials read alike in both places.

Rejected: the flavor for every file, which raises MD077 and MkDocs-style anchor slugs across `docs-dev/` and the root README, which only GitHub renders, and the slugs there are GitHub's; a `<!-- rumdl-disable -->` pair around each admonition and tab, which protects the blocks someone remembered to wrap, and the next page that gains one meets the same reflow.

Precedents: rumdl ships the `mkdocs` flavor for MkDocs and Material sites, admonitions, content tabs and the 4-space list rule included.

Cost: two flavors to keep in mind: a page moved in or out of `docs/` and `examples/` changes the rules it is held to.
