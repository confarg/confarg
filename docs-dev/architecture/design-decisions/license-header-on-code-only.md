# Code carries an SPDX header, everything else is annotated in `REUSE.toml`

Every Python file under `src/`, `tests/` and `docs-dev/todo/`, every workflow and the repository's TOML and YAML configuration start with two SPDX comment lines: a file copyright tag naming `2026 confarg contributors` and a license identifier tag naming `MPL-2.0`.
Markdown, `docs/`, `examples/`, `uv.lock` and the comment-less dotfiles are covered by one annotation in `REUSE.toml`.
The `reuse` pre-commit hook runs `reuse lint` on the whole tree, with the license text in `LICENSES/MPL-2.0.txt`; the root `LICENSE` stays for GitHub and the package metadata.

The split follows what the header is for.
MPL-2.0 is a per-file copyleft whose Exhibit A asks for a notice in each source file, so that a file copied out of the repository keeps its terms, and the wheel ships `src/` without `REUSE.toml`.
Documentation and examples are not vendored, and their bytes are shown to readers: `markdown-code-snippet` embeds `examples/` into the README and the docs, the console blocks replay commands that print fixtures, and the boards' front matter must stay the first thing in the file.

`REUSE.toml` names the annotated paths rather than `**`, so a code file added without its header still fails the lint.

Precedents: HashiCorp puts the same two-line copyright and SPDX license identifier header on its MPL-2.0 code (Terraform, Vault); the REUSE specification recommends inline headers where a comment fits and `REUSE.toml` for the rest.
The SPDX form replaced Exhibit A, which 135 files carried in its three-line form.

Rejected: a header in every file (pollutes the rendered docs and the replayed console output, and cannot reach JSON, CSV, PNG or the lock file) and `REUSE.toml` alone (passes the lint but leaves shipped files without a notice, against MPL's per-file intent).

Cost: a new code file needs the header by hand; the hook names it when it is missing.
