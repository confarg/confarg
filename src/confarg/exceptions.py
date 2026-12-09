# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Exception and warning classes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from confarg import _defaults

if TYPE_CHECKING:
    from collections.abc import Hashable, Sequence

    from confarg._types import RootKind

#: How many characters of an overflowing number a warning shows before eliding the rest.
_SHOWN_DIGITS = 20


def _locals_file_flag(config_flag: str, locals_key: str) -> str | None:
    """Return the ``--<config_flag>.<locals_key> FILE`` flag, or None when there is no flag.

    ``config_flag=""`` suppresses the config-file flag, and then no message may offer it.
    """
    return f"--{config_flag}.{locals_key} FILE" if config_flag else None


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


def _class_path_where(path: str, key: str | None) -> str:
    """Return where a dotted class path stands: ``from the 'class' key at 'db'`` for *key*'s value, else ``at 't'``.

    The subject of every refusal of a class path's reader, which says what it read the path
    from: the class key, or a ``type`` field's value (*key* None).

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#one-reader-one-wording
    """
    return f"from the {key!r} key at {_spelled_where(path)}" if key else f"at {_spelled_where(path)}"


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


def _no_class_picked(why: str, call: str) -> str:
    """Return why a class tag picks no class where *why* says the type is not built from keys, and what does.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
    """
    return (
        f"The {_defaults.CLASS_KEY!r} key picks the class to build from the keys beside it, and {why}."
        f" A '{call}:' spec computes a value the field's type accepts."
    )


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
    def typeddict_key_is_no_name(cls, typeddict: str, key: str) -> ConfargError:
        """Return the refusal to read the TypedDict *typeddict*, which declares *key*, no Python name or a keyword.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-key-is-a-python-name
        """
        return cls(
            f"TypedDict {typeddict} declares the key {key!r}, which confarg cannot read:"
            " a TypedDict's keys are read as a struct's members, which are Python names and no keyword.",
        )

    @classmethod
    def missing_value(cls, token: str, usage: tuple[str, ...] = (_defaults.VALUE_PLACEHOLDER,)) -> ConfargError:
        """Return the error for a value-taking flag that argv left without its value.

        The one spelling of the message, for every site that raises it: every
        value-consuming branch of the vanilla parser, and the adapters' own check for a
        multi-token flag the framework never saw. *usage* holds the shapes the flag takes,
        as ``_parse_cli._usage_shapes`` spells them; each is laid out as a whole invocation,
        the alternatives ``|``-separated (``--x <value> <value> | --x <json>``).

        Dev Notes:
            docs-dev/architecture/design-decisions/a-whole-value-flag-needs-its-value.md#a-whole-value-flag-needs-its-value
        """
        spelled = " | ".join(f"{token} {shape}" for shape in usage)
        return cls(f"Missing value for {token!r}. Usage: {spelled}")

    @classmethod
    def unresolved_expression(cls, path: FieldPath, expression: str) -> ConfargError:
        """Return the error for a ``${...}`` that ``from_dict()``, which evaluates nothing, met at *path*.

        *path* is the value's position in the data, ``()`` for a root set whole.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution
        """
        where = f"The value at '{_spell_field_path(path)}'" if path else "The root value"
        return cls(
            f"{where} holds the expression {expression}, which from_dict() does not resolve:"
            " build() resolves it, or pass the dict through resolve() first.",
        )

    @classmethod
    def root_cast_not_object(cls, flag: str, value: Any) -> ConfargError:
        """Return an error for a whole-configuration JSON cast that decoded to a non-mapping.

        Spelled once for the two channels that accept one -- ``--json`` and ``<PREFIX>_JSON``,
        asked by :func:`~confarg._cast.root_cast_folds` -- which differ only in how *flag* is written.
        *value* is always JSON the cast just decoded, so it is never a channel token and
        ``type()`` names it correctly on its own.
        """
        return cls(f"{flag} for a structured target must be a JSON object, got {type(value).__name__}.")

    @classmethod
    def reserved_data_key(cls, key: str, path: str) -> ConfargError:
        """Return the error for a dict key ``dump()`` would write that a file reads as its own.

        *path* is the key's construction path, spelled; the key ends it.

        Dev Notes:
            docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
        """
        return cls(
            f"Cannot dump the key {key!r} at {_spelled_where(path)}: confarg reserves it, so a configuration file"
            " would read it as its own rather than as data.",
        )

    @classmethod
    def unwritable_value(cls, value: Any, path: str, fmt: str) -> ConfargError:
        """Return the error for a value at *path* that a file of format *fmt* does not hold.

        *value* is what ``dump()`` wrote, never a channel token. TOML holding no null, a
        ``None`` names the formats that do.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back
        """
        if value is None:
            return cls(
                f"Cannot write None at {_spelled_where(path)} to {fmt}, which has no null."
                " A YAML or a JSON file holds it.",
            )
        name = type(value).__name__
        return cls(f"Cannot write the {name} at {_spelled_where(path)} to {fmt}: a {fmt} file holds no {name}.")

    @classmethod
    def unwritable_key(cls, key: Any, path: str, fmt: str) -> ConfargError:
        """Return the error for a dict key at *path* that has no spelling a file of format *fmt* reads back.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-key-is-written-as-the-text-it-is-met-by
        """
        return cls(f"Cannot write the key {key!r} at {_spelled_where(path)} to {fmt}: no {fmt} key reads back as it.")

    @classmethod
    def keys_written_alike(cls, first: Any, second: Any, text: str, path: str, fmt: str) -> ConfargError:
        """Return the error for two keys of the dict at *path* that a file of format *fmt* writes as one *text*.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-key-is-written-as-the-text-it-is-met-by
        """
        holds_both = "" if fmt == "YAML" else " A YAML file holds both."
        return cls(
            f"Cannot write the keys {first!r} and {second!r} at {_spelled_where(path)} to {fmt}:"
            f" both are written {text!r}.{holds_both}",
        )

    @classmethod
    def keys_serialized_alike(cls, first: Any, second: Any, written: Any, path: str) -> ConfargError:
        """Return the error for two keys of the dict at *path* that ``dump()`` writes as one key, *written*.

        Dev Notes:
            docs-dev/architecture/types/serialization.md#two-keys-written-as-one-are-refused
        """
        return cls(
            f"Cannot serialize the keys {first!r} and {second!r} at {_spelled_where(path)}:"
            f" both are written {written!r}.",
        )

    @classmethod
    def include_siblings_need_a_dict(cls, include_key: str, included: Any) -> ConfargError:
        """Return an error for sibling keys beside an include that produced a non-mapping."""
        return cls(
            f"{include_key} produced {type(included).__name__} but sibling keys are"
            f" also present; can only merge sibling keys into a dict include",
        )

    @classmethod
    def no_such_mount_point(cls, spelling: str, owner: str, valid: Sequence[str] | None) -> ConfargError:
        """Return the error for a mount flag whose subpath names no field of the target.

        The one spelling for the sites that intercept a mount flag — vanilla's scan, the
        adapters' rescan and the environment's config handler — which differ only in
        *spelling*: ``--config.dbb`` on argv, ``CONFARG_CONFIG__DBB`` in the environment.
        *valid* lists the field names the subpath could have named, or ``None`` when the node
        it descends to holds none.
        """
        if valid is None:
            return cls(f"{spelling} names no field of {owner} to mount a config file at: it holds no nested fields.")
        return cls(f"{spelling} names no field of {owner} to mount a config file at. Valid fields: {list(valid)}.")

    @classmethod
    def append_names_no_field(cls, subject: str, remedy: str) -> ConfargError:
        """Return the error for the append mount of the config pointer naming no field to append to.

        ``--config+`` and ``<PREFIX>_CONFIG+`` append to nothing, the root being no list a file
        lands in: one reason, spelled once for the two channels that differ only in *subject*,
        what they call the mount (``--config+``, ``Environment variable 'APP_CONFIG+'``), and
        in the *remedy* they offer (``--config.fieldname+ /path/to/file``).
        """
        return cls(f"{subject} requires a field path to append to. Use {remedy}.")

    @classmethod
    def mount_below_a_value_root(cls, spelling: str, owner: str, root_key: str) -> ConfargError:
        """Return the error for a mount flag whose subpath reaches into a non-struct root's value.

        Such a root is set whole, from *root_key*, so no subpath of it is a mount point,
        whatever its type would hold there.
        """
        return cls(
            f"{spelling} mounts a config file below the {owner} root, which is set whole: "
            f"write its value under {root_key!r} in a root config file instead.",
        )

    @classmethod
    def reserved_key(cls, spelling: str, key: str) -> ConfargError:
        """Return the error for a flag, a variable or a mount point naming a key confarg reserves.

        The one spelling for the CLI's loop, the environment and the mount check, which differ
        only in *spelling*: ``--d.__base__``, ``APP_d.__base__``, ``--config.d.__base__``.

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
    def too_many_copies(
        cls,
        action: str,
        bound: int,
        copied: int,
        path: FieldPath | None = None,
        *,
        line: int | None = None,
    ) -> ConfargError:
        """Return the error for a configuration copying more than *bound* positions, *copied* where it crossed.

        The crossing is named by *path*, the position of the copy, or by *line* for a YAML merge
        key, merged before any position is known; by neither for a document read again at the
        configuration root. Called on a subclass, it returns that subclass.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-copies-at-most-100000-positions.md#the-refusal
        """
        where = f", at '{_spell_long_path(path)}'" if path else f", at line {line}" if line is not None else ""
        return cls(f"Cannot {action}: it copies more than {bound} positions{where} ({copied} copied).")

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

    @classmethod
    def call_never_ends(cls, action: str, cycle: Sequence[str], spec: Any) -> ConfargError:
        """Return the error for a call whose value is *spec*, a call already made at its node.

        *cycle* spells the targets the calls go round, from the one *spec* calls again back to it.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own
        """
        return cls(f"Cannot {action}: {cycle[-2]} returns {spec!r}, a call already made there ({' -> '.join(cycle)}).")

    @classmethod
    def calls_too_deep(cls, action: str, targets: Sequence[str], depth: int, bound: int) -> ConfargError:
        """Return the error for a chain of calls, *targets* in order, at a node *depth* levels deep, past *bound*.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own
        """
        return cls(
            f"Cannot {action}: each call returns another, {len(targets)} calls from {targets[0]} to {targets[-1]},"
            f" which with the node's depth of {depth} nest deeper than {bound} levels.",
        )

    @classmethod
    def callable_not_spelled(cls, value: Any, reason: str) -> ConfargError:
        """Return the error for a callable ``dump()`` refuses, since no configuration spells it.

        The one spelling for a callable whose dotted path does not read back and for one with
        no path at all, which differ only in *reason*. *value* is the callable itself, never a
        channel token.

        Dev Notes:
            docs-dev/architecture/callables.md#round-trip
        """
        return cls(
            f"Cannot serialize callable {value!r}: no configuration spells it, since {reason}."
            " Dump the merged configuration instead, which keeps the spec that produced it.",
        )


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

        *field_type* is the type as every message names it, which the caller spells
        (``_types._spell_type``): this module imports nothing from confarg. *descriptor* names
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

    Distinct from :class:`TypeCoercionError` because the problem is with the
    import path itself (typo, missing module, attribute not found), not with a
    value that failed type conversion.
    """

    @classmethod
    def class_import_failed(cls, name: str, path: str, cause: str, *, key: str | None = None) -> SymbolImportError:
        """Return the error for the dotted class path *name*, a module on which fails while imported, as *cause* says.

        *key* is as for :meth:`TypeCoercionError.class_not_found`.

        Dev Notes:
            docs-dev/architecture/types/dotted-imports.md#one-reader-one-wording
        """
        return cls(f"Cannot import class {name!r} {_class_path_where(path, key)}: {cause}")


