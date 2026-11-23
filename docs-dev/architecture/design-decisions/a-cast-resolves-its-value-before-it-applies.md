# A cast resolves its value before it applies

A cast's value may hold an expression on every channel, and it resolves before the cast reads it: `--f.str 'at ${x}'`, `APP_F__STR='at ${x}'` and a file's `{__cast__: str, __value__: 'at ${x}'}` all build `'at 7'`, and `$${x}` in a cast is the text `${x}`, as anywhere else (BUG-327, maintainer-chosen).
Text the expression computes is read by the cast as written text is: `--f.int '1${x}'` builds `17`, and `--c.str '${n}'` at `c: Color | str` builds the text `'red'` the enum would otherwise take.
A result that is no text must already be of the cast's type, as at a plain field: `--f.int '${x}'` builds `7`, and `--f.str '${x}'` is refused, `Cannot coerce int 7 to str`, as a `str` field given `${x}` is.

**One form on every channel.**
argv and the environment store a scalar cast as the file spells it, `{__cast__: <name>, __value__: <token>}` (`_cast.resolve_forced_value`), so every reader of the merged dict meets one shape: the merge lets it replace what lies below (BUG-239), a write below it within one source replaces it as it replaces a scalar (`_merge._open_for_ops`), resolution scans and copies into it, BUG-326's escape and `from_dict()`'s reading of one walk into it, a reference reads it as the value it pins ([values and references](../expressions/values-and-references.md#a-cast-reads-as-the-value-it-pins)), and `dump_file()` writes it as it stands.
Until then argv and the environment stored a `_Pinned`, which PR-50 introduced so that construction would not steal the value, and which every walker but construction treated as an opaque leaf, so the cast's value was neither evaluated nor unescaped and a reference read the pin's `repr`.
`construct()` still reads the dict as a pin (`_construct._try_pinned_dict`), which is all PR-50 needed.

- Rejected: refusing a live `${...}` in a cast's value, on the grounds that a cast disambiguates text and an expression can call `int()` or `str()` itself.
  An expression's result is stolen by the same rule as written text, so `--c '${str(n)}'` at `Color | str` builds `Color.RED`: the cast is the only spelling of computed text as the `str` variant.
  It would not have saved code either: `dump()` writes text spelling `${...}` escaped inside a cast (`{__cast__: str, __value__: '$${HOME}'}` for a `Path | str` holding `'${HOME}'`), so resolution has to enter a cast to unescape it on every channel, and the refusal would have been one more check over that.
- Rejected: reading a computed result as a value, as a plain field does, so that `.int '1${x}'` is refused.
  It needs a marker telling computed text from written text inside the cast, both plain `str` once resolved, and it leaves the cast no use with an interpolation.
- Rejected: converting any result to the cast's type, `.str '${x}'` building `'7'`.
  It is a conversion that exists nowhere else: a `str` field refuses the int `${x}` yields.
- Rejected: keeping `_Pinned` and teaching each walker to enter it.
  Two shapes for one meaning, which every walker written later must know both of; the file's shape was already handled by all of them.
- Precedents (run): OmegaConf 2.3 resolves an interpolation and converts its result to the node's type, `${s}` holding `'12'` reading `12` at an `int` node and `${x}` reading `'7'` at a `str` one; Hydra 1.3's override casts apply to the raw text when the override is parsed, so `int(${x})` is refused and `str(${x})` is the text `'${x}'`, which resolves later — the eager reading confarg's argv had.
- Cost: `merge()` hands back an argv or environment cast as the dict a file writes, no longer as a `_Pinned`, and a path written below a cast in one source replaces it, as it replaces any value.
