# The clicklike seam

Typer vendors click (`typer/_click/__init__.py`: "Code taken and adapted from Click 8.3.1"), so `typer._click.Context`, `.Parameter` and `.Command` and `typer.core.TyperOption` are unrelated to the real click classes of the same shape.
The fork has also dropped click's parameter types: an option is typed by an annotation, carried in a `TypeDescriptor`, and typer validates every value against it through pydantic in `process_value`, so there is no choice class to subclass.
Registering a real `click.Option` on a typer command fails inside click's own `Parameter.handle_parse_result`, which reaches for a `Context` slot typer's fork does not have; and `Context.get_parameter_source` returns a member of typer's `ParameterSource`, which is never equal to a member of click's.

Typer is therefore a front-end in its own right, not a click spelling, but the two frameworks' APIs match almost everywhere, so `cli/_clicklike/` holds every part that does not name a framework class and each adapter supplies only what its framework spells differently:

| Shared in `_clicklike` | Supplied by the adapter |
|---|---|
| `option_kwargs`, the whole `FlagSpec` → option-keyword mapping, in click's keywords | the choice type (click's expression-tolerant `Choice`, typer's `Literal`), the completion keyword |
| `DottedNameMixin`: `--db.host` is not an identifier | the option base class |
| `StandsBareMixin`: a flag that may carry no value ([a flag that stands bare](a-flag-that-stands-bare.md#a-flag-that-stands-bare)) | the option base class |
| `load_flags_into_command`, `populate_command`, and with it the completion parse registering the line ([completion](completion.md#completion)) | the option factory |
| `flat_from_ctx`, `registered_prefix`, `command_prefix`, `merge_from_ctx`, `construct_from_ctx` | nothing: the Context is duck-typed |

The `${...}` bypass is not shared: click checks a choice in its `Choice.convert`, typer in the option's `process_value`, so each adapter carries its own ([expression-tolerant choice gates](parity.md#expression-tolerant-choice-gates)).
The mapping speaks click's keywords: typer's option takes a `type_descriptor` in place of `type`, which the typer adapter's option class builds from `type`, `nargs` and `multiple`, so the mapping itself does not fork.

The shared parts are mixins placed ahead of the framework's own class, not a wrapper around it: each framework keeps its real base (typer inspects `TyperOption` to render help and to wire completion), so what is shared is the behavior, not the hierarchy.

`flat_from_ctx` compares the parameter source by member name (`"COMMANDLINE"`) rather than by identity.
That is the one place the fork is visible in shared code; passing each framework's enum in would buy nothing, since the question "did the user type this?" has one answer, and the name is what both forks agree on.

The pair `cli/{click,typer}/_context.py` repeats one docstring per function, which differs by the framework it names and by how a command gets its Context (returned by `click.get_current_context`, or passed by Typer to the command function); each body is a one-line forward to `_clicklike`.
Rejected: writing that prose once and assigning each function's `__doc__` from a template at import, as pandas' `@doc` decorator does.
The docstring is the part of the adapter its framework's user reads, in an IDE's hover and in griffe, and neither runs the assignment, so both would show nothing; ruff's `D103` would also need a `noqa` on every such function.

`_clicklike` imports neither click nor typer, so `import confarg.cli.typer` leaves click out of `sys.modules` and vice versa, as `cli/_build.py` does argparse ([framework-neutral flag model](flag-model.md#framework-neutral-flag-model)).

Where the frameworks disagree, the seam widens rather than the shared code branching.
Completion is the one such case: click takes a `shell_complete` callback returning its own `CompletionItem`s, while typer deprecates that in favour of an `autocompletion` callback returning bare strings which typer wraps itself.
So `option_kwargs` takes a `completer_kwargs` builder instead of a completion-item class.
Typer also filters the result by `startswith(incomplete)`, which changes nothing: a confarg completer (`_build._make_path_completer`) already prefix-filters.

The adapter reaches into two private typer modules (`typer._coercion`, `typer._click`), because `resolve_type_descriptor`, the only way to build the `TypeDescriptor` an option requires, and the fork's `Context`/`Command` types have no public spelling.
The exposure is confined to `cli/typer/_register.py`'s imports, and `cli/typer/__init__.py` probes those names in its availability guard, so a typer too old to type its options through pydantic reports confarg's own message rather than an ImportError on a private module.
`typer>=0.29` is therefore the floor.
Rejected: keeping typer 0.27–0.28 alongside, behind a switch on the installed version.
The older branch would be tested only while the lock held typer below 0.29, and each typer change to these private modules would have to be followed twice, for no user, since confarg has not shipped.
