# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""What registration read, recorded where the merge finds it again.

An adapter registers its flags before the framework parses argv, and types each one by the
layers below argv (:func:`confarg._pipeline.below_argv`): the framework splits argv by those
types, so the merge must read the very same sources. ``populate_*`` records the options it
read them by, and how many tokens the framework binds to each flag it registered; ``merge_*`` / ``from_*``
reuse the options it is not given, and refuse one that differs (:func:`reconcile`), as
:func:`~confarg.cli._prefix.resolve_prefix` does for ``cli_prefix``.

Dev Notes:
    docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters
"""

from __future__ import annotations

import dataclasses
import logging
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from confarg._merge import MergeDict
    from confarg._parse_cli import HostBinds
    from confarg.cli._spec import FlagSpec

from confarg._defaults import _Options, _resolve_options
from confarg._parse_cli import HostBound, _config_pairs_in, _EqValue, _looks_like_flag
from confarg._pipeline import below_argv, reads_environment, reads_variables
from confarg.cli._argv import before_separator
from confarg.cli._build import build_static_flags, host_count, registered_flags
from confarg.exceptions import ConfargError

_log = logging.getLogger(__name__)

#: The attribute the registration is recorded under: on an argparse Namespace, a click or
#: typer option, a cyclopts app's metadata.
REGISTRATION_ATTR = "__confarg_registration__"

#: The options naming the sources registration reads and how it reads them: every one but
#: ``argv``, which each step is given, and ``cli_prefix``, which ``resolve_prefix`` keeps.
RECORDED_OPTIONS = ("files", "env", "env_prefix", "env_separator", "env_config", "config_flag")


@dataclasses.dataclass(frozen=True)
class Registration:
    """What ``populate_*`` read and registered, recorded on the parser, the command or the app."""

    #: The value of each of :data:`RECORDED_OPTIONS` registration read the sources by; ``env``
    #: is ``None`` when it read ``os.environ``, which the merge reads again.
    sources: Mapping[str, Any]
    #: How many tokens after it the framework binds to one occurrence of each flag registered, by
    #: its dotted name, ``cli_prefix`` off (:func:`~confarg.cli._build.bound_counts`); ``None``
    #: for a run, every token up to the next one the framework reads as an option.
    counts: Mapping[str, int | None] = dataclasses.field(default_factory=dict)
    #: The target the flags are a registration of: one per parser, command or app.
    target: Any = None
    #: The framework's own test of a token ending a run, beyond a confarg flag's shape: argparse
    #: ends one at a ``-v`` it reads as an option. ``None`` where the shape alone ends one.
    ends_run: Callable[[str], bool] | None = None


def refuse_a_second_target(registered: Registration | None, target: Any, holder: str) -> None:
    """Refuse registering *target* on a *holder* that already holds another target's flags.

    What ``populate_*`` read is recorded once per parser, command or app, where the merge finds
    it, so a second target's record would replace the first's and the first target's merge would
    read the second's prefix and sources (BUG-273). The same target registered again replaces
    its own record.

    Raises:
        ConfargError: If *registered* is another target's registration.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters
    """
    if registered is None or registered.target is None or registered.target == target:
        return
    held, given = _type_name(registered.target), _type_name(target)
    msg = (
        f"This {holder} already holds the flags of {held}, and confarg reads one target's flags per"
        f" {holder}: populate {given} on a second {holder}, or populate one dataclass holding a"
        f" field of each type."
    )
    raise ConfargError(msg)


def _type_name(tp: Any) -> str:
    """Return how a refusal names the target type *tp*."""
    return getattr(tp, "__qualname__", None) or repr(tp)


def host_binds(
    counts: Mapping[str, int | None],
    count: Callable[[FlagSpec], int | None],
    *,
    ends_run: Callable[[str], bool] | None = None,
    equals_ends_a_run: bool = False,
) -> HostBinds:
    """Return what the framework binds to an occurrence of a confarg flag, for vanilla's loop to read it by.

    A count comes from *counts*, what registration recorded, first, from the shape registration
    gives the flag otherwise (:func:`~confarg.cli._build.host_count`).  An exact count binds
    that many tokens whatever they look like; several of them are a fixed-arity flag's
    positions, the whole-value token declined (BUG-346).  A run binds every token up to the
    next flag, or the next token the framework reads as an option (argparse's ``-v``,
    *ends_run*), and, where *equals_ends_a_run*, the value half of a ``--key=value`` alone.

    Registration asks it with no count recorded yet, for the ``--config`` paths it reads
    ahead of loading its flags, so it opens the files the merge mounts and no other.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#a-flag-is-read-by-what-the-host-bound-to-it
    """

    def binds(argv: Sequence[str], i: int, name: str, tp: Any) -> HostBound:
        n = host_count(counts, name, tp, count)
        if n is not None:
            return HostBound(min(i + n, len(argv)), positions=n > 1)
        equals_spelled = i < len(argv) and isinstance(argv[i], _EqValue)
        if equals_spelled and equals_ends_a_run:
            return HostBound(i + 1)
        end = i + 1 if equals_spelled else i
        while end < len(argv) and not _looks_like_flag(argv[end]) and not (ends_run and ends_run(argv[end])):
            end += 1
        return HostBound(end)

    return binds


def registration_inputs(
    target: Any,
    caller: str,
    given: Mapping[str, Any],
    *,
    binds: HostBinds,
) -> tuple[_Options, MergeDict, dict[str, Any]]:
    """Return what ``populate_*`` registers by: its options resolved, what lies below argv, and the sources to record.

    The options' ``argv`` is the part of argv confarg reads, before the first bare ``--``
    (:func:`~confarg.cli._argv.before_separator`): a flag spelled after it is the host's
    positional, so it registers nothing, opens nothing and imports nothing.  The ``--config``
    paths are read by what the framework binds to that flag, *binds* (:func:`host_binds` with no
    count recorded yet, as the adapter's merge asks it), so a token the host binds to its own
    positional is never opened as a file.

    Raises:
        TypeError: If *given* holds a keyword :class:`~confarg.MergeOptions` does not declare.
    """
    return _inputs_of(target, _resolve_options(caller, given), given, binds=binds)


def _inputs_of(
    target: Any,
    options: _Options,
    given: Mapping[str, Any],
    *,
    binds: HostBinds,
) -> tuple[_Options, MergeDict, dict[str, Any]]:
    """Return :func:`registration_inputs` for *options*, already resolved from *given*."""
    options = dataclasses.replace(options, argv=before_separator(options.argv))
    prefix = options.cli_prefix or ""
    try:
        configs = _config_pairs_in(options.argv, target, prefix, options.config_flag, host_binds=binds)
    except ConfargError:
        configs = []  # the merge raises it, naming the flag
    # Read whatever argv holds: a class a layer below names narrows its node with an empty argv too.
    below = below_argv(target, configs, options)
    return options, below, _recorded_sources(options, given)


def _recorded_sources(options: _Options, given: Mapping[str, Any]) -> dict[str, Any]:
    """Return the sources a registration records, :data:`RECORDED_OPTIONS`.

    `env` is `None` where *given* left it to `os.environ`, which the merge then reads again.
    """
    sources = {key: getattr(options, key) for key in RECORDED_OPTIONS}
    if given.get("env") is None:
        sources["env"] = None
    return sources


def registration_flags(  # noqa: PLR0913  # registration_inputs' arguments, the walk's switch and the line
    target: Any,
    caller: str,
    given: Mapping[str, Any],
    *,
    binds: HostBinds,
    config_subkeys: bool,
    completing: Sequence[str] | None = None,
) -> tuple[_Options, list[FlagSpec], dict[str, Any]]:
    """Return the options ``populate_*`` read, the flags it registers, and the sources to record.

    *completing* is the line a shell is completing, the words before the cursor, ``None`` in any
    other run. It is registration's argv, whatever *given* holds, so a class the line names
    narrows its node as the same tokens do on a run. Completion must never fail the shell: a
    registration that raises while completing registers the declared type's flags alone, read
    from no source, and a failing dynamic scan is logged rather than warned on the terminal.
    An unknown keyword is refused before the line is read, on every run.

    Raises:
        TypeError: If *given* holds a keyword :class:`~confarg.MergeOptions` does not declare.

    Dev Notes:
        docs-dev/architecture/cli-adapters/completion.md#completion
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone
    """
    if completing is not None:
        given = {**given, "argv": list(completing)}
    options = _resolve_options(caller, given)

    def registered() -> tuple[_Options, list[FlagSpec], dict[str, Any]]:
        read, below, sources = _inputs_of(target, options, given, binds=binds)
        flags = registered_flags(target, read, below, config_subkeys=config_subkeys, quiet=completing is not None)
        return read, flags, sources

    if completing is None:
        return registered()
    try:
        return registered()
    except Exception:  # noqa: BLE001  # completion degrades to the static flags, never fails the shell
        _log.debug("registering the line being completed failed", exc_info=True)
    flags = build_static_flags(
        target,
        cli_prefix=options.cli_prefix or "",
        config_flag=options.config_flag,
        config_subkeys=config_subkeys,
        below={},
    )
    return dataclasses.replace(options, argv=()), flags, _recorded_sources(options, given)


def reconcile(registration: Registration | None, given: Mapping[str, Any], caller: str) -> dict[str, Any]:
    """Return the options the merge reads: those registration read, with *given* beside them.

    An option *given* that registration read differently -- a default it read included --
    raises: the framework split argv by the types the sources registration read gave its
    flags, so the merge must read the same ones. An option registration read nothing by
    differs from nothing: the environment and its separator where registration read no
    variable. A merge of a parse result confarg did not register reads *given* alone.

    Raises:
        ConfargError: If *given* holds a recorded option whose value differs from the one
            registration read.
    """
    if registration is None:
        return dict(given)
    sources = registration.sources
    unread = set()
    if not reads_variables(sources["env_prefix"]):
        unread.add("env_separator")
    if not reads_environment(sources["env_prefix"], sources["env_config"]):
        unread.add("env")
    for key in RECORDED_OPTIONS:
        if key in given and key not in unread and not _same(key, given[key], sources[key]):
            msg = (
                f"{key} mismatch: the flags were registered with {key}={registration.sources[key]!r},"
                f" but {given[key]!r} was passed to {caller}(). The framework split the command line"
                f" by the sources registration read: pass {key} to populate_*() (or make_parser()),"
                f" and omit it here to reuse it."
            )
            raise ConfargError(msg)
    recorded = {key: value for key, value in registration.sources.items() if not (key == "env" and value is None)}
    return {**recorded, **given}


def options_for(registration: Registration | None, caller: str, opts: Mapping[str, Any]) -> _Options:
    """Return *caller*'s options: what *registration* read, with *opts* beside them (:func:`reconcile`).

    Raises:
        ConfargError: As :func:`reconcile`.
        TypeError: If *opts* holds a keyword :class:`~confarg.MergeOptions` does not declare.
    """
    return _resolve_options(caller, reconcile(registration, opts, caller))


def _same(key: str, given: Any, recorded: Any) -> bool:
    """Return whether the option *key* given as *given* names the sources registration read as *recorded*."""
    if key == "files":
        return [os.fspath(f) for f in given or ()] == [os.fspath(f) for f in recorded or ()]
    if key == "env":
        given_env = os.environ if given is None else given
        recorded_env = os.environ if recorded is None else recorded
        return given_env is recorded_env or given_env == recorded_env
    return given == recorded
