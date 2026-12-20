# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Click adapter: populate commands from dataclass types and construct them back."""

try:
    import click as _click  # noqa: F401  # availability check; click is an optional dependency
except ImportError as exc:
    msg = "confarg.cli.click requires click: pip install click"
    raise ImportError(msg) from exc

from confarg.cli.click._context import from_context, merge_context
from confarg.cli.click._register import load_flags_into_command, populate_command

__all__ = [
    "from_context",
    "load_flags_into_command",
    "merge_context",
    "populate_command",
]
