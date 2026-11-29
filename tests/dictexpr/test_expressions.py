# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for field references and expressions (${...} syntax)."""

from __future__ import annotations

import ast
import errno
import math
import os
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from hypothesis import given
from hypothesis import strategies as st

import confarg
from confarg._merge import ListOp
from confarg._types import _StrToken
from confarg.dictexpr._expressions import (
    _ALLOWED_NODES,
    _AST_EVALUATORS,
    _BINOP_MAP,
    _CMPOP_MAP,
    _SAFE_FUNCTIONS,
    _UNARYOP_MAP,
    _anchor_markers,
    _anchor_prefix,
    _extract_references,
    _parse_expression,
    _Path,
    _prefix_content,
    _RefusedError,
    _scan_expressions,
    _topological_sort,
    _unparse,
    _validate_ast,
    canonicalize_references,
    contains_expression,
    escape_data,
    escape_expressions,
    prefix_references,
    resolve_expressions,
    unescape_data,
)
from confarg.exceptions import (
    CircularReferenceError,
    ConfargError,
    ExpressionEvalError,
    MissingReferenceError,
    UnsafeExpressionError,
)
from tests._work import count_calls
from tests.conftest import (
    WithDefaults,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from confarg._merge import MergeDict

# ---------------------------------------------------------------------------
# contains_expression: the canonical "would resolution rewrite this?" predicate
# ---------------------------------------------------------------------------


class TestContainsExpression:
    """The single predicate every pre-resolution value gate must consult.

    Eager leaf coercion and the three CLI adapters' parse-time domain checks all
    defer on it, so it must agree exactly with what ``resolve_expressions``
    rewrites — no narrower (a gate would eat an expression) and no wider (a gate
    would wave through a value it could have rejected).
    """

    @pytest.mark.parametrize(
        "value",
        [
            "${a}",
            "${a.b.c}",
            "${a * 1.5}",
            "pre-${a}-post",
            "${a}:${b}",
            "$${a}",
            _StrToken("${a}"),
        ],
    )
    def test_true_for_rewritten_values(self, value: object) -> None:
        """Real and escaped expressions, bare or embedded, are all deferred."""
        assert contains_expression(value) is True

    @pytest.mark.parametrize(
        "value",
        ["", "plain", "$a", "${", "}", "${}", "$", "100%", 42, 4.5, None, True, ["${a}"], {"k": "${a}"}],
    )
    def test_false_for_untouched_values(self, value: object) -> None:
        """Non-strings and strings resolution leaves alone are not deferred."""
        assert contains_expression(value) is False

    def test_agrees_with_the_resolver_scan(self) -> None:
        """Every leaf the predicate accepts is a leaf ``_scan_expressions`` collects."""
        data: MergeDict = {"real": "${a}", "escaped": "$${a}", "embedded": "x${a}y", "plain": "a", "open": "${"}
        scanned = set(_scan_expressions(data))
        predicted = {(k,) for k, v in data.items() if contains_expression(v)}
        assert scanned == predicted == {("real",), ("escaped",), ("embedded",)}


# ---------------------------------------------------------------------------
# Scan expressions
# ---------------------------------------------------------------------------


class TestScanExpressions:
    """Detection of ${...} in merged dicts."""

    def test_simple_reference(self) -> None:
        """A simple ${b} reference is detected."""
        data: MergeDict = {"a": "${b}", "b": "hello"}
        result = _scan_expressions(data)
        assert result == {("a",): "${b}"}

    def test_nested_dict(self) -> None:
        """Expressions in nested dicts are detected with their path, one segment per key."""
        data: MergeDict = {"db": {"url": "jdbc://${db.host}:${db.port}/mydb", "host": "localhost", "port": 5432}}
        result = _scan_expressions(data)
        assert result == {("db", "url"): "jdbc://${db.host}:${db.port}/mydb"}

    def test_non_string_ignored(self) -> None:
        """Non-string values are ignored in expression scanning."""
        data: MergeDict = {"count": 42, "rate": math.pi, "flag": True, "nothing": None}
        result = _scan_expressions(data)
        assert result == {}

    def test_no_expressions(self) -> None:
        """A dict with no expressions returns an empty scan result."""
        data: MergeDict = {"name": "hello", "nested": {"value": "world"}}
        result = _scan_expressions(data)
        assert result == {}

    def test_escaped_not_detected(self) -> None:
        """Escaped $${...} is detected for processing (to unescape) but not as a real reference."""
        data: MergeDict = {"a": "$${not_a_ref}"}
        result = _scan_expressions(data)
        # Escaped expressions ARE detected for processing (to unescape them)
        assert result == {("a",): "$${not_a_ref}"}

    def test_list_values_scanned(self) -> None:
        """Expressions inside list elements are detected with their index as a segment."""
        data: MergeDict = {"items": ["${a}", "plain"]}
        result = _scan_expressions(data)
        assert result == {("items", "0"): "${a}"}

    def test_deeply_nested(self) -> None:
        """Deeply nested expressions are detected with their full path."""
        data: MergeDict = {"a": {"b": {"c": {"d": "${x}"}}}}
        result = _scan_expressions(data)
        assert result == {("a", "b", "c", "d"): "${x}"}

    def test_multiple_expressions(self) -> None:
        """Multiple expression fields are all detected."""
        data: MergeDict = {"a": "${x}", "b": "${y}", "c": "plain"}
        result = _scan_expressions(data)
        assert result == {("a",): "${x}", ("b",): "${y}"}


# ---------------------------------------------------------------------------
# Extract references
# ---------------------------------------------------------------------------


class TestExtractReferences:
    """Extracting field paths, segment by segment, from expression strings."""

    def test_simple_name(self) -> None:
        """A simple field name reference is extracted correctly."""
        refs = _extract_references("${name}")
        assert refs == {("name",)}

    def test_dotted_path(self) -> None:
        """A dotted-path reference is extracted correctly."""
        refs = _extract_references("${db.host}")
        assert refs == {("db", "host")}

    def test_multiple_refs(self) -> None:
        """Multiple references in one string are all extracted."""
        refs = _extract_references("jdbc://${db.host}:${db.port}/mydb")
        assert refs == {("db", "host"), ("db", "port")}

    def test_arithmetic_expr(self) -> None:
        """An arithmetic expression yields the variable references."""
        refs = _extract_references("${db.port + 1000}")
        assert refs == {("db", "port")}

    def test_function_call(self) -> None:
        """Function call arguments are extracted as references."""
        refs = _extract_references("${max(a, b)}")
        assert refs == {("a",), ("b",)}

    def test_no_refs_in_escaped(self) -> None:
        """An escaped expression yields no references."""
        refs = _extract_references("$${not_a_ref}")
        assert refs == set()

    def test_mixed_escaped_and_real(self) -> None:
        """Only the real reference is extracted when mixed with an escaped one."""
        refs = _extract_references("$${escape}${real}")
        assert refs == {("real",)}

    def test_string_literal_not_a_ref(self) -> None:
        """A string literal inside an expression is not extracted as a reference."""
        refs = _extract_references('${db.host + ":"}')
        assert refs == {("db", "host")}

    def test_list_index_ref(self) -> None:
        """A list index is one segment of the path."""
        refs = _extract_references("${servers[0].host}")
        assert refs == {("servers", "0", "host")}


# ---------------------------------------------------------------------------
# Topological sort
# ---------------------------------------------------------------------------


class TestTopologicalSort:
    """Dependency ordering and circular detection, over positions held as segment tuples."""

    def test_simple_chain(self) -> None:
        """A simple dependency chain is sorted topologically."""
        deps: dict[_Path, set[_Path]] = {("c",): {("b",)}, ("b",): {("a",)}, ("a",): set()}
        order = _topological_sort(deps)
        assert order.index(("a",)) < order.index(("b",))
        assert order.index(("b",)) < order.index(("c",))

    def test_independent(self) -> None:
        """Independent nodes all appear in the sorted result."""
        deps: dict[_Path, set[_Path]] = {("a",): set(), ("b",): set()}
        order = _topological_sort(deps)
        assert set(order) == {("a",), ("b",)}

    def test_diamond(self) -> None:
        """A diamond dependency graph is sorted correctly."""
        deps: dict[_Path, set[_Path]] = {
            ("d",): {("b",), ("c",)},
            ("b",): {("a",)},
            ("c",): {("a",)},
            ("a",): set(),
        }
        order = _topological_sort(deps)
        assert order.index(("a",)) < order.index(("b",))
        assert order.index(("a",)) < order.index(("c",))
        assert order.index(("b",)) < order.index(("d",))
        assert order.index(("c",)) < order.index(("d",))

    def test_circular_raises(self) -> None:
        """A two-node cycle raises CircularReferenceError."""
        deps: dict[_Path, set[_Path]] = {("a",): {("b",)}, ("b",): {("a",)}}
        with pytest.raises(CircularReferenceError):
            _topological_sort(deps)

    def test_self_reference_raises(self) -> None:
        """A self-referencing node raises CircularReferenceError."""
        deps: dict[_Path, set[_Path]] = {("a",): {("a",)}}
        with pytest.raises(CircularReferenceError):
            _topological_sort(deps)

    def test_circular_three(self) -> None:
        """A three-node cycle raises CircularReferenceError."""
        deps: dict[_Path, set[_Path]] = {("a",): {("c",)}, ("b",): {("a",)}, ("c",): {("b",)}}
        with pytest.raises(CircularReferenceError):
            _topological_sort(deps)

    def test_circular_message_names_the_unresolved_nodes(self) -> None:
        """The message names every node the cycle leaves unresolved, and no other."""
        deps: dict[_Path, set[_Path]] = {
            ("a",): {("b",)},
            ("b",): {("a",)},
            ("c",): set(),
            ("d",): {("a",)},
        }
        with pytest.raises(CircularReferenceError, match=r"^Circular reference detected among: a, b, d$"):
            _topological_sort(deps)

    def test_circular_message_spells_a_pending_list_op_as_a_file_writes_it(self) -> None:
        """An item appended to the list it reads is a cycle whose position names the op ``__append__``."""
        data: MergeDict = {"names": {ListOp.APPEND: ["${names}"]}}
        with pytest.raises(CircularReferenceError, match=r"^Circular reference detected among: names\.__append__\.0$"):
            resolve_expressions(data)

    def test_empty(self) -> None:
        """An empty dependency dict returns an empty list."""
        assert _topological_sort({}) == []


# ---------------------------------------------------------------------------
# AST validation
# ---------------------------------------------------------------------------


class TestAstValidation:
    """Safety: allowed ops pass, disallowed constructs rejected."""

    def test_simple_name(self) -> None:
        """A simple variable name passes AST validation."""
        _validate_ast("x")

    def test_dotted_name(self) -> None:
        """A dotted attribute name passes AST validation."""
        _validate_ast("x.y")

    def test_arithmetic(self) -> None:
        """Arithmetic expressions pass AST validation."""
        _validate_ast("x + 1")
        _validate_ast("x * 2 - 3")
        _validate_ast("x / y")
        _validate_ast("x // y")
        _validate_ast("x % y")
        _validate_ast("x ** 2")

    def test_comparison(self) -> None:
        """Comparison expressions pass AST validation."""
        _validate_ast("x > 0")
        _validate_ast("x == y")

    def test_boolean(self) -> None:
        """Boolean expressions pass AST validation."""
        _validate_ast("x and y")
        _validate_ast("not x")

    def test_ternary(self) -> None:
        """Ternary expressions pass AST validation."""
        _validate_ast("x if x > 0 else y")

    def test_function_call(self) -> None:
        """Allowed function calls pass AST validation."""
        _validate_ast("max(x, y)")
        _validate_ast("abs(x)")
        _validate_ast("len(name)")

    def test_string_method(self) -> None:
        """String method calls pass AST validation."""
        _validate_ast("name.upper()")
        _validate_ast("name.replace('a', 'b')")

    def test_subscript(self) -> None:
        """Subscript expressions pass AST validation."""
        _validate_ast("x[0]")

    def test_constant(self) -> None:
        """Constant expressions pass AST validation."""
        _validate_ast("42")
        _validate_ast('"hello"')

    @pytest.mark.parametrize(
        "expr",
        [
            "import os",
            "__import__('os')",
            "lambda: 1",
            "[x for x in y]",
            "eval('1')",
            "exec('1')",
            "compile('1', '', 'eval')",
            "x.__class__",
            "x.__dict__",
            "x.__module__",
        ],
        ids=[
            "import",
            "__import__",
            "lambda",
            "comprehension",
            "eval",
            "exec",
            "compile",
            "__class__",
            "__dict__",
            "__module__",
        ],
    )
    def test_unsafe_rejected(self, expr: str) -> None:
        """Unsafe expression constructs are refused, for resolution to quote the expression around."""
        with pytest.raises(_RefusedError):
            _validate_ast(expr)

    @pytest.mark.parametrize("expr", ["a @ b", "~a", "a is b", "a in b"], ids=["matmul", "invert", "is", "in"])
    def test_operator_without_an_evaluator_rejected(self, expr: str) -> None:
        """An operator the evaluator has no entry for is refused before evaluation."""
        with pytest.raises(_RefusedError, match="Disallowed construct"):
            _validate_ast(expr)

    def test_every_allowed_node_has_an_evaluator(self) -> None:
        """What validation accepts, evaluation can evaluate: the evaluators raise on no other node."""
        operator_bases = (ast.operator, ast.unaryop, ast.cmpop, ast.boolop)
        operators = {node for node in _ALLOWED_NODES if issubclass(node, operator_bases)}
        evaluated = _ALLOWED_NODES - operators - {ast.Load}
        assert evaluated <= set(_AST_EVALUATORS)
        assert operators <= {*_BINOP_MAP, *_UNARYOP_MAP, *_CMPOP_MAP, ast.And, ast.Or}


# ---------------------------------------------------------------------------
# Evaluate expressions
# ---------------------------------------------------------------------------


class TestEvaluateExpressions:
    """All operators, math functions, string methods, type conversions, runtime errors."""

    @pytest.mark.parametrize(
        ("expr", "ctx", "expected"),
        [
            # reference
            ("${b}", {"b": "hello"}, "hello"),
            # arithmetic
            ("${b + 1}", {"b": 10}, 11),
            ("${b - 3}", {"b": 10}, 7),
            ("${b * 3}", {"b": 10}, 30),
            ("${b / 4}", {"b": 10}, 2.5),
            ("${b // 3}", {"b": 10}, 3),
            ("${b % 3}", {"b": 10}, 1),
            ("${b ** 2}", {"b": 5}, 25),
            # unary
            ("${-b}", {"b": 5}, -5),
            ("${+b}", {"b": 5}, 5),
            # comparison
            ("${b > 5}", {"b": 10}, True),
            # boolean
            ("${b and c}", {"b": True, "c": False}, False),
            ("${b or c}", {"b": False, "c": True}, True),
            # ternary
            ("${b if b > 0 else c}", {"b": 5, "c": 10}, 5),
            ("${b if b > 0 else c}", {"b": -1, "c": 10}, 10),
            # built-in functions
            ("${abs(b)}", {"b": -5}, 5),
            ("${min(b, c)}", {"b": 3, "c": 7}, 3),
            ("${max(b, c)}", {"b": 3, "c": 7}, 7),
            ("${round(b, 2)}", {"b": math.pi}, round(math.pi, 2)),
            ("${ceil(b)}", {"b": 3.2}, 4),
            ("${floor(b)}", {"b": 3.8}, 3),
            ("${str(b)}", {"b": 42}, "42"),
            ("${int(b)}", {"b": "42"}, 42),
            ("${float(b)}", {"b": "3.14"}, pytest.approx(3.14)),
            ("${bool(b)}", {"b": 0}, False),
            ("${len(b)}", {"b": "hello"}, 5),
            # string methods
            ("${b.upper()}", {"b": "hello"}, "HELLO"),
            ("${b.lower()}", {"b": "HELLO"}, "hello"),
            ("${b.strip()}", {"b": "  hello  "}, "hello"),
            ("${b.replace('world', 'there')}", {"b": "hello world"}, "hello there"),
            ("${b.startswith('he')}", {"b": "hello"}, True),
            ("${b.endswith('lo')}", {"b": "hello"}, True),
            ("${b.split(',')}", {"b": "a,b,c"}, ["a", "b", "c"]),
            ("${','.join(b.split(' '))}", {"b": "a b c"}, "a,b,c"),
        ],
        ids=[
            "ref",
            "add",
            "sub",
            "mul",
            "div",
            "floordiv",
            "mod",
            "pow",
            "neg",
            "pos",
            "gt",
            "and",
            "or",
            "ternary-true",
            "ternary-false",
            "abs",
            "min",
            "max",
            "round",
            "ceil",
            "floor",
            "str",
            "int",
            "float",
            "bool",
            "len",
            "upper",
            "lower",
            "strip",
            "replace",
            "startswith",
            "endswith",
            "split",
            "join",
        ],
    )
    def test_expression_eval(self, expr: str, ctx: dict, expected) -> None:
        """Expressions evaluate to their expected values."""
        data = {"a": expr, **ctx}
        resolved = resolve_expressions(data)
        assert resolved["a"] == expected

    def test_division_by_zero(self) -> None:
        """Division by zero raises ExpressionEvalError."""
        data = {"a": "${b / 0}", "b": 10}
        with pytest.raises(ExpressionEvalError, match="division"):
            resolve_expressions(data)


# ---------------------------------------------------------------------------
# Resolve expressions (full resolution on raw dicts)
# ---------------------------------------------------------------------------


class TestResolveExpressions:
    """Full resolution: field refs, interpolation, chaining, and escaping."""

    def test_field_ref_typed(self) -> None:
        """Pure ${expr} retains native type."""
        data = {"a": "${b}", "b": 42}
        resolved = resolve_expressions(data)
        assert resolved["a"] == 42
        assert isinstance(resolved["a"], int)

    def test_interpolation_string(self) -> None:
        """Interpolation result is always string."""
        data = {"url": "jdbc://${host}:${port}/db", "host": "localhost", "port": 5432}
        resolved = resolve_expressions(data)
        assert resolved["url"] == "jdbc://localhost:5432/db"
        assert isinstance(resolved["url"], str)

    def test_chaining(self) -> None:
        """Expressions can reference other expressions."""
        data = {"a": "${b}", "b": "${c}", "c": 42}
        resolved = resolve_expressions(data)
        assert resolved["a"] == 42
        assert resolved["b"] == 42

    def test_whole_dict_node_reference(self) -> None:
        """A reference may denote a whole subtree, not just a leaf."""
        data = {
            "db": {"host": "localhost", "port": 5432},
            "replica": "${db}",
        }
        resolved = resolve_expressions(data)
        assert resolved["replica"] == {"host": "localhost", "port": 5432}

    def test_whole_list_node_reference(self) -> None:
        """A reference to a list node substitutes the whole list."""
        data = {"primary": ["a", "b"], "backup": "${primary}"}
        resolved = resolve_expressions(data)
        assert resolved["backup"] == ["a", "b"]

    def test_node_reference_aliases_the_source_node(self) -> None:
        """The substituted node is the live sub-dict, not a copy.

        Documented as a limitation: a caller that mutates a resolved dict in
        place reaches every path that referenced the mutated node.  Pinned so
        the aliasing cannot change silently.
        """
        data = {
            "db": {"host": "localhost", "port": 5432},
            "replica": "${db}",
        }
        resolved = resolve_expressions(data)
        assert resolved["replica"] is resolved["db"]

    def test_escape(self) -> None:
        """$${...} produces literal ${...}."""
        data = {"a": "$${not_a_ref}"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "${not_a_ref}"

    def test_nested_dict_refs(self) -> None:
        """An expression can reference nested dict fields."""
        data = {
            "db": {"host": "localhost", "port": 5432},
            "url": "jdbc://${db.host}:${db.port}/mydb",
        }
        resolved = resolve_expressions(data)
        assert resolved["url"] == "jdbc://localhost:5432/mydb"

    def test_cross_nested_ref(self) -> None:
        """An expression inside a nested dict can reference sibling fields."""
        data = {
            "db": {"host": "localhost", "port": 5432, "url": "jdbc://${db.host}:${db.port}/mydb"},
        }
        resolved = resolve_expressions(data)
        assert resolved["db"]["url"] == "jdbc://localhost:5432/mydb"

    def test_non_expression_strings_unchanged(self) -> None:
        """Plain strings without expressions are left unchanged."""
        data = {"a": "hello", "b": "world"}
        resolved = resolve_expressions(data)
        assert resolved == {"a": "hello", "b": "world"}

    def test_mixed_expressions_and_plain(self) -> None:
        """A mix of expression and plain fields resolves correctly."""
        data = {"a": "${b}", "b": 42, "c": "plain"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == 42
        assert resolved["c"] == "plain"

    def test_list_index_reference(self) -> None:
        """A list index reference resolves correctly."""
        data = {
            "servers": [{"host": "s1"}, {"host": "s2"}],
            "primary": "${servers[0].host}",
        }
        resolved = resolve_expressions(data)
        assert resolved["primary"] == "s1"

    def test_negative_list_index_reference(self) -> None:
        """A negative list index reference resolves correctly."""
        data = {
            "servers": [{"host": "s1"}, {"host": "s2"}],
            "last": "${servers[-1].host}",
        }
        resolved = resolve_expressions(data)
        assert resolved["last"] == "s2"

    def test_deeply_nested_path(self) -> None:
        """A deeply nested path reference resolves correctly."""
        data = {
            "a": {"b": {"c": {"d": 42}}},
            "result": "${a.b.c.d}",
        }
        resolved = resolve_expressions(data)
        assert resolved["result"] == 42


# ---------------------------------------------------------------------------
# Load with expressions (end-to-end)
# ---------------------------------------------------------------------------


@dataclass
class ExprDb:
    """Database config with an expression-based URL field."""

    host: str
    port: int
    url: str = ""


@dataclass
class ExprAppConfig:
    """Application config wrapping an ExprDb for expression tests."""

    db: ExprDb
    debug: bool = False


class TestLoadWithExpressions:
    """End-to-end via load() from TOML, YAML, env, CLI."""

    def test_toml_expression(self, tmp_toml) -> None:
        """Test that ${...} expressions in a TOML file are resolved end-to-end."""
        path = tmp_toml("""\
            [db]
            host = "localhost"
            port = 5432
            url = "jdbc://${db.host}:${db.port}/mydb"
        """)
        result = confarg.load(ExprAppConfig, argv=[], env={}, files=[path])
        assert result.db.url == "jdbc://localhost:5432/mydb"

    def test_yaml_expression(self, tmp_yaml) -> None:
        """Test that ${...} expressions in a YAML file are resolved end-to-end."""
        path = tmp_yaml("""\
            db:
              host: localhost
              port: 5432
              url: "jdbc://${db.host}:${db.port}/mydb"
        """)
        result = confarg.load(ExprAppConfig, argv=[], env={}, files=[path])
        assert result.db.url == "jdbc://localhost:5432/mydb"

    def test_env_expression(self) -> None:
        """Env var value with expression referencing another env-provided field."""

        @dataclass
        class Cfg:
            greeting: str = ""
            name: str = ""

        result = confarg.load(
            Cfg,
            argv=[],
            env={"MYAPP_GREETING": "hello", "MYAPP_NAME": "${greeting}"},
            env_prefix="MYAPP_",
        )
        assert result.name == "hello"

    def test_cli_expression(self) -> None:
        """CLI arg value with expression referencing another CLI-provided field."""

        @dataclass
        class Cfg:
            greeting: str = ""
            name: str = ""

        result = confarg.load(
            Cfg,
            argv=["--name", "${greeting}", "--greeting", "hello"],
            env={},
        )
        assert result.name == "hello"

    def test_cross_source_toml_cli(self, tmp_toml) -> None:
        """CLI value referenced by TOML expression."""
        path = tmp_toml("""\
            [db]
            host = "localhost"
            port = 5432
            url = "jdbc://${db.host}:${db.port}/mydb"
        """)
        # Override host via CLI
        result = confarg.load(
            ExprAppConfig,
            argv=["--db.host", "prod-server"],
            env={},
            files=[path],
        )
        # CLI has higher priority, so db.host = "prod-server"
        # Expression references db.host which is now "prod-server"
        assert result.db.url == "jdbc://prod-server:5432/mydb"

    def test_merge_output_preserves_raw_expressions(self, tmp_toml) -> None:
        """Merge() preserves raw ${...} expressions without evaluating them."""
        path = tmp_toml("""\
            [db]
            host = "localhost"
            port = 5432
            url = "${db.host}"
        """)
        raw = confarg.merge(ExprAppConfig, argv=[], env={}, files=[path])
        assert raw["db"]["url"] == "${db.host}"

    def test_pure_expression_retains_type(self, tmp_toml) -> None:
        """A pure ${expr} preserving int type through load."""

        @dataclass
        class Cfg:
            a: int
            b: int = 0

        path = tmp_toml("""\
            a = 42
            b = "${a}"
        """)
        result = confarg.load(Cfg, argv=[], env={}, files=[path])
        assert result.b == 42
        assert isinstance(result.b, int)


# ---------------------------------------------------------------------------
# Cross-source interpolation
# ---------------------------------------------------------------------------


@dataclass
class CrossCfg:
    """Configuration for cross-source interpolation tests."""

    host: str = "localhost"
    port: int = 5432
    url: str = ""


class TestCrossSourceInterpolation:
    """${...} expressions in one source can reference values from a higher-priority source."""

    # --- right config → left config ---

    def test_right_config_value_interpolated_in_left_config(self, tmp_toml) -> None:
        """Expression in left file resolves a value defined only in right file."""
        left = tmp_toml('url = "jdbc://${host}"\n', "left.toml")
        right = tmp_toml('host = "prod"\nport = 5432\n', "right.toml")
        result = confarg.load(CrossCfg, argv=[], env={}, files=[left, right])
        assert result.url == "jdbc://prod"

    def test_right_config_overrides_then_referenced(self, tmp_toml) -> None:
        """Expression uses the right-config value when both files define the field."""
        left = tmp_toml('host = "dev"\nurl = "jdbc://${host}"\nport = 5432\n', "left.toml")
        right = tmp_toml('host = "prod"\n', "right.toml")
        result = confarg.load(CrossCfg, argv=[], env={}, files=[left, right])
        assert result.url == "jdbc://prod"  # right file's host wins

    # --- env var → config ---

    def test_env_value_interpolated_in_config(self, tmp_toml) -> None:
        """Config expression resolves a value supplied by an env var."""
        path = tmp_toml('url = "jdbc://${host}"\nport = 5432\n')
        result = confarg.load(CrossCfg, argv=[], env={"MYAPP_HOST": "env-host"}, env_prefix="MYAPP_", files=[path])
        assert result.url == "jdbc://env-host"

    def test_env_overrides_config_value_used_in_expression(self, tmp_toml) -> None:
        """Env var overrides a config-file value; expression uses the env var version."""
        path = tmp_toml('host = "file-host"\nurl = "jdbc://${host}"\nport = 5432\n')
        result = confarg.load(CrossCfg, argv=[], env={"MYAPP_HOST": "env-host"}, env_prefix="MYAPP_", files=[path])
        assert result.url == "jdbc://env-host"

    # --- CLI → config ---

    def test_cli_value_interpolated_in_config(self, tmp_toml) -> None:
        """Config expression resolves a value supplied via CLI."""
        path = tmp_toml('url = "jdbc://${host}"\nport = 5432\n')
        result = confarg.load(CrossCfg, argv=["--host", "cli-host"], env={}, files=[path])
        assert result.url == "jdbc://cli-host"

    def test_cli_overrides_config_value_used_in_expression(self, tmp_toml) -> None:
        """CLI overrides a config-file value; expression uses the CLI version."""
        path = tmp_toml('host = "file-host"\nurl = "jdbc://${host}"\nport = 5432\n')
        result = confarg.load(CrossCfg, argv=["--host", "cli-host"], env={}, files=[path])
        assert result.url == "jdbc://cli-host"

    # --- CLI → env var ---

    def test_cli_value_interpolated_in_env_expression(self) -> None:
        """Env var containing an expression resolves a value supplied via CLI."""
        result = confarg.load(
            CrossCfg,
            argv=["--host", "cli-host"],
            env={"MYAPP_URL": "jdbc://${host}", "MYAPP_PORT": "5432"},
            env_prefix="MYAPP_",
        )
        assert result.url == "jdbc://cli-host"

    # --- multi-source: CLI + env + config all contribute to one expression ---

    def test_expression_spans_three_sources(self, tmp_toml) -> None:
        """A config expression references values from env and CLI simultaneously."""
        path = tmp_toml('url = "jdbc://${host}:${port}/db"\n')
        result = confarg.load(
            CrossCfg,
            argv=["--host", "cli-host"],
            env={"MYAPP_PORT": "9999"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.url == "jdbc://cli-host:9999/db"


# ---------------------------------------------------------------------------
# Dump with expressions
# ---------------------------------------------------------------------------


class TestDump:
    """dump() always outputs resolved values."""

    def test_dump_resolved_values(self, tmp_toml) -> None:
        """Dump() outputs the resolved value, not the raw expression string."""
        path = tmp_toml("""\
            [db]
            host = "localhost"
            port = 5432
            url = "jdbc://${db.host}:${db.port}/mydb"
        """)
        result = confarg.load(ExprAppConfig, argv=[], env={}, files=[path])
        dumped = confarg.dump(result)
        assert dumped["db"]["url"] == "jdbc://localhost:5432/mydb"

    def test_dump_no_expressions_unchanged(self) -> None:
        """Dump() leaves values without expressions unchanged."""
        obj = WithDefaults(name="alice", count=1, rate=2.0, verbose=True)
        dumped = confarg.dump(obj)
        assert dumped == {"name": "alice", "count": 1, "rate": 2.0, "verbose": True}

    def test_dump_file_toml_resolved(self, tmp_toml, tmp_path) -> None:
        """Dump_file() writes resolved values without ${...} expressions."""
        path = tmp_toml("""\
            [db]
            host = "localhost"
            port = 5432
            url = "jdbc://${db.host}:${db.port}/mydb"
        """)
        result = confarg.load(ExprAppConfig, argv=[], env={}, files=[path])
        out_path = tmp_path / "out.toml"
        confarg.dump_file(result, out_path)
        content = out_path.read_text()
        assert "${db.host}" not in content
        assert "localhost" in content


# ---------------------------------------------------------------------------
# Expression errors
# ---------------------------------------------------------------------------


class TestExpressionErrors:
    """Circular, missing, unsafe, eval errors."""

    def test_circular_reference(self) -> None:
        """A two-field circular reference raises CircularReferenceError."""
        data = {"a": "${b}", "b": "${a}"}
        with pytest.raises(CircularReferenceError):
            resolve_expressions(data)

    def test_circular_three_way(self) -> None:
        """A three-field circular reference raises CircularReferenceError."""
        data = {"a": "${b}", "b": "${c}", "c": "${a}"}
        with pytest.raises(CircularReferenceError):
            resolve_expressions(data)

    def test_self_reference(self) -> None:
        """A self-referencing field raises CircularReferenceError."""
        data = {"a": "${a}"}
        with pytest.raises(CircularReferenceError):
            resolve_expressions(data)

    def test_missing_reference(self) -> None:
        """A reference to an undefined field raises MissingReferenceError."""
        data = {"a": "${nonexistent}"}
        with pytest.raises(MissingReferenceError):
            resolve_expressions(data)

    def test_missing_nested_reference(self) -> None:
        """A reference to a missing nested path raises MissingReferenceError."""
        data = {"a": "${x.y.z}"}
        with pytest.raises(MissingReferenceError):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        "expr",
        [
            "${__import__('os').system('ls')}",
            "${eval('1+1')}",
            "${exec('x=1')}",
            "${(lambda: 1)()}",
            "${[x for x in [1,2,3]]}",
        ],
        ids=["import", "eval", "exec", "lambda", "comprehension"],
    )
    def test_unsafe_expression(self, expr: str) -> None:
        """Unsafe expression constructs raise UnsafeExpressionError during resolution."""
        data = {"a": expr}
        with pytest.raises(UnsafeExpressionError):
            resolve_expressions(data)

    def test_dunder_access(self) -> None:
        """Accessing dunder attributes raises UnsafeExpressionError."""
        data = {"a": "${b.__class__}", "b": "hello"}
        with pytest.raises(UnsafeExpressionError):
            resolve_expressions(data)

    def test_division_by_zero_error(self) -> None:
        """Division by zero raises ExpressionEvalError."""
        data = {"a": "${b / 0}", "b": 10}
        with pytest.raises(ExpressionEvalError):
            resolve_expressions(data)

    def test_type_error_in_expression(self) -> None:
        """A type error in an expression raises ExpressionEvalError."""
        data = {"a": "${b + c}", "b": "hello", "c": 42}
        with pytest.raises(ExpressionEvalError):
            resolve_expressions(data)

    def test_unknown_function(self) -> None:
        """Calling a non-whitelisted function raises UnsafeExpressionError."""
        data = {"a": "${open('foo')}"}
        with pytest.raises(UnsafeExpressionError):
            resolve_expressions(data)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestExpressionEdgeCases:
    """Empty strings, $foo without braces, multiple ${...}, None, lists, deeply nested."""

    def test_empty_string(self) -> None:
        """An empty string is left unchanged."""
        data = {"a": ""}
        resolved = resolve_expressions(data)
        assert resolved["a"] == ""

    def test_dollar_without_braces(self) -> None:
        """$foo is NOT treated as an expression."""
        data = {"a": "$foo"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "$foo"

    def test_multiple_expressions_in_one_string(self) -> None:
        """Multiple expressions in one string are all resolved."""
        data = {"a": "${x}-${y}", "x": "hello", "y": "world"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "hello-world"

    def test_none_value_unchanged(self) -> None:
        """A None value is left unchanged while expressions are resolved."""
        data = {"a": None, "b": "${c}", "c": 42}
        resolved = resolve_expressions(data)
        assert resolved["a"] is None
        assert resolved["b"] == 42

    def test_no_expressions_returns_same_object(self) -> None:
        """Invariant: resolve_expressions returns the *same* dict object (not a copy).

        When there are no ${...} expressions present, the early-exit path returns
        data unchanged — callers must not rely on always receiving a fresh copy.
        """
        data = {"host": "localhost", "port": 5432, "enabled": True}
        result = resolve_expressions(data)
        assert result is data

    def test_no_expressions_empty_dict_returns_same_object(self) -> None:
        """Empty dict with no expressions: same object identity guaranteed."""
        data: dict = {}
        result = resolve_expressions(data)
        assert result is data

    def test_with_expressions_returns_new_object(self) -> None:
        """When expressions are present, resolve_expressions returns a new dict.

        The returned dict is a different object, not the original dict.
        """
        data = {"a": "${b}", "b": "hello"}
        result = resolve_expressions(data)
        assert result is not data

    def test_input_dict_not_mutated(self) -> None:
        """resolve_expressions must not modify the caller's dict."""
        data = {"host": "localhost", "url": "${host}:8080"}
        original = {"host": "localhost", "url": "${host}:8080"}
        resolve_expressions(data)
        assert data == original

    def test_input_dict_not_mutated_nested(self) -> None:
        """Nested dicts are also not mutated."""
        data = {"db": {"host": "localhost", "url": "${db.host}:5432"}}
        original_inner = dict(data["db"])
        resolve_expressions(data)
        assert data["db"] == original_inner

    def test_bool_value_unchanged(self) -> None:
        """Boolean values are left unchanged during expression resolution."""
        data = {"a": True, "b": False}
        resolved = resolve_expressions(data)
        assert resolved["a"] is True
        assert resolved["b"] is False

    def test_integer_value_unchanged(self) -> None:
        """Integer values are left unchanged during expression resolution."""
        data = {"a": 42}
        resolved = resolve_expressions(data)
        assert resolved["a"] == 42

    def test_expression_referencing_list(self) -> None:
        """Can reference a list value."""
        data = {"items": [1, 2, 3], "count": "${len(items)}"}
        resolved = resolve_expressions(data)
        assert resolved["count"] == 3

    def test_deeply_nested_expression_path(self) -> None:
        """An expression referencing a deeply nested path resolves correctly."""
        data = {
            "level1": {"level2": {"level3": {"value": 42}}},
            "result": "${level1.level2.level3.value}",
        }
        resolved = resolve_expressions(data)
        assert resolved["result"] == 42

    def test_string_concat_via_interpolation(self) -> None:
        """String concatenation via interpolation works correctly."""
        data = {"first": "John", "last": "Doe", "full": "${first} ${last}"}
        resolved = resolve_expressions(data)
        assert resolved["full"] == "John Doe"

    def test_escaped_in_middle(self) -> None:
        """An escaped expression in the middle of a string is unescaped."""
        data = {"a": "before$${escaped}after"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "before${escaped}after"

    def test_mixed_escaped_and_real_in_string(self) -> None:
        """A mix of escaped and real expressions in one string works correctly."""
        data = {"a": "$${esc}${b}", "b": "real"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "${esc}real"

    def test_expression_with_string_literal(self) -> None:
        """Expressions with string literals concatenate correctly."""
        data = {"a": '${b + " world"}', "b": "hello"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == "hello world"

    def test_constant_expression(self) -> None:
        """Pure constant expression (no refs)."""
        data = {"a": "${42}"}
        resolved = resolve_expressions(data)
        assert resolved["a"] == 42


# ---------------------------------------------------------------------------
# Bug-fix regression tests
# ---------------------------------------------------------------------------


class TestExpressionBugFixes:
    """Regression tests for bugs fixed in the expression engine."""

    # Bug: _scan_expressions skipped list values entirely
    def test_expression_inside_list_is_resolved(self) -> None:
        """Expressions inside list elements are resolved end-to-end."""
        data = {"host": "localhost", "endpoints": ["${host}:8080", "static"]}
        resolved = resolve_expressions(data)
        assert resolved["endpoints"][0] == "localhost:8080"
        assert resolved["endpoints"][1] == "static"

    def test_expression_inside_nested_list_is_resolved(self) -> None:
        """Expressions inside a list of dicts are resolved."""
        data = {
            "base": "prod",
            "servers": [{"env": "${base}"}, {"env": "dev"}],
        }
        resolved = resolve_expressions(data)
        assert resolved["servers"][0]["env"] == "prod"
        assert resolved["servers"][1]["env"] == "dev"

    def test_end_to_end_expression_in_list(self) -> None:
        """load() resolves ${...} expressions that appear inside a list field."""

        @dataclass
        class Cfg:
            host: str = "localhost"
            endpoints: list[str] = field(default_factory=list)

        result = confarg.load(
            Cfg,
            argv=["--host", "prod", "--endpoints", "${host}:8080", "other"],
            env={},
        )
        assert result.endpoints[0] == "prod:8080"
        assert result.endpoints[1] == "other"


class TestExpressionDelimiting:
    """Where a ``${...}`` ends: the first ``}`` outside string literals and nested braces."""

    def test_braces_inside_a_string_literal_stay_in_the_expression(self) -> None:
        """A ``str.format``-style template concatenated in an expression keeps its braces."""
        data = {"root_dir": "/data/", "path": '${root_dir + "{city}/{city}_{sequence_id}_{frame_idx}.png"}'}
        resolved = resolve_expressions(data)
        assert resolved["path"] == "/data/{city}/{city}_{sequence_id}_{frame_idx}.png"

    @pytest.mark.parametrize(
        ("expr", "expected"),
        [
            pytest.param("${a + '}'}", "x}", id="single-quoted"),
            pytest.param('${a + "}"}', "x}", id="double-quoted"),
            pytest.param("${a + '''}'''}", "x}", id="triple-quoted"),
            pytest.param("${a + '\\'}'}", "x'}", id="escaped-quote"),
            pytest.param("${a + r'\\'}'}", "x\\'}", id="escaped-quote-in-raw-string"),
            pytest.param('${a + "\'}"}', "x'}", id="other-quote-inside"),
            pytest.param("${'{}'.join(a)}", "x", id="string-method-receiver"),
        ],
    )
    def test_closing_brace_in_a_literal_does_not_end_the_expression(self, expr: str, expected: str) -> None:
        """Quoting rules match Python's: a backslash escapes the quote, even in a raw string."""
        assert resolve_expressions({"a": "x", "v": expr})["v"] == expected

    def test_interpolation_around_a_literal_brace(self) -> None:
        """Text after the expression is literal text, whatever quote it holds."""
        resolved = resolve_expressions({"a": "x", "v": "<${a + '}'}>'s ${a}"})
        assert resolved["v"] == "<x}>'s x"

    def test_pure_expression_keeps_its_type(self) -> None:
        """A whole-string expression holding a brace literal is still a typed result."""
        assert resolve_expressions({"n": 2, "v": "${len('{}') * n}"})["v"] == 4

    def test_escape_is_delimited_like_an_expression(self) -> None:
        """``$${...}`` is unescaped to the literal ``${...}`` it would otherwise evaluate."""
        resolved = resolve_expressions({"a": "x", "v": "$${a + '}'} ${a}"})
        assert resolved["v"] == "${a + '}'} x"

    def test_references_ignore_braced_literals(self) -> None:
        """Only the names outside the literal become dependencies."""
        assert _extract_references("${a + '{b}'}") == {("a",)}

    def test_predicate_spans_the_whole_expression(self) -> None:
        """``contains_expression`` and the resolver scan agree on a braced literal."""
        assert contains_expression("${a + '}'}") is True
        assert _scan_expressions({"v": "${a + '}'}"}) == {("v",): "${a + '}'}"}

    def test_nested_braces_belong_to_the_expression(self) -> None:
        """A brace pair inside the body is balanced, so the whole set literal is rejected."""
        with pytest.raises(UnsafeExpressionError, match="Set"):
            resolve_expressions({"v": "${len({1})}"})

    @pytest.mark.parametrize("value", ["${a", "${'a}", '${a + "}'])
    def test_unclosed_expression_is_literal_text(self, value: str) -> None:
        """A ``${`` with no closing brace outside a literal is no expression, as before."""
        assert contains_expression(value) is False
        assert resolve_expressions({"a": "x", "v": value})["v"] == value

    @pytest.mark.parametrize(
        ("expr", "expected"),
        [
            pytest.param("${ a }", 2, id="pure"),
            pytest.param("${  a * 2\t}", 4, id="tab"),
            pytest.param("<${ a }>", "<2>", id="interpolated"),
            pytest.param("${ ::a }", 2, id="root-anchored"),
        ],
    )
    def test_whitespace_around_the_body_is_ignored(self, expr: str, expected: object) -> None:
        """Padding inside the braces is layout, as in an f-string field or ``eval()``."""
        assert resolve_expressions({"a": 2, "v": expr})["v"] == expected

    def test_prefixing_a_padded_body(self) -> None:
        """Mounting a file whose expression is padded rewrites it rather than failing."""
        assert prefix_references({"v": "${ a }"}, ("db",)) == {"v": "${db.a}"}

    def test_prefixing_leaves_a_body_that_does_not_parse(self) -> None:
        """Mounting rewrites what parses and leaves the rest for validation to refuse (BUG-130)."""
        assert prefix_references({"v": "${a +}", "w": "${a} ${a +}"}, ("db",)) == {"v": "${a +}", "w": "${db.a} ${a +}"}

    def test_prefixing_keeps_the_literal(self) -> None:
        """Mounting a file rewrites the references, not the braces of the literal."""
        assert _prefix_content("root + '{x}'", ("db",)) == "db.root + '{x}'"
        assert prefix_references({"v": "${root + '{x}'}"}, ("db",)) == {"v": "${db.root + '{x}'}"}

    def test_end_to_end_from_the_command_line(self) -> None:
        """``load()`` resolves the expression however the argument spells its braces."""

        @dataclass
        class Cfg:
            root_dir: str = ""
            pattern: str = ""

        argv = ["--root_dir", "/data/", "--pattern", '${root_dir + "{city}_{frame_idx}.png"}']
        result = confarg.load(Cfg, argv=argv, env={})
        assert result.pattern == "/data/{city}_{frame_idx}.png"


class TestReservedNamesInExpressions:
    """Names the expression engine must resolve from the config, not from Python."""

    def test_locals_is_not_a_safe_function(self) -> None:
        """``locals`` is a Python builtin but not whitelisted, so it stays a config path."""
        assert "locals" not in _SAFE_FUNCTIONS

    def test_locals_path_resolves_from_the_namespace(self) -> None:
        """${locals.k} reads the reserved namespace rather than Python's locals()."""
        result = resolve_expressions({"locals": {"k": 3}, "n": "${locals.k * 2}"})
        assert result["n"] == 6

    @pytest.mark.parametrize(
        ("expression", "expected"),
        [
            ("${max}", 3),
            ("n=${max}", "n=3"),
            ("${max + 1}", 4),
            ("${max(max, 5)}", 5),
        ],
    )
    def test_a_function_name_off_a_call_is_a_key(self, expression: str, expected: object) -> None:
        """A whitelisted name is a function only as a callee; anywhere else it is a config key (BUG-120)."""
        assert resolve_expressions({"max": 3, "limit": expression})["limit"] == expected

    def test_a_function_name_as_a_receiver_is_a_key(self) -> None:
        """``str.upper()`` calls the method on the key ``str``, not on the builtin type."""
        assert resolve_expressions({"str": "abc", "u": "${str.upper()}"})["u"] == "ABC"

    def test_a_path_rooted_at_a_function_name_is_a_reference(self) -> None:
        """``len.a`` is a dependency, so the expression it names resolves first."""
        assert _extract_references("${len.a}") == {("len", "a")}
        assert resolve_expressions({"limit": "${len.a}", "len": {"a": "${b}"}, "b": 4})["limit"] == 4

    def test_a_bare_function_name_with_no_key_is_missing(self) -> None:
        """With no such key, a bare function name is a missing field, not the function object."""
        with pytest.raises(MissingReferenceError, match=r"Field 'max' not found.*max\(\.\.\.\)"):
            resolve_expressions({"limit": "${max}"})

    def test_a_mounted_function_name_off_a_call_follows_the_file(self) -> None:
        """Prefixing rewrites a bare function name as any key, and leaves a callee alone."""
        assert prefix_references({"lim": "${max}"}, ("sub",)) == {"lim": "${sub.max}"}
        assert prefix_references({"lim": "${max(max, a)}"}, ("sub",)) == {"lim": "${max(sub.max, sub.a)}"}


class TestSubscriptPaths:
    """A constant subscript spells a path segment, as a dot does (BUG-121)."""

    @pytest.mark.parametrize("spelling", ["svc['web']['host']", 'svc["web"].host', "svc.web['host']"])
    def test_a_string_subscript_is_a_dependency(self, spelling: str) -> None:
        """The referenced expression resolves first, whichever way the path is spelled."""
        data = {"v": "${" + spelling + "}", "svc": {"web": {"host": "${base}.x"}}, "base": "b"}
        assert _extract_references(data["v"]) == {("svc", "web", "host")}
        assert resolve_expressions(data)["v"] == "b.x"

    def test_a_top_level_index_is_a_dependency(self) -> None:
        """``servers[0]`` alone is a path too, not just as the base of a longer one."""
        data = {"v": "${servers[0]}", "servers": ["${base}"], "base": "b"}
        assert resolve_expressions(data)["v"] == "b"

    def test_a_method_receiver_spelled_with_a_subscript_is_a_dependency(self) -> None:
        """The receiver's path is the dependency, as for ``svc.web.upper()``."""
        data = {"v": "${svc['web'].upper()}", "svc": {"web": "${base}"}, "base": "b"}
        assert resolve_expressions(data)["v"] == "B"

    def test_an_attribute_after_a_string_subscript_reads_the_config(self) -> None:
        """``svc['web'].host`` is the path ``svc.web.host``, not ``getattr`` on a dict."""
        assert resolve_expressions({"svc": {"web": {"host": "h"}}, "v": "${svc['web'].host}"})["v"] == "h"

    @pytest.mark.parametrize("key", ["web-1", "example.com", "a b"])
    def test_a_key_that_is_no_identifier_is_reachable(self, key: str) -> None:
        """A subscript is the spelling for a key the dotted form cannot write."""
        data = {"svc": {key: {"port": 80}}, "v": "${svc['" + key + "'].port + 1}"}
        assert resolve_expressions(data)["v"] == 81

    def test_a_missing_subscripted_key_is_a_missing_field(self) -> None:
        """A miss reads like the dotted spelling's, not like a ``KeyError``."""
        with pytest.raises(MissingReferenceError, match=r"Field 'svc\.nope' not found"):
            resolve_expressions({"svc": {"web": 1}, "v": "${svc['nope']}"})

    def test_an_index_past_the_end_names_the_index(self) -> None:
        """The path read's own detail survives the runtime fallback."""
        with pytest.raises(MissingReferenceError, match=r"index 5 out of range"):
            resolve_expressions({"xs": [1], "v": "${xs[5]}"})

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            pytest.param({"m": {"0": "x"}, "v": "${m[0]}"}, "x", id="digit-string-key"),
            pytest.param({"m": {0: "x"}, "v": "${m[0]}"}, "x", id="int-key"),
            pytest.param({"s": "abc", "v": "${s[0]}"}, "a", id="index-into-a-string"),
            pytest.param({"svc": {"web": 1}, "k": "web", "v": "${svc[k]}"}, 1, id="computed-subscript"),
        ],
    )
    def test_what_no_path_reaches_is_indexed_at_runtime(self, data: dict, expected: object) -> None:
        """The path is tried first; a subscript it cannot answer is Python's own."""
        assert resolve_expressions(data)["v"] == expected

    def test_a_node_anchored_subscript_stays_a_subscript(self) -> None:
        """Anchoring keeps ``['__class__']`` an item lookup, which misses like any other key."""
        with pytest.raises(MissingReferenceError, match=r"Field 'svc\.a\.__class__' not found"):
            resolve_expressions({"svc": {"a": {}, "v": "${.a['__class__'].mro}"}})

    def test_a_node_anchored_subscript_keeps_its_integer_key(self) -> None:
        """Anchoring never rebuilds ``[0]`` as an attribute, whose fallback could only key by ``"0"``."""
        assert resolve_expressions({"svc": {"m": {0: "x"}, "v": "${.m[0]}"}})["svc"]["v"] == "x"

    def test_a_node_anchored_subscript_reads_the_config(self) -> None:
        """A relative path may continue with subscripts like any other."""
        data = {"svc": {"web-1": {"host": "h"}, "v": "${..svc['web-1'].host}"}}
        assert resolve_expressions(data)["svc"]["v"] == "h"

    def test_mounting_prefixes_the_base_and_keeps_the_subscript(self) -> None:
        """Only the base name is file-anchored, so only it takes the prefix."""
        assert prefix_references({"v": "${svc['web-1'].host}"}, ("db",)) == {"v": "${db.svc['web-1'].host}"}

    @pytest.mark.parametrize(
        ("prefix", "spelled"),
        [
            pytest.param(("xs", "0"), "xs[0].p", id="list-index"),
            pytest.param(("svc", "web-1"), "svc['web-1'].p", id="hyphen"),
            pytest.param(("svc", "h.com"), "svc['h.com'].p", id="dot-in-key"),
            pytest.param(("svc", "import"), "svc['import'].p", id="keyword"),
            pytest.param(("svc", "__x__"), "svc['__x__'].p", id="dunder"),
            pytest.param(("svc", "ﬁle"), "svc['ﬁle'].p", id="nfkc"),
            pytest.param(("svc", "007"), "svc['007'].p", id="padded-digits"),
            pytest.param(("xs", "-1"), "xs[-1].p", id="negative-index"),
            pytest.param(("xs", "+1"), "xs['+1'].p", id="signed-digits"),
            pytest.param(("web-1",), "::['web-1'].p", id="root-hyphen"),
            pytest.param(("0", "a"), "::[0].a.p", id="root-index"),
            pytest.param(("__UP1__",), "::['__UP1__'].p", id="root-stand-in"),
        ],
    )
    def test_mounting_spells_each_prefix_segment_so_it_parses_back(self, prefix: tuple[str, ...], spelled: str) -> None:
        """A segment no dot can spell is a constant subscript, and a first one hangs off ``::`` (BUG-127)."""
        assert prefix_references({"q": "${p}"}, prefix) == {"q": "${" + spelled + "}"}

    def test_a_node_anchor_reaches_a_root_key_that_is_no_identifier(self) -> None:
        """The path a dot run stands for is spelled the same way, so ``web-1`` is one root key."""
        data = {"web-1": {"a": {"v": "${..p}"}, "p": 2}}
        assert resolve_expressions(data)["web-1"]["a"]["v"] == 2


class TestMethodCalls:
    """A method is whitelisted by its name among the string methods, and runs on a string only (BUG-122)."""

    @pytest.mark.parametrize("name", ["max", "round", "int", "len"])
    def test_a_function_name_is_no_method(self, name: str) -> None:
        """Only a string method's name passes validation as a method."""
        with pytest.raises(_RefusedError, match=rf"^Method '{name}' is not allowed$"):
            _validate_ast(f"x.{name}(5)")

    def test_a_function_name_called_off_a_decimal_is_refused(self) -> None:
        """``Decimal.max`` is not reachable through the whitelist's ``max``."""
        with pytest.raises(UnsafeExpressionError, match=r"Method 'max' is not allowed"):
            resolve_expressions({"d": Decimal(1), "m": "${d.max(5)}"})

    @pytest.mark.parametrize(
        ("receiver", "call", "type_name"),
        [
            pytest.param(date(2024, 1, 1), "x.replace(2000)", "date", id="date"),
            pytest.param(b"ab", "x.upper()", "bytes", id="bytes"),
            pytest.param({"upper": lambda: "called"}, "x.upper()", "dict", id="dict-holding-the-method-name"),
        ],
    )
    def test_a_method_off_anything_but_a_string_is_refused(self, receiver: object, call: str, type_name: str) -> None:
        """The receiver must be a string; a key spelled like the method is never what is called."""
        with pytest.raises(UnsafeExpressionError, match=rf"Method '\w+' is called on {type_name} "):
            resolve_expressions({"x": receiver, "v": "${" + call + "}"})

    def test_a_method_off_a_string_subclass_runs(self) -> None:
        """A CLI or env token is a ``str`` subclass, and a string like any other."""
        assert resolve_expressions({"x": _StrToken("ab"), "v": "${x.upper()}"})["v"] == "AB"

    def test_a_method_off_a_computed_string_runs(self) -> None:
        """The receiver may be any expression whose value is a string."""
        assert resolve_expressions({"n": 7, "v": "${(str(n) + 'a').upper()}"})["v"] == "7A"


class TestAttributeIsAKey:
    """A dot reads a key, never a Python attribute, so ``.x`` is ``['x']`` even off a path (BUG-125)."""

    @pytest.mark.parametrize(
        ("expression", "receiver"),
        [("${n.upper}", "n"), ("x=${n.upper}", "n"), ("${svc['web-1'].strip}", "svc['web-1']")],
    )
    def test_a_method_named_without_a_call_is_missing(self, expression: str, receiver: str) -> None:
        """A bound method never leaks into a value; the miss says how to call it."""
        data = {"n": "abc", "svc": {"web-1": " a "}, "v": expression}
        hint = rf"is a method only when called, as in {re.escape(receiver)}\."
        with pytest.raises(MissingReferenceError, match=hint):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("value", "attribute"),
        [
            pytest.param(Path("a.txt"), "unlink", id="path-method"),
            pytest.param(date(2024, 1, 1), "year", id="date-field"),
            pytest.param(3, "real", id="int-field"),
        ],
    )
    def test_no_attribute_of_a_value_is_reachable(self, value: object, attribute: str) -> None:
        """Only the data's keys are; a host-language attribute is a missing field like any other."""
        with pytest.raises(MissingReferenceError, match=rf"Field 'x\.{attribute}' not found"):
            resolve_expressions({"x": value, "v": "${x." + attribute + "}"})

    @pytest.mark.parametrize(
        ("data", "dotted", "subscripted"),
        [
            pytest.param({"svc": {"web": {"h": 1}}, "k": "web"}, "svc[k].h", "svc[k]['h']", id="computed-subscript"),
            pytest.param({"a": {"h": 1}, "c": True}, "(a if c else a).h", "(a if c else a)['h']", id="conditional"),
            pytest.param({"m": {0: {"h": 1}}}, "m[0].h", "m[0]['h']", id="int-key"),
        ],
    )
    def test_a_dot_off_a_computed_base_reads_the_key(self, data: dict, dotted: str, subscripted: str) -> None:
        """What no path answers, a dot reads as the constant subscript spelling the same segment."""
        assert resolve_expressions({**data, "v": "${" + dotted + "}"})["v"] == 1
        assert resolve_expressions({**data, "v": "${" + subscripted + "}"})["v"] == 1


class TestComputedSubscriptPaths:
    """A computed key spells a path segment once evaluated, as a constant one does (BUG-128)."""

    @pytest.mark.parametrize(
        ("data", "spelling", "message"),
        [
            pytest.param({"k": "nope"}, "svc[k]", r"Field 'svc\.nope' not found in configuration", id="key"),
            pytest.param({"k": "web"}, "svc[k].nope", r"Field 'svc\.web\.nope' not found", id="dot-off-it"),
            pytest.param({"k": "web", "j": "nope"}, "svc[k][j]", r"Field 'svc\.web\.nope' not found", id="two"),
            pytest.param({"k": 5}, "xs[k]", r"Field 'xs\.5' not found: index 5 out of range", id="index"),
        ],
    )
    def test_a_miss_is_a_missing_field(self, data: dict, spelling: str, message: str) -> None:
        """The miss names the path the evaluated key spells, as the constant spelling's does."""
        data = {"svc": {"web": {"host": "h"}}, "xs": [1], **data, "v": "${" + spelling + "}"}
        with pytest.raises(MissingReferenceError, match=message):
            resolve_expressions(data)

    def test_a_method_named_without_a_call_is_missing(self) -> None:
        """A dot off a computed base names a string method the way it does off a path."""
        data = {"svc": {"web": "abc"}, "k": "web", "v": "${svc[k].upper}"}
        with pytest.raises(MissingReferenceError, match=r"is a method only when called, as in svc\[k\]\.upper\("):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("data", "key", "constant", "computed"),
        [
            pytest.param({"m": {0: "i"}}, "0", "m[0]", "m[k]", id="integer-key-by-its-digits"),
            pytest.param({"xs": ["a", "b"]}, "1", "xs['1']", "xs[k]", id="digit-string-index"),
        ],
    )
    def test_a_key_reads_as_its_constant_spelling(self, data: dict, key: object, constant: str, computed: str) -> None:
        """The path comes first whichever way the key is spelled, so one segment has one answer."""
        expected = resolve_expressions({**data, "v": "${" + constant + "}"})["v"]
        assert resolve_expressions({**data, "k": key, "v": "${" + computed + "}"})["v"] == expected


class TestReferenceDependencies:
    """A reference waits for every expression its path reads, not just one at that exact path (BUG-123)."""

    def test_an_interpolated_subtree_waits_for_the_expressions_inside_it(self) -> None:
        """The subtree is stringified on the spot, so what it holds must be resolved by then."""
        data = {"v": "s=${svc}", "svc": {"h": "${base}"}, "base": 1}
        assert resolve_expressions(data)["v"] == "s={'h': 1}"

    def test_a_referenced_list_waits_for_its_elements(self) -> None:
        """A list is a subtree too."""
        data = {"v": "n=${xs}", "xs": ["${base}", 2], "base": 1}
        assert resolve_expressions(data)["v"] == "n=[1, 2]"

    def test_a_subtree_passed_to_a_function_waits_for_the_expressions_inside_it(self) -> None:
        """What a function reads of the subtree is not known, so all of it resolves first."""
        data = {"v": "${max(xs)}", "xs": ["${b}", "a"], "b": "c"}
        assert resolve_expressions(data)["v"] == "c"

    @pytest.mark.parametrize(
        ("spelling", "expected"),
        [("xs[-1]", "b"), ("xs[-2]", 0), ("ys[-1][-1]", "b"), ("svc['xs'][-1]", "b")],
    )
    def test_a_negative_index_waits_for_the_element_it_names(self, spelling: str, expected: object) -> None:
        """``xs[-1]`` names the element the scan calls ``xs.1``."""
        data = {"v": "${" + spelling + "}", "xs": [0, "${base}"], "ys": [[0, "${base}"]], "svc": {"xs": [0, "${base}"]}}
        assert resolve_expressions({**data, "base": "b"})["v"] == expected

    def test_a_path_through_an_expression_waits_for_it(self) -> None:
        """``a.b.c`` reads into the value ``a.b`` resolves to."""
        data = {"v": "${a.b.c}", "a": {"b": "${d}"}, "d": {"c": 1}}
        assert resolve_expressions(data)["v"] == 1

    def test_a_negative_index_through_an_expression_waits_for_it(self) -> None:
        """The list ``xs`` resolves to is not there to count yet; the dependency is on ``xs`` itself."""
        data = {"v": "${xs[-1]}", "xs": "${ys}", "ys": [1, 2]}
        assert resolve_expressions(data)["v"] == 2

    def test_an_index_into_an_expression_string_waits_for_it(self) -> None:
        """``name[0]`` indexes the resolved string, never the raw ``${...}``."""
        data = {"v": "${name[0]}", "name": "${base}", "base": "xyz"}
        assert resolve_expressions(data)["v"] == "x"

    @pytest.mark.parametrize("reference", ["${svc}", "s=${svc}", "${..svc}", "${len(svc)}", "${svc[k]}"])
    def test_a_reference_to_an_ancestor_from_inside_it_is_a_cycle(self, reference: str) -> None:
        """``svc`` holds ``svc.a`` itself, so its value is not known before ``svc.a``'s."""
        with pytest.raises(CircularReferenceError, match=r"svc\.a"):
            resolve_expressions({"svc": {"a": reference, "b": 1}, "k": "b"})

    def test_a_reference_to_a_sibling_is_no_cycle(self) -> None:
        """Only the expression's own ancestors hold it."""
        data = {"svc": {"a": "${svc.b}", "b": "${base}"}, "base": 1}
        assert resolve_expressions(data)["svc"] == {"a": 1, "b": 1}


class TestKeysHoldingADot:
    """An expression's position is a sequence of segments, so a key holding a dot is one segment (BUG-124)."""

    def test_an_expression_under_a_key_holding_a_dot_resolves(self) -> None:
        """The result is written back to the key that held the expression."""
        assert resolve_expressions({"a.b": "${x}", "x": 1}) == {"a.b": 1, "x": 1}

    def test_a_key_holding_a_dot_is_not_the_nested_path_it_spells(self) -> None:
        """``a.b`` the key and ``a`` → ``b`` the nesting are two positions, each resolved in place."""
        data = {"a.b": "${x}", "a": {"b": "${y}"}, "x": 1, "y": 2}
        assert resolve_expressions(data) == {"a.b": 1, "a": {"b": 2}, "x": 1, "y": 2}

    def test_a_key_holding_a_dot_is_not_below_its_first_segment(self) -> None:
        """``${a}`` reads the key ``a``, which does not hold the key ``a.b``: no cycle."""
        assert resolve_expressions({"a.b": "${a}", "a": 1}) == {"a.b": 1, "a": 1}

    def test_the_nested_path_a_key_holding_a_dot_spells_is_no_cycle(self) -> None:
        """``${a.b}`` reads ``a`` → ``b``, not the key ``a.b`` that holds it."""
        data = {"a.b": "${a.b}", "a": {"b": 1}}
        assert resolve_expressions(data) == {"a.b": 1, "a": {"b": 1}}

    def test_a_reference_into_a_key_holding_a_dot_waits_for_it(self) -> None:
        """The dependency is on the segment the subscript spells."""
        data = {"v": "${hosts['example.com']}", "hosts": {"example.com": "${base}"}, "base": 80}
        assert resolve_expressions(data)["v"] == 80

    @pytest.mark.parametrize(
        ("reference", "expected"),
        [("${.p}", 1), ("${..x}", 5), ("${...x}", 5)],
    )
    def test_a_relative_reference_climbs_a_key_holding_a_dot_as_one_level(self, reference: str, expected: int) -> None:
        """One dot is the container holding the value, and ``h.com`` is one level of it."""
        data = {"a": {"h.com": {"p": 1, "q": reference}, "x": 5}, "x": 5}
        assert resolve_expressions(data)["a"]["h.com"]["q"] == expected


# ---------------------------------------------------------------------------
# Anchor marker lexing
# ---------------------------------------------------------------------------


class TestAnchorMarkerLexing:
    """``(offset, length, levels, before_name)`` for each marker that begins an operand.

    The scan is lexical rather than a regex because a dot belongs to whatever token
    the tokenizer put it in.  Two details bite: Python tokenizes ``...`` as one
    ellipsis token while ``..`` arrives as two dots, and a ``::`` is a slice step
    inside a subscript but a root marker anywhere else.
    """

    @pytest.mark.parametrize(
        ("expr", "expected"),
        [
            pytest.param(".host", [(0, 1, 1, True)], id="one-dot"),
            pytest.param("..host", [(0, 2, 2, True)], id="two-dots"),
            pytest.param("...host", [(0, 3, 3, True)], id="three-dots-is-one-ellipsis-token"),
            pytest.param("....host", [(0, 4, 4, True)], id="four-dots-spans-both"),
            pytest.param("::name", [(0, 2, 0, True)], id="root"),
            pytest.param(".[0]", [(0, 1, 1, False)], id="before-a-subscript"),
            pytest.param("::['web-1']", [(0, 2, 0, False)], id="root-before-a-subscript"),
            pytest.param(". + 1", [(0, 1, 1, False)], id="bare"),
            pytest.param(". if c else d", [(0, 1, 1, False)], id="before-a-keyword"),
            pytest.param(". host", [(0, 1, 1, True)], id="before-a-name-after-a-blank"),
            pytest.param("a.b", [], id="ordinary-attribute"),
            pytest.param("1.5 + n", [], id="inside-float"),
            pytest.param("'a.b'.upper()", [], id="after-string-literal"),
            pytest.param("str(n)[0].upper()", [], id="after-closing-bracket"),
            pytest.param("n if .name else 0", [(5, 1, 1, True)], id="after-keyword"),
            pytest.param("min(.a, ::b)", [(4, 1, 1, True), (8, 2, 0, True)], id="both-inside-a-call"),
        ],
    )
    def test_markers(self, expr: str, expected: list[tuple[int, int, int, bool]]) -> None:
        """Each case pins one way a marker is or is not spelled."""
        assert _anchor_markers(expr) == expected

    def test_double_colon_in_a_subscript_is_a_slice(self) -> None:
        """``items[::2]`` keeps its slice reading, so widening the grammar stays possible."""
        assert _anchor_markers("items[::2]") == []

    def test_parentheses_reopen_the_root_marker_inside_a_subscript(self) -> None:
        """The documented escape hatch: parenthesise to reach the root within brackets."""
        assert _anchor_markers("items[(::step)]") == [(7, 2, 0, True)]

    def test_a_slice_is_still_refused(self) -> None:
        """Nothing here makes slices legal; they remain outside the whitelist."""
        with pytest.raises(UnsafeExpressionError):
            resolve_expressions({"items": [1, 2, 3], "n": "${items[::2]}"})


class TestAnchorNameRoundTrip:
    """Markers become stand-ins to parse, and must unparse as written.

    ``prefix_references`` unparses a rewritten tree, so a dumped configuration that
    still carries ``${.host}`` only survives being re-included if this round-trips.
    """

    @pytest.mark.parametrize(
        "expr",
        [".host", "..host", "...host", "::name", "min(.a, ::b) + n", "x.upper()"],
    )
    def test_round_trip(self, expr: str) -> None:
        """Parsing the markers and unparsing them is the identity."""
        assert _unparse(_parse_expression(expr)) == expr

    def test_mounting_leaves_anchored_references_alone(self) -> None:
        """Only a bare name is file-anchored, so only a bare name takes the prefix."""
        assert _prefix_content("host", ("db",)) == "db.host"
        assert _prefix_content(".host", ("db",)) == ".host"
        assert _prefix_content("..host", ("db",)) == "..host"
        assert _prefix_content("::name", ("db",)) == "::name"


class TestARootMarkerInASubscriptKeepsItsParentheses:
    """Inside a subscript ``::`` is a slice step, so a root marker there unparses parenthesized (BUG-138)."""

    @pytest.mark.parametrize(
        "expr",
        [
            "items[(::step)]",
            "items[(::step).k]",
            "items[(::)['web-1']]",
            "items[(::step) + 1]",
            "items[str(::step)]",
            "items[(::step)][(::k)]",
            "items[.k] + ::n",
        ],
    )
    def test_round_trip(self, expr: str) -> None:
        """Parsing the markers and unparsing them is the identity."""
        assert _unparse(_parse_expression(expr)) == expr

    @pytest.mark.parametrize(
        ("body", "prefixed"),
        [
            pytest.param("items[(::step)]", "db.items[(::step)]", id="root-marker"),
            pytest.param("items[(::step).k]", "db.items[(::step).k]", id="root-marker-then-a-dot"),
            pytest.param("items[k]", "db.items[db.k]", id="bare-key"),
        ],
    )
    def test_mounting_keeps_it_a_root_marker(self, body: str, prefixed: str) -> None:
        """The prefixed body reads the root where the file's own body did."""
        assert _prefix_content(body, ("db",)) == prefixed

    def test_a_root_key_mounted_in_a_subscript_is_parenthesized(self) -> None:
        """A mount path whose first segment is no name hangs off ``::``, inside the brackets too."""
        prefixed = _prefix_content("items[k]", ("web-1",))
        assert prefixed == "::['web-1'].items[(::)['web-1'].k]"
        data = {"web-1": {"k": "a", "items": {"a": 7}, "p": "${" + prefixed + "}"}}
        assert resolve_expressions(data)["web-1"]["p"] == 7


class TestAMarkerCountsRowsAsTheTokenizerDoes:
    r"""A marker's offset counts rows only at a ``\n``, where the tokenizer does (BUG-139).

    ``str.splitlines`` also splits at a form feed, a lone ``\r``, ``\x85``, U+2028 and more,
    which Python reads as whitespace or, inside a string, as its text, so splitting there
    edited every marker on a later row at the wrong offset.
    """

    BODIES = (
        pytest.param("(.y +\x0c\n .x)", id="form-feed"),
        pytest.param("(.y +\r .y - .y +\n .x)", id="lone-carriage-return"),
        pytest.param("(len('\x85') +\n .x)", id="next-line-in-a-string"),
        pytest.param("(len('\u2028') +\n .x)", id="line-separator-in-a-string"),
    )

    @pytest.mark.parametrize("body", BODIES)
    def test_a_marker_on_a_later_row_is_found_where_it_is(self, body: str) -> None:
        """The last marker is the ``.`` of ``.x``, wherever the line breaks fall."""
        assert _anchor_markers(body)[-1] == (body.index(".x"), 1, 1, True)

    @pytest.mark.parametrize("body", BODIES)
    def test_a_marker_on_a_later_row_resolves(self, body: str) -> None:
        r"""The body resolves as the one with a plain ``\n`` does, as Python reads it."""
        resolved = resolve_expressions({"a": {"x": 1, "y": 2, "p": "${" + body + "}"}})
        assert resolved["a"]["p"] == eval(body.replace(".", ""), {"x": 1, "y": 2})

    def test_merge_drops_the_root_marker_it_wrote(self) -> None:
        """``canonicalize_references`` cuts the ``::`` on the later row, not the characters before it."""
        assert canonicalize_references({"p": "${(::y +\x0c\n ::x)}"}) == {"p": "${(y +\x0c\n x)}"}


class TestAnchorDepthArithmetic:
    """One dot drops the value's own key; each further dot drops one more segment."""

    @pytest.mark.parametrize(
        ("node_path", "levels", "expected"),
        [
            pytest.param(("dbs", "0", "url"), 1, ("dbs", "0"), id="sibling-in-a-list-element"),
            pytest.param(("dbs", "0", "url"), 2, ("dbs",), id="the-list-itself"),
            pytest.param(("dbs", "0", "url"), 3, (), id="document-root"),
            pytest.param(("a",), 1, (), id="already-at-the-root"),
            pytest.param(("h.com", "url"), 1, ("h.com",), id="a-key-holding-a-dot-is-one-segment"),
        ],
    )
    def test_prefix(self, node_path: tuple[str, ...], levels: int, expected: tuple[str, ...]) -> None:
        """A list index is an ordinary segment, as it is everywhere else."""
        assert _anchor_prefix(node_path, levels) == expected

    def test_climbing_past_the_root_is_an_error(self) -> None:
        """The message names the run, the depth it had, and the way out."""
        with pytest.raises(MissingReferenceError, match=r"above the document root"):
            _anchor_prefix(("a",), 2)

    def test_a_non_identifier_key_is_still_addressable(self) -> None:
        """The absolute path is built as a tree, so ``web-1`` never has to parse."""
        data = {"svc": {"web-1": {"host": "h", "url": "x://${.host}"}}}
        assert resolve_expressions(data)["svc"]["web-1"]["url"] == "x://h"


class TestAnchorFollowedByASubscript:
    """A subscript spells a segment after an anchor marker as it does after a name (BUG-126)."""

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            pytest.param(
                {"svc": {"web-1": 5, "p": "${.['web-1']}"}},
                {"svc": {"web-1": 5, "p": 5}},
                id="sibling-key-no-identifier",
            ),
            pytest.param({"xs": [1, "${.[0]}"]}, {"xs": [1, 1]}, id="sibling-list-element"),
            pytest.param({"xs": [1, "${.[-2]}"]}, {"xs": [1, 1]}, id="negative-index"),
            pytest.param(
                {"a": {"b": {"c": 1, "d": "${..['b'].c}"}}},
                {"a": {"b": {"c": 1, "d": 1}}},
                id="two-dots-then-a-dot",
            ),
            pytest.param({"web-1": 5, "p": "${::['web-1']}"}, {"web-1": 5, "p": 5}, id="configuration-root"),
            pytest.param(
                {"web-1": 5, "a": {"p": "${..['web-1'] + 1}"}},
                {"web-1": 5, "a": {"p": 6}},
                id="dots-up-to-the-root",
            ),
            pytest.param({"xs": [[1, 2], "${::xs[0][1]}"]}, {"xs": [[1, 2], 2]}, id="root-name-then-subscripts"),
        ],
    )
    def test_the_subscript_reads_the_segment(self, data: dict, expected: dict) -> None:
        """``.['web-1']`` reads the sibling ``web-1``, as ``svc['web-1']`` reads it from the root."""
        assert resolve_expressions(data) == expected

    def test_the_subscript_keeps_its_integer_key(self) -> None:
        """The segment after the marker stays a subscript, so its fallback keys by the integer."""
        assert resolve_expressions({"m": {0: "x", "v": "${.[0]}"}})["m"]["v"] == "x"

    def test_the_subscript_is_a_dependency(self) -> None:
        """The element read resolves first, as for any other spelling of its path."""
        data = {"xs": ["${base}", "${.[0]}"], "base": "b"}
        assert resolve_expressions(data)["xs"] == ["b", "b"]

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param({"xs": [1, "${.}"]}, id="bare-dot"),
            pytest.param({"p": "${::}"}, id="bare-root"),
            pytest.param({"a": {"p": "${..}"}}, id="dots-up-to-the-root"),
            pytest.param({"k": "p", "p": "${::[k]}"}, id="computed-subscript-on-the-root"),
        ],
    )
    def test_a_marker_naming_an_ancestor_whole_is_a_cycle(self, data: dict) -> None:
        """The node a marker names holds the expression, so reading it reads the expression itself."""
        with pytest.raises(CircularReferenceError):
            resolve_expressions(data)

    @pytest.mark.parametrize("expr", [".[0]", "..['web-1'].host", "::['web-1']", ".", "::", "min(.[0], ::[1])"])
    def test_round_trip(self, expr: str) -> None:
        """Parsing the markers and unparsing them is the identity."""
        assert _unparse(_parse_expression(expr)) == expr

    @pytest.mark.parametrize("expr", [".[0]", "::['web-1']"])
    def test_mounting_leaves_it_alone(self, expr: str) -> None:
        """An anchored reference takes no prefix, whatever spells its first segment."""
        assert _prefix_content(expr, ("db",)) == expr


class TestAnchoredExpressionQuotedAsWritten:
    """A message quotes an anchored expression as the user wrote it, never its stand-in names (BUG-129)."""

    @pytest.mark.parametrize(
        ("data", "quoted"),
        [
            pytest.param({"a": {"x": 1, "p": "${.x +}"}}, "${.x +}", id="node-anchor"),
            pytest.param({"x": 1, "p": "${::x +}"}, "${::x +}", id="root-anchor"),
            pytest.param({"a": {"x": 1, "p": "pre ${..a.x +} post"}}, "${..a.x +}", id="interpolated"),
            pytest.param({"xs": [1, "${.[0] +}"]}, "${.[0] +}", id="anchor-then-subscript"),
        ],
    )
    def test_a_syntax_error(self, data: dict, quoted: str) -> None:
        """A syntax refusal quotes the expression with its anchor markers."""
        with pytest.raises(
            UnsafeExpressionError,
            match=f"^Error in expression {re.escape(repr(quoted))}: Invalid syntax$",
        ):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("data", "quoted"),
        [
            pytest.param({"a": {"x": "s", "p": "${-.x}"}}, "${-.x}", id="node-anchor"),
            pytest.param({"x": "s", "p": "${::x < 1}"}, "${::x < 1}", id="root-anchor"),
            pytest.param({"a": {"x": "s", "p": "v=${.x < 1}"}}, "${.x < 1}", id="interpolated"),
        ],
    )
    def test_an_evaluation_error(self, data: dict, quoted: str) -> None:
        """``Error in expression`` quotes the expression with its anchor markers."""
        with pytest.raises(ExpressionEvalError, match=f"^Error in expression {re.escape(repr(quoted))}: "):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("data", "field", "callee"),
        [
            pytest.param({"xs": [{"n": "s", "p": "${.n.upper}"}]}, "xs.0.n.upper", ".n.upper", id="node-anchor"),
            pytest.param({"a": {"n": "s", "b": {"p": "${..n.upper}"}}}, "a.n.upper", "..n.upper", id="two-dots"),
            pytest.param({"xs": ["s", "${.[0].upper}"]}, "xs.0.upper", ".[0].upper", id="anchor-then-subscript"),
            pytest.param({"n": "s", "p": "${::n.upper}"}, "n.upper", "::n.upper", id="root-anchor"),
            pytest.param(
                {"web-1": "s", "p": "${::['web-1'].upper}"},
                "web-1.upper",
                "::['web-1'].upper",
                id="root-key",
            ),
            pytest.param({"a": {"n": "s", "p": "v=${.n.upper}"}}, "a.n.upper", ".n.upper", id="interpolated"),
        ],
    )
    def test_an_uncalled_method_hint(self, data: dict, field: str, callee: str) -> None:
        """The field is named by its absolute path, the call it hints at as written (BUG-136).

        Spelled absolute, the hint would pin a list element to its index, which is what a
        relative reference exists to avoid.
        """
        message = f"^Field {re.escape(repr(field))} not found: .* as in {re.escape(callee)}\\(\\.\\.\\.\\)$"
        with pytest.raises(MissingReferenceError, match=message):
            resolve_expressions(data)


