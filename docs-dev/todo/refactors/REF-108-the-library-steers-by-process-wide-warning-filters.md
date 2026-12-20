---
filed: 2026-10-20
where:
  - src/confarg/_typedload/_coerce.py::_try_coerce
  - src/confarg/_typedload/_coerce.py::read_as_object
  - src/confarg/_typedload/_construct.py::_quietly_taking  # read_union_leaf's and the struct match's
  - src/confarg/_pipeline.py::below_argv
  - src/confarg/cli/_build.py::_collect_loop_typed_specs
  - src/confarg/_typed_read.py::_read_tagged_leaf
  - src/confarg/_serialize.py
effort: M
needs_design: true  # what the user sees under a `default` or `once` filter changes, and no note picks which
risk: medium
impact: behavior
severity: trivial  # a bug if the inferred race is observed
inferred: true  # the race is read off the documented behavior of catch_warnings; never reproduced
---

# REF-108 — The library steers by process-wide warning filters

Ten `with warnings.catch_warnings():` blocks sit in library paths, most of them added by the fixes for BUG-154, BUG-230, BUG-233 and BUG-234.
`catch_warnings` swaps the module-global filter list, and Python documents it as not thread-safe before 3.14's context-aware warnings: a `confarg.load` on one thread changes what another thread's warnings do while it runs (inferred) — `_try_coerce`'s `simplefilter("error", FloatOverflowWarning)` would turn a concurrent construction's overflow warning into an exception there.
`_try_coerce` also uses the filter as control flow: it raises the warning as an error, catches it, reads the infinity again from the token (`_float_from_text`), and warns again under the flag's spelling.

## The blocks

1. Float overflow, three blocks, each about `FloatOverflowWarning` only:
   - `_typedload/_coerce.py::read_as_object` and `_typedload/_construct.py::_quietly_taking` ignore it on every leaf an expression reads, a pair repeating the same three lines; `_quietly_taking` is the walk `read_union_leaf` and the union's struct match both read a value by;
   - `_typedload/_coerce.py::_try_coerce` turns it into an error on every token a parser coerces.
2. `ConfargWarning` silenced around a whole run, four blocks (the registration dry run is silenced on purpose: [a float reads an int as its digits](../../architecture/design-decisions/a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits), "each overflow warns once"):
   - `_pipeline.py::below_argv` and `cli/_build.py::_collect_loop_typed_specs`, the registration of the adapters;
   - `_typed_read.py::_read_tagged_leaf`, a whole `construct`;
   - `_serialize.py::_read_quietly` and `_same_value`, the read-backs of a dump.
3. `_serialize.py::_serialize_held_object` and `_reading_tag` record with `catch_warnings(record=True)` and replay what was kept with `warn_explicit`, original filename and line included.

Only `ConfargWarning` is silenced by 2, not everything.
[FEAT-77](../features/FEAT-77-the-object-dump-is-forensic-with-no-read-back-promise.md) removes the dump's read-backs, and with them `_read_quietly`, `_same_value`'s block and the whole of group 3.

## What closing it changes for a user

Taking the filter swaps out also removes a side effect of them.
Every exit of a `catch_warnings` block bumps the filter version, and Python clears a module's `__warningregistry__` ("already shown at this location") when it sees a stale version.
So under a filter that dedupes by location, `default` or `once`, an identical warning from the same line is shown again after every swap, and today confarg swaps on every load.

Run, isolating the cause (Python 3.12.11):

```python
def warn_():
    warnings.warn("same", UserWarning)


# under simplefilter("default"), twice:
warn_()  # -> 1 shown (Python's once-per-location)
with warnings.catch_warnings():
    pass  # then warn_(), twice -> 2 shown
# registry: {'version': 12, ('same', UserWarning, 8): True}  ->  after the swap and a second warn_(): {'version': 14, ...}
```

The registry's version moves with each swap, which is the clearing: this is run, not inferred.

Run on confarg, `--x 1e999` at a `float` field, loaded twice under `warnings.simplefilter("default")`, counting the warnings shown and the callers of `catch_warnings`:

```text
vanilla          -> 2 warnings; catch_warnings entered by: _typedload/_coerce.py:_try_coerce
argparse adapter -> 2 warnings; catch_warnings entered by: _pipeline.py:below_argv, cli/_build.py:_collect_loop_typed_specs, _typedload/_coerce.py:_try_coerce
```

With group 1 alone applied to the tree (run, then reverted), vanilla shows 1, once per location as Python documents.
The adapters would keep 2, since their registration (group 2) still swaps on every load (inferred: that patch was not run on the adapter), so the dedupe would differ between front-ends: a cross-channel discrepancy no one asked for.
Under `error` and under `always`, and in the location each warning reports, the output was identical to today's.

## The choice

- (a) Accept Python's once-per-location under `default`, for all three groups or none.
  A user who filters with `default` sees one overflow warning per line instead of one per load, on every front-end alike.
  Costs: the sinks of group 2 (through `_parse_cli`, `_parse_env`, whose four `warnings.warn` sites count `stacklevel=4` from where they are, and the whole of `construct`) and, for group 3, a reimplementation of `warn_explicit`'s location capture; either puts the reported location, which a `default` filter keys on, at risk.
- (b) Keep the per-occurrence behavior with the swaps gone, which needs the private `warnings._filters_mutated()` or an explicit reset of the registries, on purpose, after each load.
  Nothing a user sees changes; the library depends on a private function.
- (c) Leave the filters as they are.
  Nothing changes, and the inferred race stays.

Only (a) with all three groups, or (c), leaves every front-end alike.

## Design of group 1, which was built and reverted

- `_typedload/_coerce.py`: `type OnOverflow = Callable[[str, float, str], None]` (spelling, infinity, path); `_overflowed(text, infinity, path, on_overflow)` warns where it did, `stacklevel=4`, when the sink is `None`, and calls the sink otherwise; `_coerce_float_value(value, path, on_overflow=None)`; `_coerce_leaf(tp, value, path="", *, on_overflow=None)`.
- `read_as_object` and `_quietly_taking` pass `_ignore_overflow`; `_try_coerce` passes a sink that notes the overflow, then warns once after the coercion with the `FloatOverflowWarning` naming the spelling, `stacklevel=3` as before.
- Threaded through `_construct_scalar`, `_construct_scalar_variant` and `_first_scalar_variant_taking` (a sixth parameter, `noqa: PLR0913`), all defaulting to `None`.
- The trap: a helper that called the float coercer (`_coerce_scalar(builtin, value, path, on_overflow)`) added a frame, and the warning reported `_coerce.py` instead of `_construct.py`.
  A `_scalar_coercer(builtin, on_overflow)` that returns the coercer (a `functools.partial` for the float) keeps the frames.
- The exotic edge: a registered leaf coercer that itself calls confarg and overflows inside a read-side block warned nothing before and would warn now.
- The test that fails first: `tests/_typedload/test_coerce.py::TestFloatCoercion::test_an_overflow_is_steered_without_swapping_the_process_wide_filters`, parametrized by `read_as_object`, `read_union_leaf` and `_try_coerce`, spying on `warnings.catch_warnings` and recording what `showwarning` is given (`_try_coerce` warns once with the flag's spelling, the two readings nothing).
