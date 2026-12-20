# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Defaults and reserved key names shared by ``confarg.load`` and every CLI adapter.

Always reference these constants instead of repeating the literals, so the five front-ends
cannot drift apart.

Dev Notes:
    docs-dev/architecture/design-decisions/README.md
"""

from __future__ import annotations

import dataclasses
import os
import sys
from typing import TYPE_CHECKING, Any, Final, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

ENV_PREFIX: Final[str | None] = None
"""Default of :attr:`MergeOptions.env_prefix`: environment variables are not read.

Dev Notes:
    docs-dev/architecture/design-decisions/environment-variables-off-by-default.md#environment-variables-off-by-default
"""

ENV_SEPARATOR: Final[str] = "__"
"""Default of :attr:`MergeOptions.env_separator`."""

CONFIG_FLAG: Final[str] = "config"
"""Default name of the config-file CLI flag and env-pointer segment.

``""`` disables config-file handling entirely.
"""

VALUE_PLACEHOLDER: Final[str] = "<value>"
"""The placeholder an error's usage spells for one plain token, ``--level <value>``."""

JSON_PLACEHOLDER: Final[str] = "<json>"
"""The placeholder an error's usage spells for a value only a JSON token fills, ``--json <json>``."""

LOCALS_KEYS: Final[tuple[str, str]] = ("locals", "_locals")
"""Names that may address the reserved namespace holding local variables.

Local variables are scratch values that expressions reference as ``${locals.<name>}`` but
that are not fields of the target type; the namespace is stripped before construction.
Either spelling addresses the namespace unless the target has a field of that name, in
which case the other spelling is used; a target owning both names has no namespace.
See ``confarg._parse_cli._locals_keys_reached``.

Dev Notes:
    docs-dev/architecture/locals.md
"""

ROOT_KEY: Final[str] = "__root__"
"""Reserved key under which a non-struct target's value is stored in the merged dict.

Every channel writes it and ``build`` reads it, so all five front-ends have to agree on the
spelling.

Dev Notes:
    docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
"""

INCLUDE_KEY: Final[str] = "__include__"
"""Reserved file key naming the documents whose content a node of the file takes."""

CAST_KEY: Final[str] = "__cast__"
"""Reserved file key naming the type ``VALUE_KEY`` is cast to, in a dict holding only the two."""

VALUE_KEY: Final[str] = "__value__"
"""Reserved file key holding the value ``CAST_KEY`` casts."""

APPEND_KEY: Final[str] = "__append__"
"""How a file writes the merge's append op: the items to append to the list below."""

DELETE_KEY: Final[str] = "__delete__"
"""How a file writes the merge's delete op: the indices to delete before the appends."""

DELETE_AFTER_KEY: Final[str] = "__delete_after__"
"""How a file writes the merge's post-append delete op: the indices to delete after the appends."""

BASE_KEY: Final[str] = "__base__"
"""How a file writes the merge's base op: the list the other ops apply to, replacing the one below."""

UNSET_KEY: Final[str] = "__unset__"
"""How a file deletes the node it stands in, from the layers below: ``name: {__unset__: true}``.

Beside other keys, the node is deleted below them first: ``{__unset__: true, a: 1}`` replaces what
lies below with ``{a: 1}``.
"""

RESERVED_KEYS: Final[frozenset[str]] = frozenset(
    {ROOT_KEY, INCLUDE_KEY, CAST_KEY, VALUE_KEY, APPEND_KEY, DELETE_KEY, DELETE_AFTER_KEY, BASE_KEY, UNSET_KEY},
)
"""Keys that mean something other than data to the merge or to ``build()``.

A configuration file writes them; a flag, an environment variable or a mount point naming one is
refused, through ``confarg._parse_cli._reserved_segment``. The four ops are held in the merged dict
as markers no channel can type, built from these spellings in ``confarg._merge``, and ``UNSET_KEY``
as the delete sentinel every channel's key delete leaves.

Dev Notes:
    docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
"""


CLASS_KEY: Final[str] = "class"
"""Key naming the class to build from the keys beside it: a union's variant, a subclass, a spec's class.

A Python keyword, so no member of a struct confarg reads can be spelled like it.

Dev Notes:
    docs-dev/architecture/design-decisions/the-class-key-is-class.md#the-class-key-is-class
    docs-dev/architecture/design-decisions/one-class-key-in-every-role.md#one-class-key-in-every-role
"""