class TestAWrittenNameIsNeverAStandIn:
    """A name the body writes reads the key it spells, whatever its spelling (BUG-131).

    Anchor markers parse as stand-in names, so a stand-in is told apart by what made it,
    never by a spelling a body could also write.
    """

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            pytest.param(
                {"__ROOT__": {"x": 1}, "a": {"p": "${__ROOT__.x}"}, "x": 2},
                {"__ROOT__": {"x": 1}, "a": {"p": 1}, "x": 2},
                id="root-spelling",
            ),
            pytest.param(
                {"__UP1__": {"x": 1}, "a": {"x": 2, "p": "${__UP1__.x}"}},
                {"__UP1__": {"x": 1}, "a": {"x": 2, "p": 1}},
                id="up-spelling",
            ),
            pytest.param({"__ROOT__": 1, "p": "${__ROOT__}"}, {"__ROOT__": 1, "p": 1}, id="bare"),
            pytest.param(
                {"__ROOT__": {"x": 1}, "x": 2, "p": "${__ROOT__.x + ::x}"},
                {"__ROOT__": {"x": 1}, "x": 2, "p": 3},
                id="beside-a-root-marker",
            ),
            pytest.param(
                {"__UP1__": {"x": 1}, "a": {"x": 2, "p": "${__UP1__.x + .x}"}},
                {"__UP1__": {"x": 1}, "a": {"x": 2, "p": 3}},
                id="beside-a-dot-marker",
            ),
        ],
    )
    def test_a_written_name_reads_its_key(self, data: dict, expected: dict) -> None:
        """``${__ROOT__.x}`` reads the key ``__ROOT__``, not the configuration root."""
        assert resolve_expressions(data) == expected

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            pytest.param({"__ROOT__": 1, "p": "${::['__ROOT__']}"}, {"__ROOT__": 1, "p": 1}, id="root-marker"),
            pytest.param(
                {"__UP1__": 1, "a": {"p": "${..['__UP1__']}"}},
                {"__UP1__": 1, "a": {"p": 1}},
                id="dots-up-to-the-root",
            ),
            pytest.param({"::": 1, "p": "${::['::']}"}, {"::": 1, "p": 1}, id="key-spelled-as-a-root-marker"),
            pytest.param({"..": 1, "p": "${::['..']}"}, {"..": 1, "p": 1}, id="key-spelled-as-a-dot-marker"),
        ],
    )
    def test_a_root_key_spelled_off_a_marker_reads_the_key(self, data: dict, expected: dict) -> None:
        """The first segment after a marker for the root becomes the base name, and stays a key."""
        assert resolve_expressions(data) == expected

    def test_a_written_name_is_a_reference(self) -> None:
        """The graph depends on the key the name spells."""
        assert _extract_references("${__ROOT__.x}") == {("__ROOT__", "x")}
        assert _extract_references("${__UP1__}", ("a", "p")) == {("__UP1__",)}

    @pytest.mark.parametrize("expr", ["__ROOT__.x + ::x", "__UP1__ + .[0]", "___ROOT__ + __ROOT__ + ::x"])
    def test_round_trip(self, expr: str) -> None:
        """A written name beside a marker unparses as written, and so does the marker."""
        assert _unparse(_parse_expression(expr)) == expr

    @pytest.mark.parametrize(
        ("body", "prefixed"),
        [
            pytest.param("__ROOT__.x", "db['__ROOT__'].x", id="root-spelling"),
            pytest.param("__UP1__.x", "db['__UP1__'].x", id="up-spelling"),
            pytest.param("__UP1__.x + .x", "db['__UP1__'].x + .x", id="beside-a-marker"),
        ],
    )
    def test_mounting_prefixes_a_written_name(self, body: str, prefixed: str) -> None:
        """A written name is file-anchored like any other, so it takes the prefix."""
        assert _prefix_content(body, ("db",)) == prefixed


