# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Check that every name of confarg's code an architecture note spells in a code span exists.

A note names the function that makes a decision (``_merge._replace_base``), and a rename or a
deletion that forgets the note leaves it pointing at nothing: a reader searching for the name
finds no definition, and a contributor routing a decision through it writes a second one.

Run it after renaming or deleting a function::

    uv run python docs-dev/todo/names.py

It exits non-zero and lists every name that does not resolve. It writes nothing.

A span is checked when its first segment is a module of ``src/confarg`` (spelled whole, by its
trailing segments, or from ``confarg``) or one of its classes, or when it is a bare private name,
a bare constant or a bare call; any other span is skipped. A trailing call ``(...)`` is dropped::

    `cli._build._shaped`       the module cli._build, then a name it defines or imports
    `_build._shaped`           the same: a module may be spelled by its trailing segments
    `confarg.ListOp`           the package's root module, then a name it defines or imports
    `cli/_build._shaped`       the same as the first: a / separates segments as a . does
    `cli.shaped.limit`         cli imports shaped from cli._build: looked up there
    `MergeAt.key_identity`     the class MergeAt, then a member it, or a base of it, defines
    `_steal_rank`              a module-level or class-level name, a def, or a module's last segment
    `MAX_COPIED`, `load()`     the same, for a constant and a call that is no builtin's
    `_merge._decide.deeper`    reported: nothing below a function is looked into
    `__root__`, `Any`, `read_key`, `str.splitlines`, `_defaults.py`, `${a.b}`    skipped

A bare public name such as ``read_key`` is skipped, as a key or a parameter is spelled the same
way: qualify it with its module to have it checked. So is a span through a module spelled by a
public last segment that also names a module of the standard library or one ``src/confarg`` imports:
``argparse.ArgumentParser`` is skipped, ``cli.argparse.ArgumentParser`` checked.

