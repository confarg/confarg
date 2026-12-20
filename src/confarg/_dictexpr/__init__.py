# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Expression interpolation engine for nested dicts.

Resolves ``${field.path}`` references and safe Python expressions embedded in
string values of a nested dict. The engine operates on plain dicts and has no
dependency on any config-source or dataclass logic.

Dev Notes:
    docs-dev/architecture/expressions/README.md
"""
