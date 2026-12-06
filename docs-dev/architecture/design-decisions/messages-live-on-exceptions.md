# A user-facing message lives on the exception that raises it

An error message raised from **more than one site** is built by a classmethod factory on its exception class, not by an f-string at each of them.
`InvalidConfigFileError` and `LocalsError` were written that way from the start; `ConfargError.root_cast_not_object`, `ConfargError.include_siblings_need_a_dict` and the three `UnknownArgumentError` factories followed once the duplication had cost something (REF-51, closed).
The construction-error factories in `typedload/` followed before they could drift a second time (REF-69, closed): `TypeCoercionError.wrong_shape` for the six shape refusals, `TypeCoercionError.not_a_subclass` for the type-ref constraint refusals, and `TypeCoercionError.tag_not_a_subclass` for the class-tag refusal, which FEAT-29 split off so it could name `call:`, plus a `none_sentinel` keyword on `cannot_coerce` carrying the none-word remedy.
The arity and index-key refusals of a fixed-length sequence followed once they had drifted on the type's name, a namedtuple named by `__name__` and a fixed tuple by its repr (REF-77, closed): `TypeCoercionError.wrong_length` and `TypeCoercionError.keys_not_indices`, each site naming the type through `_spell_type`, and the Callable's shape refusal now goes through `wrong_shape`.
The append mount that names no field followed (REF-120, closed): `ConfargError.append_names_no_field` takes what each channel calls the mount and the remedy it offers, `--config+` and `Environment variable 'APP_CONFIG+'`, so the reason is spelled once and the channels' own spellings stay theirs.
The per-variant breakdown of the ambiguity refusal stays out of `exceptions.py`: it reads `_struct_fields` and `_construct._struct_needs`, so it lives as a module-level builder in `_construct.py`.
The threshold is duplication, not user-facing-ness: a message with one call site is fine where it is raised, and most of them still are.
The point is not tidiness either — a message spelled at four call sites drifts, and the drift is invisible because no test reads more than one of them.
Two of the four "Unknown argument" spellings had already lost the quotes around the flag, so the same failure printed `'--foo'` or `--foo` depending on which branch of `_parse_cli` noticed it.

A factory that says where a value stands writes `at {_spelled_where(path)}` and is handed the spelled path as before, so the root reads `at the root` in every one of them and no call site spells it by hand (BUG-290, REF-109).

Where such a message reaches a user, the flag is **quoted** — `Unknown argument: '--no-value1'`.
That matches the messages beside it (`Missing value for '--value1'`) and cyclopts; argparse and click leave it bare, and the divergence from them is deliberate, since confarg's flag paths are dotted and a bare `--db.hosts.0-` at the end of a sentence is hard to see the end of (maintainer-chosen).

A message puts **no article before a name it interpolates** — a class, a builtin, a holder — since the name's spelling does not tell its sound (BUG-364, maintainer-chosen): `an instance of Inner, or a dict of its fields, builds one`, `does not take a value of type int`, `populate B on a second app`, `its member Ellipsis is of type ellipsis`, where a fixed `a` printed `a Inner`, `a int`, `a app` and `a ellipsis`.
pydantic writes `instance of Inner` and CPython `must be str, not int` for the same reason; choosing `a` or `an` from the first letter, as the `inflect` package does, was rejected: `an UserConfig`, `a HTTPServer`.
An article stays before a word drawn from a closed set that only ever takes it (`a {fmt} file`, `TOML`, `YAML` or `JSON`).

The constraint on the factories is that **`exceptions.py` imports nothing from `confarg`**.
`dictexpr` is allowed to depend on the standard library and this one module, and no more ([README § Source map](../README.md)), so an import here would pull the type machinery into `dictexpr`'s closure.
A factory therefore cannot reach `_src_type` or `dotted_name`: either the caller formats the piece and passes it in, or — as for `root_cast_not_object`, whose value is always JSON the cast has just decoded — the argument provably cannot be a token and `type()` names it correctly unaided.
Holding that line is why `_locals_file_flag` is a module-level helper in `exceptions.py` rather than a call into `cli`.
