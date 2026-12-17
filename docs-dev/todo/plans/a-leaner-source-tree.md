# A leaner source tree

The aim is to cut the library's code by about a tenth without changing anything a user sees.
This plan records what was measured, what was decided and what was rejected, the order to build it in, and how to tell it worked.
Each step is a refactor ticket that cites this file.

## The measure

The metric is the number of code lines under `src/confarg/`, as [`../footprint.py`](../footprint.py) counts them: physical lines minus docstrings, comment lines and blank lines.
The baseline, measured on 2026-12-14, is 14,356 code lines in 29,323 physical lines.
Docstrings are not a lever: they shrink only when the code they describe goes.

The target is to remove 1,000 to 1,400 code lines, which is 7 to 10 per cent.

## What stays fixed

- The public API: `confarg.__all__`, the public functions of the four adapters, and the public exception classes.
- Every type kind, channel, front-end, file format and in-band spelling, and every console block in `README.md`, `docs/` and `examples/`.
- What an error reports: its class, the location it names and the remedy it suggests.
  The wording is free.
  When a step rewords a message, a test that asserts the old wording is loosened to check the class, location and remedy.
- `confarg.typedload` and `confarg.dictexpr` are outside the surface.
  No page documents them, and neither is a layer on its own: `typedload` imports the callable, cast and merge modules, and they import it back.
  Both become internal packages, and their tests become tests of internals.

A test that reaches a private name may be rewritten against the public API, or deleted along with the code it pins.
A test of the public API changes only to loosen a wording assertion.

## Why a tenth and not a third

The work began with a target of a third.
Four measurements show that a third cannot be reached without removing behaviour.

- Reachability.
  With coverage recorded per test, the tests of the public API reach 81 per cent of the statements inside functions.
  Another 388 statements are reached only by tests of internals, and only 32 functions, with 143 statements, are reached by no public-API test.
  Deleting dead code is therefore worth a few hundred lines at most.
- Duplication.
  A clone detector finds no repeated block of six lines or more.
  The 1,405 functions have a median of four code lines, and only eight of them are rated D or worse for complexity.
- Consolidation.
  A review of each subsystem found 650 to 1,000 lines that can be merged safely.
  Each of the reviews found the rest of the module to be rules that a decision note fixes.
- Redesign.
  A prototype rewrote `typedload/_construct.py` around shared walks.
  It saved 133 of the file's 1,133 code lines, 0.9 per cent of the tree, with the suite green and no decision reversed.
  Only one pattern shrank: two near-identical kinds with separate walks, the fixed tuple and the namedtuple.
  Every other function holds a rule with its own refusal.

## Steps

Each step is one revision.
The suite, the differential suite and the console blocks stay green after it, and `footprint.py` records what it saved.

1. REF-150: make `typedload` and `dictexpr` internal packages.
   About 35 lines.
2. REF-151: one walk builds both namedtuples and fixed tuples, union construction runs as a table of rungs, fields and unions share one tag binding, and the unreachable scalar branches go.
   The prototype's diff is this step.
   133 lines.
3. REF-152: bring the same patterns to the other walks that handle namedtuples and fixed tuples apart.
   Measured at none: the walks that read positions already share `_fixed_position`, and the two pairs left, serialization and the CLI's static flags, produce different output for each kind.
4. REF-153: inline the message factories that have a single call site, then fold the family of construction refusals into a few builders.
   236 lines.
5. REF-154: JSON and YAML share one refusal of a key written twice, tomllib refusing its own, and each detects the duplicate in one pass.
   12 lines.
