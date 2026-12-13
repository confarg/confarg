# A lone value is a run of one token

A variable at a list, a set, a tuple, a namedtuple or a union holding one of them is read as the run of one token the flag reads, by the one shaper `_parse_cli._run_value` (BUG-325, maintainer-chosen).
`APP_TAGS=a` builds `['a']` as `--tags a` does, `APP_X=hello` builds `['hello']` at a `bool | list[str]` as `--x hello` does, and `APP_PT=7` builds `One(x=7)` at a one-field namedtuple as `--pt 7` does.
The variable is not split: `APP_TAGS='a b'` is the one item `'a b'`, as `--tags 'a b'` is.
A JSON value is still decoded first, by the type, as a flag's is ([token consumption](../cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type)).

A lone token that is one `${...}` and nothing around it is the whole value of such a type, as a lone `[`-led token is, on argv and in the environment alike (BUG-257, maintainer-chosen): `--names '${other}'` is the list `other` holds, which the environment, a file and a dict or struct flag already read that way.
`_parse_cli._lone_whole_value` is the one answer, `dictexpr.is_whole_expression` its test, so an interpolation (`pre-${x}`), which resolves to a string, and an escape (`$${x}`), which resolves to its text, stay one item.
Beside another token, or on a repeated flag, it is an item, as the `[`-led token is, and an append (`--names+ '${other}'`) appends it as one item ([a scalar append is one item](a-pending-list-op-is-applied-before-resolution.md#a-scalar-append-is-one-item)).

**An empty variable is the bare flag** where no scalar variant would read it: `APP_TAGS=` is `[]` at a `list[str]` or a `list[int]`, as a bare `--tags` is (maintainer-chosen).
Beside a scalar variant it is the empty token `--p ''` gives, so `str | list[str]` still reads `''` and no variable that worked changes its value; `bool | list[str]` reads `['']`.
At a fixed arity an empty variable is a run of no positions, which construction refuses (`APP_T=` at `tuple[int, int] | None` reads `expected 2 elements, got 0` where a bare `--t` reads `Missing value`, for the reason below).
Which tokens a variable's text spells is decided once, by `_parse_cli._variable_run`, beside the shaper it feeds.

**A fixed arity reads the positions the variable has** (maintainer-chosen).
A variable cannot spell more than one position, so arity 1 builds and a larger arity is refused by construction as the short run it is, as a file's `pair: [7]` is: `expected 2 elements, got 1`, or the namedtuple's `Missing required field 'p.y'`.
argv refuses the same short run at parse time with `Missing value`, which names the flag's usage line; a variable has no flag to complete, so the refusal is construction's.

**A lone token at an optional sequence keeps its none remedy.**
`--xs x` and `APP_XS=x` at `list[int] | None` could each have been the none word that nulls the field ([a lone none word nulls an optional sequence](a-lone-none-word-nulls-an-optional-sequence.md#a-lone-none-word-nulls-an-optional-sequence)), so the one item a lone token makes is a `_LoneRunItem`, and `_construct._reads_none_word` reads the one-item list holding it as it reads a token: its failure ends with `To set this field to None, pass 'none' or 'null'.` ([construction](../types/construction.md#an-optional-field-fails-as-its-variant), maintainer-chosen).
The environment offered the remedy before, because it stored the whole variable as one token, which no sequence takes; argv, which read the token as an item, never did.

## What stays apart

- **A file is not read this way** (approved divergence, maintainer-chosen).
  A file carries native values and spells a one-item list `[a]`, so its `tags: a` at a `list[str]` is refused as no list; a text channel has no other spelling for one item than the item.
  OmegaConf's structured configs and pydantic refuse a document's scalar at a list too.
- **click and typer decline a lone `${...}` on a fixed-arity flag**, as they decline a lone `[`-led one: their exact-count registration binds the positions before confarg reads them ([whole-value flags](../cli-adapters/whole-value-flags.md#whole-value-flags), approved divergence extended, maintainer-chosen).
  `--pair.json '"${src}"'` is the spelling all five take.

## Precedents

Run on 2026-12-06 with a lone variable at a `list[str]`:

- click 8.5 (`multiple=True`), typer 0.29 and cyclopts 5.3 read `APP_TAGS=a` as `['a']` and an empty variable as `[]`, and split on whitespace (`'a b'` is two items).
- pydantic-settings 2.16 and jsonargparse 4.53 read a list from the environment as JSON only, and refuse `a` and an empty variable; jsonargparse refuses `--tags a` on argv as well, so its two channels agree.

confarg's argv took `--tags a` already, so the environment follows its own command line rather than the JSON-only libraries.
OmegaConf and Hydra read an override `names='${other}'` as the node's whole value, never as an item.

## Rejected

- **Keeping the environment strict**, a recorded divergence that a variable spells a list in JSON only: confarg's two text channels would have kept disagreeing on the commonest spelling of one item.
- **Splitting a variable on whitespace**, as click, typer and cyclopts do: it is a new in-band spelling, a path with a space would need JSON, and `--tags 'a b'` is one item on argv.
- **A file's scalar as a one-item list**: no document reader does it, and `tags: 3` at a `list[str]` or a mis-shaped value would silently become a list.
- **An empty variable as the one empty token everywhere** (`APP_TAGS=` → `['']`): an empty variable is how Docker and compose files clear a value, and `['']` stays spellable as `APP_TAGS='[""]'`.
- **An empty variable as no token beside a scalar variant too**: `str | list[str]` would have read `[]` where it reads `''` today.
- **Keeping a lone `${...}` an item on argv**, its whole value spelled through the cast: argv's collection flags alone would have read it so, against its own dict and struct flags.
- **Dropping the none remedy for a lone run**: the item's error is more precise, but a user who meant `None` would get no hint, where `none` in that very place nulls the field.

## Cost

- A variable cannot put an empty item alone in a list (`APP_TAGS=` is `[]`): it takes `APP_TAGS='[""]'`.
- A one-item list's variable no longer refuses a scalar typo at a list field: `APP_PORTS=80` builds `[80]` where it was refused.
