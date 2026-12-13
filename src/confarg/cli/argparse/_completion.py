# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""The line argcomplete completes, read as argcomplete reads it.

Dev Notes:
    docs-dev/architecture/cli-adapters/completion.md#completion
"""

from __future__ import annotations

import logging
import os

_log = logging.getLogger(__name__)


def completion_line(prefix_chars: str) -> list[str] | None:
    """Return the words before the cursor argcomplete parses, or ``None`` outside an argcomplete run.

    The shell runs the program with no argument while completing and hands the line over in
    ``COMP_LINE`` and ``COMP_POINT``. The words are argcomplete's own: split by its
    ``split_line``, the interpreter words ``_ARGCOMPLETE`` counts skipped (``python script.py``),
    the program name dropped, and the option of a ``--flag=PARTIAL`` word being completed kept,
    as argcomplete gives it to the parser. A line it cannot read is an empty one.

    Args:
        prefix_chars: The parser's option prefix characters, which tell an option being
            completed from a value.
    """
    if "_ARGCOMPLETE" not in os.environ:
        return None
    try:
        from argcomplete import split_line  # noqa: PLC0415  # an optional dependency, read while completing alone

        line, point = os.environ["COMP_LINE"], int(os.environ["COMP_POINT"])
        _, word, _, words, _ = split_line(line, point)
        words = words[int(os.environ["_ARGCOMPLETE"]) - 1 :]
    except Exception:  # noqa: BLE001  # completion degrades to the line's absence, never fails the shell
        _log.debug("reading the line being completed failed", exc_info=True)
        return []
    if word and word[0] in prefix_chars and "=" in word:
        words.append(word.split("=", 1)[0])
    return words[1:]
