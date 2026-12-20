# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Typer adapter: populate commands from dataclass types and construct them back."""

try:
    # typer is optional. The private names are imported here too, so a typer too old to type
    # its options through pydantic fails with this message, not an ImportError on a private
    # module (docs-dev/architecture/cli-adapters/clicklike-seam.md#the-clicklike-seam).
    import typer as _typer  # noqa: F401
    from typer._coercion import resolve_type_descriptor  # noqa: F401
    from typer.core import TyperOption  # noqa: F401
except ImportError as exc:
    msg = "confarg.cli.typer requires typer>=0.29: pip install 'typer>=0.29'"
    raise ImportError(msg) from exc

from confarg.cli.typer._context import from_context, merge_context
from confarg.cli.typer._register import load_flags_into_command, populate_command

__all__ = [
    "from_context",
    "load_flags_into_command",
    "merge_context",
    "populate_command",
]
