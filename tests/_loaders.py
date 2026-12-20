# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Loader wrappers that give each CLI integration a confarg.load()-compatible interface.

Each loader provides ``load()`` and ``merge()`` methods with the same signature
as ``confarg.load()`` / ``confarg.merge()``, forwarding arguments unchanged to
the underlying integration.  ``registered_flags()`` exposes the dotted flag
names that ``populate_*`` registers on the host framework (``None`` for
vanilla, which has no registration step).

Every option but ``argv`` reaches the adapters through their registration step:
each adapter loader passes them to ``populate_*`` and then calls
``merge_*``/``from_*`` with ``argv`` alone, so every parity test also exercises
the recovery of what registration read -- the prefix
(docs-dev/architecture/cli-parsing/cli-prefix.md#cli_prefix) and the sources
(docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters).

List-field CLI syntax differs between loaders:
- ``VanillaLoader``, ``KnownLoader``, ``ArgparseLoader``, ``CycloptsLoader``: space-separated
  (``--tags a b c``, nargs="*" style)
- ``ClickLoader``, ``TyperLoader``: repeated flags (``--tags a --tags b --tags c``)
- ``CycloptsLoader``: accepts both forms

This difference is intentional and must be visible in tests: write separate
test functions for each convention rather than hiding the difference. It is a
difference of *spelling* only -- repeating such a flag accumulates its tokens on
every loader, so that belongs to ``loader`` and not to ``REPEATED_FLAG_LOADERS``
(docs-dev/architecture/testing.md#list-syntax-split).

A second, independent divergence has the same membership today but is not the
same rule: a fixed-arity flag (``tuple[X, Y]``, namedtuple) also accepts one
whole-value token (``--pair '[13, 42]'``) on every loader except
``ClickLoader`` and ``TyperLoader``, whose options cannot take a variable token count
(``WHOLE_VALUE_ARITY_LOADERS``, docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).
Keep the two sets apart so a later change to one does not silently move the other.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Annotated, Any, Unpack

import click
import cyclopts
import typer
from click.testing import CliRunner
from typer.main import get_command

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path
    from types import UnionType
    from typing import TypeAliasType

import confarg
import confarg.cli.click as confargclick
import confarg.cli.cyclopts as confargcyclopts
import confarg.cli.typer as confargtyper
from confarg import _defaults
from confarg._api import _build_for_cli, _merge_known
from confarg._defaults import _resolve_options
from confarg._files import Reads
from confarg._parse_cli import _looks_like_flag
from confarg.cli._sources import REGISTRATION_ATTR
from confarg.cli.argparse import from_namespace, make_parser, merge_namespace
from confarg.cli.click import populate_command
from confarg.cli.cyclopts import populate_app
from confarg.cli.cyclopts._register import _app_meta
from confarg.cli.typer import populate_command as populate_typer_command
from confarg.exceptions import UnknownArgumentError


def _resolved(caller: str, opts: Mapping[str, Any]) -> dict[str, Any]:
    """Return *opts* with every default applied, as keywords every ``_run`` can pop.

    ``cli_prefix`` comes back as the string ``populate_*`` takes, ``""`` when omitted.
    """
    options = _resolve_options(caller, opts)
    kw = {f.name: getattr(options, f.name) for f in dataclasses.fields(options)}
    kw["cli_prefix"] = kw["cli_prefix"] or ""
    return kw


class ConfargLoader(ABC):
    """Abstract base for CLI-integration loaders."""

    id: str

    @abstractmethod
    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        """Run the integration's full pipeline; construct the target or return the raw dict."""

    def load(self, target: type | TypeAliasType | UnionType, **opts: Unpack[confarg.MergeOptions]) -> Any:
        """Load *target* using this integration's CLI parser (mirrors ``confarg.load``)."""
        return self._run(target, construct=True, **_resolved("load", opts))

    def merge(self, target: type | TypeAliasType | UnionType, **opts: Unpack[confarg.MergeOptions]) -> dict[str, Any]:
        """Merge all sources into a raw dict (mirrors ``confarg.merge``)."""
        return self._run(target, construct=False, **_resolved("merge", opts))

    def registered_flags(  # noqa: PLR0913  # the populate_* keywords a test varies
        self,
        target: type | TypeAliasType | UnionType,
        *,
        argv: Sequence[str] = (),
        cli_prefix: str = "",
        config_flag: str = _defaults.CONFIG_FLAG,
        config_subkeys: bool = True,
        files: Sequence[str | Path] = (),
        env: Mapping[str, str] | None = None,
        env_prefix: str | None = None,
    ) -> set[str] | None:
        """Dotted flag names that ``populate_*`` registers, or None (vanilla: no registration).

        ``argv`` is what ``populate_*`` sees: it selects the dynamic flags, and it names the
        classes whose subclasses registration can see at all
        (docs-dev/architecture/cli-adapters/union-inheritance-and-cast-flags.md#union-inheritance-and-cast-flags).
        ``files``, ``env`` and ``env_prefix`` are the layers below argv, whose class keys name nodes too.
        """
        return None

    def beside_host(self, target: type, argv: Sequence[str]) -> tuple[dict[str, Any], dict[Any, Any]]:
        """Merge *argv* on a host declaring parameters of its own beside confarg's flags.

        The host declares a ``-v`` switch, a ``--name`` option and a ``rest`` positional taking
        any number of tokens, so a test reads what the host bound beside what confarg merged.

        Returns:
            What the host bound, as ``{"v": ..., "name": ..., "rest": [...]}``, and confarg's
            merged dict.

        Raises:
            NotImplementedError: For a front-end with no host parameters (vanilla, cyclopts).
        """
        raise NotImplementedError(self.id)

    def __repr__(self) -> str:
        return self.id


class VanillaLoader(ConfargLoader):
    """Delegates directly to ``confarg.load()`` / ``confarg.merge()``."""

    id = "vanilla"

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        fn = confarg.load if construct else confarg.merge
        return fn(target, **kw)


class KnownLoader(ConfargLoader):
    """Runs ``confarg.merge_known()``'s reading, then refuses what it hands back, as vanilla's loop refuses a stray.

    The contract is written against vanilla's argv, mostly with no prefix, and its messages
    name the flags as that argv spells them, so the loader reads it through ``_merge_known``,
    which ``load_known()`` and ``merge_known()`` call once they have refused an empty prefix.
    A token handed back is refused before anything is built, standing for the application's
    own parser, which has no parameter for it: so every contract test checks that
    ``load_known()`` reads confarg's flags as ``load()`` does, and hands back exactly the tokens
    ``load()`` refuses as strays
    (docs-dev/architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host).

    With a *prefix*, an argv given none is read under it, each of its flags spelled
    ``--<prefix>.<flag>``: the mode the public entries require, which the differential suite
    reads every drawn value in, since it compares values and no message.
    """

    id = "known"

    def __init__(self, prefix: str | None = None) -> None:
        self.prefix = prefix

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        if self.prefix and not kw["cli_prefix"]:
            argv = kw["argv"] or []
            kw = {**kw, "cli_prefix": self.prefix, "argv": [_under(t, self.prefix) for t in argv]}
        options = _resolve_options("load_known", {**kw, "cli_prefix": kw["cli_prefix"] or None})
        reads = Reads()
        merged, rest = _merge_known(target, options, reads)
        if rest:
            if _looks_like_flag(rest[0]):
                msg = f"Unknown argument: {rest[0]!r} (handed back to the application)"
                raise UnknownArgumentError(msg)
            raise UnknownArgumentError.unexpected_positional(rest[0])
        return _build_for_cli(target, merged, kw["cli_prefix"], reads.copies) if construct else merged


def _under(token: str, prefix: str) -> str:
    """Return *token* spelled under *prefix* when it is a flag: ``--x`` as ``--<prefix>.x``."""
    return f"--{prefix}.{token[2:]}" if _looks_like_flag(token) else token


class ArgparseLoader(ConfargLoader):
    """Wraps ``make_parser`` → ``parse_args`` → ``from_namespace`` / ``merge_namespace``."""

    id = "argparse"

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        argv = list(kw.pop("argv") or [])
        parser = make_parser(target, argv=argv, **kw)
        ns = parser.parse_args(argv)
        fn = from_namespace if construct else merge_namespace
        return fn(target, ns, argv=argv)

    def registered_flags(  # noqa: PLR0913  # the populate_* keywords a test varies
        self,
        target: type | TypeAliasType | UnionType,
        *,
        argv: Sequence[str] = (),
        cli_prefix: str = "",
        config_flag: str = _defaults.CONFIG_FLAG,
        config_subkeys: bool = True,
        files: Sequence[str | Path] = (),
        env: Mapping[str, str] | None = None,
        env_prefix: str | None = None,
    ) -> set[str] | None:
        parser = make_parser(
            target,
            cli_prefix=cli_prefix,
            config_flag=config_flag,
            config_subkeys=config_subkeys,
            argv=list(argv),
            files=list(files),
            env=env,
            env_prefix=env_prefix,
        )
        return {s[2:] for a in parser._actions for s in a.option_strings if s.startswith("--") and s != "--help"}

    def beside_host(self, target: type, argv: Sequence[str]) -> tuple[dict[str, Any], dict[Any, Any]]:
        argv = list(argv)
        parser = make_parser(target, argv=argv, env={})
        parser.add_argument("-v", action="store_true")
        parser.add_argument("--name")
        parser.add_argument("rest", nargs="*")
        ns = parser.parse_args(argv)
        host = {"v": ns.v, "name": ns.name, "rest": list(ns.rest)}
        return host, merge_namespace(target, ns, argv=argv)


class ClickLoader(ConfargLoader):
    """Wraps ``populate_command`` → ``CliRunner.invoke`` → ``from_context`` / ``merge_context``.

    Click uses repeated flags for list fields (``--tags a --tags b``).
    Tests that exercise list CLI args must use that convention when parametrised
    with this loader.
    """

    id = "click"

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        argv = list(kw.pop("argv") or [])
        result_holder: list[Any] = []

        base_cmd = click.command()(lambda **kwargs: None)
        populate_command(target, base_cmd, argv=argv, **kw)

        @click.command()
        def _inner(**kwargs: Any) -> None:
            ctx = click.get_current_context()
            fn = confargclick.from_context if construct else confargclick.merge_context
            result_holder.append(fn(target, ctx, argv=argv))

        real_cmd = click.Command(name="cli", callback=_inner.callback, params=base_cmd.params)
        # The params carry what registration read; a target that registered none leaves it on the command.
        setattr(real_cmd, REGISTRATION_ATTR, getattr(base_cmd, REGISTRATION_ATTR, None))
        result = CliRunner().invoke(real_cmd, argv, catch_exceptions=False)
        if not result_holder:
            # Click rejected argv itself: standalone mode printed the usage error and
            # exited, and CliRunner swallowed the SystemExit.  Re-raise it so callers
            # see the framework's verdict instead of an IndexError on an empty list.
            raise SystemExit(result.exit_code)
        return result_holder[0]

    def registered_flags(  # noqa: PLR0913  # the populate_* keywords a test varies
        self,
        target: type | TypeAliasType | UnionType,
        *,
        argv: Sequence[str] = (),
        cli_prefix: str = "",
        config_flag: str = _defaults.CONFIG_FLAG,
        config_subkeys: bool = True,
        files: Sequence[str | Path] = (),
        env: Mapping[str, str] | None = None,
        env_prefix: str | None = None,
    ) -> set[str] | None:
        cmd = click.command()(lambda **kwargs: None)
        populate_command(
            target,
            cmd,
            cli_prefix=cli_prefix,
            config_flag=config_flag,
            config_subkeys=config_subkeys,
            argv=list(argv),
            files=list(files),
            env=env,
            env_prefix=env_prefix,
        )
        return {opt[2:] for p in cmd.params for opt in p.opts if opt.startswith("--")}

    def beside_host(self, target: type, argv: Sequence[str]) -> tuple[dict[str, Any], dict[Any, Any]]:
        argv = list(argv)

        def callback(v: bool, name: str | None, rest: tuple[str, ...], **_: Any) -> tuple[dict[str, Any], Any]:  # noqa: FBT001  # click passes the switch by keyword
            host = {"v": v, "name": name, "rest": list(rest)}
            return host, confargclick.merge_context(target, click.get_current_context(), argv=argv)

        params: list[click.Parameter] = [
            click.Option(["-v"], is_flag=True),
            click.Option(["--name"]),
            click.Argument(["rest"], nargs=-1),
        ]
        cmd = click.Command("cli", callback=callback, params=params)
        populate_command(target, cmd, argv=argv, env={})
        return cmd.main(argv, standalone_mode=False)


class TyperLoader(ConfargLoader):
    """Wraps ``populate_command`` -> ``TyperCommand.main`` -> ``from_context`` / ``merge_context``.

    Typer inherits click's repeated-flag list syntax (``--tags a --tags b``) and
    click's inability to vary an option's token count, so it sits in the same
    loader sets as ``ClickLoader``.
    """

    id = "typer"

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        argv = list(kw.pop("argv") or [])
        result_holder: list[Any] = []

        app = typer.Typer(add_completion=False)

        @app.command()
        def _inner(ctx: typer.Context) -> None:
            fn = confargtyper.from_context if construct else confargtyper.merge_context
            result_holder.append(fn(target, ctx, argv=argv))

        cmd = get_command(app)
        populate_typer_command(target, cmd, argv=argv, **kw)
        sink = io.StringIO()
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                cmd.main(args=argv, prog_name="cli", standalone_mode=True)
        except SystemExit:
            # Standalone mode exits on success too; an empty holder is the only sign
            # that typer rejected argv itself, so that verdict is what callers see.
            if not result_holder:
                raise
        if not result_holder:
            raise SystemExit(1)
        return result_holder[0]

    def registered_flags(  # noqa: PLR0913  # the populate_* keywords a test varies
        self,
        target: type | TypeAliasType | UnionType,
        *,
        argv: Sequence[str] = (),
        cli_prefix: str = "",
        config_flag: str = _defaults.CONFIG_FLAG,
        config_subkeys: bool = True,
        files: Sequence[str | Path] = (),
        env: Mapping[str, str] | None = None,
        env_prefix: str | None = None,
    ) -> set[str] | None:
        app = typer.Typer(add_completion=False)

        @app.command()
        def _inner(ctx: typer.Context) -> None: ...

        cmd = get_command(app)
        populate_typer_command(
            target,
            cmd,
            cli_prefix=cli_prefix,
            config_flag=config_flag,
            config_subkeys=config_subkeys,
            argv=list(argv),
            files=list(files),
            env=env,
            env_prefix=env_prefix,
        )
        return {opt[2:] for p in cmd.params for opt in p.opts if opt.startswith("--")}

    def beside_host(self, target: type, argv: Sequence[str]) -> tuple[dict[str, Any], dict[Any, Any]]:
        argv = list(argv)
        app = typer.Typer(add_completion=False)

        @app.command()
        def _inner(
            ctx: typer.Context,
            rest: Annotated[list[str] | None, typer.Argument()] = None,
            name: Annotated[str | None, typer.Option("--name")] = None,
            v: Annotated[bool, typer.Option("-v")] = False,  # noqa: FBT002  # typer reads the switch off its default
        ) -> tuple[dict[str, Any], Any]:
            host = {"v": v, "name": name, "rest": list(rest or ())}
            return host, confargtyper.merge_context(target, ctx, argv=argv)

        cmd = get_command(app)
        populate_typer_command(target, cmd, argv=argv, env={})
        return cmd.main(args=argv, prog_name="cli", standalone_mode=False)


class CycloptsLoader(ConfargLoader):
    """Wraps ``populate_app`` → ``from_app`` / ``merge_app``.

    Cyclopts accepts both space-separated (``--tags a b c``) and repeated
    (``--tags a --tags b``) flags for list fields.
    """

    id = "cyclopts"

    def _run(self, target: type | TypeAliasType | UnionType, *, construct: bool, **kw: Any) -> Any:
        argv = list(kw.pop("argv") or [])
        app = cyclopts.App()
        populate_app(target, app, argv=argv, **kw)
        fn = confargcyclopts.from_app if construct else confargcyclopts.merge_app
        return fn(target, app, argv=argv)

    def registered_flags(  # noqa: PLR0913  # the populate_* keywords a test varies
        self,
        target: type | TypeAliasType | UnionType,
        *,
        argv: Sequence[str] = (),
        cli_prefix: str = "",
        config_flag: str = _defaults.CONFIG_FLAG,
        config_subkeys: bool = True,
        files: Sequence[str | Path] = (),
        env: Mapping[str, str] | None = None,
        env_prefix: str | None = None,
    ) -> set[str] | None:
        app = cyclopts.App()
        populate_app(
            target,
            app,
            cli_prefix=cli_prefix,
            config_flag=config_flag,
            config_subkeys=config_subkeys,
            argv=list(argv),
            files=list(files),
            env=env,
            env_prefix=env_prefix,
        )
        meta = _app_meta[id(app)]
        return set(meta["name_map"].values())


# ---------------------------------------------------------------------------
# Loader sets for fixture parametrisation
# ---------------------------------------------------------------------------

ALL_LOADERS: list[ConfargLoader] = [
    VanillaLoader(),
    KnownLoader(),
    ArgparseLoader(),
    ClickLoader(),
    TyperLoader(),
    CycloptsLoader(),
]

SPACE_SEP_LOADERS: list[ConfargLoader] = [
    VanillaLoader(),
    KnownLoader(),
    ArgparseLoader(),
    CycloptsLoader(),
]

REPEATED_FLAG_LOADERS: list[ConfargLoader] = [
    ClickLoader(),
    TyperLoader(),
    CycloptsLoader(),
]

# Loaders whose fixed-arity flags also accept a single whole-value token: click and
# typer register their exact token count and decline it
# (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).
WHOLE_VALUE_ARITY_LOADERS: list[ConfargLoader] = [
    VanillaLoader(),
    KnownLoader(),
    ArgparseLoader(),
    CycloptsLoader(),
]

# Loaders whose host can declare parameters of its own beside confarg's flags, a positional
# among them (beside_host()); cyclopts' confarg command takes none.
HOST_LOADERS: list[ConfargLoader] = [
    ArgparseLoader(),
    ClickLoader(),
    TyperLoader(),
]

# Of those, the hosts that bind a flag an exact token count per occurrence: one for a
# multi-token flag, which they register as repeated, and the arity for a fixed-arity one
# (docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning).
EXACT_COUNT_HOST_LOADERS: list[ConfargLoader] = [
    ClickLoader(),
    TyperLoader(),
]

# Loaders with a populate_* registration step (registered_flags() returns a set).
POPULATING_LOADERS: list[ConfargLoader] = [
    ArgparseLoader(),
    ClickLoader(),
    TyperLoader(),
    CycloptsLoader(),
]
