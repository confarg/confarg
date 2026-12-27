# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Exception and warning classes.

``_dictexpr`` depends on nothing else of confarg, so this module imports only
``_defaults`` when it loads: a factory takes each type, key and value it names
already spelled.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from confarg import _defaults

if TYPE_CHECKING:
    from collections.abc import Hashable, Sequence

    from confarg._types import RootKind

#: How many characters of an overflowing number a warning shows before eliding the rest.
_SHOWN_DIGITS = 20


FieldPath = tuple[str | int, ...]
"""A position below the target, one segment per step: a field or dict key by name, a sequence element by index."""


def _spell_field_path(path: FieldPath) -> str:
    """Spell *path* as a message names a field: each key after a dot, each index in brackets.

    ``("items", 0, "size")`` is ``items[0].size``; ``()``, the target itself, is ``""``.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-construction-path-is-a-sequence-of-segments
    """
    spelled = ""
    for segment in path:
        if isinstance(segment, int):
            spelled += f"[{segment}]"
        else:
            spelled += f".{segment}" if spelled else segment
    return spelled


def _spelled_where(path: FieldPath | str) -> str:
    """Return where a message says a value stands, from its *path* or the path as spelled: ``'port'``, or ``the root``.

    The one spelling of a position, so no message quotes the empty path the root is spelled as
    (:func:`_spell_field_path`) and every one names the root alike; a message writes ``at {where}``.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-construction-path-is-a-sequence-of-segments
    """
    spelled = path if isinstance(path, str) else _spell_field_path(path)
    return f"'{spelled}'" if spelled else "the root"


def var_keyword_hint(subject: str, var: str, name: str) -> str:
    """Return the sentence a refusal of the unknown key *name* ends with, where *subject* takes a ``**kwargs`` *var*.

    The one wording on both routes, a struct's fields and a ``bind:``'s or ``call:``'s
    ``args``, since both read the extra keyword under *var*.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
    """
    return f" {subject} takes other keywords under {var!r}: {{{var}: {{{name}: <value>}}}}."


def _spell_long_path(path: FieldPath) -> str:
    """Spell *path* as :func:`_spell_field_path` does, its middle elided once it runs past eight segments.

    ``d.a.a ... a.a``: the first three segments and the last two, which say where the path starts
    and what it ends in; the count beside it says how long it is. The elision is ASCII, as a
    console in any encoding prints it, and spaced, so the dots of a path do not run into it.
    """
    if len(path) <= 8:  # noqa: PLR2004  # a path short enough to read whole
        return _spell_field_path(path)
    return f"{_spell_field_path(path[:3])} ... {_spell_field_path(path[-2:])}"


#: The remedy for a field whose ``None`` a channel spells as a none word.
_NONE_REMEDY = "To set this field to None, pass 'none' or 'null'."

#: What :meth:`TypeCoercionError.cannot_construct` is given for a refusal that says more than the value's shape.
_NOT_PLAIN: Any = object()


def _append_none_remedy(message: str) -> str:
    """Return *message* followed by the remedy for a field whose ``None`` a channel spells as a none word."""
    return f"{message.removesuffix('.')}. {_NONE_REMEDY}"


def _a_copy_of_the_script(name: Any, twin: str | None) -> str:
    """Return the sentence saying the class *name* is a copy of the running script's class *twin*, or nothing.

    A dotted path naming the script being run by its file's module name imports it a second time,
    so its classes are copies of the ones the script runs as ``__main__``. *twin* is the dotted
    name of the class *name* copies, given by the caller only where that class would be taken.

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#a-path-naming-the-running-script-imports-a-copy
    """
    if twin is None:
        return ""
    return (
        f" {name!r} is a copy of {twin}: the path imports the running script a second time, under another name."
        " Define the classes in a module the script imports."
    )


def _capitalized(reason: str) -> str:
    """Return *reason*, a clause one channel quotes after a colon, as the sentence another one opens with."""
    return reason[:1].upper() + reason[1:]


def _bare_value_on_a_struct_root(bare: str, field: str) -> str:
    """Return why the bare prefix sets nothing on a struct root, set field by field alone, as a clause.

    *bare* is the channel's bare spelling (``--app flag``, ``APP_ variable``) and *field* its
    spelling of a field below it (``--app.<field>``, ``APP_<FIELD>``): the CLI refuses with
    this text and the environment warns with it, so the two give one cause for one mistake.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#the-bare-prefix-names-the-root
    """
    return (
        f"the bare {bare} sets a root whole, and this root is set field by field;"
        f" set one of its fields ({field}) instead"
    )


def _merge_suffix_on_the_root(suffix: str, *, deletes: bool, kind: RootKind, field: str, whole: str) -> str:
    """Return why a merge *suffix* on the bare prefix patches nothing, as a clause: the root takes no patch.

    A root with fields is patched one field at a time, so that remedy keeps the suffix on
    *field*, the channel's spelling of a field below it. A root set whole takes the other,
    *whole*, the channel's spelling of the root's json cast, the one that sets every such
    root; a mixed root, a union of a struct and another variant, takes both. The CLI refuses
    with this text and the environment warns with it.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#the-bare-prefix-names-the-root
    """
    acts = "deletes from" if deletes else "appends onto"
    spell_whole = f"spell its whole value with {whole}"
    if not kind.has_fields:
        return f"the root is set whole, so nothing {acts} it; {spell_whole}"
    act = "delete" if deletes else "append onto"
    if not kind.sets_whole:
        return f"the root has fields, so nothing {acts} it; {act} one of them ({field}{suffix}) instead"
    return (
        f"the root is set whole or by field, so nothing {acts} it;"
        f" {act} one of its fields ({field}{suffix}), or {spell_whole}"
    )


