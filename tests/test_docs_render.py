# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Every page the documentation site builds renders its admonitions and content tabs."""

from __future__ import annotations

import pkgutil
import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import markdown
import pytest

REPO = Path(__file__).resolve().parents[1]

# Needs the zensical build context, and renders no block structure.
_BUILD_ONLY = {"zensical.extensions.preview"}

# Configuration values zensical resolves from a dotted name before handing them to the extension.
_DOTTED = {"emoji_generator", "emoji_index", "format"}

_MARKER = re.compile(r"^\s*(!!!|\?\?\?|===)", re.MULTILINE)
_EMPTY_ADMONITION = re.compile(r'<div class="admonition[^"]*">\s*<p class="admonition-title">[^<]*</p>\s*</div>')
_EMPTY_TAB = re.compile(r'<div class="tabbed-block">\s*</div>')


def _resolve(key: str, value: Any) -> Any:
    """Turn the dotted names zensical resolves into the objects they name."""
    if isinstance(value, dict):
        return {k: _resolve(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(key, v) for v in value]
    if key in _DOTTED and isinstance(value, str):
        return pkgutil.resolve_name(value)
    return value


def _extensions() -> dict[str, dict[str, Any]]:
    """Return the Markdown extensions ``zensical.toml`` configures, keyed by import name."""
    with (REPO / "zensical.toml").open("rb") as f:
        table = tomllib.load(f)["project"]["markdown_extensions"]
    found: dict[str, dict[str, Any]] = {}

    def walk(node: dict[str, Any], prefix: str) -> None:
        for key, value in node.items():
            name = f"{prefix}{key}"
            if key in {"pymdownx", "zensical", "extensions"}:
                walk(value, f"{name}.")
            elif name not in _BUILD_ONLY:
                found[name] = _resolve(key, value)

    walk(table, "")
    return found


class _VisibleText(HTMLParser):
    """Collect the text a browser shows: no comment, script or style."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._hidden += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def _pages() -> list[Path]:
    """Return every page the site publishes: ``docs/`` and the tutorials it copies from ``examples/``."""
    return sorted([*(REPO / "docs").rglob("*.md"), *(REPO / "examples").rglob("*.md")])


EXTENSIONS = _extensions()


@pytest.mark.parametrize("page", _pages(), ids=lambda p: p.relative_to(REPO).as_posix())
def test_block_syntax_renders(page: Path):
    """No admonition or tab marker is left as text, and none renders with an empty body (BUG-321)."""
    html = markdown.markdown(
        page.read_text(encoding="utf-8"),
        extensions=list(EXTENSIONS),
        extension_configs=EXTENSIONS,
    )
    parser = _VisibleText()
    parser.feed(html)
    assert _MARKER.findall("".join(parser.parts)) == []
    assert _EMPTY_ADMONITION.findall(html) == []
    assert _EMPTY_TAB.findall(html) == []
