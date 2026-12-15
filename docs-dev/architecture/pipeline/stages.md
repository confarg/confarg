# Stages and intermediate representations

## The pipeline

```text
argv  ──▶ _parse_cli ─┐                        build()
env   ──▶ _parse_env ─┼─▶ _merge_sources ─▶ lay defaults ─▶ resolve_expressions ─▶ drop untouched ─▶ strip locals ─▶ construct ─▶ T
files ──▶ _files ─────┘   (_pipeline.py)    (_default_layer)  (_dictexpr)                                             (_typedload)
                          config < env < CLI
```

`load()` is `merge()` then `build()`.
`build()` lays the target's field defaults (`_default_layer.lay_defaults`), resolves the expressions (`resolve_expressions`), drops what no source touched (`drop_untouched`), strips the locals (`_strip_locals`) and constructs (`_typedload._phase.two_phase` over `_typedload._construct.construct`), unwrapping `__root__` for a non-struct target.
The field defaults are the layer below every source, laid in `build()` rather than in `merge()` ([design decisions](../design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer)).
Construction walks twice: a dry pass that collects every error and calls no constructor, then the real one; `check()` stops after the dry pass ([design decisions](../design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found)).

## Plain dicts as the intermediate representation

Every stage before construction produces and consumes plain nested `dict`s, of two kinds:

1. the merged dict: the union of all sources, `${...}` still literal (`merge()`);
2. the resolved dict: the same shape, expressions evaluated over the target's field defaults, the patches pending over a default applied, each number of its field's type wherever one type is known for it (`resolve(target, data)`).

Why: it makes the API decomposable (stop, inspect, persist or hand-assemble at any seam), keeps the engines independent of where data came from, makes round-tripping trivial, and lets the contract tests assert byte-equality across front-ends.

Cost: the dict is untyped and stringly keyed, so structural mistakes surface late (in `build()`), and reserved keys (`__root__`, `__cast__`, `__include__`, …) live in the same key space as user data: a file reads them as its own and the other channels may not write them ([config files](../config-files/reserved-keys.md#reserved-file-only-keys)).
The list ops alone are kept out of it, as markers no channel types ([deep merge](deep-merge.md#no-channel-types-an-op)).
