# Look-alike code that behaves differently stays apart

A collapse is worth making when the copies are the same code: one loop written three times (`_construct._first_that_builds`), one filter spelled four ways (`_callable._fillable_params`).
It is declined when the copies only share a shape, and the one function replacing them would have to take every difference between them as a parameter.
The differences are then still all there, but they move out of the code, where a reader sees them, into a table or a flag, where a reader has to work them out.
Two collapses are declined on that ground (REF-52):

- The four scalar coercions in `_typedload/_coerce.py` (`_coerce_bool_value`, `_coerce_int_value`, `_coerce_float_value`, `_coerce_str_value`) all pass a native value through, parse a token and refuse anything else.
  But `bool` refuses a bad token with its own message, which lists the accepted words; `int` passes an `int` through but refuses a `bool`; `float` refuses an `int`; and `str` parses any string, not only a token, so a `StrEnum` member becomes its plain value.
  Driving all four from `_SCALAR_COERCIONS` would need each entry to carry what it passes through, what it parses and how, and a special case for `bool`, which is four functions' worth of rules spread across a table, saving about ten lines.
- `_dictexpr`'s `_strip_anchor` and `_name_anchor` share their one common step, `_replace_spans`, run over `_anchor_markers`.
  What is left differs: one drops the root markers a name follows, the other names every marker and has to pick a stand-in spelling the body does not use.
  Folding them further saves two lines.
  The other duplication in `_dictexpr`, between `_resolve_single` and `_map_expressions` (since folded into `_map_references`, REF-158), is a real one and is collapsed: their loops differ only in what a span becomes, so `_rewrite_spans` writes the accumulate loop and a `Callable[[_ExpressionSpan], str]` carries each caller's answer, escape handling included (REF-54).

Two pairs of walks over a namedtuple and a fixed tuple are kept apart on the same ground (REF-152).
Construction builds both kinds with one walk (`_construct._construct_fixed`), and default layering and the typed merge read both kinds' positions through `_types._fixed_position`; the two pairs left differ in what they produce:

- `_serialize._serialize_namedtuple` writes a dict keyed by field name, `_serialize._serialize_tuple` a list.
- `cli._build._collect_namedtuple_specs` registers a flag for each field, under its name and its indices, which `--help` shows; a fixed tuple registers its own flag alone (`cli._build._build_leaf_spec`).

Three pairs across the parsers and the flag builder are kept apart on the same ground (REF-156):

- Four places write a value through the argv loop's own writers, `_parse_cli._open_callable_shorthand` then `_parse_cli._restart_restated_node`: the loop, the environment parser twice and argv's naming scan.
  The loop handles a delete between the two, so a writer wrapping both would serve the other three, and its own three lines would cost what it saves.
- `_parse_cli._refuse_a_class_key` and `_parse_env._refuse_a_class_key` share their reason, `exceptions._keyed_by_classes`.
  What is left is how each channel spells the dict's own flag or variable.
- `cli._build._arity` ranks a run above a fixed count, so `tuple[int, int] | None` takes a run, while `_parse_cli._takes_a_run` asks only whether a value is spelled as several tokens.
  One built on the other would ask the same three predicates again.

The walks that copy a node only where something below it changed share their test, `_listops._copied_if_changed`, but not their descent (REF-98).
`_typed_read._walk` steps a typed position to each child and asks what replaces a dict whole, `_serialize._walk_written` carries only the path, and `_dictexpr._map_text` keeps a dict's keys raw in the path where `_walk_written` spells them.
One walker taking a `Callable` per child would carry those differences in each caller's closure, build one closure per node of every configuration a walk reads, and was measured at no saving.

The precedent is Sandi Metz's "duplication is far cheaper than the wrong abstraction", as applied in Kent C. Dodds's "AHA programming": an abstraction that needs a parameter for each of its callers' differences is the wrong one.
The cost is that a change to what the four coercions do share, such as a new way of refusing a value, has to be made four times.
