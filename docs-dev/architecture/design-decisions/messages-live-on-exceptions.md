# A user-facing message lives on the exception that raises it

An error message raised from more than one site is built by a classmethod factory on its exception class, not by an f-string at each of them (REF-51, REF-69, REF-77, REF-120).
What differs between the sites is an argument: `ConfargError.append_names_no_field` takes what each channel calls the mount and the remedy it offers, `--config+` and `Environment variable 'APP_CONFIG+'`, so the reason is spelled once and the channels' own spellings stay theirs.
The per-variant breakdown of the ambiguity refusal stays out of `exceptions.py`: it reads `_struct_fields` and `_construct._struct_needs`, so it lives as a module-level builder in `_construct.py`.
The threshold is duplication, not user-facing-ness: a message with one call site is written where it is raised, and most of them are.
A factory left with one call site is folded back into it, and refusals that differ only in a clause share one factory that takes it: `TypeCoercionError.cannot_construct` builds every `Cannot construct X at Y` refusal, `cannot_coerce` every `Cannot coerce` one, a hint or a union's reasons included (REF-153).
Nor is it tidiness: a message spelled at four call sites drifts, and the drift is invisible because no test reads more than one of them.
Spelled at four sites, two of the "Unknown argument" messages lost the quotes around the flag, so the same failure printed `'--foo'` or `--foo` depending on which branch of `_parse_cli` noticed it.

A factory that says where a value stands writes `at {_spelled_where(path)}` and is handed the spelled path, so the root reads `at the root` in every one of them and no call site spells it by hand (BUG-290, REF-109).

Where such a message reaches a user, the flag is quoted: `Unknown argument: '--no-value1'`.
That matches the messages beside it (`Missing value for '--value1'`) and cyclopts; argparse and click leave it bare, and the divergence from them is deliberate, since confarg's flag paths are dotted and a bare `--db.hosts.0-` at the end of a sentence is hard to see the end of (maintainer-chosen).

A message puts no article before a name it interpolates, a class, a builtin, a holder, since the name's spelling does not tell its sound (BUG-364, maintainer-chosen): `an instance of Inner, or a dict of its fields, builds one`, `does not take a value of type int`, `populate B on a second app`, `its member Ellipsis is of type ellipsis`, where a fixed `a` would print `a Inner`, `a int`, `a app` and `a ellipsis`.
pydantic writes `instance of Inner` and CPython `must be str, not int` for the same reason; choosing `a` or `an` from the first letter, as the `inflect` package does, was rejected: `an UserConfig`, `a HTTPServer`.
An article stays before a word drawn from a closed set that only ever takes it (`a {fmt} file`, `TOML`, `YAML` or `JSON`).

The constraint on the factories is that `exceptions.py` imports nothing from `confarg`.
`_dictexpr` is allowed to depend on the standard library and this one module, and no more ([README § Source map](../README.md)), so an import here would pull the type machinery into `_dictexpr`'s closure.
A factory therefore cannot reach `_src_type` or `dotted_name`: the caller formats the piece and passes it in.