BIND_KEY: Final[str] = "bind"
"""Opener of a callable spec yielding a partial of its target, ``{bind: T, args: {…}}``.

Dev Notes:
    docs-dev/architecture/callables.md#spec-grammar
"""

CALL_KEY: Final[str] = "call"
"""Opener of a callable spec yielding what its target returns, ``{call: T, args: {…}}``.

The merge reads it too: a dict holding it replaces what lies below.

Dev Notes:
    docs-dev/architecture/callables.md#spec-grammar
"""

CLASSFN_KEY: Final[str] = "classfn"
"""Opener of a callable spec yielding an instance method, its other keys the owner's fields.

Dev Notes:
    docs-dev/architecture/callables.md#spec-grammar
"""

ARGS_KEY: Final[str] = "args"
"""Key beside a ``bind`` or ``call`` opener holding the target's arguments by name.

Dev Notes:
    docs-dev/architecture/callables.md#spec-grammar
"""


class _SourceOptions(TypedDict, total=False):
    """The sources every entry reads, and how: :class:`MergeOptions` and :class:`KnownOptions` but the prefix.

    Dev Notes:
        docs-dev/architecture/pipeline/api-seams.md#one-option-set
    """

    argv: Sequence[str] | None
    """CLI arguments to parse. Defaults to ``sys.argv[1:]``.

    A CLI adapter reads its CLI values and ``--config`` files from *argv*, so pass the list
    the framework parsed whenever it was not ``sys.argv[1:]`` (in tests, typically); a parse
    result holding a confarg flag that *argv* does not spell raises
    :class:`~confarg.exceptions.ConfargError`.
    """

    env: Mapping[str, str] | None
    """Environment variable mapping to scan. Defaults to :data:`os.environ`."""

    env_prefix: str | None
    """Prefix that environment variables must start with to be read.

    Defaults to ``None``, which disables environment variable parsing entirely. Set to
    ``""`` to read every variable, or to e.g. ``"MYAPP_"`` to read only the variables with
    that prefix.
    """

    env_separator: str
    """Separator splitting environment variable names into nested keys.

    Defaults to ``"__"``: ``MYAPP_DB__MAX_CONNECTIONS`` sets ``db.max_connections``.
    """

    config_flag: str
    """Name of the CLI flag that loads config files, ``--config path/to/file.yaml``.

    It also names the environment variable that does, ``<env_prefix>CONFIG=path/to/file.yaml``.
    Defaults to ``"config"``; ``""`` disables both. A CLI adapter must be given the
    ``config_flag`` passed to ``populate_*``.
    """

    files: Sequence[str | Path]
    """Config files to load first, at the lowest priority, in the order given."""

    env_config: str | None
    """Name of an environment variable whose value is a config file path to load.

    The file is loaded after ``files`` but before CLI ``--config`` files.
    """


class MergeOptions(_SourceOptions, total=False):
    """The sources :func:`confarg.merge` and :func:`confarg.load` read, and how they read them.

    Every key is optional and passed as a keyword argument::

        confarg.load(MyConfig, env_prefix="MYAPP_", files=["defaults.yaml"])

    The CLI adapters' ``merge_*`` and ``from_*`` functions take the same keywords. To
    forward them from a function of your own, annotate its keywords with this type::

        def run(**opts: Unpack[confarg.MergeOptions]) -> MyConfig:
            return confarg.load(MyConfig, **opts)

    Dev Notes:
        docs-dev/architecture/pipeline/api-seams.md#one-option-set
    """

    cli_prefix: str | None
    """Namespace that all CLI flags live under, addressed as ``--<prefix>.<field>``.

    One or more identifiers joined by dots, as a field's path is (``"cfg"``, ``"app.db"``);
    any other prefix raises :class:`ValueError`. With one set, a flag that lacks it is
    rejected. It is also the only way to address a non-struct (scalar) target from the CLI,
    as ``--<prefix> VALUE``.

    Defaults to the prefix the flags were registered under: none for :func:`confarg.merge`
    and :func:`confarg.load`, and the one passed to ``populate_*`` for a CLI adapter, which
    is where an adapter applies it. Passing an adapter a prefix that disagrees with the
    registered one raises :class:`~confarg.exceptions.ConfargError` rather than silently
    matching no flags.
    """