class SymbolNotFoundError(SymbolImportError):
    """Raised when nothing answers to a dotted import path: no such module or attribute, or no path at all.

    A :class:`SymbolImportError` that is *not* this subclass comes from a module that does exist
    but fails while it is imported, a broken dependency or a circular import, as
    ``ModuleNotFoundError`` is the ``ImportError`` that says a module is absent.

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#a-path-names-nothing-or-a-module-fails
    """


class TypeCoercionError(ConfargError):
    """Raised when a value cannot be coerced to the target type."""

    @classmethod
    def cannot_coerce(
        cls,
        src: str,
        value: Any,
        tp: str,
        path: str,
        *,
        none_sentinel: bool = False,
    ) -> TypeCoercionError:
        """Return an error for a value that cannot be coerced to the target type.

        *none_sentinel* appends the remedy for a union field whose ``None`` a channel spells
        as a none word, offered only when *value* is a token and the union counts ``None``
        among its variants: anywhere else the remedy would ask for the value just refused.
        """
        msg = f"Cannot coerce {src} {value!r} to {tp} at {_spelled_where(path)}"
        return cls._refusal(_append_none_remedy(msg) if none_sentinel else msg, plain=(path, value))

    @classmethod
    def cannot_coerce_to_union(  # noqa: PLR0913  # cannot_coerce's arguments, and the variants' reasons
        cls,
        src: str,
        value: Any,
        tp: str,
        path: str,
        *,
        reasons: Sequence[tuple[str, str]] = (),
        none_sentinel: bool = False,
    ) -> TypeCoercionError:
        """Return :meth:`cannot_coerce`'s error for a union, each of its variants' *reasons* on a line of its own.

        *reasons* pairs a variant, as spelled, with the reason it refused the value, which the
        caller keeps only where it says more than this line (:func:`_variant_reason`). With
        none, the refusal is :meth:`cannot_coerce`'s one line; with some, the none remedy
        closes the lines, on one of its own.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        if not reasons:
            return cls.cannot_coerce(src, value, tp, path, none_sentinel=none_sentinel)
        lines = [f"{cls.cannot_coerce(src, value, tp, path)}:"]
        lines += [f"  {variant}: {reason}".replace("\n", "\n    ") for variant, reason in reasons]
        if none_sentinel:
            lines.append(_NONE_REMEDY)
        return cls("\n".join(lines))

    @classmethod
    def subclass_refuses(cls, name: str, builtin: str, path: str, reason: str) -> TypeCoercionError:
        """Return the error for the subclass *name* of *builtin*, whose constructor takes no such value."""
        return cls(
            f"{name} at {_spelled_where(path)} does not take a value of type {builtin}: {reason};"
            f" confarg.register_leaf_type({name}, ...) reads it another way",
        )

    @classmethod
    def forbidden_literal_member(cls, literal: str, member: Any, path: str) -> TypeCoercionError:
        """Return the error for a ``Literal`` holding *member*, which PEP 586 forbids, *literal* spelling it whole."""
        return cls(
            f"Invalid annotation {literal} at {_spelled_where(path)}:"
            f" its member {member!r} is of type {type(member).__name__};"
            " a Literal member is an int, str, bytes, bool, Enum member or None (PEP 586)",
        )

    @classmethod
    def cannot_coerce_because(cls, src: str, value: Any, tp: str, path: str, hint: str) -> TypeCoercionError:
        """Return :meth:`cannot_coerce`'s error followed by *hint*, what the type reads, after a colon."""
        return cls._refusal(f"{cls.cannot_coerce(src, value, tp, path)}: {hint}", reason=(path, hint))

    @classmethod
    def wrong_shape(cls, src: str, value: Any, what: str, accepted: str, path: str) -> TypeCoercionError:
        """Return the error for raw data no constructor of *what* accepts on shape.

        The one spelling for every shape refusal in construction, the sites differing only in
        *what* is being built and the *accepted* shapes. *src* is the value's type as text —
        ``_src_type(value)`` — passed in rather than computed, this module importing nothing
        from ``confarg``.

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
        """
        message = f"Cannot construct {what} at {_spelled_where(path)}: expected {accepted}, got {src} {value!r}"
        return cls._refusal(message, plain=(path, value))

    @classmethod
    def no_instance_of(cls, what: str, src: str, value: Any, path: str) -> TypeCoercionError:
        """Return the error for a value that is neither a dict nor an instance of the struct *what*.

        A struct node takes an instance of its class or a dict of its fields, so the message
        names both; *src* is the value's type as text, as for :meth:`wrong_shape`.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-built-instance-is-taken-as-it-is
        """
        message = (
            f"Cannot construct {what} at {_spelled_where(path)}: got {src} {value!r}, which is no {what};"
            f" an instance of {what}, or a dict of its fields, builds one."
        )
        return cls._refusal(message, plain=(path, value))

    @classmethod
    def unheld_member(cls, what: str, path: str, member_path: str, value: Any, member_type: str) -> TypeCoercionError:
        """Return the error for an instance of the generic struct *what* holding *value*, no *member_type*, at a member.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-built-instance-is-taken-as-it-is
        """
        return cls(
            f"Cannot construct {what} at {_spelled_where(path)}:"
            f" it holds {value!r} at '{member_path}', which is no {member_type}.",
        )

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
        message = f"Cannot construct {what} at {_spelled_where(path)}: expected {expected} elements, got {len(value)}"
        return cls._refusal(message, plain=(path, value))

    @classmethod
    def keys_not_indices(cls, what: str, path: str, value: Any) -> TypeCoercionError:
        """Return the error for the dict *value* standing for the sequence *what*, whose keys name no position.

        Keys naming no position are the value's shape, so a union gives no reason for it.

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        return cls._refusal(
            f"Cannot construct {what} at {_spelled_where(path)}: dict keys must be integer indices",
            plain=(path, value),
        )

    @classmethod
    def keys_read_as_one(cls, what: str, path: str, keys: list[Any], reading: str) -> TypeCoercionError:
        """Return the error for a value of *what* holding *keys*, two or more, that it reads as one key.

        *reading* says what each of them is to the type (``read as the key 0``, ``name the field
        x``); every key is listed by its ``repr``, in the value's order, so the text ``'0'`` and
        the integer ``0`` read apart.

        Dev Notes:
            docs-dev/architecture/pipeline/deep-merge.md#one-value-holds-each-key-once
        """
        listed = f"{', '.join(map(repr, keys[:-1]))} and {keys[-1]!r}"
        reason = f"keys {listed} {'both' if len(keys) == 2 else 'all'} {reading}"  # noqa: PLR2004  # a pair
        return cls._refusal(f"Cannot construct {what} at {_spelled_where(path)}: {reason}", reason=(path, reason))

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
    def cast_not_held(cls, cast: str, field: str, path: str) -> TypeCoercionError:
        """Return the error for a cast whose type the field's type does not hold.

        The one refusal for a pin that would place a value the field does not accept.
        *cast* names the pinned type and *field* the field's type, both spelled by the
        caller — this module importing nothing from ``confarg``.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds
        """
        return cls(
            f"Cannot cast to {cast} at {_spelled_where(path)}: the field's type {field} does not hold it."
            " A cast names one of the types the field itself holds.",
        )

    @classmethod
    def op_not_a_list(cls, key: str, what: str, src: str, value: Any, path: str) -> TypeCoercionError:
        """Return the error for a list op whose key holds no list: the base, or the indices a delete reads.

        *key* is the reserved key a file writes the op with; *what* is what it must hold.
        *src* is the value's type as text, passed in rather than computed, this module
        importing nothing from ``confarg``; the value is never a token, as only a file writes
        the key.
        """
        return cls(f"Cannot patch the list at {_spelled_where(path)}: {key!r} must hold {what}, got {src} {value!r}")

    @classmethod
    def index_unset(cls, unset_key: str, delete_key: str, index: Any, path: str) -> TypeCoercionError:
        """Return the error for an index of a list whose patch is a bare node delete.

        A file's ``"N": {__unset__: true}`` would leave nothing in the slot; the list deletes an
        index by *delete_key*. The keys are passed in, this module importing nothing from
        ``confarg``.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning
        """
        return cls(
            f"Cannot patch the list at {_spelled_where(path)}: index {index} holds {unset_key!r} alone, which would"
            f" leave nothing in its place. A list deletes an index with {delete_key!r}: [{index}].",
        )

    @classmethod
    def position_list_delete(cls, key: str, unset_key: str, what: str, path: str) -> TypeCoercionError:
        """Return the error for a list delete (*key*) on a fixed-length sequence, which unsets a position in place.

        *what* names the type as the message reads it, a fixed tuple or a namedtuple; *unset_key*
        is the reserved key a file unsets a position with, passed in, this module importing
        nothing from ``confarg``.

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
    def not_a_subclass(cls, name: Any, parent: str, path: str, *, twin: str | None = None) -> TypeCoercionError:
        """Return the error for a class that is not a subclass of the target type.

        *name* arrives as the text the caller names the class by — a dotted name, or the
        string the user typed — and *parent* as a dotted name, both passed in rather than
        computed, this module importing nothing from ``confarg``. *twin* names the running
        script's class that *name* is a copy of, when it is one (:func:`_a_copy_of_the_script`).

        Dev Notes:
            docs-dev/architecture/design-decisions/messages-live-on-exceptions.md#a-user-facing-message-lives-on-the-exception-that-raises-it
        """
        reason = f"class {name!r} is not a subclass of {parent}"
        message = f"Class {name!r} at {_spelled_where(path)} is not a subclass of {parent}."
        return cls._refusal(message + _a_copy_of_the_script(name, twin), reason=(path, reason))

    @classmethod
    def tag_names_another_than_the_typeddict(cls, name: Any, typeddict: str, path: str) -> TypeCoercionError:
        """Return the error for a class key at a TypedDict field naming another class than that TypedDict.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-class-key-names-the-typeddict-itself
        """
        reason = f"class {name!r} is not {typeddict}, the TypedDict the field names"
        message = (
            f"Class {name!r} at {_spelled_where(path)} is not {typeddict}:"
            " a class key at a TypedDict field names that TypedDict alone,"
            " even one extending it, which builds a dict holding no class to name."
        )
        return cls._refusal(message, reason=(path, reason))

    @classmethod
    def class_not_found(cls, name: str, path: str, cause: str, *, key: str | None = None) -> TypeCoercionError:
        """Return the error for the dotted class path *name*, which nothing answers to, as *cause* says.

        *key* is the key whose value *name* is, the class key; None for a ``type`` field's value
        (:func:`_class_path_where`).

        Dev Notes:
            docs-dev/architecture/types/dotted-imports.md#one-reader-one-wording
        """
        message = f"Cannot import class {name!r} {_class_path_where(path, key)}: {cause}."
        message += " Use a fully-qualified dotted path, e.g. 'mypackage.MyClass'."
        return cls._refusal(message, reason=(path, _as_clause(cause)))

    @classmethod
    def not_a_class(cls, name: str, path: str, got: str, *, key: str | None = None) -> TypeCoercionError:
        """Return the error for the dotted class path *name*, which imports a *got*, no class.

        *key* is as for :meth:`class_not_found`.

        Dev Notes:
            docs-dev/architecture/types/dotted-imports.md#one-reader-one-wording
        """
        reason = f"expected a class, got {got!r}"
        message = f"Cannot coerce {name!r} {_class_path_where(path, key)}: {reason}."
        return cls._refusal(message, reason=(path, reason))

    @classmethod
    def class_as_factory(cls, name: str, path: str, returns: str) -> TypeCoercionError:
        """Return the error for the class *name* a Callable would call as a factory, its instances no *returns*.

        The remedy spells the instance's spec under the class opener, ``class``.
        """
        reason = (
            f"class {name!r} would be used as a factory, but its instances are not {returns} (the Callable's"
            f" declared return type). To use an instance of {name} as the callable, use the dict form:"
            f" 'class: {name}'"
        )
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
    def call_shape_refused(cls, name: str, annotation: str, path: str, reason: str) -> TypeCoercionError:
        """Return the error for the callable *name*, which the Callable *annotation* cannot call, for *reason*.

        Dev Notes:
            docs-dev/architecture/callables.md#a-callable-is-checked-by-its-call-shape
        """
        reason = f"{name} cannot be called as {annotation} calls it: {reason}"
        return cls._refusal(f"Callable at {_spelled_where(path)}: {reason}.", reason=(path, reason))

    @classmethod
    def not_callable(cls, spec: Any, result: Any, path: str) -> TypeCoercionError:
        """Return the error for the Callable spec *spec*, which resolved to *result*, nothing callable."""
        reason = f"{spec!r} resolved to {result!r}, which is not callable"
        return cls._refusal(f"Callable at {_spelled_where(path)}: {reason}.", reason=(path, reason))

    @classmethod
    def openers_refused(cls, present: Sequence[str], openers: Sequence[str], path: str) -> TypeCoercionError:
        """Return the error for a Callable spec dict holding the *present* openers, not exactly one of *openers*."""
        if present:
            rule = f"must not specify more than one of {list(openers)} (got: {list(present)})"
        else:
            *head, last = (repr(o) for o in openers)
            rule = f"must specify one of {', '.join(head)} or {last}"
        return cls._refusal(f"Callable dict at {_spelled_where(path)} {rule}", reason=(path, f"a callable dict {rule}"))

    @classmethod
    def not_a_member(  # noqa: PLR0913  # the value refused, where, and what the Enum takes
        cls,
        src: str,
        value: Any,
        enum: str,
        path: str,
        members: Sequence[str],
        *,
        combined: str | None = None,
    ) -> TypeCoercionError:
        """Return the error for a value that names no member of the Enum *enum*, its *members* as spelled.

        *combined* is how a ``Flag`` spells a combination of two members (``R|W``), None for an ``Enum``.
        """
        listed = ", ".join(members)
        if combined is not None:
            listed += f", combined as {combined!r} or by their sum"
        message = f"Cannot coerce {src} {value!r} to {enum} at {_spelled_where(path)}. Valid members: {listed}"
        return cls._refusal(message, reason=(path, f"valid members {listed}"))

    @classmethod
    def keys_beside_a_whole_root(cls, tp: str, root_key: str, keys: Sequence[Any]) -> TypeCoercionError:
        """Return the error for the data of a root set whole holding *keys* beside the *root_key* that holds it.

        Dev Notes:
            docs-dev/architecture/cli-parsing/cli-prefix.md#a-root-set-whole-reads-no-key-beside-its-root
        """
        return cls(
            f"Cannot build {tp} at the root from the key(s) {sorted(map(str, keys))}:"
            f" {root_key!r} sets its whole value, so no key can be set beside it.",
        )

    @classmethod
    def op_at_a_whole_root(cls, tp: str, root_key: str, ops: Sequence[Any]) -> TypeCoercionError:
        """Return the error for *ops* at the top of the configuration of a root whose value *root_key* holds.

        Dev Notes:
            docs-dev/architecture/cli-parsing/cli-prefix.md#a-root-set-whole-reads-no-key-beside-its-root
        """
        spelled = sorted(map(str, ops))
        return cls(
            f"Cannot build {tp} at the root from the op(s) {spelled}:"
            f" the root's value is held under {root_key!r}, so an op on it is written there"
            f" ('{root_key}: {{{spelled[0]}: ...}}').",
        )

    @classmethod
    def cannot_read_key(
        cls,
        key: Any,
        tp: str,
        path: str,
        because: str | None = None,
        *,
        refused: TypeCoercionError | None = None,
    ) -> TypeCoercionError:
        """Return the error for a dict's *key* that its key type *tp*, as spelled, refuses, the dict standing at *path*.

        A key has no path of its own, so the refusal names the dict's and says it is a key;
        *because* is what the key type says beyond refusing it (an Enum's members), a clause. A
        key type that is a union passes the union's own *refused* error instead, and keeps the
        reasons of its variants on the lines after the first, without the none-word remedy that
        closes them, since a key is no field to set to ``None``. A union refusing the key
        itself gives ``key 'b' is no int`` as the variant's reason, beside its own line.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        """
        message = f"Cannot read key {key!r} of the dict at {_spelled_where(path)} as {tp}"
        reason = f"key {key!r} is no {tp}"
        if refused is not None:
            lines = [line for line in str(refused).splitlines()[1:] if line != _NONE_REMEDY]
            return cls._refusal("\n".join([f"{message}:", *lines]) if lines else message, reason=(path, reason))
        if because:
            message, reason = f"{message}: {because}", f"{reason}: {because}"
        return cls._refusal(message, reason=(path, reason))

    @classmethod
    def unsupported_leaf(cls, tp: str, path: str) -> TypeCoercionError:
        """Return the error for a value at a leaf of the type *tp* spells, which construction builds none of.

        Dev Notes:
            docs-dev/architecture/types/serialization.md#an-unsupported-leaf-is-refused-both-ways
        """
        message = f"Unsupported leaf type {tp} at {_spelled_where(path)}"
        return cls._refusal(message, reason=(path, "no leaf type confarg reads"))

    @classmethod
    def refused_empty_call(cls, name: Any, path: str, reason: str, beside: str) -> TypeCoercionError:
        """Return the error for a class a tag or an opener named, refusing to be built with no arguments.

        *name* is the class as the user named it, *reason* Python's own text, and *beside* what
        the class's fields sit beside: the tag, or the opener that named it.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-class-built-from-nothing
        """
        return cls(
            f"Class {name!r} at {_spelled_where(path)} cannot be built with no arguments: {reason}."
            f" Supply the class's fields as keys beside the {beside}.",
        )

    @classmethod
    def refused_its_arguments(cls, subject: str, path: FieldPath, reason: str) -> TypeCoercionError:
        """Return the error for a constructor or a ``call:`` target raising ``TypeError`` at *path*.

        *subject* names what was called: ``_Base``, or ``call 'pkg.make'``. Its cause is chained
        by the caller, *reason* its text.

        Dev Notes:
            docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#a-constructors-typeerror-is-a-refusal
        """
        return cls(f"{subject} at {_spelled_where(path)} refused its arguments: {reason}")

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
    def protocol_demands_tag(cls, protocol: str, path: str, examples: Sequence[str]) -> TypeCoercionError:
        """Return the error for a Protocol-typed value carrying no class key: only a class it names builds one.

        *examples* are the implementers known by inheritance, offered as examples only: a
        structural implementer is never listed, and a Protocol nobody inherits lists none.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-protocol-is-an-abstract-base-its-implementers-are-named-into
        """
        key = f"{path}.{_defaults.CLASS_KEY}" if path else _defaults.CLASS_KEY
        where = _spelled_where(path)
        message = f"{protocol} at {where} is a Protocol: name a class implementing it with the class key, {key}"
        shown = ", ".join(examples[:3]) + (", …" if len(examples) > 3 else "")  # noqa: PLR2004  # a short list of examples
        message += f" (for example {shown})." if examples else "."
        return cls._refusal(message, reason=(path, f"{protocol} is a Protocol, and no class key names an implementer"))

    @classmethod
    def inherits_a_stub_constructor(cls, name: Any, protocol: str, path: str) -> TypeCoercionError:
        """Return the error for a named class whose constructor is a Protocol's ``__init__`` stub, which sets nothing.

        *name* is the class as the user named it, *protocol* the Protocol class it inherits the stub from.

        Dev Notes:
            docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#a-protocol-class-is-refused-before-it-is-called
        """
        reason = f"class {name!r} inherits {protocol}.__init__, which has no body"
        message = (
            f"Class {name!r} at {_spelled_where(path)} cannot be built: its constructor is {protocol}.__init__,"
            " a stub with no body, which would set none of the keys given. Define an __init__ on the class."
        )
        return cls._refusal(message, reason=(path, reason))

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
        and *reason* what :func:`~confarg._conformance.class_conforms` answered. *twin* is as for
        :meth:`not_a_subclass`.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members
        """
        message = f"Class {name!r} at {_spelled_where(path)} does not implement {protocol}: {reason}."
        return cls._refusal(
            message + _a_copy_of_the_script(name, twin),
            reason=(path, f"class {name!r} does not implement {protocol}: {reason}"),
        )

    @classmethod
    def not_a_type_ref_value(cls, name: Any, reasons: str, path: str, *, twin: str | None = None) -> TypeCoercionError:
        """Return the error for a class a ``type[X]`` field refuses, *reasons* naming each bound it fails.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-typep-field-takes-a-concrete-class-whose-methods-conform
        """
        message = f"Class {name!r} at {_spelled_where(path)} {reasons}."
        return cls._refusal(message + _a_copy_of_the_script(name, twin), reason=(path, f"class {name!r} {reasons}"))

    @classmethod
    def tag_not_a_subclass(
        cls,
        name: Any,
        parent: str,
        path: str,
        call: str,
        *,
        twin: str | None = None,
    ) -> TypeCoercionError:
        """Return the error for a class tag on a typed field that names no subclass of the field's type.

        *call* is the spelling of the ``call`` directive in the spec's mode, passed in because this
        module imports nothing from ``confarg``. The message names it to say what it does: it
        computes a value the field's type accepts, so it is no way to build the refused class.
        *twin* is as for :meth:`not_a_subclass`.

        Dev Notes:
            docs-dev/architecture/design-decisions/class-names-a-subclass-call-computes.md#class-names-a-subclass-call-computes
        """
        message = f"Class {name!r} at {_spelled_where(path)} is not a subclass of {parent}."
        return cls(
            message + _a_copy_of_the_script(name, twin) + f" A '{call}:' spec computes a value the field's type"
            " accepts, so it cannot build this class either.",
        )

    @classmethod
    def tag_fits_no_variant(
        cls,
        name: Any,
        variants: Sequence[str],
        path: str,
        *,
        twin: str | None = None,
    ) -> TypeCoercionError:
        """Return the error for a union's class tag naming no subclass of any struct variant, *variants* by name.

        *twin* is as for :meth:`not_a_subclass`.

        Dev Notes:
            docs-dev/architecture/types/construction.md#inheritance
        """
        return cls(
            f"Class {name!r} at {_spelled_where(path)} is not compatible with any union variant."
            f" Expected a subclass of one of: {list(variants)}.{_a_copy_of_the_script(name, twin)}",
        )

    @classmethod
    def leaf_takes_no_tag(cls, data: Any, tp: str, path: str, call: str) -> TypeCoercionError:
        """Return the error for a class tag on a leaf field, *tp* as spelled: a leaf is built from one value.

        No tag picks anything there, whatever class it names. *call* is spelled by the caller, as
        for :meth:`tag_not_a_subclass`.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
        """
        why = f"{tp} is built from one value, not from keys"
        return cls(f"Cannot coerce dict {data!r} to {tp} at {_spelled_where(path)}. {_no_class_picked(why, call)}")

    @classmethod
    def union_takes_no_tag(cls, data: Any, tp: str, path: str, call: str) -> TypeCoercionError:
        """Return the error for a class tag on a union field, *tp* as spelled, no variant of which is built from keys.

        No variant is a struct or reads a spec, and none reads a dict, which would hold the key as
        data: no tag picks anything there, whatever class it names. *call* is spelled by the
        caller, as for :meth:`tag_not_a_subclass`.

        Dev Notes:
            docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
        """
        why = f"no variant of {tp} is built from keys"
        return cls(f"Cannot coerce dict {data!r} to {tp} at {_spelled_where(path)}. {_no_class_picked(why, call)}")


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
    def non_dict_root(cls, path: Any, value: Any) -> InvalidConfigFileError:
        """Return an error for a root config file whose top-level value is not a mapping."""
        return cls(
            f"Root config file must be a mapping, got {type(value).__name__}: {path}."
            f" A list or scalar top level is one value rather than a configuration layer, so it"
            f" is meaningful at a mounted node -- __include__, --config.<subpath> or"
            f" CONFIG__<SUBPATH> -- but not at the root of a configuration.",
        )

    @classmethod
    def misplaced_unset(cls, unset_key: str, loc: Any, path: Sequence[str], reason: str) -> InvalidConfigFileError:
        """Return the error for a file's node delete written where it has no meaning.

        *unset_key* is the reserved key the file wrote, passed in because this module imports
        nothing from ``confarg``; *path* is the node's position in the document *loc*, one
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
    def unknown_scheme(cls, scheme: str, known: list[str]) -> InvalidConfigFileError:
        """Return an error for a location naming a scheme no handler is registered for."""
        listed = ", ".join(sorted(known))
        return cls(
            f"No handler registered for config source scheme {scheme + '://'!r}."
            f" Registered schemes: {listed}. Add one with confarg.register_scheme({scheme!r}, ...)."
            f" If you meant a local file whose name contains a colon, write it as ./{scheme}:...",
        )

    @classmethod
    def no_format(cls, loc: Any) -> InvalidConfigFileError:
        """Return an error for a location carrying no file extension to dispatch on."""
        return cls(
            f"Cannot tell the format of {loc}: it has no file extension."
            f" confarg chooses the parser by extension (.yaml/.yml, .toml, .json) and does not"
            f" inspect content or a Content-Type header.",
        )

    @classmethod
    def cross_origin_include(cls, base: Any, target: Any) -> InvalidConfigFileError:
        """Return an error for a remote document including a location outside its own origin."""
        return cls(
            f"Config source {base} may not include {target}: a document loaded over the network"
            f" can only include locations on its own scheme and host. Move the file next to it,"
            f" or name it from a local configuration file instead.",
        )

    @classmethod
    def unsupported_format(cls, ext: str) -> InvalidConfigFileError:
        """Return an error for a config file extension that confarg cannot load."""
        return cls(f"Unsupported config file format: {ext!r}. Supported formats: .yaml/.yml, .toml, .json")

    @classmethod
    def locals_not_self_describing(cls, locals_key: str, path: str) -> InvalidConfigFileError:
        """Return an error for a local variable loaded from a format that carries no types."""
        return cls(
            f"Local variable {path!r} came from a data file (.csv/.tsv), whose cells are untyped strings."
            f" The {locals_key!r} namespace has no type annotations to coerce against, so it accepts only"
            f" self-describing formats: .yaml/.yml, .toml, .json.",
        )

    @classmethod
    def ragged_csv_row(cls, path: Any, row_num: int, expected: int, got: int) -> InvalidConfigFileError:
        """Return an error for a CSV row whose cell count does not match the header/first row."""
        return cls(f"Ragged CSV row {row_num} in {path}: expected {expected} cells, got {got}")

    @classmethod
    def duplicate_csv_columns(cls, path: Any, names: list[str]) -> InvalidConfigFileError:
        """Return an error for a CSV header row that repeats a column name."""
        listed = ", ".join(repr(n) for n in names)
        return cls(f"Duplicate CSV column name(s) in {path}: {listed}")

    @classmethod
    def reserved_csv_columns(cls, path: Any, names: list[str]) -> InvalidConfigFileError:
        """Return an error for a CSV header row naming a key confarg reserves, where the names become keys.

        Dev Notes:
            docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
        """
        listed = ", ".join(repr(n) for n in names)
        return cls(f"CSV column name(s) in {path} spell a key confarg reserves, which a data file cannot use: {listed}")


