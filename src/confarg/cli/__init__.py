# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Framework-agnostic CLI building blocks."""

from confarg.cli._build import build_dynamic_flags, build_static_flags
from confarg.cli._spec import FieldMeta, FlagSpec

__all__ = [
    "FieldMeta",
    "FlagSpec",
    "build_dynamic_flags",
    "build_static_flags",
]
