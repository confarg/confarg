# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for the machinery the click and typer adapters share.

Behavior that reaches a user through either adapter belongs in
``tests/cli/test_backend_contract.py``; this file covers only the shared helpers
that neither framework's public surface exposes.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from confarg.cli._clicklike import command_prefix, registered_prefix
from confarg.cli._prefix import PREFIX_ATTR
from confarg.cli._spec import FlagSpec


class TestCommandPrefix:
    """The prefix recorded on a command's options, which the merge reads (REF-50)."""

    def test_none_without_a_recorded_prefix(self) -> None:
        """A command none of whose options carries a prefix has none."""
        command = SimpleNamespace(params=[SimpleNamespace(), SimpleNamespace()])
        assert command_prefix(command) is None

    def test_first_recorded_prefix_wins(self) -> None:
        """The first option carrying a prefix gives it; a context reads its command's."""
        command = SimpleNamespace(params=[SimpleNamespace(), SimpleNamespace(**{PREFIX_ATTR: "app"})])
        assert command_prefix(command) == "app"
        assert registered_prefix(SimpleNamespace(command=command)) == "app"


class TestFlagShape:
    """The two shape classifications every adapter reads off a :class:`FlagSpec` (REF-50)."""

    @pytest.mark.parametrize(
        ("nargs", "value_less", "takes_a_run"),
        [(None, False, False), (0, True, False), ("*", False, True), (2, False, False)],
    )
    def test_classification(self, nargs: int | str | None, *, value_less: bool, takes_a_run: bool) -> None:
        """A spec is value-less at ``nargs == 0`` and takes a run at ``"*"``, and nothing else is either."""
        spec = FlagSpec(name="x", nargs=nargs)
        assert (spec.value_less, spec.takes_a_run) == (value_less, takes_a_run)
