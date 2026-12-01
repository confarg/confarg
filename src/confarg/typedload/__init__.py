# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Type-aware construction of Python dataclasses from raw dicts.

Builds typed instances from plain dicts, with union disambiguation (tag-based,
structural, or leaf-coercion), nested dataclass support, and collection handling.
Also exposes leaf-value coercion for scalar types.

Values are expected to carry their final type already, as they do when loaded from
YAML, TOML or JSON. Text is parsed into other types (``"8080"`` → ``8080``) only for
the string tokens produced from command-line arguments and environment variables;
a plain ``str`` given for an ``int`` field is a ``TypeCoercionError``.

Typical use::

    from dataclasses import dataclass
    from confarg.typedload import construct


    @dataclass
    class Server:
        host: str
        port: int


    srv = construct(Server, {"host": "localhost", "port": 8080})
    # srv == Server(host="localhost", port=8080)

Dev Notes:
    docs-dev/architecture/types/README.md
"""

from typing import Any

from confarg._types import _spell_type
from confarg.exceptions import (
    AmbiguousUnionError,
    FieldPath,
    MissingFieldError,
    TypeCoercionError,
)
from confarg.typedload._coerce import _coerce_leaf as coerce
from confarg.typedload._construct import construct as _construct
from confarg.typedload._phase import two_phase


def construct(tp: Any, data: Any, *, path: FieldPath = ()) -> Any:
    """Construct a typed value from raw data, as :func:`confarg.build` constructs one.

    In two passes: the first calls no constructor and finds every error, the second builds.

    Args:
        tp: The target type to construct.
        data: The raw data to construct from.
        path: Where *data* sits below the target, one segment per step, which error messages
            name; ``()`` is the target itself.

    Returns:
        The constructed value matching the target type.

    Raises:
        MissingFieldError: If a required dataclass field is missing.
        TypeCoercionError: If a value cannot be coerced to the target type, or a constructor
            refuses its arguments with a ``TypeError``.
        ConfargErrorGroup: Every error found, where there are several.
        Exception: What a constructor raised other than a ``TypeError``, a note naming where.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found
    """
    return two_phase(lambda: _construct(tp, data, path=path), _spell_type(tp))


__all__ = [
    "AmbiguousUnionError",
    "MissingFieldError",
    "TypeCoercionError",
    "coerce",
    "construct",
]
