# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Machinery shared by the click and typer adapters.

Typer vendors its own copy of click, so its command, context, option and choice classes are
unrelated to click's, though their APIs match. Everything that names none of those classes
lives here, and each adapter supplies the classes its framework spells differently. The
package imports neither click nor typer, so one adapter does not import the other's framework.

Dev Notes:
    docs-dev/architecture/cli-adapters/clicklike-seam.md#the-clicklike-seam
"""

from confarg.cli._clicklike._context import (
    command_prefix,
    construct_from_ctx,
    ctx_options,
    flat_from_ctx,
    merge_from_ctx,
    registered_prefix,
)
from confarg.cli._clicklike._options import (
    DottedNameMixin,
    StandsBareMixin,
    option_kwargs,
)
from confarg.cli._clicklike._register import load_flags_into_command, populate_command

__all__ = [
    "DottedNameMixin",
    "StandsBareMixin",
    "command_prefix",
    "construct_from_ctx",
    "ctx_options",
    "flat_from_ctx",
    "load_flags_into_command",
    "merge_from_ctx",
    "option_kwargs",
    "populate_command",
    "registered_prefix",
]
