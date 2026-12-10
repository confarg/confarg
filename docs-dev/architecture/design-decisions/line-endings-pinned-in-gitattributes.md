# Line endings are pinned in `.gitattributes`

Text files are LF: `* text=auto eol=lf`, with the PNGs under `docs/assets/` marked `-text`.
The pin binds only the version-control clients that read `.gitattributes`: they check out LF and normalize CRLF on commit.
A client that ignores the file snapshots a CRLF working copy as CRLF, so the `mixed-line-ending --fix=lf` pre-commit hook is the enforcement, and the file declares the answer to every tool that reads it.
Precedents: Kubernetes pins `* text=auto eol=lf`; CPython pins `* -text`, opting out of conversion rather than choosing a direction.
Cost: the binary exclusion list must grow with every new binary suffix.