class TestANameIsReadAsWritten:
    """A name Python would normalize into another is refused, never read as that other (BUG-132).

    Python NFKC-normalizes every identifier (PEP 3131), so ``ﬁle`` parses as ``file``; the
    subscript spelling, a string, is the one that reads the key as written.
    """

    @pytest.mark.parametrize(
        ("expr", "read"),
        [
            pytest.param("${ﬁle}", "file", id="name"),
            pytest.param("${svc.ﬁle}", "file", id="dotted-segment"),
            pytest.param("${::ﬁle}", "file", id="off-a-root-marker"),
            pytest.param("${svc.ﬁle + 1}", "file", id="in-an-operation"),
            pytest.param("${\uff4dax(svc.file, 1)}", "max", id="callee"),
            pytest.param("${name.\uff55pper()}", "upper", id="method"),
        ],
    )
    def test_a_name_python_normalizes_is_refused(self, expr: str, read: str) -> None:
        """The refusal names what Python reads and points at the subscript, whichever key exists."""
        data = {"file": "plain", "ﬁle": "ligature", "svc": {"file": 1, "ﬁle": 2}, "name": "n", "v": expr}
        with pytest.raises(UnsafeExpressionError, match=rf"Name '\S+' reads as '{read}'.*subscript"):
            resolve_expressions(data)

    def test_a_node_anchored_name_python_normalizes_is_refused(self) -> None:
        """A name after a dot marker is a name too."""
        with pytest.raises(UnsafeExpressionError, match=r"Name 'ﬁle' reads as 'file'"):
            resolve_expressions({"svc": {"file": 1, "ﬁle": 2, "v": "${.ﬁle}"}})

    def test_a_refused_name_is_no_cycle(self) -> None:
        """``${ﬁle}`` under the key ``file`` is refused for its spelling, not read as itself."""
        with pytest.raises(UnsafeExpressionError, match=r"Name 'ﬁle' reads as 'file'"):
            resolve_expressions({"file": "${ﬁle}"})

    def test_a_stand_in_spelled_as_python_reads_it_is_refused(self) -> None:
        """A written name Python reads as ``__ROOT__`` is refused like any other, beside a marker or not."""
        with pytest.raises(UnsafeExpressionError, match=r"reads as '__ROOT__'"):
            resolve_expressions({"__ROOT__": {"x": 1}, "x": 2, "p": "${__\uff32\uff2f\uff2f\uff34__.x + ::x}"})

    @pytest.mark.parametrize(
        ("expr", "expected"),
        [
            pytest.param("${::['ﬁle']}", "ligature", id="root-subscript"),
            pytest.param("${svc['ﬁle']}", 2, id="subscript"),
            pytest.param("${'ﬁle' + file}", "ﬁleplain", id="string-literal"),
        ],
    )
    def test_the_subscript_reads_the_key_as_written(self, expr: str, expected: object) -> None:
        """A string is never normalized, so a subscript reaches the key the name could not."""
        data = {"file": "plain", "ﬁle": "ligature", "svc": {"file": 1, "ﬁle": 2}, "v": expr}
        assert resolve_expressions(data)["v"] == expected

    def test_mounting_leaves_the_body_for_validation_to_refuse(self) -> None:
        """Mounting parses through the same cache, so it never unparses ``ﬁle`` as ``file``."""
        assert prefix_references({"v": "${ﬁle}", "w": "${a} ${svc.ﬁle}"}, ("db",)) == {
            "v": "${ﬁle}",
            "w": "${db.a} ${svc.ﬁle}",
        }


