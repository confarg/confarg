# A smaller tree keeps every behaviour

The code under `src/confarg/` is cut only where everything a user sees stays as it is: the public API, every type kind, channel, front-end, file format and in-band spelling, the console blocks of the user documentation, and what an error reports, its class, the location it names and the remedy it suggests.
The wording of a message is free.
`confarg.typedload` and `confarg.dictexpr` are outside that surface: no page documents them, and neither is a layer on its own, so both are internal packages (REF-150).

The measure is [`footprint.py`](../../todo/footprint.py): physical lines minus docstrings, comment lines and blank lines.
Docstrings are no lever: they shrink only with the code they describe.
REF-150 to REF-10 took the tree from 14,356 code lines, measured on 2026-12-14, to 13,641, 5 per cent.
The aim had been a third, then 7 to 10 per cent; the measurements below show why neither is reached without removing behaviour.

- Reachability.
  With coverage recorded per test, the tests of the public API reach 81 per cent of the statements inside functions, and only 32 functions, 143 statements, are reached by none of them.
  Deleting dead code is worth a few hundred lines at most, and the sweep that did it saved 10 (REF-10).
- Duplication.
  A clone detector finds no repeated block of six lines or more; the 1,405 functions have a median of four code lines, and eight are rated D or worse for complexity.
- Consolidation.
  A review of each subsystem found 650 to 1,000 lines that could be merged safely, and the rest of each module to be rules a decision note fixes.
- Redesign.
  A prototype rewrote `typedload/_construct.py` around shared walks and saved 133 of its 1,133 code lines, 0.9 per cent of the tree (REF-151).
  The one pattern that shrank was two near-identical kinds with separate walks, the fixed tuple and the namedtuple.

Rejected:

- One generic type walker, with a visitor for each stage.
  The walks differ in what they do at a node, not in how they descend, and the kind classifier is already shared; a visitor would take each difference as a parameter, which [look-alike code that behaves differently stays apart](look-alike-code-that-behaves-differently-stays-apart.md#look-alike-code-that-behaves-differently-stays-apart) rules out.
- Merging the four adapters.
  Each translates a flag spec into its framework's option kind, and the click and typer contexts are already thin forwards.
- Inlining helpers that have one caller.
  Most are deliberate decomposition.
- Deleting a branch no test reaches where a public input still reaches it, such as the flat constructor flags of a class key naming a namedtuple.
  The branch is behaviour.
- Dropping the flag from the too-deep message, so that one rule elides a long path: about 12 lines, but the user would no longer see the flag they typed, which every other refusal of a flag names.
- Compacting the import lists, one name per line, about 8 per cent of the code lines: that changes formatting, not design.

What the recorded decisions cost, as measured:

- Registering flags from what the parsing loop classifies, instead of rescanning argv, would save about 80 lines; [static and dynamic flags](../cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags) rejects it.
- A union refusal that does not give each variant's reason would save about 55; [a union refusal names each variant's reason](../types/construction.md#a-union-refusal-names-each-variants-reason).
- Shorter wording for the messages written by hand would save 40 to 60, with heavy churn in the tests that assert wording.

Cost: the tree stays near 13,600 code lines, most of them rules with their own refusal.
