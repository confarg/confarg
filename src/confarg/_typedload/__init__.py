# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Type-aware construction of Python values from raw data.

Values are expected to carry their final type already, as they do when loaded from
YAML, TOML or JSON. Text is parsed into other types (``"8080"`` → ``8080``) only for
the string tokens produced from command-line arguments and environment variables;
a plain ``str`` given for an ``int`` field is a ``TypeCoercionError``.

Dev Notes:
    docs-dev/architecture/types/README.md
"""
