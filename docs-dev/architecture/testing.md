# Testing architecture

## Layout

Tests mirror `src/confarg/`: `tests/cli/` for `src/confarg/cli/`, `tests/_typedload/` for `src/confarg/_typedload/`, `tests/_dictexpr/` for `src/confarg/_dictexpr/`; cross-cutting tests live directly in `tests/`.

`tests/tooling/` mirrors nothing, because what it covers ships with nobody: the repository's own scripts, `docs-dev/todo/index.py` first.
They sit under `tests/` rather than beside the scripts so that one suite runs everything and the test files inherit the `tests/**` lint profile.
A script there is imported by path, `docs-dev` being no legal package name, and has its module level `TODO` root monkeypatched at a `tmp_path` tree, so a test never touches the real boards.

## No test keeps time

A test never fails because the machine was slow: a full run under `--cov`, or beside another session, must pass what passes alone.

Hypothesis's per-example deadline defaults to 200 ms, and under load a round trip through files exceeds it, failing as a `DeadlineExceeded` or a `FlakyFailure`.
`tests/conftest.py` loads a profile with `deadline=None`.
No test states a per-example time budget (none passes `deadline=`), so the deadline is a library default and not a bound this suite wrote; an explicit `deadline=` on a test would still hold.
Health checks are left on: `too_slow` was not seen to fail under load.

A bomb test, which states that the refusal comes before the walkers expand the bomb, counts the Python functions the call starts (`tests/_work.py`, `sys.monitoring` `PY_START` on `PROFILER_ID`, not the id coverage takes) and bounds the count rather than seconds.
Each bound is twice the count measured on CPython 3.12, and says so beside it; 3.13 and 3.14 measured within 2 % of 3.12.
The count is the same under `--cov`, and it scales with the work: with `MAX_COPIED` four times higher the include and reference bombs run twice their bound, so a raised budget or an expansion before the refusal fails them.
The alias bomb and the merge chain do no work that grows with the budget (their cost is flat, shape-walked and linear), so their bounds guard against the expansion being reached at all.
`TestResolutionScalesLinearly` compares counts of two sizes.

## Contract suite

Parity is enforced by tests, not by review.
`tests/_loaders.py` wraps the five front-ends, and vanilla's second entry, behind a `confarg.load()`/`merge()`-compatible interface:

| Loader | Pipeline |
|---|---|
| vanilla | `confarg.load` |
| known | `_api._merge_known` → a token handed back refused as a stray → `build` |
| argparse | `make_parser` → `parse_args` → `from_namespace` |
| click | `populate_command` → `CliRunner.invoke` → `from_context` |
| typer | `populate_command` → `TyperCommand.main` → `from_context` |
| cyclopts | `populate_app` → `from_app` |

typer has no runner that takes a pre-built command (`typer.testing.CliRunner.invoke` calls `get_command` on the app itself and would discard the populated one), so `TyperLoader` invokes `command.main` directly under a redirected stdout/stderr.
Standalone mode exits on success too, so an empty result holder is what tells the loader typer rejected argv itself.

