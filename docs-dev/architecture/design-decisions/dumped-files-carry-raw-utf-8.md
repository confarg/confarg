# Dumped files carry raw UTF-8

`dump_file` writes every format as UTF-8 with the text spelled as it stands: `_render_yaml` passes `allow_unicode=True`, `_render_json` passes `ensure_ascii=False`, and `_dump_file` opens every file with `encoding="utf-8"` (and `newline="\n"`, the byte-level concern of [line endings](line-endings-pinned-in-gitattributes.md#line-endings-are-pinned-in-gitattributes)).
The TOML writer needs no choice of its own: `tomli_w` escapes nothing, and TOML is specified as UTF-8, so a non-ASCII value reads the same in a dumped file whatever the format.
Escaped (`naïve` as `na\xEFve` in YAML, `na\u00efve` in JSON), the byte stream would be pure ASCII and the `encoding` argument unobservable: no test could tell whether it was there.

Precedents: `python -m json.tool` ships `--no-ensure-ascii` as the opt-out to the same default; PyYAML's `allow_unicode` is the same switch for YAML.
Cost: a reader that assumes a non-UTF-8 locale code page sees mojibake — but YAML and JSON carry no encoding declaration to honor, so the escape is no fix for such a reader either, only less readable output for everyone else.