class TestAListIndexHasOneSpelling:
    """A segment addresses a list element only in the spelling an integer subscript gives (BUG-133).

    A string subscript is an index because a path segment is a string, so ``'1'`` reads
    ``xs[1]``; nothing else ``int()`` happens to parse does.
    """

    @pytest.mark.parametrize(
        ("spelling", "expected"),
        [
            pytest.param("xs[1]", "b", id="int"),
            pytest.param("xs['1']", "b", id="string"),
            pytest.param("xs[0]", "a", id="zero"),
            pytest.param("xs['0']", "a", id="zero-string"),
            pytest.param("xs[-1]", "k", id="negative"),
            pytest.param("xs['-1']", "k", id="negative-string"),
            pytest.param("xs['10']", "k", id="two-digits"),
        ],
    )
    def test_a_canonical_spelling_reads_the_element(self, spelling: str, expected: str) -> None:
        """What ``str()`` of an integer writes is an index, signed or not."""
        assert resolve_expressions({"xs": list("abcdefghijk"), "v": "${" + spelling + "}"})["v"] == expected

    @pytest.mark.parametrize(
        "segment",
        [
            pytest.param("+1", id="plus"),
            pytest.param(" 1", id="leading-space"),
            pytest.param("1 ", id="trailing-space"),
            pytest.param("1_0", id="underscore"),
            pytest.param("01", id="leading-zero"),
            pytest.param("-0", id="negative-zero"),
            pytest.param("\u0661", id="non-ascii-digit"),
        ],
    )
    def test_any_other_spelling_is_no_index(self, segment: str) -> None:
        """The miss names the segment as written, a constant subscript or a computed one."""
        message = rf"Field 'xs\.{re.escape(segment)}' not found: '{re.escape(segment)}' is not a valid index"
        with pytest.raises(MissingReferenceError, match=message):
            resolve_expressions({"xs": list("abcdefghijk"), "v": "${xs['" + segment + "']}"})
        with pytest.raises(MissingReferenceError, match=message):
            resolve_expressions({"xs": list("abcdefghijk"), "k": segment, "v": "${xs[k]}"})

    def test_a_node_anchor_reads_no_other_spelling(self) -> None:
        """The relative spelling walks the same step."""
        with pytest.raises(MissingReferenceError, match=r"'\+1' is not a valid index"):
            resolve_expressions({"xs": ["a", "b"], "c": {"v": "${..xs['+1']}"}})