class KnownOptions(_SourceOptions, total=False):
    """The sources :func:`confarg.merge_known` and :func:`confarg.load_known` read, and how they read them.

    :class:`MergeOptions` but ``cli_prefix``, which both entries take as a keyword of their
    own, required. To forward them from a function of your own, annotate its keywords with
    this type::

        def run(**opts: Unpack[confarg.KnownOptions]) -> tuple[MyConfig, list[str]]:
            return confarg.load_known(MyConfig, cli_prefix="cfg", **opts)

    Dev Notes:
        docs-dev/architecture/pipeline/api-seams.md#one-option-set
    """


@dataclasses.dataclass(frozen=True, kw_only=True, slots=True)
class _Options:
    """:class:`MergeOptions` with every default applied: what the merge pipeline reads.

    Built by :func:`_resolve_options` alone, so each default has this one home.
    """

    argv: Sequence[str]
    env: Mapping[str, str]
    env_prefix: str | None = ENV_PREFIX
    env_separator: str = ENV_SEPARATOR
    cli_prefix: str | None = None
    config_flag: str = CONFIG_FLAG
    files: Sequence[str | Path] = ()
    env_config: str | None = None


def _is_merge_option(key: str) -> bool:
    """Return whether *key* is a keyword :class:`MergeOptions` declares.

    The one test of it: :func:`_resolve_options` refuses a key it fails, and an adapter entry
    point splitting its ``**kwargs`` between the merge options and its framework's own asks
    it too.

    Dev Notes:
        docs-dev/architecture/pipeline/api-seams.md#one-option-set
    """
    return key in MergeOptions.__optional_keys__


def _check_cli_prefix(caller: str, cli_prefix: str | None) -> None:
    """Refuse a *cli_prefix* a dotted segment of which is no identifier led by a letter or ``_``; ``""`` is none.

    A flag is ``--`` then a letter or ``_`` (:func:`~confarg._parse_cli._looks_like_flag`), and
    its path segments are identifiers, so under any other prefix no flag a user writes is
    confarg's: vanilla would refuse each one, and an entry reading beside a host would hand
    each one back. ``str.isidentifier`` alone admits a non-letter start, ``℘``.

    Raises:
        ValueError: If *cli_prefix* is malformed.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-prefix-is-dotted-identifiers
    """
    if cli_prefix and not all(_prefix_segment(segment) for segment in cli_prefix.split(".")):
        msg = (
            f"{caller}() got cli_prefix={cli_prefix!r}: a prefix is one or more identifiers joined by dots,"
            f" as a field's path is (cli_prefix='cfg' gives --cfg.<field>)"
        )
        raise ValueError(msg)


def _prefix_segment(segment: str) -> bool:
    """Return whether *segment* can be one dotted segment of a prefix: an identifier led by a letter or ``_``."""
    return segment.isidentifier() and (segment[0].isalpha() or segment[0] == "_")


def _resolve_options(caller: str, opts: Mapping[str, Any]) -> _Options:
    """Return the *opts* a public function *caller* received, with every default applied.

    ``argv`` and ``env`` are read from :mod:`sys` and :mod:`os` here, at call time. A key
    :class:`MergeOptions` does not declare raises the :class:`TypeError` Python raises for
    an unexpected keyword argument, which a ``**opts`` signature does not raise itself, and
    a malformed ``cli_prefix`` a :class:`ValueError` (:func:`_check_cli_prefix`).

    Dev Notes:
        docs-dev/architecture/pipeline/api-seams.md#one-option-set
    """
    for key in opts:
        if not _is_merge_option(key):
            msg = f"{caller}() got an unexpected keyword argument {key!r}"
            raise TypeError(msg)
    _check_cli_prefix(caller, opts.get("cli_prefix"))
    argv = opts.get("argv")
    env = opts.get("env")
    given: dict[str, Any] = {
        **opts,
        "argv": sys.argv[1:] if argv is None else list(argv),
        "env": os.environ if env is None else env,
    }
    return _Options(**given)
