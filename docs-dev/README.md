# docs-dev

Reference documentation for contributors and coding agents working on confarg: why the code is the way it is, what is left to do, and how work already decided is going to be built.
It is internal: the published site (`docs/`) is for people using the library, and nothing here is copied into it.

| Folder | Holds |
|---|---|
| [architecture/](architecture/README.md) | Why the code is the way it is: design choices, rejected alternatives, trade-offs, invariants, vocabulary, source map. |
| [todo/](todo/README.md) | What is left to do: bugs, features, refactors, and questions for the maintainer, including the drive-by findings nobody is fixing yet. |
| [todo/plans/](todo/plans/README.md) | How a settled design is going to be built, for work too large for a board and not yet built. |

The order is the life of a piece of work: a ticket says something is missing, a plan says what was decided and in what order to build it, and the landed work leaves a decision in `architecture/`.

Start at [architecture/README.md](architecture/README.md): its reading guide maps source modules to the notes your change touches.

## Where things go

| What you have | Where it goes |
|---|---|
| A contract: arguments, return value, errors, footguns, an example | The docstring |
| A pointer from a function to the rationale behind it | A `Dev Notes:` section in its docstring |
| A reason, a trade-off, a rejected alternative, an invariant | `architecture/` |
| Something broken, missing, or ugly that you are not fixing now | `todo/` |
| A question only the maintainer can answer | `todo/questions/` |
| A design settled with the maintainer for work not yet built | `todo/plans/`, with a ticket on the boards pointing at it |
| Anything a user of confarg needs | `README.md`, `docs/`, `examples/` |
| A standing instruction to coding agents | `AGENTS.md`, or the protocol folder it names |

## Reference here, protocol elsewhere

These folders describe the project; they do not tell anyone how to work on it.
The protocols (read order, docstring conventions, test-first bug fixing, filing and closing a ticket) live in their own folder, which `AGENTS.md` points to.
Nothing here links to it, so that this documentation stands on its own for any reader.

## Agent instructions: one file, `AGENTS.md`

`AGENTS.md` holds the standing instructions for every coding agent.
`CLAUDE.md` is a single `@AGENTS.md` line, a Claude Code [memory import](https://code.claude.com/docs/en/memory) expanded into context at session start, so Claude reads exactly what other agents read.
Edit `AGENTS.md`, never `CLAUDE.md`; Claude-specific instructions, if any are ever needed, go below the import line.

One file rather than two copies, because hand-maintained copies drift, and both files are `.gitignore`d, so no CI check would catch it.
A symlink would also work, but creating one on Windows needs Administrator privileges or Developer Mode, and the project is developed on Windows.

`AGENTS.md` keeps only what an agent needs in every session; a protocol for one kind of task is loaded from the protocol folder when that task comes up.
