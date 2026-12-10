# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Cyclopts adapter: populate an app from dataclass types and construct them back."""

try:
    import cyclopts as _cyclopts  # noqa: F401  # availability check; cyclopts is an optional dependency
except ImportError as exc:
    msg = "confarg.cli.cyclopts requires cyclopts: pip install cyclopts"
    raise ImportError(msg) from exc

from confarg.cli.cyclopts._context import from_app, merge_app
from confarg.cli.cyclopts._register import load_flags_into_app, populate_app

__all__ = [
    "from_app",
    "load_flags_into_app",
    "merge_app",
    "populate_app",
]
