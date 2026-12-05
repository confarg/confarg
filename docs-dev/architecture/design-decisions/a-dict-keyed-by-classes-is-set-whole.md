# A dict keyed by classes is set whole on argv and in the environment

A `type[X]` key is read as a `type[X]` value is: the class its dotted path names, checked against `X`, through every route a key takes (FEAT-73).
Construction reads it with `_construct.read_key`, the merge meets two paths to one class as one key through the same reading (`TypedAt.key_identity`), and `dump()` writes it by the path that imports back as it.
Which key types are read at all is one predicate, `_coerce._reads_as_a_key`: every variant a type reference or a leaf `_is_coercible_leaf` names (`_is_read_from_text`), asked by construction and by `dump()` alike.
A union key type holding a `type[X]` reads a key as the union reads a value: `dict[type[Exception] | str, V]` reads `builtins.ValueError` as the class and `other` as the text.

**On argv and in the environment, such a dict is set whole.**
`--w '{"json.JSONDecodeError": 1}'` and `APP_W='{"json.JSONDecodeError": 1}'` read as a file's `w: {json.JSONDecodeError: 1}` does.
A flag or a variable spelling a key segment by segment is refused at parse, naming the whole-value form with a placeholder key:

| input | refusal |
|---|---|
| `--w.json.JSONDecodeError 1` | `Unknown argument: '--w.json.JSONDecodeError' ('w' is a dict keyed by classes, each key a class's whole dotted path: set the dict whole, --w '{"<module>.<Class>": ...}')` |
| `APP_W__JSON.JSONDECODEERROR=1` | `Environment variable 'APP_W__JSON.JSONDECODEERROR' has no matching field ('w' is a dict keyed by classes, …: set the dict whole, APP_W='{"<module>.<Class>": ...}').` |

`_parse_cli._class_key_at` is the one answer to "does this path key such a dict?": the first segment below the root at which every way of the walk stands on a dict whose key type holds only `type[X]` variants (`_is_keyed_by_classes`).
The CLI loop asks it of every flag, after the cast is detected, and the environment of every variable, its casts included (`_parse_env._refuse_a_class_key`), so a delete, an append and a cast below such a key are refused as a value is.
The walk itself is untouched: the walk over a file's data steps into the key `json.JSONDecodeError` as the one segment it is there.
A key type that also reads text (`type[X] | str`, `type[X] | None`) takes a segment as a key, as it does today, so `--u.other 1` sets the key `other`.

Why it holds on every channel:

- **No key is one segment on argv.**
  A bare word is never imported ([dotted imports](../types/dotted-imports.md#a-bare-word-is-never-imported)), so a class key is a dotted path, which argv splits into as many segments as it has dots.
- **The environment lowercases a key**, where a class path holds case: `APP_W__KPKG.TEXT` reads the key `kpkg.text`, which imports nothing, and `APP_W__BUILTINS.INT` reads only by the accident of a lowercase path.
  Refusing every such variable keeps the channel's answer the flag's.
- **A dotted `str` key already has this boundary on argv**: `--d.a.b 1` addresses the nested `d.a.b`, never the key `a.b`, which only the whole value spells.

## What it costs

- Setting or refining one entry of such a dict from argv or the environment takes a whole value, which merges beside the keys lower layers hold, as any whole dict value does.
- Deleting one entry is a file's alone (`json.JSONDecodeError: {__unset__: true}`); argv and the environment delete the whole field (`--w-`) and set what remains.
- The `json` cast is a key segment there as on every dict (`--w.json`, `APP_W__JSON`), refused with the same remedy, since a dict key wins over a cast word ([real field wins](../cli-parsing/casts-and-reserved-words.md#real-field-wins)); the plain whole value spells the same object.

## Rejected

- **Joining segments until they import as a class** (`--w.json.JSONDecodeError 1` read as the key `json.JSONDecodeError`): a walk state that spans segments, imports while parsing argv, a nested class (`pkg.Outer.Inner`) that a shortest match reads as `pkg.Outer`, and nothing for the environment, whose lowercasing it cannot undo.
  Its cost is the feature's several times over, for a spelling the whole value already has.
- **Showing the flag's segments below the dict as the key** (`--w '{"json.JSONDecodeError": ...}'`): on a dict of structs `--s.json.JSONDecodeError.port 1` would show `json.JSONDecodeError.port`, which imports nothing; telling a nested class (`pkg.Outer.Inner`) from a class and a field of its value (`pkg.Cls.port`) takes an import, and the environment's lowercased segments are no path to show at all.
  One placeholder answers both channels alike.
- **Leaving the per-key flag to construction's refusal**: it is loud, but names the failed import of the first segment (`cannot import 'json'`), not the remedy.
- **Refusing it on argv only**, and letting a lowercase variable through: the channels would answer one path two ways.
- **The `json` cast on a class-keyed dict alone**: a second rule beside "a dict key wins", for one key kind; changing that rule for every key type that reads no such word (`dict[int, V]`, `dict[Enum, V]`) is a question of its own.
- **Not reading class keys at all**, the workaround being a `dict[str, V]` the application imports, or a `list[tuple[type[X], V]]`: kitzen's table from a measure's class to its writer reads naturally as a mapping, and the core of the reading, construction, the merge and the dump, was a predicate away.

## Precedents

pydantic 2 takes a class object as a `type[X]` key and refuses its dotted path as text (`Input should be a subclass of Number`), run.
jsonargparse 4.53 takes `--w.builtins.int 1` on a `dict[type[Number], int]`, reading everything after `--w.` as one key, and keeps it as the text `'builtins.int'`, never the class, run.
`functools.singledispatch`'s registry and `copyreg.dispatch_table` are mappings keyed by classes in code; none read such a key from text.