The notes swept are ``NOTES``, under ``docs-dev/architecture/``; fenced blocks are not read.
"""

from __future__ import annotations

import ast
import builtins
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[2]
#: The notes whose names are checked, from ``docs-dev/architecture/``.
NOTES = ("invariants.md",)
PACKAGE = "confarg"
# `x` and ``a`b`` are each one span: the closing run of backticks is as long as the opening one.
_SPAN = re.compile(r"(`+)(.+?)\1")
# cli/_build.shaped, MergeAt.limit, load_known(); not ${a.b}, --x.y or items[0].
_PATH = re.compile(r"[A-Za-z_]\w*(?:[./][A-Za-z_]\w*)*")
_CALL = re.compile(r"\([^()]*\)$")
_CONSTANT = re.compile(r"[A-Z][A-Z_]*[A-Z]")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.With, ast.AsyncWith)


class _Code:
    """What ``src/confarg`` defines: its modules, each one's names, each class's members."""

    def __init__(self, package: Path) -> None:
        self.modules: dict[str, ast.Module] = {}
        self.packages: set[str] = set()
        for path in sorted(package.rglob("*.py")):
            parts = path.relative_to(package).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
                self.packages.add(".".join(parts))
            self.modules[".".join(parts)] = ast.parse(path.read_text(encoding="utf-8"))
        self.classes: dict[str, list[ast.ClassDef]] = {}
        self.defined: set[str] = set()
        for tree in self.modules.values():
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    self.classes.setdefault(node.name, []).append(node)
                    self.defined |= self._own_members(node)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.defined.add(node.name)
            for node in _statements(tree.body):
                self.defined |= _bound(node)
        # Every way of spelling a module from its trailing segments: cli._build is _build, cli._build
        # and confarg.cli._build.
        self.spellings: dict[tuple[str, ...], list[str]] = {}
        for name in self.modules:
            parts = (PACKAGE, *name.split(".")) if name else (PACKAGE,)
            for start in range(len(parts)):
                self.spellings.setdefault(parts[start:], []).append(name)
        # A public spelling another module also answers to (argparse spells cli.argparse and the
        # standard library's module) cannot be told apart from it, so it claims no span. A private
        # one (_json) is confarg's: no note names the interpreter's private modules.
        foreign = set(sys.stdlib_module_names).union(*map(_imported_tops, self.modules.values())) - {PACKAGE}
        self.firsts = {first for first, *_ in self.spellings if first.startswith("_") or first not in foreign}

    def is_ours(self, path: list[str], *, call: bool) -> bool:
        """Say whether a span spells a name of confarg's code, rather than Python's or a key."""
        first = path[0]
        if first.startswith("__") and first.endswith("__"):
            return False
        if first in self.firsts or first in self.classes:
            return True
        if len(path) > 1:
            return False
        return first.startswith("_") or bool(_CONSTANT.fullmatch(first)) or (call and not hasattr(builtins, first))

    def resolves(self, path: list[str]) -> bool:
        """Say whether a dotted path names something ``src/confarg`` defines."""
        if len(path) == 1 and (path[0] in self.defined or (path[0],) in self.spellings):
            return True
        for split in range(1, len(path) + 1):
            for module in self.spellings.get(tuple(path[:split]), []):
                if self._in_module(module, path[split:], set()):
                    return True
        return any(self._members_resolve(cls, path[1:], set()) for cls in self.classes.get(path[0], []))

    def _in_module(self, module: str, rest: list[str], seen: set[tuple[str, str]]) -> bool:
        """Say whether a chain of names below a module names what the module defines or imports.

        A name imported from ``confarg`` is looked up in the module it comes from; below a name
        imported from elsewhere, nothing is. Nothing below a function is looked into:
        ``_merge._decide.deeper`` does not resolve.
        """
        if not rest:
            return True
        if (module, rest[0]) in seen:
            return False
        seen.add((module, rest[0]))
        nodes = list(_statements(self.modules[module].body))
        for node in nodes:
            if isinstance(node, ast.ClassDef) and node.name == rest[0]:
                return self._members_resolve(node, rest[1:], set())
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if (alias.asname or alias.name).split(".")[0] == rest[0]:
                        return self._through_import(module, node, alias, rest, seen)
            elif rest[0] in _bound(node):
                return len(rest) == 1
        return False

    def _through_import(
        self,
        module: str,
        node: ast.Import | ast.ImportFrom,
        alias: ast.alias,
        rest: list[str],
        seen: set[tuple[str, str]],
    ) -> bool:
        """Follow the import binding ``rest[0]`` into the module of ``src/confarg`` it reads from."""
        if isinstance(node, ast.Import):
            target = alias.name if alias.asname else alias.name.split(".")[0]
            ours = self._ours(target)
            return len(rest) == 1 if ours is None else self._in_module(ours, rest[1:], seen)
        source = self._absolute(module, node)
        ours = None if source is None else self._ours(source)
        if ours is None:
            return len(rest) == 1
        submodule = f"{ours}.{alias.name}" if ours else alias.name
        if submodule in self.modules:
            return self._in_module(submodule, rest[1:], seen)
        return self._in_module(ours, [alias.name, *rest[1:]], seen)

    def _absolute(self, module: str, node: ast.ImportFrom) -> str | None:
        """Return the dotted module a ``from`` import reads from, a relative one made absolute."""
        if not node.level:
            return node.module
        package = [PACKAGE, *module.split(".")] if module else [PACKAGE]
        if module not in self.packages:
            package = package[:-1]
        if node.level > 1:
            package = package[: len(package) - node.level + 1]
        return ".".join([*package, node.module] if node.module else package)

    def _ours(self, dotted: str) -> str | None:
        """Return the key of the ``src/confarg`` module an import names, None for any other."""
        if dotted == PACKAGE:
            return ""
        prefix = f"{PACKAGE}."
        if dotted.startswith(prefix) and dotted[len(prefix) :] in self.modules:
            return dotted[len(prefix) :]
        return None

    def _members_resolve(self, cls: ast.ClassDef, rest: list[str], seen: set[int]) -> bool:
        """Say whether a chain of members below a class names what it, or a base of it, defines."""
        if not rest:
            return True
        if id(cls) in seen:
            return False
        seen.add(id(cls))
        for node in _statements(cls.body):
            if isinstance(node, ast.ClassDef) and node.name == rest[0]:
                return self._members_resolve(node, rest[1:], set())
        if rest[0] in self._own_members(cls):
            return len(rest) == 1
        return any(self._members_resolve(base, rest, seen) for base in self._bases(cls))

    def _bases(self, cls: ast.ClassDef) -> Iterator[ast.ClassDef]:
        """Yield the classes of ``src/confarg`` a class names as its bases, by their name."""
        for written in cls.bases:
            base = written.value if isinstance(written, ast.Subscript) else written
            name = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
            yield from self.classes.get(name or "", [])

    @staticmethod
    def _own_members(class_def: ast.ClassDef) -> set[str]:
        """Return the names a class body binds and the ``self.<name>`` its methods store.

        A method's local variable is no member.
        """
        members: set[str] = set()
        for node in _statements(class_def.body):
            members |= _bound(node)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                members |= {
                    store.attr
                    for store in ast.walk(node)
                    if isinstance(store, ast.Attribute)
                    and isinstance(store.ctx, ast.Store)
                    and isinstance(store.value, ast.Name)
                    and store.value.id == "self"
                }
        return members


def _statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Yield a block's statements, those of its compound statements included, not its defs'."""
    for node in body:
        yield node
        if isinstance(node, _BLOCKS):
            for block in ("body", "orelse", "finalbody"):
                yield from _statements(getattr(node, block, []))
            for handler in getattr(node, "handlers", []):
                yield from _statements(handler.body)
        if isinstance(node, ast.Match):
            for case in node.cases:
                yield from _statements(case.body)