class TestAnIntegerKeyIsReachedByItsDigits:
    """A segment spelling an integer reaches a dict key equal to it where no text key is spelled so (BUG-311).

    The one walk reaches it, so the dependency graph names the position the scan names and the
    reference waits for exactly the expressions it reads, never for a base read whole.
    """

    @pytest.mark.parametrize(
        ("data", "path", "expected"),
        [
            pytest.param({"x": 1, "a": {0: {"q": "${a[0].p}", "p": "${x}"}}}, ("a", 0, "q"), 1, id="sibling-after"),
            pytest.param({"q": "${a[0].p}", "x": 1, "a": {0: {"p": "${x}"}}}, ("q",), 1, id="from-outside"),
            pytest.param({"x": 1, "m": {1: "${m[0]}", 0: "${x}"}}, ("m", 1), 1, id="inside-the-base"),
            pytest.param({"x": 1, "m": {1: "${.[0]}", 0: "${x}"}}, ("m", 1), 1, id="node-anchor"),
            pytest.param({"q": "${::[0]}", 0: "${x}", "x": 1}, ("q",), 1, id="root-key"),
            pytest.param({"q": "${m[0].upper()}", "m": {0: "${t}"}, "t": "ab"}, ("q",), "AB", id="method-receiver"),
            pytest.param({"q": "${m[-1]}", "x": 1, "m": {-1: "${x}"}}, ("q",), 1, id="negative-key"),
            pytest.param({"q": "${m[1]}", "m": {True: "${x}"}, "x": 1}, ("q",), 1, id="bool-key"),
            pytest.param({"q": "${m[1]}", "m": {1.0: "${x}"}, "x": 1}, ("q",), 1, id="float-key"),
            pytest.param({"q": "${m['0']}", "m": {0: "${x}"}, "x": 1}, ("q",), 1, id="string-subscript"),
            pytest.param({"k": "0", "q": "${m[k]}", "m": {0: "${x}"}, "x": 1}, ("q",), 1, id="computed-text"),
            pytest.param({"q": "${key(a[0].p)}", "a": {0: {"p": 1}}}, ("q",), "p", id="key-through-it"),
        ],
    )
    def test_the_reference_reads_the_resolved_value(
        self,
        data: MergeDict,
        path: tuple[Any, ...],
        expected: object,
    ) -> None:
        """Whatever the order of the keys, the expression the reference reads has resolved first."""
        node: Any = resolve_expressions(data)
        for segment in path:
            node = node[segment]
        assert node == expected

    def test_a_reference_to_an_ancestor_through_it_is_a_cycle(self) -> None:
        """``m[0]`` holds ``m[0].b`` itself, as ``svc`` holds ``svc.a``."""
        with pytest.raises(CircularReferenceError, match=r"m\.0\.b"):
            resolve_expressions({"m": {0: {"a": 1, "b": "${m[0]}"}}})

    @pytest.mark.parametrize(
        ("m", "expr", "keys"),
        [
            pytest.param({"0": "t", 0: "i"}, "${m[0]}", "'0' could be either the key '0' or the key 0", id="int"),
            pytest.param({0: "i", "0": "t"}, "${m['0']}", "'0' could be either the key '0' or the key 0", id="text"),
            pytest.param(
                {"1": "t", True: "b"},
                "${m[1]}",
                "'1' could be either the key '1' or the key True",
                id="bool",
            ),
            pytest.param({"0": "t", 0: "i"}, "${key(m[0])}", "'0' could be either the key '0' or the key 0", id="key"),
            pytest.param({"0": "t", 0: "i"}, "${m[k]}", "'0' could be either the key '0' or the key 0", id="computed"),
        ],
    )
    def test_a_dict_holding_both_spellings_is_ambiguous(self, m: dict, expr: str, keys: str) -> None:
        """A segment that could name either entry reads neither, whichever way it is spelled."""
        message = rf"Field 'm\.(0|1)' is ambiguous: {re.escape(keys)}$"
        with pytest.raises(MissingReferenceError, match=message):
            resolve_expressions({"m": m, "k": 0, "q": expr})

    def test_a_text_key_spelled_so_is_still_read(self) -> None:
        """Only a key no text spells is reached by its digits."""
        assert resolve_expressions({"m": {"0": "t", 1: "i"}, "q": "${m[0]}"})["q"] == "t"

    @pytest.mark.parametrize("key", [date(2020, 1, 1), (1, 2), None], ids=["date", "tuple", "none"])
    def test_a_key_no_text_spells_is_walked_past(self, key: object) -> None:
        """A key that is no text spells no index, so the walk reaches what it holds."""
        resolved = resolve_expressions({"x": 1, "m": {key: {"a": "${x}"}}, "q": "${m}"})
        assert resolved["m"][key] == {"a": 1}
        assert resolved["q"] == {key: {"a": 1}}

    @pytest.mark.parametrize("expr", ["${a.nope}", "${a['nope']}", "${a.p.x}", "${xs[5]}", "${a[0]}"])
    def test_a_miss_inside_a_container_reads_no_base(self, expr: str) -> None:
        """No subscript of a dict or a list answers what the walk did not, so the base is never read whole."""
        seen: list[tuple[Any, ...]] = []

        def read(_data: MergeDict, path: Any, value: Any) -> Any:
            seen.append(tuple(path))
            return value

        with pytest.raises(MissingReferenceError, match="not found"):
            resolve_expressions({"q": expr, "a": {"p": {"y": "${y}"}}, "xs": ["${y}"], "y": 1}, read=read)
        assert seen == []