def _missing_field_name(after: str) -> str:
    """Return why a path ending in no name sets nothing, as a clause: nothing follows *after*.

    *after* is the channel's spelling up to the last separator (``--port.``, ``APP_PORT__``).
    The CLI refuses with this text and the environment refuses with it.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#a-path-no-flag-reaches-is-refused-below-the-first-segment
    """
    return f"missing field name after '{after}'"


def _no_element(segment: str, sequence: str) -> str:
    """Return why *segment* below the sequence at the dotted path *sequence* names nothing, as a clause.

    Dev Notes:
        docs-dev/architecture/cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index
    """
    return f"segment {segment!r} names no element of '{sequence}'"


def _field_not_found(path: str) -> str:
    """Return why the dotted *path* names nothing a flag writes, as a clause."""
    return f"field '{path}' not found"


def _help_hint(token: str) -> str:
    """Return a sentence pointing at the CLI adapters when the refused *token* asks for help, else ``""``.

    Dev Notes:
        docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers
    """
    if token not in ("--help", "-h"):
        return ""
    return (
        " Vanilla load() has no --help: a CLI adapter (confarg.cli.argparse, confarg.cli.click, confarg.cli.typer"
        " or confarg.cli.cyclopts) registers the flags with your parser, which provides help and completion."
    )


def _keyed_by_classes(dict_path: str, whole: str) -> str:
    """Return why a segment below the dict keyed by classes at *dict_path* names no key, and how to set it, as a clause.

    *whole* spells the flag or variable that sets the dict whole, with what joins it to its
    value (``--w `` or ``APP_W=``). The key shown is a placeholder: the segments below the
    dict cannot tell a class path (``pkg.Outer.Inner``) from a path and a field of its value
    (``pkg.Cls.port``) without importing, and the environment lowercases them.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#a-dict-keyed-by-classes-is-set-whole
    """
    return (
        f"'{dict_path}' is a dict keyed by classes, each key a class's whole dotted path:"
        f" set the dict whole, {whole}'{{\"<module>.<Class>\": ...}}'"
    )


def _in_expression(expression: str, reason: object) -> str:
    """Return the text of an expression's refusal or runtime failure: the expression as written, then why.

    *expression* is the ``${...}`` as written, the whole value for a pure expression and the
    fragment alone for one inside an interpolation; *reason* is what was refused, or
    Python's own exception for a runtime failure.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#an-evaluation-failure-names-its-expression
        docs-dev/architecture/expressions/resolution.md#a-refusal-names-its-expression
    """
    return f"Error in expression {expression!r}: {reason}"


def _failure_text(exc: BaseException) -> str:
    """Return the text of Python's *exc* as an expression's failure gives it: its own, when it names a cause.

    An exception whose arguments are no one string, and that keeps ``BaseException``'s
    ``str()``, reads as the repr of its arguments: a ``decimal`` signal as the list of signal
    classes it raised, a float overflow as an errno tuple. Such an exception is named instead,
    module-qualified outside the builtins, followed by its string arguments and, in
    parentheses, the signal classes it lists besides its own: ``decimal.InvalidOperation
    (DivisionUndefined)``, ``OverflowError: Result too large`` (the C library's ``strerror``
    text, which varies by platform).

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#a-failure-whose-text-names-no-cause-names-its-exception
    """
    tp = type(exc)
    if tp.__str__ is not BaseException.__str__ or (len(exc.args) == 1 and isinstance(exc.args[0], str)):
        return str(exc)
    name = tp.__qualname__ if tp.__module__ == "builtins" else f"{tp.__module__}.{tp.__qualname__}"
    texts = [arg for arg in exc.args if isinstance(arg, str)]
    listed = [item for arg in exc.args if isinstance(arg, list | tuple) for item in arg]
    signals = [s.__qualname__ for s in listed if isinstance(s, type) and issubclass(s, BaseException) and s is not tp]
    return name + (f": {'; '.join(texts)}" if texts else "") + (f" ({', '.join(signals)})" if signals else "")


def _variant_reason(exc: BaseException, path: str, value: Any) -> str | None:
    """Return the reason a union refusing *value* at *path* gives for *exc*, one variant's refusal; None for none.

    A refusal that says only that *value* is no value of the variant, or not of its shape,
    says nothing the union's own line does not, and gives none. Any other gives its own
    reason, the clause its factory says it in, where it was raised at *path*; else its message
    as a clause: what a value inside *value* failed on, at its own path, an Enum's members, an
    import's failure. A Python exception gives its text.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
    """
    if not isinstance(exc, ConfargError):
        return _as_clause(_failure_text(exc))
    if exc._plain is not None and exc._plain == (path, value):
        return None
    if exc._reason is not None and exc._reason_at in {None, path}:
        return _as_clause(exc._reason)
    return _as_clause(str(exc))


def _as_clause(text: str) -> str:
    """Return the sentence *text* as a clause a line gives after a colon: its first letter lowered, no period."""
    return text[:1].lower() + text[1:].removesuffix(".")


