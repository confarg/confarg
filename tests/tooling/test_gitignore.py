# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests that ``.gitignore`` hides no file the user documentation is built from."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# The Markdown the snippet hook and the console replay read.
DOCUMENTS = [REPO / "README.md", *sorted((REPO / "docs").rglob("*.md")), *sorted((REPO / "examples").rglob("*.md"))]

SNIPPET = re.compile(r"<!--\s*snippet:\s*([^\s#>]+)")
CWD = re.compile(r"<!--\s*pytest-markdown-console:[^>]*?\bcwd:([^\s>]+)")


def _referenced_paths() -> list[str]:
    """Every file a snippet quotes and every folder a console block runs in, relative to the repository.

    A snippet path with a leading ``/`` is read from the repository root, any other path from
    the document's own folder.
    """
    paths: set[str] = set()
    for document in DOCUMENTS:
        text = document.read_text(encoding="utf-8")
        for match in SNIPPET.finditer(text):
            target = match.group(1)
            path = REPO / target.lstrip("/") if target.startswith("/") else document.parent / target
            paths.add(path.resolve().relative_to(REPO).as_posix())
        for match in CWD.finditer(text):
            path = (document.parent / match.group(1)).resolve()
            # The trailing slash lets a folder-only pattern such as ``parts/`` match it.
            paths.add(path.relative_to(REPO).as_posix() + "/")
    return sorted(paths)


@pytest.mark.skipif(
    shutil.which("git") is None or not (REPO / ".git").exists(),
    reason="needs git and a Git working tree",
)
def test_no_documented_path_is_ignored() -> None:
    """A path the documentation quotes or runs in is not hidden by ``.gitignore``.

    Such a file exists on the tree it was written on and on no clean checkout, so every local
    run is green and CI's is not (BUG-348).
    """
    paths = _referenced_paths()
    assert paths, "no snippet or cwd directive found: the patterns no longer match the documents"
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--verbose", "--stdin"],
        # Bytes, so that Windows' text mode does not end each path with a carriage return.
        input="\n".join(paths).encode(),
        capture_output=True,
        cwd=REPO,
        check=False,
    )
    # check-ignore exits 1 when no path is ignored, 0 when some are, 128 on error.
    assert result.returncode in (0, 1), result.stderr.decode()
    assert result.stdout.decode() == ""
