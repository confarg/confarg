# An index is spelled as `str()` writes it

Every sequence, on every channel, reads an index key as `_types._spelled_position` reads it: text `str()` writes for an integer (`0`, `3`, `-1`), or an integer, never a `bool` (maintainer's choice, Q-11).
`01`, `+1`, `-0`, `1_0`, a digit padded with a space and a non-ASCII digit spell no index, and nor do a `bool` and a `float`.

The integer is kept because it is a key a caller's data or a tagged YAML key (`!!int 1: 5`) holds as the index it is, and because `str()` writes it as the text the rule accepts; a plain YAML key is its text ([a YAML key is its text](a-yaml-key-is-its-text.md#a-yaml-key-is-its-text)).

`_spelled_position` is the one reader of an index key; on text it answers what argv's and a reference's `_listops._list_index` answers, so the walk, a reference and a file agree.

Read by bare `int()`, one key would mean two things by the sequence it stands under: on `{"x": {"+1": 1, "0": 2, "2": 3}}`, a `list[int]` would build `[2, 1, 3]` where a `tuple[int, int, int]` refuses the keys; a file's `xs: {"01": 5}` would patch index 1 where `--xs.01` is refused; and a caller's `True` or `1.5` key would be index 1.

## What it costs

A file's `xs: {"01": 5}` below a list is refused, `Cannot patch list 'xs' with key '01', which spells no index`, and a dict built as a list with such a key is `dict keys must be integer indices`.
The index is written as the integer reads (`"1"`), which is also what `dump_file()` writes.

## Rejected

- Keeping `int()` for a list.
  Nothing that builds would change; a list and a fixed tuple would keep reading one key differently, and a `bool` or a `float` key would stay an index.
- Keeping `int()` for text and refusing a `bool` or a `float` key.
  The smallest change; it removes the two readings no author means and keeps the file's leniency, so a file and argv would disagree on `01`.

## Precedents

JSON Pointer (RFC 6901) takes only `0|[1-9][0-9]*` as an array index; jq refuses any string index into an array, so it does not settle the text case; [collection patches](../cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index) cite JSON Pointer for the walk.
Python's `int()` is the lenient reading.
