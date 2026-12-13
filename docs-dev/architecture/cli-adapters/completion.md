# Completion

Completion must never crash the shell; every failure degrades silently to fewer suggestions.

**Completion is registration run on the line being completed.**
A shell runs the program with no argument while completing and hands the line over in its environment, so `populate_*` registers from the words before the cursor in place of argv, and what completion offers is what a run with those words registers: a class the line names offers its fields and no sibling's ([a named node registers its class alone](../design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone)), a spec it binds offers its target's arguments, and with nothing typed yet a class `files=` or the environment names still narrows its node.
There is no completion walk of confarg's own, and no `setup_completion` to call.

- argparse: while argcomplete completes (`_ARGCOMPLETE` set), `populate_parser` reads the line as argcomplete reads it (`cli.argparse._completion.completion_line`): `split_line(COMP_LINE, COMP_POINT)`, the interpreter words `_ARGCOMPLETE` counts skipped (`python script.py`), the program name dropped, and the option of a `--flag=PARTIAL` word kept.
  The line wins over an `argv=` the application passes, as argcomplete itself ignores `sys.argv`.
  The application calls `argcomplete.autocomplete(parser)` before `parse_args`, argcomplete's own idiom.
- click and typer: `populate_command` has the command register again inside the framework's completion parse, the one run with `ctx.resilient_parsing` set, from the arguments the framework hands it (`cli._clicklike._register._register_by_each_parse`).
  The options that registration added are replaced, not added to, so a named node narrows; an option the application loaded itself, with `load_flags_into_command` included, stays.
  The next ordinary parse registers for the run's argv again, so a command completed in-process (a REPL, a test) accepts what it did before.
  Every resilient parse counts: a documentation tool parsing with no words registers for an empty argv, which reads the same layers a run does.
  Every shell the framework supports is covered (click's bash, zsh and fish; typer's own zsh, fish and PowerShell scripts as well), whatever the program is named.
- cyclopts: no confarg completion support ([FEAT-1](../../todo/features/FEAT-1-uneven-shell-completion-coverage.md)).

A registration that raises on the line, whatever it raises, registers the declared type's flags alone (`cli._sources.registration_flags`), and a dynamic scan that fails on it is logged at debug rather than warned: a warning would print on the terminal, mid-line.
An unknown keyword passed to `populate_*` is refused before the line is read, as on every run.

Rejected:

- **A `setup_completion` adding the line's flags after `populate_*` registered for an empty argv**, what argparse, click and typer each had.
  It can only add: after `--item.class S1` it still offered `--item.two`, which the parse refuses.
- **confarg reading `COMP_WORDS` and `COMP_CWORD` for click and typer.**
  The variable that says completion is on is `_<PROG>_COMPLETE`, derived from the program name click detects or from the `prog_name` or `complete_var` an application passes to `main()`; keyed on `command.name`, the hook never fired for `@click.command() def run()` installed as `myapp`.
  typer's zsh, fish and PowerShell scripts hand the line over in `_TYPER_COMPLETE_ARGS`, which that reader never read.
  The completion parse hands over the words the framework itself completes after, on every shell.
- **A command subclass of confarg's, or a callback, in place of wrapping `parse_args` on the instance.**
  The command is the application's, built by its framework's decorators (`@click.command`, `@app.command`) with the application's own `cls=` if any, so `populate_command` cannot pick its class; a callback runs after the parse, too late to type the options it parses.
  The wrap is installed once per command, which holds the registration it runs.
- **An explicit `argv=` winning over the line on argparse.**
  The common `argv=sys.argv[1:]` is empty while completing, so it brought the bug back, and argparse would complete otherwise than click and typer.

Precedent: argcomplete parses `COMP_LINE` and ignores `sys.argv`; click's `main(args=...)` ignores `args` while completing and reads its shell's variables (click 8.5, argcomplete 3.7).