6. REF-155: the CLI modules import the CLI parser at module level, which no cycle forbids.
   The reader of the class a tag names moves to `_naming`, so `_tags` imports the parser at module level too, and the parser imports `_tags` inside `_parse_cli`, the one function that calls it.
   No leaf module is made: [the argv lexing helpers stay in the CLI parser](../../architecture/design-decisions/the-argv-lexing-helpers-stay-in-the-cli-parser.md#the-argv-lexing-helpers-stay-in-the-cli-parser).
   25 lines.
7. REF-156: one iterator over argv flags, which the scans that read a flag's value or position beside it (`_tags.argv_key_values` and the loop's own) do not use, and one placement value in the static flag walk, which carries a flag's group and builds its spec.
   The parsers' writers, their refusals of a class key and their token counts stay apart, as no merge of them saves a line: [look-alike code that behaves differently stays apart](../../architecture/design-decisions/look-alike-code-that-behaves-differently-stays-apart.md#look-alike-code-that-behaves-differently-stays-apart).
   132 lines.
8. REF-157 and REF-158: the file walk carries what passes between documents in one value, with a node's position in its document passed beside it, and one mapper over a configuration's strings serves every reference rewrite.
   The position stays an argument: [a value built per node doubles the work an include bomb costs](../../architecture/design-decisions/a-configuration-copies-at-most-100000-positions.md#rejected).
   116 lines.
9. REF-159 and REF-98: one function says which struct a tag builds where a type is expected, the walks that copy only on change share one test, and a decorator replaces the cached introspection triples.
   The walks keep their own descent: [they differ in what each child is handed](../../architecture/design-decisions/look-alike-code-that-behaves-differently-stays-apart.md#look-alike-code-that-behaves-differently-stays-apart).
   6 lines.
10. REF-10: a sweep driven by coverage, once the restructuring has landed.
    What no public path needs goes: the flag builders' own read of argv's `--config` files gives way to the read `populate_*` makes, and the file loader only that read and tests called goes with it, beside two helpers left with no caller.
    The expression evaluator's `and`, `or`, conditional and string methods, which only tests of internals reached, gain a public test of the documented tables.
    10 lines.

Steps 1 and 2 come first because they set the shape the later walks follow.
Step 7 needs step 6.
The sweep comes last because every earlier step moves its input.
The steps add up to 705 lines, which leaves the tree at 13,641 code lines.

## Rejected

- One generic type walker, with a visitor for each stage.
  The walks differ in what they do at a node, not in how they descend, and the kind classifier is already shared.
  A visitor would take each difference as a parameter, which [look-alike code that behaves differently stays apart](../../architecture/design-decisions/look-alike-code-that-behaves-differently-stays-apart.md#look-alike-code-that-behaves-differently-stays-apart) rules out.
- Merging the four adapters.
  Each one translates a flag spec into its framework's option kind, and the click and typer contexts are already thin forwards.
- Inlining helpers that have one caller.
  Most of them are deliberate decomposition, and inlining them makes the code worse.
- Deleting a branch no test reaches where a public input still reaches it, such as the flat constructor flags of a class key naming a namedtuple.
  The branch is behaviour, and a sweep that deletes behaviour changes the surface.
- Dropping the flag from the too-deep message, so that one rule elides a long path.
  It would save about 12 lines, but the user would no longer see the flag they typed, which every other refusal of a flag names.
- Compacting the import lists.
  About 8 per cent of the code lines are names imported one per line, but rewriting those lines changes formatting, not design.

## Left to the maintainer

Each item below was measured but is not planned, because it would change behaviour or reverse a recorded decision.

- One reader of argv, Q-15: about 110 lines.
- The forensic object dump, FEAT-77, which has its own plan: about 140 lines.
- Registering flags from what the parsing loop classifies, instead of five rescans of argv: about 80 lines.
  This reverses the rejection in [static and dynamic flags](../../architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags).
- A union refusal that does not give each variant's reason: about 55 lines.
  This reverses [a union refusal names each variant's reason](../../architecture/types/construction.md#a-union-refusal-names-each-variants-reason).
- Shorter wording for the messages written by hand: 40 to 60 lines, with heavy churn in the tests that assert wording.

## How to tell it worked

- `uv run python docs-dev/todo/footprint.py` reports 13,000 code lines or fewer.
- The full suite, the differential suite, the console blocks, `ty check` and pre-commit all pass.
- Any public-API test that changed had only a wording assertion loosened.
