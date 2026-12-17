# Boards

Open work on confarg, split into four boards.
They are the standing place for drive-by findings: anything you notice while doing something else and must not silently fix, forget, or fold into an unrelated change.

| Board | Holds |
|---|---|
| [bugs/](bugs/README.md) | Things that are wrong: defects, parity gaps, code that deviates from the documented intent. |
| [features/](features/README.md) | Things that are missing: desirable behavior, and unvetted ideas worth considering. |
| [refactors/](refactors/README.md) | Things that work but should be cleaner: duplication, misplaced code, dead weight, test hygiene, performance. |
| [questions/](questions/README.md) | Things only the maintainer can settle: missing rationale, undecided trade-offs. |

The boards say what is left to do; `../architecture/` says why the code is the way it is, and the decision a closed ticket leaves goes there.
Boards hold open work only: a ticket's file is deleted when it closes, and the commit that closes it names its ID in its message.
Beside the boards, [plans/](plans/README.md) holds the settled designs of work not yet built; a plan is cited by the ticket it serves and carries no work items of its own.

## One ticket, one file

Every ticket is its own file in its board's folder, named `<ID>-<slug>.md`: `bugs/BUG-3-root-json-cast-refused-in-env.md`.
The ID leads, because commit messages and tests cite it; the slug only makes a listing readable and may be reworded freely.
The file opens with its [front matter](#front-matter), then a blank line and `# <ID> — <headline>`, then the body.

Each board folder also has a `README.md`: the board's intro, and a table of its open tickets with severity, blockers, effort, risk and impact, sorted in [work order](#work-order).
The ticket files are authoritative and the table is generated from them, never edited.
After filing, closing or re-sizing a ticket, run:

```bash
uv run python docs-dev/todo/index.py
```

It rewrites the table between the `tickets:start` and `tickets:end` markers, leaving the prose around them alone, and checks what it reads: a filename that disagrees with its heading, a board holding another board's prefix, a missing, unknown or misspelled front matter field, a bug ticket with no reproduction or no [origin](#origin), two tickets claiming one ID, a `where` naming a file or symbol that no longer exists, a `blocked_by` naming a closed ticket or closing a cycle, and an [exotic](#reach) ticket scored above `minor`.
One error anywhere leaves every table as it was, because a table written beside an error is missing the row of a ticket that is still open.
`--check` writes nothing and exits non-zero on a stale table, which is the form for CI.

`--where PATH` lists the open tickets touching a file: filed against that file, against a directory above it, against a file below it when `PATH` is a directory, or through a glob.

```console
$ uv run python docs-dev/todo/index.py --where src/confarg/_files.py
features/FEAT-22-environment-namespace-in-expressions.md
  FEAT-22 — The process environment as an expression namespace
  where: src/confarg/_files.py
…
```

`--next [N]` prints the first `N` (10 by default) unblocked tickets across every board, in [work order](#work-order):

```console
$ uv run python docs-dev/todo/index.py --next 1
 1. BUG-367 — A union undecided once settled hides its refusal behind a miss
    minor, exotic · S · bugs/BUG-367-a-union-undecided-once-settled-hides-its-refusal-behind-a-miss.md
```

`--exotic` lists the tickets only an [exotic](#reach) configuration reaches, the list a reach review goes through.
`--release` lists what stands before a first release, and exits non-zero while anything does: see the [release gate](#release-gate).

Documentation defects go on the same boards: documentation wrong about itself is a bug, missing documentation is a feature, untidy documentation is a refactor.
The boards sort by what the entry is, not by which files it touches; `where` says which files those are.

## Ticket format

````markdown
---
filed: 2026-09-12
where:
  - src/confarg/_parse_env.py::_parse_env  # the `if not is_struct:` branch
effort: M
risk: high
impact: config
severity: critical
inferred: true  # from code reading, no test covers it
introduced_by: [BUG-12]  # PR-87, the branch that skips a non-struct root
---

# BUG-99 — One-line summary in the imperative or as a defect statement

Two or three lines: what is wrong, when it bites, and what the fix direction looks like.
Link the rationale it touches:
[expressions/deferral-rule.md#deferral-rule](../architecture/expressions/deferral-rule.md#deferral-rule).

Origin: regression from the fix for BUG-12, which let a scalar root take its value from the
environment and kept the same branch for every prefixed variable, matched or not.

```python
@dataclass
class Config:
    port: int = 8080

confarg.load(Config, argv=[], env={"MYAPP_PORT": "5432"}, env_prefix="MYAPP_")
# expected: Config(port=5432)
# actual:   Config(port=8080)
```
````

- ID: a prefix (`BUG` / `FEAT` / `REF` / `Q`) and the next unused number on that board.
  IDs are never reused, so they stay greppable in the commit messages and in `tests/`.
  Check the board folder, not memory.
- Confidence: mark anything you have not observed as *(inferred)*, as in the architecture notes: the whole ticket with `inferred: true`, a single claim in the body with the inline marker.
  A suspicion is worth filing; a suspicion sold as a fact is not.
- Origin: every ticket on `bugs/` names the commit that introduced the bug, and why ([Origin](#origin)).
- Reproduction: every ticket on `bugs/` ends with one ([Reproduction](#reproduction)); the other boards have nothing broken to reproduce.
- Effort, risk, impact and severity: every ticket on `bugs/`, `features/` and `refactors/` carries all four ([Effort](#effort), [Risk](#risk), [Impact](#impact), [Severity](#severity)); a question is answered, not implemented.
- Reach: a ticket only an exotic configuration reaches says so with `exotic: true`, and is `minor` at most ([Reach](#reach)).
- Ordering: there is no priority field; the tables sort in [work order](#work-order), which `index.py` derives from severity, `blocked_by` and effort.
- Links are relative to the ticket file, one level deeper than the board: `../../architecture/…`.
- Keep it short: a ticket only has to be enough to pick the work up cold.

## Front matter

Every ticket opens with YAML front matter between two `---` lines.
It holds the fields a script reads (to build the tables, to answer `--where`, to catch a ticket orphaned by a rename) and nothing else: the ID and headline are the filename and the heading, and the rest is the body.
A value is bare; what qualifies it goes in a YAML comment on the same line, which the parser drops and a reader still sees.

| Key | Boards | Value |
|---|---|---|
| `filed` | all, required | The filing date, `YYYY-MM-DD`. |
| `where` | all | A list of repository-root paths the work touches, each optionally followed by `::` and a symbol the file defines (`src/confarg/_files.py::_render_yaml`, as pytest spells a node). A directory ends with `/`; a glob (`src/confarg/cli/*/_register.py`) must match a file. `where: []  # a new console script` when the code does not exist yet. |
| `effort` | sized, required | `S`, `M`, `L` or `XL`: see [Effort](#effort). |
| `risk` | sized, required | `low`, `medium` or `high`: see [Risk](#risk). |
| `impact` | sized, required | `none`, `behavior`, `api` or `config`: see [Impact](#impact). |
| `severity` | sized, required | `critical`, `major`, `minor` or `trivial`: see [Severity](#severity). |
| `needs_design` | sized | `true` when the effort sizes the design pass, not the implementation: see [Effort](#effort). Omitted otherwise. |
| `exotic` | sized | `true` when no application plausibly writes the configuration that meets the ticket; the comment names the clause of [Reach](#reach). Caps `severity` at `minor`. Omitted otherwise. |
| `inferred` | all | `true` when the ticket rests on something nobody observed; the comment says what. Omitted otherwise. |
| `blocked_by` | all | A list of open ticket IDs that must close first, on any board. Omitted when empty. |
| `introduced_by` | bugs, required on those filed since 2026-10-07 | The commit that introduced the bug: the ticket IDs it closed, open or not, or `PR-<n>` when it closed none, or `unknown` with a comment saying what was searched: see [Origin](#origin). |

`where` is checked against the tree: a path that no longer exists or a symbol its file no longer holds is an error, so a rename that orphans a ticket is caught by the next run.
The agent-facing files (`AGENTS.md`, `CLAUDE.md`, `docs-agents/`) are exempt, since version control ignores them.
A `blocked_by` entry naming a closed ticket is an error (drop the entry), and so is a cycle of `blocked_by` entries, which nothing could start.
Any other key is refused; there is deliberately no `id`, `title`, `status`, `priority` or `labels`.
A priority is computed, never written: see [Work order](#work-order).

## Reproduction

A bug ticket is not filed until someone else can see the bug.
Every entry on `bugs/` ends with a reproduction: the smallest thing someone can run that shows the defect, with the expected outcome and the actual one side by side.

For a defect in the code, that is a snippet runnable as written: a `.py` file someone can paste into a scratch directory and run with `confarg`, the standard library, and the front-end the bug is in.
No pytest, no fixtures, no repository test helpers: a ticket is read cold, often by someone who has not cloned anything.
A bug about import timing or module layout shows each of its files under its filename, each a handful of lines.
Use the smallest shape that still shows the bug: one field where one is enough, defaults where the values do not matter, `argv=[...]` and `env={...}` passed explicitly rather than taken from the real environment.

For a defect in the documentation, the reproduction is the broken reference and what it fails to reach: a `console` block showing the command that finds it (a `grep`, a link check) and the target it lands on instead.
The block never executes, since `docs-dev/` is excluded from pytest collection ([testing.md#examples-and-documentation](../architecture/testing.md#examples-and-documentation)), so paste the real output.

For both kinds:

- Spell out expected and actual, as trailing comments or as two labelled lines of output, so a reader never has to work out which line is the bug.
- Copy them from a real run: paste the exception type and message the snippet produced.
  When you cannot run it (a front-end you cannot invoke, a platform you are not on), keep the *(inferred)* marker and label the actual line as predicted, in those words.
- Running it settles the confidence marker: if an *(inferred)* ticket reproduces, drop the marker in the same edit; if it does not, the ticket is wrong, so correct it or delete it.
- The reproduction is not the regression test.
  It stays on the board, never in `tests/`; fixing the bug starts by turning it into a real test, and closing the ticket deletes the file it lives in.

## Origin

A bug ticket says which commit introduced the bug, and why.
A fix aimed at the symptom alone can land in three wrong places, and the origin shows them:

- The change that introduced the bug was wrong, and the right fix reverts or reworks it rather than patching around it.
- One change introduced several bugs: fixed one by one, each fix is narrow and the next ticket still stands; fixed at their shared origin, they close together.
- Two fixes undo each other: a bug introduced by the fix for another means two constraints meet at one place in the code, and only a change that honors both ends the loop.

To find it, start from the code the bug runs through: annotate those lines with the commit that last changed each, then search the history for the commit where the deciding line or the missing branch appeared.
When the cause is spread out, bisect: run the reproduction against older commits until it stops failing.
Then read the commit found (its message, its diff and the ticket it closed) until you can say what it set out to do and why that produced the bug.

`introduced_by` names it by:

- the ticket IDs the commit closed, which its message cites (`fix(cli): … (BUG-97)`), usually closed by now;
- `PR-<n>` when it closed none: every commit on `master` carries the number of the pull request that merged it (`feat: Add cyclopts integration (#26)` is `PR-26`);
- never a commit ID, which a rebase or a squash merge replaces;
- several entries when the bug took more than one commit to appear, and `unknown` when the search came back empty, with a YAML comment saying what was searched; an absent key is a ticket nobody researched.

The YAML comment carries the PR number or the code involved.
The body carries the why, in an `Origin:` paragraph: what that commit meant to do, and how it produced the bug.
It says whether the bug is a regression (it worked before that commit) or latent (wrong since the code was written, and the commit is where the case was missed).
A regression introduced by a bug fix gets the closest look, since it is the third case above.

Bugs sharing an origin share a value in the Introduced by column of the [bugs table](bugs/README.md): grep the table for an ID to find them.

Closing the ticket deletes the file and the origin with it, so the message of the fixing commit keeps it, as a trailer on the last line:

```text
fix(env): Match a prefixed variable against the root before setting it (BUG-115)

Introduced-by: BUG-12
```

`Introduced-by: unknown` when the ticket said so.
The history then answers both questions: what a commit fixed (its subject), and what a commit broke (a search of the messages for `Introduced-by: BUG-12`).

`index.py` requires `introduced_by` on every bug filed since 2026-10-07; one filed earlier may lack it until a sweep reaches it.

## Effort

How much work the change is, anchored to properties of this repository rather than to hours, which nobody can predict:

| | |
|---|---|
| `S` | One module, mechanical. The design is obvious and the existing tests cover the behavior. |
| `M` | A few modules, or one channel or front-end. The design is settled; the work is writing it and its tests. |
| `L` | Crosses channels or front-ends, or needs a new decision recorded in `../architecture/`, or sweeps the whole test suite. |
| `XL` | A new subsystem or a new public seam, with several design axes still open. |

An unvetted idea has no design yet, so its implementation cannot be sized.
Size the design pass instead, since deciding whether to do it at all is the next step, and mark it `needs_design: true`.
Size that pass by the investigation it needs, not by the `L` clause above, which every design pass would meet since each ends in a decision record.

## Risk

What catches the mistake if the change turns out to be wrong: not how likely that is, and not how much work it is.

| | |
|---|---|
| `low` | An existing test fails. The suite catches you before you commit. |
| `medium` | Nothing covers it yet, and a mistake stays silent in one channel or front-end while the others stay correct. Closing it means adding a test there. |
| `high` | Nothing covers it yet, and a mistake stays silent in every channel and front-end at once: the merge core, the coercion rules, the expression engine, anything under [invariants.md](../architecture/invariants.md), the [fragile couplings](../architecture/invariants.md#fragile-couplings) above all. Closing it means extending the cross-channel contract suite, as [cross-channel parity](../architecture/invariants.md#cross-channel-parity) demands. |

Risk and effort are independent: a small, obvious deletion of a branch in the merge core that no test exercises is `S` and `high`, while a wide mechanical move of test files the suite catches at once is `M` and `low`.
Score by what covers the change, not by how careful you intend to be or how small the edit looks: two edits to one file differ when only one of them is covered.

## Impact

What a user of the library has to change, assuming the change is correct.
Risk is about us catching a mistake; impact is about users feeling a success.
The rungs run in order of how late the user finds out:

| | |
|---|---|
| `none` | Invisible to a user of the library: internal structure, tests, internal documentation. |
| `behavior` | A user sees a difference but changes nothing: a new flag or field shape becomes available, an error message improves, a failing case starts working. |
| `api` | A user's code must change: a public signature, keyword name, import path or exception type. It fails loudly, at import or under a type checker, at development time. |
| `config` | A user's configuration must change: a config file, environment variable or command line that works stops working, or starts meaning something else. |

Where a change is both, take the higher rung.
`config` outranks `api` because an API break is caught by the tools a user already runs, while a config break passes all of them and surfaces in deployment, sometimes silently: a fix that makes `int | Decimal` read `5` as `Decimal('5')` rather than `5` changes the meaning of every deployed configuration relying on it, with no error anywhere.

Impact doubles as a smell test: anything above `none` on `refactors/` is not a refactor.

## Severity

What a user meets while the ticket stays open.
Effort, risk and impact describe the change; severity describes the problem as it stands, the cost of leaving it there.
The rungs run in order of how late the user finds out:

| | |
|---|---|
| `critical` | A wrong result with no error. A configuration loads and means something other than it says (a value misread, dropped or left uncoerced, one front-end meaning what the others do not), or a configuration can exhaust the host. Nothing in the user's tooling catches it. |
| `major` | A valid use fails loudly, with no workaround. A configuration or flag that should work is refused, or crashes with a raw Python exception instead of a confarg error, or a front-end cannot register the target at all. |
| `minor` | Slowed, not stopped. A loud failure with a workaround, invalid input answered with a raw exception or a misleading message, a wrong usage or help line, a missing convenience. |
| `trivial` | No user of the library meets it: internal documentation, test hygiene, code structure. |

Score the symptom from the reproduction, then cap it by [reach](#reach): a ticket only an exotic configuration reaches is `minor` at most.
Between two ordinary tickets, do not weigh how often each bites: that frequency is a guess, and the symptom is in the reproduction.
A feature's severity is what its absence costs: a missing feature that makes an ordinary dataclass field crash `build()` is `major`.
A refactor is almost always `trivial`; when one matters, it blocks something that does, and the [work order](#work-order) carries that through `blocked_by` without re-scoring.

## Reach

Who writes the configuration that meets it.
Severity reads the symptom; reach asks whether an application would ever write the reproduction.
A ticket is ordinary when each feature in its reproduction is used as its documentation shows, and at most two of them meet: a cast beside an expression, a list flag on an adapter, a union read from a file.
It is exotic when the reproduction needs any of these:

- Three or more advanced features meeting: a cast word that is also an enum member's name, under a union holding a struct, on one front-end.
- A type or a name chosen to collide: a type no type checker accepts, a field or a dict key spelled like one of confarg's own keys, two bindings of one generic in one union, a class that subclasses two variants of the union it is read under.
- Input only an adversary or an accident writes: a configuration built to exhaust the host, or a malformed command line whose only defect is that the refusal is missing, late, worded by another layer or naming another flag.
- A value construction cannot produce, handed to `dump()` or to a later step: an object mutated after `build()`, an instance of a class no channel can name.

An exotic ticket carries `exotic: true`, with a YAML comment naming the clause, and is `minor` at most: `index.py` refuses one scored higher.
When in doubt it is ordinary; the flag is for a reproduction the filer would be surprised to meet in an application, not one that is merely uncommon.

The cap is a queue position, not a verdict.
An exotic ticket waits for a reach review, which goes through `index.py --exotic` and settles each one of three ways: the input is refused with a clear error (a fix like any other, usually small); the limit is accepted, with one sentence in [limitations.md](../architecture/limitations.md) and one in the user documentation of the feature it bounds, and the ticket closes with no change to the code; or the case is judged worth supporting and the flag comes off.
Nothing else picks an exotic ticket up: it is no drive-by to fold into a neighbouring fix, and no unattended run schedules one.

The rationale and its precedents are in [design-decisions/ticket-severity-and-work-order.md](../architecture/design-decisions/ticket-severity-and-work-order.md#reach-caps-a-severity).

## Release gate

The boards never empty, so "no open ticket" cannot end the work.
What stands before a first release is finite, and `index.py --release` lists it:

1. No open bug above `minor`, and nothing such a bug is `blocked_by`, on any board.
   With the reach cap, that means no ordinary configuration loads to a wrong value, and no valid ordinary use fails without a workaround.
2. The generated differential suite passes ([testing.md](../architecture/testing.md)): every channel and front-end builds the same object from the same logical value, and a dump reads back, over the type kinds the suite generates.
   A cell it excludes names the open ticket that owns it.
3. Users can read what is not supported: the limitations the project accepts are in the user documentation, not only in [limitations.md](../architecture/limitations.md).

A `minor` or `trivial` ticket, an exotic one, a feature and a refactor do not hold a release; the maintainer picks them up by choice.

## Work order

There is no priority field: `index.py` derives the order, and both the tables and `--next` read it.

1. Effective severity, highest first.
   A ticket's effective severity is its own, or the highest effective severity among the tickets it blocks, transitively and across boards: a refactor blocking a `critical` bug is `critical`, shown as `critical (via BUG-…)`.
   A question carries no severity of its own and only inherits one.
2. Unblocked before blocked: a ticket whose `blocked_by` is empty can start now.
3. Effort, smallest first: among equally severe tickets, the cheapest buys the most.
4. ID, which is filing order.

The order is derived rather than written because a stored priority goes stale as soon as another ticket gains or loses a blocker.
The rationale and its precedents are in [design-decisions/ticket-severity-and-work-order.md](../architecture/design-decisions/ticket-severity-and-work-order.md).
