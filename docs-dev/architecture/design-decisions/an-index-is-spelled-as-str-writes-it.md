# An index is spelled as `str()` writes it

A list's index keys were read by bare `int()`, in construction and in the merge, while a fixed tuple's and a namedtuple's were read by `_types._fixed_position`, and argv, the environment and a `${xs.0}` reference by `_listops._list_index`, which take an index only as `str()` writes one.
So one key meant two things by the sequence it stood under: on `{"x": {"+1": 1, "0": 2, "2": 3}}`, a `list[int]` built `[2, 1, 3]` and a `tuple[int, int, int]` refused `dict keys must be integer indices`; a file's `xs: {"01": 5}` patched index 1 where `--xs.01` was refused; and a caller's `True` or `1.5` key was index 1 (Q-11).

**Every sequence, on every channel, reads an index key as `_types._spelled_position` reads it: text `str()` writes for an integer (`0`, `3`, `-1`), or an integer, never a `bool`.**
`01`, `+1`, `-0`, `1_0`, a digit padded with a space and a non-ASCII digit spell no index, and nor do a `bool` and a `float`.

The integer is kept because it is a key a caller's data or a tagged YAML key (`!!int 1: 5`) holds as the index it is, and because `str()` writes it as the text the rule accepts; a plain YAML key is its text already ([a YAML key is its text](a-yaml-key-is-its-text.md#a-yaml-key-is-its-text)).

`_spelled_position` is the one reader, asked by construction's reader of an index-keyed dict (`_construct._read_index_keys`, through `_fixed_position` for a fixed-length sequence), by the merge (`_merge._apply_list_ops`, `_merge._patch_needs_the_type`, `_merge._navigate_append_spec`), by the locals layer (`_pipeline._lookup_path`, `_pipeline._below_at`, `_pipeline._LayerReading._lay_index_patches`), by the default layer's reading of an index-keyed dict (`_default_layer._index_keyed`), and by the union's arity filter (`_construct._try_fixed_seq_variants`).
On text it answers what `_list_index` answers, so the walk, a reference and a file agree.

## What it costs

A configuration that loaded before is refused: a file's `xs: {"01": 5}` below a list is `Cannot patch list 'xs' with key '01', which spells no index`, and a dict built as a list with such a key is `dict keys must be integer indices`.
The fix is to write the index as the integer reads (`"1"`), which is also what `dump_file()` writes; confarg has not shipped, so no deprecation period stands between the two readings.

## Rejected

- **Keep `int()` for a list.**
  Nothing that builds changes; a list and a fixed tuple keep reading one key differently, and a `bool` or a `float` key stays an index.
- **Keep `int()` for text and refuse a `bool` or a `float` key.**
  The smallest change; it removes the two readings no author means and keeps the file's leniency, so a file and argv still disagree on `01`.

## Precedents

JSON Pointer (RFC 6901) takes only `0|[1-9][0-9]*` as an array index; jq refuses any string index into an array, so it does not settle the text case; [collection patches](../cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index) already cite JSON Pointer for the walk.
Python's `int()` is the lenient reading, and the one the code started with.