class ConfargError(Exception):
    """Base exception for all confarg errors."""

    #: The reason a union's refusal gives for this error, raised by one of its variants, where
    #: the message says more than it (:func:`_variant_reason`); None for the message itself.
    _reason: str | None = None
    #: The path :attr:`_reason` is said relative to, the one the error was raised at: a union
    #: standing there gives it, one above gives the message, which names the path. None for a
    #: reason that names its own position.
    _reason_at: str | None = None
    #: The path and the value this error says only to be no value of its type, or not of its
    #: shape, where it says nothing else; a union's refusal gives no reason for it there.
    _plain: tuple[str, Any] | None = None

    @classmethod
    def _refusal(
        cls,
        message: str,
        *,
        reason: tuple[str, str] | None = None,
        plain: tuple[str, Any] | None = None,
    ) -> Self:
        """Return the error saying *message*, and what a union's refusal gives for it: its *reason*, none if *plain*.

        The one way a factory marks its error for :func:`_variant_reason`. A refusal a union may
        meet at its own position says its reason apart, or that it is *plain*, since its message
        names the position the union's own line names already. Both are given with the path
        they are relative to, the one the error is raised at: *reason* as ``(path, clause)``,
        *plain* as ``(path, value)``.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        error = cls(message)
        if reason is not None:
            error._reason_at, error._reason = reason
        error._plain = plain
        return error

    def _with_none_remedy(self) -> Self:
        """Return an error of this type whose message ends with the none-word remedy.

        For an optional field that failed on a channel token: the error its one variant raised,
        and how to set the field to ``None`` instead.

        Dev Notes:
            docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
        """
        return type(self)(_append_none_remedy(str(self)))

    @classmethod
    def missing_value(cls, token: str, usage: tuple[str, ...] = (_defaults.VALUE_PLACEHOLDER,)) -> ConfargError:
        """Return the error for a value-taking flag that argv left without its value.

        One wording on vanilla and the adapters alike. *usage* holds the shapes the flag
        takes, as ``_parse_cli._usage_shapes`` spells them; each is laid out as a whole
        invocation, the alternatives ``|``-separated (``--x <value> <value> | --x <json>``).

        Dev Notes:
            docs-dev/architecture/design-decisions/a-whole-value-flag-needs-its-value.md#a-whole-value-flag-needs-its-value
        """
        spelled = " | ".join(f"{token} {shape}" for shape in usage)
        return cls(f"Missing value for {token!r}. Usage: {spelled}")

    @classmethod
    def missing_config_path(cls, flag: str) -> ConfargError:
        """Return the error for a config-file flag argv left without its path, *flag* spelled as typed.

        The one spelling of the message: vanilla's loop raises it, and an adapter refuses a
        bare occurrence with it (``FlagSpec.bare_refusal``). The flag is named with its
        ``cli_prefix`` (``--cfg.config.db``), since a host may own the unprefixed ``--config``.

        Dev Notes:
            docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
        """
        return cls(f"Missing file path after {flag}. Usage: {flag} /path/to/config.yaml")

    @classmethod
    def keys_written_alike(
        cls,
        first: Any,
        second: Any,
        written: Any,
        path: str,
        fmt: str | None = None,
    ) -> ConfargError:
        """Return the error for two keys of the dict at *path* written as one key, *written*.

        ``dump()`` writes them so, or, given *fmt*, a file of that format.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-key-is-written-as-the-text-it-is-met-by
        """
        action = "serialize" if fmt is None else "write"
        to = "" if fmt is None else f" to {fmt}"
        return cls(
            f"Cannot {action} the keys {first!r} and {second!r} at {_spelled_where(path)}{to}:"
            f" both are written {written!r}.",
        )

    @classmethod
    def append_names_no_field(cls, subject: str, remedy: str) -> ConfargError:
        """Return the error for the append mount of the config pointer naming no field to append to.

        ``--config+`` and ``<PREFIX>_CONFIG+`` append to nothing, the root being no list a file
        lands in. The two channels differ only in *subject*, what they call the mount
        (``--config+``, ``Environment variable 'APP_CONFIG+'``), and in the *remedy* they offer
        (``--config.fieldname+ /path/to/file``).
        """
        return cls(f"{subject} requires a field path to append to. Use {remedy}.")

    @classmethod
    def reserved_key(cls, spelling: str, key: str) -> ConfargError:
        """Return the error for a flag, a variable or a mount point naming a key confarg reserves.

        The three differ only in *spelling*: ``--d.__base__``, ``APP_d.__base__``,
        ``--config.d.__base__``.

        Dev Notes:
            docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
        """
        return cls(
            f"Cannot set {spelling!r}: {key!r} is a key confarg reserves, which only a configuration file may write.",
        )

    @classmethod
    def invalid_json(cls, spelling: str, error: Exception) -> ConfargError:
        """Return the error for a value that *spelling* gives as JSON, which is none, *error* its decoder's.

        The one spelling for a ``json`` cast, the root cast, and a ``{``- or ``[``-led value
        whose type reads nothing else, on argv and in the environment alike: ``--d``,
        ``APP_D``, ``--d.json``.

        Dev Notes:
            docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
        """
        return cls(f"Invalid JSON for {spelling}: {error}")

    @classmethod
    def too_deep(cls, action: str, path: FieldPath | None, bound: int, subject: str = "it") -> ConfargError:
        """Return the error for a value nesting deeper than *bound* levels, *path* the first position past it.

        *action* is what was being done (``read config.yaml``, ``set '--d.json'``, ``build
        Config``), *subject* what nests (the value, or what its expressions resolve to). A
        *path* of None is a document too deep for its own parser, which names no position.
        Called on a subclass, it returns that subclass: ``InvalidConfigFileError`` for a document.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-configuration-nests-at-most-64-levels
        """
        message = f"Cannot {action}: {subject} nests deeper than {bound} levels"
        if path is None:
            return cls(f"{message}.")
        return cls(f"{message}, at '{_spell_long_path(path)}' ({len(path)} levels).")

    @classmethod
    def key_written_twice(
        cls,
        action: str,
        keys: tuple[Any, Any],
        *,
        path: FieldPath = (),
        lines: tuple[int, int] | None = None,
    ) -> ConfargError:
        """Return the error for a mapping writing one key twice, *keys* its two spellings in the document's order.

        Two keys of one type are a key written twice; two of different types are spellings a dict
        holds as one (``1`` and ``True``), named as such. A YAML mapping is named by *lines*, those
        of its two keys; a JSON object, which its parser gives no position, by *path*. Called on a
        subclass, it returns that subclass: ``InvalidConfigFileError`` for a document.

        Dev Notes:
            docs-dev/architecture/pipeline/deep-merge.md#a-document-writes-each-key-once
        """
        first, second = keys
        if type(first) is type(second):
            what = f"key {first!r} is written twice"
        else:
            what = f"keys {first!r} and {second!r} both read as the key {first!r}"
        if lines is None:
            where = f"in the object at '{_spell_long_path(path)}'" if path else "in the top-level object"
        elif lines[0] == lines[1]:
            where = f"in one mapping, both on line {lines[0]}"
        else:
            where = f"in one mapping, at lines {lines[0]} and {lines[1]}"
        return cls(f"Cannot {action}: {what} {where}.")

    @classmethod
    def holds_itself(cls, action: str, path: FieldPath, holder: FieldPath) -> ConfargError:
        """Return the error for a container at *path* that is the container at *holder*, one of its ancestors.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-value-that-holds-itself-is-refused-as-one
        """
        held = f"'{_spell_long_path(holder)}'" if holder else "the configuration root"
        return cls(f"Cannot {action}: '{_spell_long_path(path)}' holds {held}, a value that contains itself.")


class MissingFieldError(ConfargError):
    """Raised when a required field is not provided by any source.

    The message is spelled when the error is shown rather than when it is raised: its remedy
    names the CLI flag that sets the field, and every flag lives under the ``cli_prefix`` only
    the front-end that parsed the command line knows. :func:`confarg.load` and the adapters'
    ``from_*`` spell it under theirs; :func:`confarg.build` is given none.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-missing-fields-remedy-is-spelled-as-the-cli-spells-it
    """

    def __init__(self, path: FieldPath, field_type: str, *, descriptor: str = "") -> None:
        """Record the field at construction path *path*, ``()`` the target itself, of the type *field_type* spells.

        *field_type* is the type as every message names it, spelled by the caller
        (``_types._spell_type``). *descriptor* names
        the data descriptor a dataclass field defaults to, which is why it has no default.
        """
        super().__init__(path, field_type)
        self._path = path
        self._field_type = field_type
        self._descriptor = descriptor
        # A union's line names what is missing, never the flag, which only the front-end's prefix spells.
        self._reason = f"missing required field '{_spell_field_path(path)}' of type {field_type}" if path else None
        self._cli_prefix = ""
        self._in_root_value = False
        self._none_remedy = False

    def __str__(self) -> str:
        """Return the message, its remedy naming the flag the CLI accepts under ``_cli_prefix``.

        The field is named as every construction message names it (``items[0].size``); its
        flag writes each segment of the path as one dotted CLI segment, an index included, so
        it names ``--items.0.size``, and a dict key spelled ``x[0]`` stays ``--d.x[0].size``.
        A field inside a non-struct target's value (``_in_root_value``) has no flag of its
        own, so it names the root ``json`` cast that sets the whole value. The target itself
        is set by the bare ``--<prefix>``, or, with no prefix, by the root ``json`` cast alone.
        """
        # Imported here: confarg._cast imports this module.
        from confarg._cast import JSON_CAST_NAME  # noqa: PLC0415

        if self._path:
            segments = (JSON_CAST_NAME,) if self._in_root_value else self._path
            flag = ".".join(str(segment) for segment in segments)
            flag = f"{self._cli_prefix}.{flag}" if self._cli_prefix else flag
            usage = f"--{flag} {_defaults.JSON_PLACEHOLDER}" if self._in_root_value else f"--{flag}"
            message = (
                f"Missing required field '{_spell_field_path(self._path)}' of type {self._field_type}. "
                f"Set it via CLI ({usage}), environment variable, or config file."
            )
            if self._descriptor:
                message += (
                    f" Its descriptor {self._descriptor} returns itself on class access, which a dataclass takes"
                    " as the field's default: no value of the field, so it has none. Return the default"
                    " from __get__ when its instance is None, or raise AttributeError there."
                )
        else:
            usage = (
                f"--{self._cli_prefix} {_defaults.VALUE_PLACEHOLDER}"
                if self._cli_prefix
                else f"--{JSON_CAST_NAME} {_defaults.JSON_PLACEHOLDER}"
            )
            message = (
                f"No value provided for target type {self._field_type}."
                f" Provide a value via CLI flag ({usage}), environment variable, or config file."
            )
        return _append_none_remedy(message) if self._none_remedy else message

    def _with_none_remedy(self) -> Self:
        """Return this error with the none-word remedy after its message, still spelled when shown."""
        error = type(self)(self._path, self._field_type, descriptor=self._descriptor)
        error._none_remedy = True
        return error


class SymbolImportError(ConfargError):
    """Raised when a dotted import path cannot be resolved.

    Not a :class:`TypeCoercionError`: the fault is in the path or its module, not in
    a value's type.
    """


class SymbolNotFoundError(SymbolImportError):
    """Raised when nothing answers to a dotted import path: no such module or attribute, or no path at all.

    A :class:`SymbolImportError` that is not this subclass comes from a module that does exist
    but fails while it is imported, a broken dependency or a circular import, as
    ``ModuleNotFoundError`` is the ``ImportError`` that says a module is absent.

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#a-path-names-nothing-or-a-module-fails
    """


class TypeCoercionError(ConfargError):
    """Raised when a value cannot be coerced to the target type."""

    @classmethod
    def cannot_coerce(  # noqa: PLR0913  # the value refused, where, and what the type says of it
        cls,
        src: str,
        value: Any,
        tp: str,
        path: str,
        *,
        hint: str | None = None,
        reasons: Sequence[tuple[str, str]] = (),
        none_sentinel: bool = False,
    ) -> TypeCoercionError:
        """Return the refusal to coerce *value*, of the type *src* spells, to the type *tp* spells at *path*.

        *hint* is what the type reads, given after a colon and as the reason a union gives for
        the refusal; with none, the refusal says only that the value is no *tp*. A union *tp*
        passes *reasons* instead, pairing a variant, as spelled, with the reason it refused the
        value, which the caller keeps only where it says more than this line
        (:func:`_variant_reason`); each goes on a line of its own. *none_sentinel* appends the
        remedy for a union field whose ``None`` a channel spells as a none word, offered only
        when *value* is a token and the union counts ``None`` among its variants: anywhere else
        the remedy would ask for the value just refused. After *reasons*, it closes the lines,
        on one of its own. *hint* is given alone: a refusal with one says neither of the others.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        message = f"Cannot coerce {src} {value!r} to {tp} at {_spelled_where(path)}"
        if hint is not None:
            return cls._refusal(f"{message}: {hint}", reason=(path, hint))
        if reasons:
            lines = [f"{message}:", *(f"  {variant}: {reason}".replace("\n", "\n    ") for variant, reason in reasons)]
            return cls("\n".join([*lines, _NONE_REMEDY] if none_sentinel else lines))
        return cls._refusal(_append_none_remedy(message) if none_sentinel else message, plain=(path, value))

    @classmethod
    def cannot_construct(cls, what: str, path: str, why: str, *, plain: Any = _NOT_PLAIN) -> TypeCoercionError:
        """Return the refusal to build *what*, as spelled, at *path*, *why* saying what in the value it cannot build.

        Every construction refusal of a value's shape or members, differing only in *why*,
        which is the reason a union gives for it. Where *why* says only that the value, given as
        *plain*, is of no shape *what* takes, its type, its length or its keys, the union gives
        no reason for it.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        message = f"Cannot construct {what} at {_spelled_where(path)}: {why}"
        if plain is _NOT_PLAIN:
            return cls._refusal(message, reason=(path, why))
        return cls._refusal(message, plain=(path, plain))

    @classmethod
    def wrong_shape(cls, src: str, value: Any, what: str, accepted: str, path: str) -> TypeCoercionError:
        """Return the error for raw data no constructor of *what* accepts on shape, *accepted* the shapes it takes.

        *src* is the value's type as text (``_src_type(value)``).
        """
        return cls.cannot_construct(what, path, f"expected {accepted}, got {src} {value!r}", plain=value)

    @classmethod
    def wrong_length(cls, what: str, path: str, expected: int, value: Sequence[Any]) -> TypeCoercionError:
        """Return the error for the positions *value* where the fixed-length sequence *what* holds *expected*.

        The one spelling of an arity refusal, a fixed tuple's and a namedtuple's, their list
        and the base a patch carries alike; *what* is the type as ``_spell_type`` spells it. A
        length is the value's shape, so a union gives no reason for it.

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        return cls.cannot_construct(what, path, f"expected {expected} elements, got {len(value)}", plain=value)

    @classmethod
    def keys_not_indices(cls, what: str, path: str, value: Any) -> TypeCoercionError:
        """Return the error for the dict *value* standing for the sequence *what*, whose keys name no position.

        Keys naming no position are the value's shape, so a union gives no reason for it.

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        return cls.cannot_construct(what, path, "dict keys must be integer indices", plain=value)

    @classmethod
    def unknown_fields(
        cls,
        names: Any,
        what: str,
        path: str,
        valid: list[str],
        var_keyword: str | None = None,
    ) -> TypeCoercionError:
        """Return the error for keys a struct or a namedtuple declares no field for.

        *names* are the refused keys, listed sorted by the text a file spells them with (a YAML
        integer key, a pending list op), so keys of different types sort together; *valid* is
        the field list as the caller orders it. Where the struct takes a ``**kwargs`` named
        *var_keyword*, the message says an extra keyword goes under it (:func:`var_keyword_hint`).

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
        """
        unknown = sorted(str(name) for name in names)
        hint = "." + var_keyword_hint(what, var_keyword, unknown[0]) if var_keyword is not None else ""
        reason = f"unknown field(s) {unknown}. Valid fields: {valid}{hint}"
        message = f"Unknown field(s) {unknown} for {what} at {_spelled_where(path)}. Valid fields: {valid}{hint}"
        return cls._refusal(message, reason=(path, reason))

    @classmethod
    def op_not_a_list(cls, key: str, what: str, src: str, value: Any, path: str) -> TypeCoercionError:
        """Return the error for a list op whose key holds no list: the base, or the indices a delete reads.

        *key* is the reserved key a file writes the op with; *what* is what it must hold.
        *src* is the value's type as text; the value is never a token, as only a file writes
        the key.
        """
        return cls(f"Cannot patch the list at {_spelled_where(path)}: {key!r} must hold {what}, got {src} {value!r}")

    @classmethod
    def index_unset(cls, unset_key: str, delete_key: str, index: Any, path: str) -> TypeCoercionError:
        """Return the error for an index of a list whose patch is a bare node delete.

        A file's ``"N": {__unset__: true}`` would leave nothing in the slot; the list deletes an
        index by *delete_key*.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning
        """
        return cls(
            f"Cannot patch the list at {_spelled_where(path)}: index {index} holds {unset_key!r} alone, which would"
            f" leave nothing in its place. A list deletes an index with {delete_key!r}: [{index}].",
        )

    @classmethod
    def position_in_a_set(cls, positions: list[Any], path: str) -> TypeCoercionError:
        """Return the error for a patch naming *positions* of a set default, which holds its elements in no order.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-set-default-has-no-position
        """
        return cls(
            f"Cannot patch {_spelled_where(path)}: its default is a set, whose elements have no position, so"
            f" {positions} names none of them. Append to it, or set the whole value.",
        )

    @classmethod
    def position_list_delete(cls, key: str, unset_key: str, what: str, path: str) -> TypeCoercionError:
        """Return the error for a list delete (*key*) on a fixed-length sequence, which unsets a position in place.

        *what* names the type as the message reads it, a fixed tuple or a namedtuple; *unset_key*
        is the reserved key a file unsets a position with.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-fixed-length-delete-unsets-a-position.md#a-fixed-length-delete-unsets-a-position
        """
        return cls(
            f"Cannot apply {key!r} to the {what} at {_spelled_where(path)}: a fixed-length sequence keeps its length,"
            f" so a position is unset in place rather than deleted. Write {{{unset_key}: true}} at the position:"
            f' {{"0": {{{unset_key}: true}}}}.',
        )

    @classmethod
    def list_op_on(cls, key: str, what: str, path: str) -> TypeCoercionError:
        """Return the error for a list op the merge recorded where the type has no list to apply it to.

        *key* is the reserved key a file writes the op with; *what* names the field's type
        as the message reads it: ``dict``, a fixed tuple, a namedtuple.
        """
        return cls(f"Cannot apply {key!r} to the {what} at {_spelled_where(path)}: it is an operation on a list.")

    @classmethod
    def callable_refused(cls, path: str, reason: str) -> TypeCoercionError:
        """Return the refusal of the Callable at *path* for *reason*, a clause, which is what a union gives for it."""
        return cls._refusal(f"Callable at {_spelled_where(path)}: {reason}.", reason=(path, reason))

    @classmethod
    def positional_gap(cls, unset: str, later: str, subject: str, path: str) -> TypeCoercionError:
        """Return the error for the positional parameter *unset* of *subject*, which no value fills before *later*.

        *later* is a set parameter no keyword reaches, a positional-only one or ``*args``, so the
        call must pass *unset* by position, and it has no default to pass.

        Dev Notes:
            docs-dev/architecture/callables.md#arguments-go-by-position-where-they-can
        """
        reason = (
            f"positional parameter {unset!r} of {subject} is unset and has no default, so no call reaches"
            f" {later!r} after it: set {unset!r} too"
        )
        return cls._refusal(f"At {_spelled_where(path)}: {reason}.", reason=(path, reason))

    @classmethod
    def keyword_of_a_parameter(cls, name: str, var: str, subject: str, path: str) -> TypeCoercionError:
        """Return the error for the key *name* under the ``**kwargs`` *var* of *subject*, which names a parameter.

        *path* is the key's own. A call binds such a keyword to the parameter, never into *var*, so the key spells the
        parameter twice or sets it from the wrong place.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
        """
        reason = (
            f"{name!r} under {var!r} names a parameter of {subject}, which a call fills instead of {var!r}:"
            f" set it as {name!r}, beside {var!r}"
        )
        return cls._refusal(f"At {_spelled_where(path)}: {reason}.", reason=(path, reason))

    @classmethod
    def unsupported_leaf(cls, tp: str, path: str) -> TypeCoercionError:
        """Return the error for a value at a leaf of the type *tp* spells, which construction builds none of.

        Dev Notes:
            docs-dev/architecture/types/serialization.md#what-nothing-can-write-is-a-placeholder
        """
        message = f"Unsupported leaf type {tp} at {_spelled_where(path)}"
        return cls._refusal(message, reason=(path, "no leaf type confarg reads"))

    @classmethod
    def names_a_protocol(cls, name: Any, path: str) -> TypeCoercionError:
        """Return the error for a class a tag or an opener named, which is a Protocol: no key makes one buildable.

        *name* is the class as the user named it.

        Dev Notes:
            docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#a-protocol-class-is-refused-before-it-is-called
        """
        message = (
            f"Class {name!r} at {_spelled_where(path)} is a Protocol, so it cannot be built:"
            " name a class that implements it."
        )
        return cls._refusal(message, reason=(path, f"class {name!r} is a Protocol"))

    @classmethod
    def tag_does_not_implement(
        cls,
        name: Any,
        protocol: str,
        reason: str,
        path: str,
        *,
        twin: str | None = None,
    ) -> TypeCoercionError:
        """Return the error for a class tag on a Protocol-typed field naming a class that does not implement it.

        *protocol* is the Protocol's dotted name, its arguments spelled where it is parameterized,
        and *reason* what :func:`~confarg._conformance.class_conforms` answered. *twin* names the
        running script's class that *name* is a copy of, when it is one (:func:`_a_copy_of_the_script`).

        Dev Notes:
            docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members
        """
        message = f"Class {name!r} at {_spelled_where(path)} does not implement {protocol}: {reason}."
        return cls._refusal(
            message + _a_copy_of_the_script(name, twin),
            reason=(path, f"class {name!r} does not implement {protocol}: {reason}"),
        )

    @classmethod
    def takes_no_tag(cls, data: Any, tp: str, path: str, why: str) -> TypeCoercionError:
        """Return the error for a class tag on a field of the type *tp* spells, which *why* says is not built from keys.

        A leaf is built from one value, and a union none of whose variants is a struct or reads a
        spec or a dict is built from no keys either: no tag picks anything there, whatever class
        it names.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
        """
        return cls(
            f"Cannot coerce dict {data!r} to {tp} at {_spelled_where(path)}. The {_defaults.CLASS_KEY!r} key picks"
            f" the class to build from the keys beside it, and {why}. A '{_defaults.CALL_KEY}:' spec computes a value"
            " the field's type accepts.",
        )


class InvalidConfigFileError(ConfargError):
    """Raised for config file issues: not found, malformed, or unsupported format."""

    @classmethod
    def not_found(cls, path: Any) -> InvalidConfigFileError:
        """Return an error for a config file that does not exist."""
        return cls(f"Config file not found: {path}")

    @classmethod
    def malformed(cls, fmt: str, path: Any, exc: Any) -> InvalidConfigFileError:
        """Return an error for a config file that failed to parse."""
        return cls(f"Malformed {fmt}: {path}: {exc}")

    @classmethod
    def missing_library(cls, lib: str, pkg: str, action: str) -> InvalidConfigFileError:
        """Return an error when an optional parser library is not installed."""
        return cls(f"{lib} is required for {action}. Install it with: pip install {pkg}")

    @classmethod
    def misplaced_unset(cls, unset_key: str, loc: Any, path: Sequence[str], reason: str) -> InvalidConfigFileError:
        """Return the error for a file's node delete written where it has no meaning.

        *unset_key* is the reserved key the file wrote; *path* is the node's position in the document *loc*, one
        segment per key or list index, and *reason* says why no delete stands there.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning
        """
        where = f"'{'.'.join(path)}' in {loc}" if path else f"the root of {loc}"
        return cls(f"Cannot read {unset_key!r} at {where}: {reason}.")

    @classmethod
    def unreachable(cls, loc: Any, exc: Any) -> InvalidConfigFileError:
        """Return an error for a config location whose scheme handler could not read it."""
        return cls(f"Cannot read config source {loc}: {exc}")

    @classmethod
    def unsupported_format(cls, ext: str) -> InvalidConfigFileError:
        """Return an error for a config file extension that confarg cannot load."""
        return cls(f"Unsupported config file format: {ext!r}. Supported formats: .yaml/.yml, .toml, .json")


class UnknownArgumentError(ConfargError):
    """Raised when an unrecognized CLI argument is encountered."""

    @classmethod
    def unexpected_positional(cls, token: str) -> UnknownArgumentError:
        """Return an error for an argv token no flag consumed.

        A bare word on vanilla's argv and a token an adapter's host bound to a flag past its
        arity are the same surplus, named alike.
        """
        return cls(
            f"Unexpected positional argument: {token!r}. All arguments must be named flags (e.g. --fieldname value)."
            f"{_help_hint(token)}",
        )


class LocalsError(ConfargError):
    """Raised for misuse of the reserved local-variables namespace.

    Local variables are declared only in a self-describing configuration file
    (YAML, TOML, JSON), which fixes their type; any channel may modify them, but
    only to a value of that type. Setting an undeclared local, adding or
    removing one from the environment or command line, or declaring the same
    namespace under both ``locals`` and ``_locals`` raises this error.

    Dev Notes:
        docs-dev/architecture/locals.md
    """


class AmbiguousUnionError(ConfargError):
    """Raised when a Union cannot be disambiguated by structure and no tag is provided."""


class ConfargErrorGroup(ExceptionGroup, ConfargError):
    """Raised when construction finds several errors in one configuration: each is one of its exceptions.

    Its message says how many there are and what was being built, which a traceback follows
    with each one's; ``str()`` lists them under it, one a line, as each reads when it is shown.
    ``except*`` splits it by type, each part counting its own.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#several-errors-raise-together
    """

    _what: str

    def __new__(cls, what: str, exceptions: Sequence[ConfargError]) -> Self:
        """Return the group of *exceptions*, found building *what*: a type as messages spell it."""
        count = f"{len(exceptions)} error" + ("s" if len(exceptions) != 1 else "")
        group = super().__new__(cls, f"{count} building {what}", exceptions)
        group._what = what
        return group

    def __init__(self, what: str, exceptions: Sequence[ConfargError]) -> None:  # noqa: ARG002  # __new__ read it
        """Initialize the group :meth:`__new__` made, its message in place of *what*."""
        super().__init__(self.message, exceptions)

    def __str__(self) -> str:
        """Return the message, then each error's own, indented, one a line."""
        return "\n".join([f"{self.message}:", *("  " + str(e).replace("\n", "\n  ") for e in self.exceptions)])

    def derive(self, excs: Sequence[ConfargError]) -> ConfargErrorGroup:
        """Return a group of this type holding *excs*, which ``except*`` splits it into."""
        return ConfargErrorGroup(self._what, excs)

    def __reduce__(self) -> tuple[Any, ...]:
        """Return how :mod:`pickle` and :mod:`copy` rebuild the group: from *what*, never from its message."""
        return (type(self), (self._what, list(self.exceptions)), self.__dict__)


class CircularReferenceError(ConfargError):
    """Raised when expression references form a cycle in the dependency graph."""


class MissingReferenceError(ConfargError):
    """Raised when an expression references a field path that does not exist.

    Attributes:
        parts: The absolute path that reached nothing, one segment per key or index, named
            as the data names it where resolution missed: ``xs[-1]`` is ``xs.1`` in a
            two-item list, as far as the data answers. Empty for a miss no path names.
    """

    parts: tuple[Hashable, ...] = ()

    @classmethod
    def field_not_found(
        cls,
        path: str,
        detail: str | None = None,
        *,
        parts: Sequence[Hashable] = (),
    ) -> MissingReferenceError:
        """Return an error for an expression reference to a missing field path, *parts* spelling it."""
        base = f"Field '{path}' not found"
        error = cls(f"{base}: {detail}") if detail is not None else cls(f"{base} in configuration")
        error.parts = tuple(parts)
        return error

    @classmethod
    def uncalled(cls, path: str, kind: str, name: str, callee: str) -> MissingReferenceError:
        """Return an error for a missing field spelled like a whitelisted *kind* named without a call.

        *kind* is ``"function"`` or ``"method"``; *callee* is the text the call would put
        before ``(...)``.
        """
        return cls.field_not_found(path, f"'{name}' is a {kind} only when called, as in {callee}(...)")

    @classmethod
    def position_in_a_set(cls, base: str, spelled: str, parts: Sequence[Hashable] = ()) -> MissingReferenceError:
        """Return an error for a reference, spelled *spelled*, naming a position of the set default *base* reads.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-set-default-has-no-position
        """
        error = cls(
            f"Cannot read '{spelled}': '{base}' holds the elements of a set default, which have no position."
            " Read the whole value, or give it as a list.",
        )
        error.parts = tuple(parts)
        return error

    @classmethod
    def pending_list_ops(cls, path: str) -> MissingReferenceError:
        """Return an error for a read reaching list operations no type applies before resolution."""
        return cls(
            f"Field '{path}' holds list operations that build() applies only where the type is a list,"
            " a set or a variable-length tuple, so no expression can read it as a list",
        )


class UnsafeExpressionError(ConfargError):
    """Raised when an expression contains disallowed AST nodes or function calls."""

    @classmethod
    def refused(cls, expression: str, reason: str) -> UnsafeExpressionError:
        """Return the refusal of *expression*, as written, for *reason*."""
        return cls(_in_expression(expression, reason))


class ExpressionEvalError(ConfargError):
    """Raised for runtime errors during expression evaluation."""


class ConfargWarning(UserWarning):
    """Emitted for non-fatal configuration issues.

    These are an environment variable under the prefix that names no field, an
    adapter flag that cannot be registered (the flag is skipped, not the parse), a
    dumped value that will not read back as its own variant, and a number too large for a
    float, read as infinity (:class:`FloatOverflowWarning`). Turn it into an error in
    a test suite with::

        warnings.filterwarnings("error", category=confarg.exceptions.ConfargWarning)
    """


class FloatOverflowWarning(ConfargWarning):
    """Emitted when a finite number too large for a float reads as infinity.

    A file's integer and a CLI or environment token are read as their digits read, so
    ``1e400`` and a 400-digit integer are ``inf`` on every channel; an infinity word
    (``inf``, ``-Infinity``) is meant and never warns. Cancel it alone via::

        warnings.filterwarnings("ignore", category=confarg.exceptions.FloatOverflowWarning)
    """

    @classmethod
    def at_path(cls, text: str, infinity: float, path: str) -> FloatOverflowWarning:
        """Return the warning for *text*, a finite number construction reads as *infinity* at *path*."""
        return cls(
            f"{_elided(text)} is too large for a float and reads as {infinity} at {_spelled_where(path)}."
            " Write inf to mean infinity.",
        )


def _elided(text: str) -> str:
    """Return *text*, cut after its first characters when an overflowing number is too long to show."""
    return text if len(text) <= _SHOWN_DIGITS else f"{text[:_SHOWN_DIGITS]}... ({len(text)} characters)"
