# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Measure the work a call does by the Python calls it makes, which a loaded machine or ``--cov`` does not change."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: Not ``COVERAGE_ID`` (1), which coverage takes when it runs on ``sys.monitoring``, nor the debugger's (0).
_TOOL = sys.monitoring.PROFILER_ID


def count_calls(fn: Callable[[], object]) -> tuple[int, BaseException | None]:
    """Return how many Python functions *fn* started, and the exception it raised, if any."""
    calls = 0

    def started(code: object, offset: int) -> None:
        nonlocal calls
        calls += 1

    monitoring = sys.monitoring
    monitoring.use_tool_id(_TOOL, "confarg-tests-work")
    try:
        monitoring.register_callback(_TOOL, monitoring.events.PY_START, started)
        monitoring.set_events(_TOOL, monitoring.events.PY_START)
        error = None
        try:
            fn()
        except Exception as exc:  # noqa: BLE001  # the caller asserts which one
            error = exc
    finally:
        monitoring.set_events(_TOOL, 0)
        monitoring.register_callback(_TOOL, monitoring.events.PY_START, None)
        monitoring.free_tool_id(_TOOL)
    return calls, error
