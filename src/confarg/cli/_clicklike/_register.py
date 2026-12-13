# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Registration steps shared by the click and typer adapters.

Both frameworks model a command as an object carrying a ``params`` list and a
``callback``, so the whole of registration is framework-agnostic once the option
factory is supplied.

Dev Notes:
    docs-dev/architecture/cli-adapters/clicklike-seam.md#the-clicklike-seam
"""

from __future__ import annotations

import dataclasses
import functools
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from confarg.cli._spec import FlagSpec

from confarg.cli._build import bound_counts
from confarg.cli._clicklike._options import bound_count
from confarg.cli._prefix import PREFIX_ATTR
from confarg.cli._sources import (
    REGISTRATION_ATTR,
    Registration,
    host_binds,
    refuse_a_second_target,
    registration_flags,
)

_log = logging.getLogger(__name__)


def load_flags_into_command(
    flags: list[FlagSpec],
    command: Any,
    option_factory: Callable[[FlagSpec], Any],
) -> None:
    """Append one option per spec to ``command.params``, skipping known names.

    Args:
        flags: The specs to register.
        command: The framework command to populate.
        option_factory: Builds the framework's option object from one spec.
    """
    existing = {p.name for p in command.params}
    for spec in flags:
        if spec.name in existing:
            continue
        command.params.append(option_factory(spec))
        existing.add(spec.name)


#: The attribute holding a command's :class:`_Registrar`; its presence says the parse is wrapped.
_REGISTRAR_ATTR = "__confarg_registrar__"


def _made_by_confarg(param: Any) -> bool:
    """Return whether *param* is an option confarg registered: one ``DottedNameMixin`` made."""
    return hasattr(param, "_confarg_name")


def _record(command: Any, registration: Registration, cli_prefix: str) -> None:
    """Record *registration* and *cli_prefix* on the options confarg made, and *registration* on *command*."""
    # Recorded on the options, not on the command alone: both frameworks routinely copy
    # ``params`` onto another command (groups, decorators), and what registration read
    # must survive that so the merge step still finds it.
    for param in command.params:
        if _made_by_confarg(param):
            setattr(param, REGISTRATION_ATTR, registration)
            if cli_prefix:
                setattr(param, PREFIX_ATTR, cli_prefix)
    # And on the command, for a target that registers no option at all (a scalar root
    # with no prefix), whose sources the merge still reads.
    setattr(command, REGISTRATION_ATTR, registration)


@dataclasses.dataclass
class _Registrar:
    """Registers one target's options on a command: for the run's argv, then again for each line completed.

    Dev Notes:
        docs-dev/architecture/cli-adapters/completion.md#completion
    """

    command: Any
    target: object
    option_factory: Callable[[FlagSpec], Any]
    caller: str
    opts: Mapping[str, Any]
    config_subkeys: bool
    #: The options this registration put on the command, the only ones a later one replaces.
    added: list[Any] = dataclasses.field(default_factory=list)
    #: Whether the options were last registered from a line being completed, not from the run's argv.
    from_line: bool = False

    def register(self, completing: list[str] | None) -> None:
        """Register the options for the run's argv, or for *completing*, the words before the cursor."""
        options, flags, sources = registration_flags(
            self.target,
            self.caller,
            self.opts,
            binds=host_binds({}, bound_count),
            config_subkeys=self.config_subkeys,
            completing=completing,
        )
        # Replaced, not added to: a class the line names narrows its node. An option the
        # application loaded itself stays.
        params = self.command.params
        params[:] = [p for p in params if not any(p is mine for mine in self.added)]
        held = list(params)
        load_flags_into_command(flags, self.command, self.option_factory)
        self.added = [p for p in params if not any(p is h for h in held)]
        self.from_line = completing is not None
        cli_prefix = options.cli_prefix or ""
        counts = bound_counts(flags, cli_prefix, bound_count)
        _record(self.command, Registration(sources, counts, self.target), cli_prefix)


def _register_by_each_parse(command: Any, registrar: _Registrar) -> None:
    """Have *command* register again before a parse that needs another registration than the one it holds.

    click and typer complete by parsing the words before the cursor with ``resilient_parsing``
    set, whichever shell asked and whatever the program is named, then offer the parameters the
    command holds; so such a parse registers from its words first. Every resilient parse counts:
    a documentation tool's parse with no words registers for an empty argv. The next ordinary
    parse registers for the run's argv again, so a command completed in-process (a REPL, a test)
    accepts what it did before.

    The parse is wrapped on the instance: the command is the application's, built by its
    framework's decorators, so no subclass of confarg's can stand in for it, and a callback runs
    after the parse, too late to type it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/completion.md#completion
    """
    wrapped = hasattr(command, _REGISTRAR_ATTR)
    setattr(command, _REGISTRAR_ATTR, registrar)
    if wrapped:
        return  # populated again: the wrapped parse asks the latest registrar
    parse_args = command.parse_args

    def registering_parse_args(ctx: Any, args: list[str]) -> list[str]:
        current: _Registrar = getattr(command, _REGISTRAR_ATTR)
        if ctx.resilient_parsing:
            try:
                current.register(list(args))
            except Exception:  # noqa: BLE001  # completion degrades to what is registered, never fails the shell
                _log.debug("registering the line being completed failed", exc_info=True)
        elif current.from_line:
            current.register(None)
        return parse_args(ctx, args)

    command.parse_args = registering_parse_args


def populate_command(  # noqa: PLR0913  # mirrors the public populate_* signatures
    target: object,
    command: Any,
    option_factory: Callable[[FlagSpec], Any],
    caller: str,
    opts: Mapping[str, Any],
    *,
    config_subkeys: bool = True,
) -> None:
    """Register the static and dynamic flags of ``target`` as options on ``command``.

    While the framework completes a line, ``command`` registers them again from the words
    before the cursor, so the fields of a class the line names are offered, and no sibling's.

    Args:
        target: The type whose fields to register.
        command: The framework command to populate.
        option_factory: Builds the framework's option object from one spec.
        caller: The public function's name, which an unknown keyword is refused by.
        opts: The sources and how to read them (:class:`~confarg.MergeOptions`).
        config_subkeys: Whether to register ``--<config_flag>.<path>`` options.
    """
    before_names = {p.name for p in command.params}
    refuse_a_second_target(getattr(command, REGISTRATION_ATTR, None), target, "command")

    registrar = _Registrar(command, target, option_factory, caller, dict(opts), config_subkeys)
    held: _Registrar | None = getattr(command, _REGISTRAR_ATTR, None)
    if held is not None:
        registrar.added = held.added  # populated again: what the first registration added is still this target's
    registrar.register(None)
    _register_by_each_parse(command, registrar)

    confarg_names = {p.name for p in command.params} - before_names
    if command.callback is not None and confarg_names:
        _original = command.callback

        @functools.wraps(_original)
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            filtered = {k: v for k, v in kwargs.items() if k not in confarg_names}
            return _original(*args, **filtered)

        command.callback = _wrapped