class TestAMissOffAValueNoPathNames:
    """A subscript no config path answers misses with the key it looked for (BUG-134).

    A base not rooted at a name, or a key that spells no segment, has no field to name, so
    the miss stays an ``ExpressionEvalError`` quoting the expression as written.
    """

    @pytest.mark.parametrize(
        ("value", "expr", "detail"),
        [
            pytest.param("${(a if c else a)['x']}", "${(a if c else a)['x']}", "key 'x' not found", id="subscript"),
            pytest.param("${(a if c else a).x}", "${(a if c else a).x}", "key 'x' not found", id="dot"),
            pytest.param("${m[f]}", "${m[f]}", "key False not found", id="key-that-spells-no-segment"),
            pytest.param("${(xs if c else xs)[5]}", "${(xs if c else xs)[5]}", "index 5 out of range", id="index"),
            pytest.param("<${(a if c else a).x}>", "${(a if c else a).x}", "key 'x' not found", id="interpolated"),
        ],
    )
    def test_the_miss_names_the_key(self, value: str, expr: str, detail: str) -> None:
        """The message says what was not found, not Python's bare ``KeyError`` repr."""
        data = {"a": {"y": 1}, "c": True, "m": {True: 1}, "f": False, "xs": [1], "v": value}
        with pytest.raises(ExpressionEvalError, match=re.escape(f"Error in expression {expr!r}: {detail}") + "$"):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            pytest.param({"n": 3, "v": "${(n if c else n)[0]}"}, "is not subscriptable", id="not-subscriptable"),
            pytest.param({"s": "ab", "v": "${(s if c else s)['x']}"}, "indices must be integers", id="wrong-key-type"),
        ],
    )
    def test_any_other_failure_keeps_python_s_message(self, data: dict, message: str) -> None:
        """Only a miss is reworded: a value that cannot be indexed so says."""
        with pytest.raises(ExpressionEvalError, match=message):
            resolve_expressions({"c": True, **data})

    def test_a_miss_inside_the_base_is_still_the_field_it_names(self) -> None:
        """A path inside the base misses as that path, before the subscript is tried."""
        with pytest.raises(MissingReferenceError, match=r"Field 'b' not found in configuration"):
            resolve_expressions({"c": True, "v": "${(b if c else b)['x']}"})