`tests/cli/test_backend_contract.py` holds every behavior shared by the front-ends, written once against the parametrized `loader` fixture.
Only framework-specific behavior (help text, registration idioms, completion) goes in the per-backend directories; what the click and typer adapters share is covered once by the contract suite, so `tests/cli/test_clicklike.py` holds only the shared helpers neither public surface exposes ([CLI adapters](cli-adapters/clicklike-seam.md#the-clicklike-seam)).
Writing a shared behavior per backend would let the backends drift.

The `known` loader reads argv as `load_known()` does, with no prefix where a contract test gives none, which only the public entry refuses: so the suite holds that a flag means on `load_known()` what it means on `load()`, and that what `load()` refuses as a stray is exactly what `load_known()` hands back ([reading beside a host](cli-parsing/reading-beside-a-host.md#one-loop-in-the-mode-an-adapters-argv-is-read-in)).
The contract's messages name each flag as its argv spells it, so an unprefixed argv stays unprefixed there; the differential suite, which compares values and no message, reads its `known` channel under a prefix, each drawn flag spelled `--kn.<flag>` (`KnownLoader(prefix="kn")`), the mode the public entries require.

Fixtures (`tests/conftest.py`): `loader` (all six), `space_sep_loader`, `repeated_loader`, `populating_loader` (front-ends with a `populate_*` step, exposing `registered_flags()`).

Several contract classes pin divergences front-ends once had, one test each (`TestPipelineParity`, `TestCollectionPatchContract`, `TestExpressionOverCliContract`, `TestExpressionIntoRestrictedFieldContract`).
Keep them as regression guards.

`TestBareVarlenFlagContract` is one of them and carries a second job: it is what pins `FlagSpec.stands_bare` to the flags the merge step knows how to read a dropped token back for ([CLI adapters](cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare)).
A case per multi-token type, plus the union that has no empty value to store and must still be refused; the dict-subkey and element spellings of the same rule sit with the rest of their family in `TestCollectionPatchContract`.

## List syntax split

List syntax differs by framework ([CLI adapters](cli-adapters/list-syntax-divergence.md#list-syntax-divergence)).
The difference stays visible: separate tests per convention (`space_sep_loader` for vanilla/argparse/cyclopts, `repeated_loader` for click/typer/cyclopts) rather than a helper hiding it.

Only the *spelling* is split that way.
What repeating a multi-token flag means is shared, so it is a `loader` contract (`TestRepeatedFlagAccumulationContract`), written in the repeated form every front-end accepts; a case only the space-separated form can express keeps `space_sep_loader`.
Reaching for `repeated_loader` for anything but a spelling lets the two answers drift apart.

## Examples and documentation

`examples/*/README.md` console blocks are executed as subprocess tests by the `pytest-markdown-console` plugin during a full `uv run pytest`; a Markdown file opts out with `<!-- pytest-markdown-console-file: notest -->` (the root README does, since it illustrates a fictitious app).

That verbatim subprocess replay is the only mechanism covering the example commands.
Rejected: an in-process replay through every CLI loader, curating per script the `confarg.load` arguments and the output rendering.
The subprocess replay executes the README command exactly as a reader would, so a curated second copy adds nothing but drift: a script changed without its entry fails the suite, a failure the subprocess replay cannot have.

`docs-dev/` is excluded from collection instead, via `norecursedirs` in `pyproject.toml`: internal documentation is never test material, and a board reproduction is meant to be read, not run — its commands are repository-root-relative, and the block runs from the ticket's own directory, so a replay can only fail.
The exclusion makes the decision once, at collection time, where a per-block `<!-- pytest-markdown-console: notest -->` directive would leave it to each filer.
Naming a `docs-dev` path on the command line still replays it, because pytest's ignore mechanisms do not apply to arguments passed explicitly: that is the invoker asking for documentation.

An HTML comment hides a block from the rendered page, not from the replay: hidden backend blocks cost a subprocess each, exactly like the visible ones.
Each backend therefore appears once per section: a duplicate set replays the same command for no new coverage and only lengthens the run.
A block that must not run at all takes the `notest` directive, never duplication.

A hidden block sits at column 0, between list items rather than inside one.
rumdl's sentence-per-line reflow reads an HTML comment inside a list item as a paragraph and joins its lines, the `$` prompt dropped, so the command and its output become one line the plugin parses as no command at all, and the block stops running with nothing failing.
At column 0 the comment is an HTML block rumdl leaves alone; the cost is that the list splits into one list per item around it.

`tests/test_docs_render.py` renders every page the site publishes, `docs/` and the tutorials it copies from `examples/`, through Python-Markdown with the extensions `zensical.toml` configures, and fails on an admonition or tab marker left as visible text and on an admonition or tab with an empty body.
It renders rather than running `zensical build`, which needs the tutorials copied into `docs/` first and takes seconds per run; the one extension it leaves out, `zensical.extensions.preview`, needs the build context and renders no block structure.
What it does not see is a list item whose content fell out of the list, which renders as valid markup; rumdl's MkDocs flavor reports that one ([site pages lint as MkDocs](design-decisions/site-pages-lint-as-mkdocs.md#site-pages-lint-as-mkdocs)).

Each block runs with the README's own directory as its working directory, so a script that writes a file writes it there: `22_expressions` and `23_variable_scopes` end their scripts with `dump_file()` and leave `saved_config_*.yaml` behind on every run.
Those artifacts are `.gitignore`d rather than redirected: writing next to the configuration is what the tutorials show a reader getting, and parameterizing the path would put test scaffolding into script source the documentation site renders verbatim.
Rejected: copying each example into a per-block temporary directory with `cwd:${tmpdir}` and a fixture, the larger change: it needs a `conftest.py` inside the published `examples/` tree and a `UV_PROJECT` injection, because `uv run` outside the project root resolves no project environment.

## Asserting against a front-end's internals

A white-box test on a framework object asserts what the adapter registered, never the framework's normalization of it.
`tests/cli/cyclopts/test_cyclopts_integration.py::test_choices` reads the `Literal` back off cyclopts' `Argument.hint`, whose shape is undocumented and differs by version: from cyclopts 5.0 (`converter=partial(resolve, optional=False)`) the registered `Literal[...] | None` arrives as `Optional[Literal[...]]`, before it (`converter=resolve`) as `Literal[...]`, since 5.0's union rework (members of a union may consume different token counts, and `"none"` parses to `None`) needs `NoneType` to survive resolution.

So the test normalizes through `_literal_of` instead of matching one version's spelling, and no `cyclopts` version is named in the assertion.
The helper stays whichever version is locked: the dev floor is `cyclopts>=4.11.2` and the test is expected to hold from there to the latest release.

## Property tests

`tests/test_hypothesis.py` uses Hypothesis.
Generated strings escape `${` as `$${` so random text is not mistaken for an expression.

A property that feeds arbitrary strings to the CLI spells the flag with the `=` form (`--name=<value>`): the space form refuses a value that starts with `--` by design, so a property over unfiltered strings goes red the moment Hypothesis draws one.
The refusal and the `=` escape are pinned per front-end by the contract suite, so the `=` form costs the property nothing ([The `=` form is the escape for a dashed value](design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value)).
An explicit `@example("--A")` keeps the dashed draw in the test whatever the random seed and the example database replay; when a property only needs CLI-safe strings, it draws `cli_safe_strs` from `tests/conftest.py` instead.
A multi-value collection spells one `--tags=<value>` occurrence per element rather than filtering its strategy: repeated occurrences accumulate, so empty and dashed elements both stay in the property.

## The differential suite

`tests/test_differential.py` generates the matrix the contract suite writes out by hand.
Hypothesis draws a typed target and a logical value for it together, from the table of type kinds in `tests/_differential.py`; the value is spelled on argv for each of the five front-ends, in the environment and in each file format; and the suite checks that every channel builds the object `build()` builds from the logical value, that a dump written in each format loads back to it, that the value split between a file and a layer above merges to it, and that every channel builds it again with each leaf a cast word names spelled through its cast, `--f.int ${'-'}17`, `APP_F__INT`, the file's `{__cast__: int, __value__: ...}`, its value an interpolation whose text the cast parses.
A failure names the channels that built each distinct result.

A rule here is decided once and read by every channel, front-end and type kind, so a rule that misses one is a cell of a product nobody can enumerate by hand.
Found by hand, those cells come one at a time, by whoever fixes the cell beside them, and the queue refills as fast as it empties ([reach caps a severity](design-decisions/ticket-severity-and-work-order.md#reach-caps-a-severity)).
A generated search finds a divergent cell without anyone looking for it, and it is bounded: it covers the kinds its table lists, and says so.

The tables are the scope.
`KINDS` lists the type kinds the suite draws, each with a switch; a kind is in when the suite passes with it on.
A `type[Exception]` leaf and a dict keyed by classes are drawn from a fixed pool of importable classes, each under every path the pool gives it (a builtin's bare word and `builtins.`, `json.JSONDecodeError` and its defining `json.decoder`, a class of the test module), so two paths to one class are searched as one value; `build()` is handed the class itself or its path.
The split property parts a map's keys between the layers too, a decoy below spelled, for a class key, by another path to its class, which searches the merge meeting them as one key ([a dict keyed by classes is set whole](design-decisions/a-dict-keyed-by-classes-is-set-whole.md)).
Text is drawn from an alphabet that leaves out confarg's in-band syntax (a leading `-`, `+`, `[` or `{`, `${`, `=`, commas, the cast words), since the suite searches types against channels and the escapes have tests of their own.
`KNOWN` lists the cells that fail today, each as a predicate with the open ticket that owns it: closing the ticket deletes the row, and the cell is searched again from then on.
A cell excluded by anything other than a row of that table is a hole in the search, so an encoder follows a documented divergence, citing its note, rather than skipping the cell.

The suite runs at two sizes.
The default run is derandomized and small, so it costs the suite a few seconds and gives the same answer on every run: a red default run is a regression, never a new draw.
`CONFARG_DIFFERENTIAL_EXAMPLES=<n>` runs a random search of `n` examples per property instead, which is how new cells are looked for, deliberately and in one pass, rather than met by accident.
A passing suite over the kinds it lists is one of the three conditions of the [release gate](../todo/README.md#release-gate).

What it does not cover is the kinds still off or absent from `KINDS` (variable-length tuples, sets, namedtuples; then the registered leaf types but `Path`, struct unions, `Any`, plain classes, generics and `Callable`; a Protocol is drawn only as `type[Greets]`, its struct cells waiting for a tagged shape the tables do not draw yet, as do a struct field with subclasses and the class its class key names, the base itself included), a union of a type reference with text (`type[X] | str`, as a leaf or a key type), where a word reads as a class or as text by the [stealing rule](design-decisions/stealing-rule-for-text-in-unions.md) the drawn text keeps out of, the second spelling of a value where a channel has two other than a leaf's cast, a value a type refuses (an empty `Path`, which the hand-picked tests cover), and files and the environment delivered through an adapter rather than through `load()`.
Each is switched on when the kinds before it pass.