class UnknownArgumentError(ConfargError):
    """Raised when an unrecognized CLI argument is encountered."""

    @classmethod
    def no_such_field(cls, token: str, path: Sequence[str]) -> UnknownArgumentError:
        """Return an error for a flag whose dotted path names no field of the target."""
        message = f"Unknown argument: {token!r} ({_field_not_found('.'.join(path))})"
        hint = _help_hint(token)
        return cls(f"{message}.{hint}" if hint else message)

    @classmethod
    def missing_field_name(cls, after: str) -> UnknownArgumentError:
        """Return an error for a flag whose path ends in no name: nothing, ``+`` or ``-`` after *after*."""
        return cls(_capitalized(_missing_field_name(after)))

    @classmethod
    def keyed_by_classes(cls, token: str, dict_path: str, whole: str) -> UnknownArgumentError:
        """Return an error for a flag spelling a key of the dict keyed by classes at *dict_path* segment by segment."""
        return cls(f"Unknown argument: {token!r} ({_keyed_by_classes(dict_path, whole)})")

    @classmethod
    def no_element(cls, token: str, segment: str, sequence: str) -> UnknownArgumentError:
        """Return an error for a flag whose *segment* below the sequence at *sequence* names no element."""
        return cls(f"Unknown argument: {token!r} ({_no_element(segment, sequence)})")

    @classmethod
    def not_indexable(cls, token: str, path: Sequence[str]) -> UnknownArgumentError:
        """Return an error for an index patch on a path that is not a list or dict."""
        return cls(f"Unknown argument: {token!r} (field '{'.'.join(path)}' not found or not indexable)")

    @classmethod
    def wrong_prefix(cls, token: str, cli_prefix: str) -> UnknownArgumentError:
        """Return an error for a flag that does not carry the required ``cli_prefix``."""
        return cls(f"Unknown argument: {token!r}. Expected arguments to start with --{cli_prefix}.{_help_hint(token)}")

    @classmethod
    def bare_prefix_on_struct_root(cls, token: str, cli_prefix: str) -> UnknownArgumentError:
        """Return an error for the bare prefix flag spelled against a struct root, set field by field alone.

        The bare ``--<cli_prefix>`` flag sets a root whole; a struct root, or a union of
        structs alone, has fields to address instead, so the flag names nothing.
        """
        reason = _bare_value_on_a_struct_root(f"--{cli_prefix} flag", f"--{cli_prefix}.<field>")
        return cls(f"Unknown argument: {token!r}. {_capitalized(reason)}.")

    @classmethod
    def merge_suffix_on_the_root(  # noqa: PLR0913  # the flag, its spellings, and the root's kind
        cls,
        token: str,
        cli_prefix: str,
        suffix: str,
        cast_name: str,
        *,
        deletes: bool,
        kind: RootKind,
    ) -> UnknownArgumentError:
        """Return an error for the bare prefix flag spelled with the merge *suffix*, ``--<cli_prefix>+``.

        No flag patches the root: a root of *kind* with fields is patched one field at a time,
        and one set whole is set by its json cast *cast_name*.
        """
        reason = _merge_suffix_on_the_root(
            suffix,
            deletes=deletes,
            kind=kind,
            field=f"--{cli_prefix}.<field>",
            whole=f"--{cli_prefix}.{cast_name} {_defaults.JSON_PLACEHOLDER}",
        )
        return cls(f"Unknown argument: {token!r}. {_capitalized(reason)}.")

    @classmethod
    def unexpected_positional(cls, token: str) -> UnknownArgumentError:
        """Return an error for an argv token no flag consumed.

        Raised wherever a token run ends before argv does: by the vanilla scan when it
        meets a bare word, and by the adapters when a fixed-arity flag was handed more
        tokens than its arity takes -- the same surplus, named the same way.
        """
        return cls(
            f"Unexpected positional argument: {token!r}. All arguments must be named flags (e.g. --fieldname value)."
            f"{_help_hint(token)}",
        )