class TestAnEvaluationFailureNamesItsExpression:
    """Every failure evaluation raises quotes the expression that failed (BUG-135).

    An operator and a call used to raise Python's bare text, while a unary operator and a
    comparison named the expression: one wrapper, ``_eval_expr``, now words them all.
    """

    @pytest.mark.parametrize(
        ("value", "expr", "detail"),
        [
            pytest.param("${b / 0}", "${b / 0}", "division by zero", id="binary-operator"),
            pytest.param("${s.strip(1)}", "${s.strip(1)}", "strip arg must be None or str", id="method-call"),
            pytest.param("${int(s)}", "${int(s)}", "invalid literal for int() with base 10: 'x'", id="function-call"),
            pytest.param("${-s}", "${-s}", "bad operand type for unary -: 'str'", id="unary-operator"),
            pytest.param("<${b / 0}>", "${b / 0}", "division by zero", id="interpolated"),
        ],
    )
    def test_the_message_quotes_the_expression(self, value: str, expr: str, detail: str) -> None:
        """The detail is Python's own, prefixed by the expression as written."""
        with pytest.raises(ExpressionEvalError, match=re.escape(f"Error in expression {expr!r}: {detail}") + "$"):
            resolve_expressions({"b": 1, "s": "x", "v": value})

    def test_the_failure_is_chained_to_python_s_own(self) -> None:
        """The original exception stays reachable as the cause."""
        with pytest.raises(ExpressionEvalError) as info:
            resolve_expressions({"b": 1, "v": "${b / 0}"})
        assert isinstance(info.value.__cause__, ZeroDivisionError)

    @pytest.mark.parametrize(
        ("expr", "detail"),
        [
            pytest.param("${d ** 10 ** 9}", "decimal.Overflow", id="decimal-overflow"),
            pytest.param("${d / 0}", "decimal.DivisionByZero", id="decimal-division-by-zero"),
            pytest.param("${d * 0 / 0}", "decimal.InvalidOperation (DivisionUndefined)", id="decimal-signal"),
            pytest.param("${f ** 10000}", f"OverflowError: {os.strerror(errno.ERANGE)}", id="float-overflow"),
        ],
    )
    def test_a_failure_whose_text_names_no_cause_names_its_exception(self, expr: str, detail: str) -> None:
        """A decimal signal's list of classes and a float overflow's errno tuple read as the exception (BUG-247).

        The overflow's text is the C library's ``strerror(ERANGE)``, which glibc spells differently from Windows.
        """
        with pytest.raises(ExpressionEvalError, match=re.escape(f"Error in expression {expr!r}: {detail}") + "$"):
            resolve_expressions({"d": Decimal("1.1"), "f": 2.0, "v": expr})


class TestARefusalNamesItsExpression:
    """Every refusal quotes the expression it refuses, as a runtime failure does (BUG-143).

    Only a body that did not parse used to quote anything, and then its bare body: a
    disallowed construct or call named the construct alone, and so did a method off a value
    that is no string.
    """

    @pytest.mark.parametrize(
        ("value", "expr", "reason"),
        [
            pytest.param("${s[0:1]}", "${s[0:1]}", "Disallowed construct: Slice", id="construct"),
            pytest.param(
                "${s.upper() + eval('1')}",
                "${s.upper() + eval('1')}",
                "Function 'eval' is not allowed",
                id="function",
            ),
            pytest.param("${s.title()}", "${s.title()}", "Method 'title' is not allowed", id="method-name"),
            pytest.param("${s[0]()}", "${s[0]()}", "Indirect function calls are not allowed", id="indirect-call"),
            pytest.param(
                "${s.__class__}",
                "${s.__class__}",
                "Access to dunder attribute '__class__' is not allowed",
                id="dunder",
            ),
            pytest.param("${s.upper(}", "${s.upper(}", "Invalid syntax", id="syntax"),
            pytest.param("<${s} ${s[0:1]}>", "${s[0:1]}", "Disallowed construct: Slice", id="interpolated"),
            pytest.param(
                "${n.upper()}",
                "${n.upper()}",
                "Method 'upper' is called on int 1; it is allowed only on a string",
                id="receiver",
            ),
            pytest.param(
                "<${n.upper()}>",
                "${n.upper()}",
                "Method 'upper' is called on int 1; it is allowed only on a string",
                id="interpolated-receiver",
            ),
        ],
    )
    def test_the_message_quotes_the_expression(self, value: str, expr: str, reason: str) -> None:
        """The reason follows the expression as written, worded as a runtime failure is."""
        with pytest.raises(
            UnsafeExpressionError,
            match="^" + re.escape(f"Error in expression {expr!r}: {reason}") + "$",
        ):
            resolve_expressions({"n": 1, "s": "x", "v": value})

    def test_a_normalized_name_quotes_the_expression(self) -> None:
        """The NFKC refusal quotes the ``${...}`` it sits in, not its bare body."""
        with pytest.raises(
            UnsafeExpressionError,
            match=r"^Error in expression '\$\{ﬁle\}': Name 'ﬁle' reads as 'file', as Python",
        ):
            resolve_expressions({"file": 1, "v": "<${ﬁle}>"})

    def test_a_syntax_refusal_is_chained_to_python_s_own(self) -> None:
        """The parser's ``SyntaxError`` stays reachable as the cause."""
        with pytest.raises(UnsafeExpressionError) as info:
            resolve_expressions({"v": "${s.upper(}"})
        assert isinstance(info.value.__cause__, SyntaxError)


class TestABodyTooDeepToParse:
    """A body Python's parser gives up on is refused as one that does not parse (BUG-137).

    On a deeply nested body the parser raises a ``RecursionError`` or a ``MemoryError``, not a
    ``SyntaxError``; which one depends on the depth and the Python version.
    """

    TOO_DEEP = "-" * 100_000 + "a"

    def test_validation_refuses_it_as_written(self) -> None:
        """``resolve()`` raises the library's own error, quoting the expression."""
        with pytest.raises(UnsafeExpressionError, match=r"^Error in expression '\$\{---") as info:
            resolve_expressions({"a": 1, "v": "${" + self.TOO_DEEP + "}"})
        assert str(info.value).endswith("-a}': Too deeply nested to parse")

    def test_it_contributes_no_reference(self) -> None:
        """Reference extraction skips it, as any body that does not parse."""
        assert _extract_references("${" + self.TOO_DEEP + "} ${b}") == {("b",)}

    def test_mounting_leaves_it_as_written(self) -> None:
        """Mounting prefixes what parses and leaves the rest for validation to refuse."""
        value = "${" + self.TOO_DEEP + "} ${a}"
        assert prefix_references({"v": value}, ("db",)) == {"v": "${" + self.TOO_DEEP + "} ${db.a}"}

    @pytest.mark.parametrize("error", [RecursionError, MemoryError])
    def test_either_give_up_is_a_syntax_error(self, error: type[Exception], monkeypatch: pytest.MonkeyPatch) -> None:
        """Python 3.14 raises only ``MemoryError`` on a unary chain, so the other is forced here."""
        body = f"{error.__name__} + 1"  # a body no other test caches
        parse = ast.parse

        def give_up(source: str, *args: Any, **kwargs: Any) -> ast.AST:
            if source == body:
                raise error
            return parse(source, *args, **kwargs)

        monkeypatch.setattr(ast, "parse", give_up)
        with pytest.raises(SyntaxError):
            _parse_expression(body)


class TestABodyNestedPastTheBoundDoesNotParse:
    """A body nesting over 100 expression levels is refused as one that does not parse (BUG-145).

    Python's parser accepts a few hundred levels, but every walker after it recurses in Python
    (reference collection, the transformers, ``copy.deepcopy``, ``ast.unparse``, the
    evaluator), so such a body reached ``resolve()`` and a mounting ``merge()`` as a raw
    ``RecursionError``.
    """

    SHAPES: ClassVar[dict[str, Callable[[int], str]]] = {
        "unary": lambda n: "-" * (n - 1) + "a",
        "sum": lambda n: "+".join(["a"] * n),
        "conditional": lambda n: "a if c else " * (n - 1) + "a",
    }

    @pytest.mark.parametrize("shape", SHAPES)
    def test_one_hundred_levels_resolve(self, shape: str) -> None:
        """The bound refuses only what is deeper."""
        resolve_expressions({"a": 1, "c": True, "v": "${" + self.SHAPES[shape](100) + "}"})

    @pytest.mark.parametrize("shape", SHAPES)
    @pytest.mark.parametrize("depth", [101, 500, 1000])
    def test_a_deeper_body_is_refused_as_written(self, shape: str, depth: int) -> None:
        """Refused at validation whatever its depth, never a ``RecursionError``."""
        with pytest.raises(UnsafeExpressionError, match=r"Too deeply nested to parse$"):
            resolve_expressions({"a": 1, "c": True, "v": "${" + self.SHAPES[shape](depth) + "}"})

    def test_it_contributes_no_reference(self) -> None:
        """Reference extraction skips it, as any body that does not parse."""
        assert _extract_references("${" + self.SHAPES["sum"](101) + "} ${b}") == {("b",)}


class TestEscapeExpressions:
    """A string escaped by ``escape_expressions`` resolves back to itself, byte for byte.

    A field default enters the data a reference reads as a literal, whatever ``${...}`` it
    holds: resolution must give back the text the class declared.
    """

    @pytest.mark.parametrize(
        "text",
        [
            "${x}",
            "$${x}",
            "$$${x}",
            "a ${x} b $${y} c",
            "${}",
            "$${}",
            "${'a",
            "${a + '}'}",
            "$",
            "$$",
            "{x}",
            "plain",
            "${x}${y}",
            "a$${x}",
        ],
    )
    def test_resolution_gives_the_text_back(self, text: str) -> None:
        """Each spelling, expression or escape or neither, resolves to what it was."""
        assert resolve_expressions({"s": escape_expressions(text)})["s"] == text

    @given(st.text(alphabet="${}'\" ax", max_size=24))
    def test_any_text_resolves_back(self, text: str) -> None:
        """No arrangement of dollars, braces and quotes escapes the escape."""
        assert resolve_expressions({"s": escape_expressions(text)})["s"] == text

    def test_an_escaped_string_reads_no_reference(self) -> None:
        """An escaped expression names no field, so nothing is missing from the data."""
        assert resolve_expressions({"s": escape_expressions("${missing.path}")}) == {"s": "${missing.path}"}

    def test_text_with_nothing_to_escape_is_handed_back(self) -> None:
        """An argv token stays the token it is, which a union reads by its type (BUG-326)."""
        token = _StrToken("5")
        assert escape_expressions(token) is token


