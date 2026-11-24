# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""What every adapter reads back of a registration: its options and its token counts (REF-114, BUG-332)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from confarg.cli._build import bound_counts, host_count
from confarg.cli._clicklike._options import bound_count as clicklike_bound_count
from confarg.cli._sources import Registration, host_binds, options_for, registration_inputs
from confarg.cli._spec import FlagSpec
from confarg.cli.argparse._register import bound_count

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
from confarg.exceptions import ConfargError


def test_options_for_an_unregistered_parse_reads_given_alone() -> None:
    """With no registration, the options are the ones given, resolved."""
    options = options_for(None, "merge_namespace", {"argv": ["--a", "1"], "env_prefix": "APP_"})
    assert options.argv == ["--a", "1"]
    assert options.env_prefix == "APP_"


def test_options_for_reuses_what_registration_read() -> None:
    """An option not given is the one registration read."""
    registration = Registration(_recorded(env_prefix="APP_"))
    assert options_for(registration, "merge_namespace", {"argv": []}).env_prefix == "APP_"


def test_options_for_refuses_a_recorded_option_that_differs() -> None:
    """An option given that registration read differently is refused, naming the caller."""
    registration = Registration(_recorded(env_prefix="APP_"))
    with pytest.raises(ConfargError, match=r"env_prefix mismatch.*merge_context\(\)"):
        options_for(registration, "merge_context", {"env_prefix": "OTHER_"})


def test_bound_counts_names_a_flag_as_the_loop_strips_it() -> None:
    """A count is keyed by the flag's path, the prefix off, and the bare prefix flag by ``""``."""
    specs = [FlagSpec(name="app"), FlagSpec(name="app.xs", nargs="*"), FlagSpec(name="app.pair", nargs=2)]
    assert bound_counts(specs, "app", bound_count) == {"": 1, "xs": None, "pair": 2}


def test_host_count_reads_registration_first() -> None:
    """A registered count wins over the type's shape; an unregistered flag is counted by its type's shape."""
    counts = {"x": None}
    assert host_count(counts, "x", int, bound_count) is None  # registered wider than typed
    assert host_count(counts, "y", int, bound_count) == 1
    assert host_count(counts, "z", list[int], bound_count) is None
    assert host_count(counts, "p", tuple[int, int], bound_count) is None  # argparse: greedy, for the whole value


@dataclass
class _TwoFiles:
    host: str = "x"
    port: int = 0


@pytest.mark.parametrize(
    ("count", "opens_b"),
    [
        pytest.param(clicklike_bound_count, False, id="click-one-path-per-occurrence"),
        pytest.param(bound_count, True, id="argparse-a-run"),
    ],
)
def test_registration_opens_only_the_config_paths_the_merge_mounts(
    tmp_path: Path,
    count: Callable[[FlagSpec], int | None],
    opens_b: bool,  # noqa: FBT001  # a parametrized expectation
) -> None:
    """Registration reads ``--config`` by what the host binds, as the merge does: a host's positional is never opened.

    Click binds one path to ``--config``, so the second token is the host's (BUG-332).
    """
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_text("host: from-a\n")
    b.write_text("port: 9\n")
    argv = ["--config", str(a), str(b)]
    _, below, _ = registration_inputs(_TwoFiles, "populate_command", {"argv": argv}, binds=host_binds({}, count))
    assert below["host"] == "from-a"
    assert ("port" in below) is opens_b


def _recorded(**overrides: object) -> dict[str, object]:
    """Return the recorded options of a registration made with the defaults, *overrides* beside them."""
    return {
        "files": (),
        "env": None,
        "env_prefix": None,
        "env_separator": "__",
        "env_config": None,
        "config_flag": "config",
    } | overrides
