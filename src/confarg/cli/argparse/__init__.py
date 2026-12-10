# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Argparse integration.

The framework-neutral half, :class:`~confarg.cli.FlagSpec`, :class:`~confarg.cli.FieldMeta`,
:func:`~confarg.cli.build_static_flags` and :func:`~confarg.cli.build_dynamic_flags`, lives in
:mod:`confarg.cli`; this package holds what speaks :mod:`argparse`:

- :func:`make_parser` builds a parser holding a target's flags;
- :func:`populate_parser` registers them on an existing parser;
- :func:`load_flags_into_parser` loads specs into a parser;
- :func:`merge_namespace` merges all sources into a raw dict, given the parsed Namespace;
- :func:`from_namespace` constructs the target from them.
"""

from confarg.cli.argparse._namespace import from_namespace, merge_namespace
from confarg.cli.argparse._register import load_flags_into_parser, make_parser, populate_parser

__all__ = [
    "from_namespace",
    "load_flags_into_parser",
    "make_parser",
    "merge_namespace",
    "populate_parser",
]