class TestEscapeData:
    """``escape_data`` spells each string value so that resolution gives it back, copying only what it rewrites."""

    def test_each_string_value_is_escaped_and_no_key(self) -> None:
        """Values of dicts and items of lists are escaped; keys are left as written."""
        data = {"${k}": ["${x}", {"a": "$${y}"}], "n": 1}
        assert escape_data(data) == {"${k}": ["$${x}", {"a": "$$${y}"}], "n": 1}

    def test_a_part_with_nothing_to_escape_is_shared(self) -> None:
        """A container holding no text to escape is handed back itself, tokens kept."""
        untouched = {"a": [_StrToken("5"), 1]}
        data = {"untouched": untouched, "s": "${x}"}
        escaped = escape_data(data)
        assert escaped["untouched"] is untouched
        assert escape_data(untouched) is untouched

    @given(st.recursive(st.text(alphabet="${}ax", max_size=8), lambda c: st.lists(c) | st.dictionaries(st.text(), c)))
    def test_unescape_data_reads_it_back(self, data: Any) -> None:
        """``unescape_data`` is its inverse, the reading resolution gives a dict holding no expression."""
        assert unescape_data(escape_data(data)) == data


class TestUnescapeData:
    """``unescape_data`` reads each escape as its text, and refuses a ``${...}``, which it does not evaluate."""

    def test_an_escape_is_read_as_resolution_reads_it(self) -> None:
        """The escape loses one ``$``, as resolution's interpolation takes it off."""
        data = {"s": "a $${x} b", "l": ["$$${y}"], "${k}": "plain"}
        assert unescape_data(data) == resolve_expressions(data) == {"s": "a ${x} b", "l": ["$${y}"], "${k}": "plain"}

    def test_a_part_with_nothing_to_read_is_shared(self) -> None:
        """A container holding no escape is handed back itself, tokens kept."""
        untouched = {"a": [_StrToken("5")]}
        assert unescape_data({"u": untouched, "s": "$${x}"})["u"] is untouched

    def test_an_expression_is_refused_at_its_position(self) -> None:
        """The position is spelled as construction spells a field."""
        with pytest.raises(ConfargError, match=r"^The value at 'a\.l\[1\]' holds the expression \$\{x \+ 1\}"):
            unescape_data({"a": {"l": ["ok", "at ${x + 1}"]}})


class TestKeyReadsAPosition:
    """``key(p)`` is the key the path ``p`` is filed under, never the value it holds."""

    @pytest.mark.parametrize(
        ("data", "path", "expected"),
        [
            pytest.param({"foo": {"web": {"name": "${key(.)}"}}}, ("foo", "web", "name"), "web", id="dict-entry"),
            pytest.param({"foo": {"web": {"name": "${key(..)}"}}}, ("foo", "web", "name"), "foo", id="two-dots"),
            pytest.param({"xs": [{"i": "a"}, {"i": "${key(.)}"}]}, ("xs", 1, "i"), 1, id="list-position-is-an-int"),
            pytest.param({"xs": [1, 2], "n": "${key(xs[-1])}"}, ("n",), 1, id="negative-index-normalized"),
            pytest.param({"a": {"v": "${key(::a)}"}}, ("a", "v"), "a", id="root-path"),
            pytest.param({"svc": {"web-1": {"n": "${key(.)}"}}}, ("svc", "web-1", "n"), "web-1", id="no-identifier"),
            pytest.param({"h.com": {"n": "${key(.)}"}}, ("h.com", "n"), "h.com", id="key-holding-a-dot"),
            pytest.param({"m": {0: {"n": "${key(.)}"}}}, ("m", 0, "n"), 0, id="yaml-integer-key"),
            pytest.param({"a": {"v": "https://${key(.)}/"}}, ("a", "v"), "https://a/", id="interpolation"),
        ],
    )
    def test_key(self, data: MergeDict, path: tuple[Any, ...], expected: object) -> None:
        """A dict key is itself, a list element's key its position."""
        node: Any = resolve_expressions(data)
        for segment in path:
            node = node[segment]
        assert node == expected

    def test_the_value_is_no_dependency(self) -> None:
        """Reading ``.`` would be the cycle it holds; reading where it is is none."""
        assert _extract_references("${key(.)}", ("foo", "web", "name")) == set()
        data = {"a": {"x": "${key(.)}", "y": "${.x}"}}
        assert resolve_expressions(data) == {"a": {"x": "a", "y": "a"}}

    def test_a_key_named_key_is_still_read(self) -> None:
        """``key`` is a function only as a callee."""
        assert resolve_expressions({"key": 3, "v": "${str(key) + key(key)}"}) == {"key": 3, "v": "3key"}

    def test_an_absent_key_named_key_hints_at_the_call(self) -> None:
        """``${key}`` with no key ``key`` says how the function is spelled."""
        with pytest.raises(MissingReferenceError, match=r"'key' is a function only when called, as in key\(\.\.\.\)"):
            resolve_expressions({"v": "${key}"})

    @pytest.mark.parametrize(
        ("body", "reason"),
        [
            pytest.param("key()", "takes exactly one argument", id="no-argument"),
            pytest.param("key(a, b)", "takes exactly one argument", id="two-arguments"),
            pytest.param("key(p=a)", "takes exactly one argument", id="keyword"),
            pytest.param("key(a + 1)", "takes a path", id="operand"),
            pytest.param("key(svc[k])", "takes a path", id="computed-subscript"),
            pytest.param("key('a')", "takes a path", id="constant"),
        ],
    )
    def test_an_argument_spelling_no_path_is_refused(self, body: str, reason: str) -> None:
        """The argument is never evaluated, so it must spell a path."""
        with pytest.raises(_RefusedError, match=reason):
            _validate_ast(body)

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param({"v": "${key(::)}"}, id="root-marker"),
            pytest.param({"v": "${key(.)}"}, id="dot-run-up-to-the-root"),
        ],
    )
    def test_the_root_has_no_key(self, data: MergeDict) -> None:
        """The configuration root is filed under nothing."""
        with pytest.raises(ExpressionEvalError, match=r"the configuration root has no key"):
            resolve_expressions(data)

    def test_an_item_a_pending_op_holds_has_no_key(self) -> None:
        """An appended item's position is only known once construction applies the op."""
        with pytest.raises(ExpressionEvalError, match=r"held by a pending list op, and has no key"):
            resolve_expressions({"xs": {ListOp.APPEND: [{"i": "${key(.)}"}]}})

    def test_a_pending_op_has_no_key(self) -> None:
        """The op is no key of the data, so the dots climbing to it name none."""
        with pytest.raises(ExpressionEvalError, match=r"held by a pending list op, and has no key"):
            resolve_expressions({"xs": {ListOp.APPEND: [{"i": "${key(..)}"}]}})

    def test_a_path_reaching_nothing_is_a_missing_field(self) -> None:
        """The miss names the whole path, as a read of it would."""
        with pytest.raises(MissingReferenceError, match=r"Field 'foo\.nope' not found"):
            resolve_expressions({"foo": {}, "v": "${key(foo.nope)}"})

    def test_prefixing_keeps_the_key(self) -> None:
        """A mounted fragment's bare path is prefixed, its last segment kept; a dot run is left alone."""
        assert _prefix_content("key(foo)", ("sub",)) == "key(sub.foo)"
        assert _prefix_content("key(.)", ("sub",)) == "key(.)"


class TestAComputedValueIsBounded:
    """Every value an expression computes is bounded, and so is their total (BUG-146).

    A value a few characters long could stall the host: ``${10 ** 10 ** 7}`` took 17 s, and
    ``'ab' * 10 ** 8`` allocated 200 MB. A result too large is refused before it is computed
    wherever computing it is the cost, and measured once computed everywhere else.
    """

    S = "a" * 10_000

    @pytest.mark.parametrize(
        ("data", "size"),
        [
            ({"v": "${10 ** 10 ** 7}"}, "digits"),
            ({"v": "${10 ** 4300}"}, "digits"),
            ({"v": "${'ab' * 10 ** 7}"}, "characters"),
            ({"v": "${10 ** 7 * 'ab'}"}, "characters"),
            ({"v": "${'a' * 1000001}"}, "characters"),
            ({"xs": [1, 2], "v": "${xs * 10 ** 7}"}, "items"),
            ({"v": "${'%0100000000d' % 1}"}, "characters"),
            ({"v": "${'%.*f' % xs}", "xs": (100_000_000, 1.0)}, "characters"),
            ({"s": S, "v": "${s.replace('', s)}"}, "characters"),
            ({"s": "a " * 5_000, "v": "${(s * 200).join(s.split())}"}, "characters"),
        ],
        ids=[
            "pow",
            "pow-just-over",
            "repeat",
            "repeat-reversed",
            "repeat-just-over",
            "list",
            "width",
            "star-precision",
            "replace",
            "join",
        ],
    )
    def test_a_result_over_its_cap_is_refused(self, data: dict[str, Any], size: str) -> None:
        """Refused as unsafe, naming the size and the limit, before the value is built."""
        with pytest.raises(UnsafeExpressionError, match=f"over the limit of [0-9]+ {size}"):
            resolve_expressions(data)

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("10 ** 4299", 10**4299),
            ("len('a' * 1000000)", 1_000_000),
            ("'%04d' % 7", "0007"),
            ("'%-6s|' % 'ab'", "ab    |"),
            ("'abc'.replace('b', 'xyz')", "axyzc"),
            ("','.join('abc')", "a,b,c"),
        ],
        ids=["pow-at-cap", "repeat-at-cap", "zero-pad", "pad-left", "replace", "join"],
    )
    def test_a_result_at_its_cap_computes(self, body: str, expected: Any) -> None:
        """The caps refuse only what exceeds them."""
        assert resolve_expressions({"v": "${" + body + "}"})["v"] == expected

    def test_a_doubling_chain_is_refused_at_the_step_past_the_cap(self) -> None:
        """Each key doubles the one before, by ``+`` or by interpolation; the chain stops at the cap."""
        for spell in ("${{k{0} + k{0}}}", "${{k{0}}}${{k{0}}}"):
            data: dict[str, Any] = {"k0": "x" * 10}
            data.update({f"k{i}": spell.format(i - 1) for i in range(1, 24)})
            with pytest.raises(UnsafeExpressionError, match="over the limit of 1000000 characters"):
                resolve_expressions(data)

    def test_a_squaring_chain_is_refused_at_the_step_past_the_cap(self) -> None:
        """An int squared key after key reaches the digit cap in a few steps, never minutes."""
        data: dict[str, Any] = {"k0": "${10 ** 1000}"}
        data.update({f"k{i}": f"${{k{i - 1} * k{i - 1}}}" for i in range(1, 14)})
        with pytest.raises(UnsafeExpressionError, match="digits"):
            resolve_expressions(data)

    def test_the_total_over_the_budget_is_refused(self) -> None:
        """Values each under the cap add up: one configuration computes at most 10 000 000 characters."""
        data: dict[str, Any] = {"big": "x" * 999_000}
        data.update({f"k{i}": "${big}y" for i in range(11)})
        with pytest.raises(UnsafeExpressionError, match="over 10000000 characters in total"):
            resolve_expressions(data)

    def test_a_read_costs_nothing(self) -> None:
        """A reference computes nothing: a hundred reads of a large value stay under the budget."""
        data: dict[str, Any] = {"big": "x" * 999_000}
        data.update({f"k{i}": "${big}" for i in range(100)})
        assert resolve_expressions(data)["k99"] == data["big"]

    def test_the_int_cap_follows_the_interpreter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Raised with ``sys.set_int_max_str_digits``; unlimited, the length cap bounds the digits instead."""
        monkeypatch.setattr(sys, "get_int_max_str_digits", lambda: 10_000)
        assert resolve_expressions({"v": "${10 ** 9999}"})["v"] == 10**9999
        monkeypatch.setattr(sys, "get_int_max_str_digits", lambda: 0)
        with pytest.raises(UnsafeExpressionError, match="over the limit of 1000000 digits"):
            resolve_expressions({"v": "${10 ** 1000000}"})

    def test_an_object_the_application_supplied_computes_with_its_own_operators(self) -> None:
        """A type no source can produce came from the application, and is trusted."""
        assert resolve_expressions({"f": Fraction(1, 3), "v": "${f * 3}"})["v"] == 1


class TestResolutionScalesLinearly:
    """Telling a node of pending list ops costs the same whatever the node holds (BUG-264)."""

    @staticmethod
    def _build_calls(n: int) -> int:
        """Return how many Python functions building *n* references sitting beside the value they read starts."""

        @dataclass
        class Config:
            d: Any = None

        data = {"d": {"host": "h", **{f"r{i}": "${d.host}" for i in range(n)}}}
        calls, raised = count_calls(lambda: confarg.build(Config, data))
        assert raised is None
        return calls

    def test_sibling_references_resolve_in_linear_time(self) -> None:
        """Eight times the references take about eight times as many calls, not sixty-four.

        Calls are counted, not timed, so a loaded machine or ``--cov`` does not fail it (REF-119).

        Each reference's path crosses the dict holding all of them, which a scan of every key
        made quadratic: the ratio was about 47; linear, it is about 8.
        """
        ratio = self._build_calls(3200) / self._build_calls(400)
        assert ratio < 20, f"3200 references took {ratio:.0f} times as many calls as 400"


class TestResolutionCopiesOnlyWhatItWrites:
    """Resolution copies the dicts and lists an expression is written into, nothing else (BUG-284)."""

    def test_a_leaf_beside_an_expression_is_the_callers_own(self) -> None:
        """An object stays the very object handed in, whatever else resolves."""
        client = object()
        resolved = resolve_expressions({"client": client, "name": "app", "label": "${name}"})
        assert resolved["client"] is client

    def test_a_leaf_copy_refuses_is_kept(self) -> None:
        """A lock, which ``copy.deepcopy`` refuses, is handed on as it is."""
        lock = threading.Lock()
        resolved = resolve_expressions({"lock": lock, "name": "app", "label": "${name}"})
        assert resolved["lock"] is lock

    def test_a_container_no_expression_is_written_in_is_the_callers_own(self) -> None:
        """A dict or a list holding no expression is shared, not copied."""
        blob = {"k": [1]}
        items = [object()]
        resolved = resolve_expressions({"blob": blob, "items": items, "name": "app", "label": "${name}"})
        assert resolved["blob"] is blob
        assert resolved["items"] is items

    def test_a_container_an_expression_is_written_in_is_copied(self) -> None:
        """The dicts and lists on an expression's path are new, and the caller's stay as written."""
        client = object()
        data = {"svc": {"client": client, "hosts": ["h", "${svc.client_name}"], "client_name": "c"}}
        resolved = resolve_expressions(data)
        assert resolved["svc"]["hosts"] == ["h", "c"]
        assert data["svc"]["hosts"] == ["h", "${svc.client_name}"]
        assert resolved["svc"] is not data["svc"]
        assert resolved["svc"]["client"] is client

    def test_a_dict_subclass_an_expression_is_written_in_is_copied_as_a_dict(self) -> None:
        """A changed node is rebuilt as a plain dict, as every walker rebuilds one."""
        resolved = resolve_expressions({"name": "app", "blob": OrderedDict(k="${name}")})
        assert type(resolved["blob"]) is dict
        assert resolved["blob"] == {"k": "app"}

    def test_a_part_the_callers_data_shares_resolves_at_each_position(self) -> None:
        """A shared dict holding a relative reference reads from each position it is reached by."""
        shared = {"v": "${..tag}"}
        data = {"a": {"tag": "A", "s": shared}, "b": {"tag": "B", "s": shared}}
        resolved = resolve_expressions(data)
        assert resolved["a"]["s"] == {"v": "A"}
        assert resolved["b"]["s"] == {"v": "B"}
        assert shared == {"v": "${..tag}"}