def _imported_tops(tree: ast.Module) -> set[str]:
    """Return the top-level module of every absolute import in a module, a lazy one included."""
    tops: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            tops.add(node.module.split(".")[0])
    return tops


def _bound(node: ast.AST) -> set[str]:
    """Return the names one statement defines: ``a, b = ...`` defines both, ``a.b = ...`` none."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor)):
        targets = [node.target]
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        targets = [item.optional_vars for item in node.items if item.optional_vars is not None]
    elif isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
        targets = [node.name]
    return {name.id for target in targets for name in _target_names(target)}


def _target_names(target: ast.expr) -> Iterator[ast.Name]:
    """Yield the names an assignment target binds: not those inside a subscript or an attribute."""
    if isinstance(target, ast.Name):
        yield target
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _target_names(element)
    elif isinstance(target, ast.Starred):
        yield from _target_names(target.value)


def _prose(lines: list[str]) -> Iterator[tuple[int, str]]:
    """Yield each line outside a fenced block with its number, a fence closed as CommonMark closes it.

    A fence closes on a run of its own character at least as long as the opening run, with
    nothing after it.
    """
    opening = ""
    for number, line in enumerate(lines, start=1):
        fence = _FENCE.match(line)
        if not opening:
            if fence and not (fence.group(1)[0] == "`" and "`" in fence.group(2)):
                opening = fence.group(1)
            else:
                yield number, line
        elif (
            fence
            and fence.group(1)[0] == opening[0]
            and len(fence.group(1)) >= len(opening)
            and not fence.group(2).strip()
        ):
            opening = ""


def sweep(root: Path, notes: tuple[str, ...] = NOTES) -> list[str]:
    """Return every name the notes spell that ``root``'s ``src/confarg`` does not define."""
    code = _Code(root / "src" / PACKAGE)
    errors: list[str] = []
    for name in notes:
        note = root / "docs-dev" / "architecture" / name
        for number, line in _prose(note.read_text(encoding="utf-8").splitlines()):
            for span in _SPAN.finditer(line):
                text = span.group(2).strip()
                name_text = _CALL.sub("", text)
                if not _PATH.fullmatch(name_text) or name_text.endswith(".py"):
                    continue
                path = re.split(r"[./]", name_text)
                if code.is_ours(path, call=name_text != text) and not code.resolves(path):
                    errors.append(
                        f"docs-dev/architecture/{name}:{number}: names `{text}`, which src/confarg does not define",
                    )
    return errors


def main() -> int:
    """List every name the notes spell that the code does not define, and fail if there is one."""
    errors = sweep(ROOT)
    for error in errors:
        print(f"error: {error}")
    if not errors:
        print(f"{len(NOTES)} note(s) swept, every name of the code resolves")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