class LocalsError(ConfargError):
    """Raised for misuse of the reserved local-variables namespace.

    Local variables may only be *declared* in a self-describing configuration file
    (YAML, TOML, JSON), which fixes their type; they may be *modified* from any
    channel, but only to a value of that type. Setting an undeclared local, adding or
    removing one from the environment or command line, or declaring the same
    namespace under both ``locals`` and ``_locals`` raises this error.

    Dev Notes:
        docs-dev/architecture/locals.md
    """

    @classmethod
    def ambiguous(cls, keys: list[str], where: str = "") -> LocalsError:
        """Return an error for local variables declared under more than one spelling."""
        listed = " and ".join(repr(k) for k in keys)
        at = f" under {where!r}" if where else ""
        return cls(
            f"Local variables are declared{at} under both {listed}, so which block holds them"
            f" is ambiguous. Use one spelling: {keys[0]!r} normally, or {keys[-1]!r} when the"
            f" configuration class has a field of the other name.",
        )

    @classmethod
    def not_assignable(cls, locals_key: str, config_flag: str, source: str) -> LocalsError:
        """Return an error for an attempt to replace the whole namespace from env or CLI."""
        flag = _locals_file_flag(config_flag, locals_key)
        hint = f" or declare a new set with {flag}." if flag else "."
        return cls(
            f"The {locals_key!r} namespace cannot be assigned as a whole from the {source}."
            f" Modify one variable at a time ({locals_key}.<name>){hint}",
        )

    @classmethod
    def not_restructurable(cls, path: str, locals_key: str, source: str) -> LocalsError:
        """Return an error for an attempt to add or remove a local from env or CLI."""
        return cls(
            f"Local variable '{locals_key}.{path}' cannot be added or removed from the {source}:"
            f" which locals exist is owned by the configuration files that declare them."
            f" Change its value instead, or edit the declaring file.",
        )

    @classmethod
    def not_declared(cls, path: str, locals_key: str, config_flag: str, source: str) -> LocalsError:
        """Return an error for an override of a local variable no config file declared."""
        flag = _locals_file_flag(config_flag, locals_key)
        hint = (
            f" Declare it in a configuration file, or add one with {flag}."
            if flag
            else " Declare it in a configuration file first."
        )
        return cls(
            f"Local variable '{locals_key}.{path}' is set on the {source} but declared by no configuration file.{hint}",
        )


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
        parts: The absolute path, one segment per key or index as the reference spells it,
            that reached nothing; empty for a miss no path names.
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
    def ambiguous_key(cls, path: str, text: str, other: object) -> MissingReferenceError:
        """Return an error for a segment spelling both the key *text* and the key *other*, equal to its integer."""
        return cls(f"Field '{path}' is ambiguous: '{text}' could be either the key {text!r} or the key {other!r}")

    @classmethod
    def uncalled(cls, path: str, kind: str, name: str, callee: str) -> MissingReferenceError:
        """Return an error for a missing field spelled like a whitelisted *kind* named without a call.

        *kind* is ``"function"`` or ``"method"``; *callee* is the text the call would put
        before ``(...)``.
        """
        return cls.field_not_found(path, f"'{name}' is a {kind} only when called, as in {callee}(...)")

    @classmethod
    def anchor_above_root(cls, path: str, depth: int, dots: int, scope: str = "document") -> MissingReferenceError:
        """Return an error for a relative reference that climbs past the root of its scope.

        *depth* is the number of segments in *path*, given apart because a key holding a dot
        makes the dotted *path* ambiguous to count.
        """
        where = _spelled_where(path)
        return cls(
            f"Relative reference '{'.' * dots}' at {where} climbs {dots} level(s) from a depth"
            f" of {depth}, above the {scope} root; use '::' for the configuration root",
        )

    @classmethod
    def unanchorable(cls, name: str) -> MissingReferenceError:
        """Return an error for a bare reference at the root of an appended document, which no dot run reaches.

        The document is the expression itself, so the reference would read inside its own value.
        """
        return cls(
            f"Reference '{name}' at the root of an appended document cannot be anchored to it:"
            f" the document is the value the expression computes, so '{name}' would be read inside"
            f" its own value; use '::{name}' for the configuration root",
        )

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

    @classmethod
    def failed(cls, expression: str, exc: Exception) -> ExpressionEvalError:
        """Return the runtime failure of *expression*, as written, with Python's own *exc* as the reason."""
        return cls(_in_expression(expression, _failure_text(exc)))


class ConfargWarning(UserWarning):
    """Emitted for non-fatal configuration issues.

    Currently raised when an environment variable matches the configured prefix
    but does not correspond to any known field on the target type, when dynamic
    CLI flag registration fails (the flags are skipped, not the parse), when a
    dumped value will not read back as its own variant, and when a number too large for
    a float reads as infinity (:class:`FloatOverflowWarning`). Convert to errors in your test-suite via::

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

    @classmethod
    def for_spelling(cls, text: str, infinity: float, spelling: str) -> FloatOverflowWarning:
        """Return the warning for *text*, a finite number the flag or variable *spelling* gives, read as *infinity*.

        A parser reads a token before the field's path is spelled, so the warning names
        what the user typed instead.
        """
        return cls(
            f"{_elided(text)} for {spelling} is too large for a float and reads as {infinity}."
            " Write inf to mean infinity.",
        )


def _elided(text: str) -> str:
    """Return *text*, cut after its first characters when an overflowing number is too long to show."""
    return text if len(text) <= _SHOWN_DIGITS else f"{text[:_SHOWN_DIGITS]}... ({len(text)} characters)"
