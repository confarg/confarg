# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for environment variable parsing: naming, prefix, separator, coercion, indexed collections."""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass as _dc
from dataclasses import field, make_dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional, Union
from uuid import UUID

if TYPE_CHECKING:
    from tests._loaders import ConfargLoader

import pytest

import confarg
from tests.conftest import (
    AppConfig,
    Color,
    Flat,
    WithDefaults,
    make_target,
)

# ---------------------------------------------------------------------------
# Basic env var naming
# ---------------------------------------------------------------------------


class TestEnvNaming:
    """Env var name construction."""

    def test_flat_field_no_prefix(self, loader: ConfargLoader) -> None:
        """Flat field is uppercased with env_prefix="" (no prefix)."""
        result = loader.load(WithDefaults, argv=[], env={"NAME": "hello"}, env_prefix="")
        assert result.name == "hello"

    def test_flat_field_explicit_prefix(self, loader: ConfargLoader) -> None:
        """Env vars are read when an explicit env_prefix is set."""
        result = loader.load(WithDefaults, argv=[], env={"CONFARG_NAME": "hello"}, env_prefix="CONFARG_")
        assert result.name == "hello"

    def test_env_disabled_by_default(self, loader: ConfargLoader) -> None:
        """Env vars are ignored when env_prefix is None (the default)."""
        result = loader.load(WithDefaults, argv=[], env={"NAME": "ignored"})
        assert result.name == "default"

    def test_flat_field_with_prefix(self, loader: ConfargLoader) -> None:
        """Flat field with prefix: PREFIX__FIELD."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP__NAME": "world"}, env_prefix="MYAPP")
        assert result.name == "world"

    def test_nested_field_double_underscore(self, loader: ConfargLoader) -> None:
        """Nested field uses __ as level separator."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={"MYAPP_DB__HOST": "h", "MYAPP_DB__PORT": "1", "MYAPP_DB__NAME": "n"},
            env_prefix="MYAPP_",
        )
        assert result.db.host == "h"

    def test_nested_with_prefix(self, loader: ConfargLoader) -> None:
        """Nested field with prefix: PREFIX__LEVEL__FIELD."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={"APP__DB__HOST": "h", "APP__DB__PORT": "1", "APP__DB__NAME": "n"},
            env_prefix="APP",
        )
        assert result.db.host == "h"


# ---------------------------------------------------------------------------
# Custom separator
# ---------------------------------------------------------------------------


class TestEnvCustomSeparator:
    """Custom env var level separator."""

    def test_single_underscore_separator(self, loader: ConfargLoader) -> None:
        """Use single underscore as separator (less safe but user's choice)."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={"MYAPP_DB_HOST": "h", "MYAPP_DB_PORT": "1", "MYAPP_DB_NAME": "n"},
            env_prefix="MYAPP_",
            env_separator="_",
        )
        assert result.db.host == "h"

    def test_dot_separator(self, loader: ConfargLoader) -> None:
        """Use dot as separator."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={"MYAPP_DB.HOST": "h", "MYAPP_DB.PORT": "1", "MYAPP_DB.NAME": "n"},
            env_prefix="MYAPP_",
            env_separator=".",
        )
        assert result.db.host == "h"

    def test_custom_separator_with_prefix(self, loader: ConfargLoader) -> None:
        """Custom separator combined with prefix."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={"X_DB_HOST": "h", "X_DB_PORT": "1", "X_DB_NAME": "n"},
            env_prefix="X",
            env_separator="_",
        )
        assert result.db.host == "h"


# ---------------------------------------------------------------------------
# Type coercion from env
# ---------------------------------------------------------------------------


class TestEnvCoercion:
    """Env var string-to-type coercion."""

    @pytest.mark.parametrize(
        ("env_key", "env_val", "field", "expected", "target_cls"),
        [
            ("MYAPP_COUNT", "42", "count", 42, None),
            ("MYAPP_RATE", "3.14", "rate", pytest.approx(3.14), None),
            ("MYAPP_LOCATION", "/tmp", "location", Path("/tmp"), make_target("location", Path, default=Path())),
            ("MYAPP_COLOR", "green", "color", Color.GREEN, make_target("color", Color, default=Color.RED)),
        ],
        ids=["int", "float", "path", "enum"],
    )
    def test_type_coercion(self, loader: ConfargLoader, env_key, env_val, field, expected, target_cls) -> None:  # noqa: PLR0913, PLR0917 — pytest parametrize + loader fixture
        """Env var string coerced to the target type."""
        cls = target_cls or WithDefaults
        result = loader.load(cls, argv=[], env={env_key: env_val}, env_prefix="MYAPP_")
        actual = getattr(result, field)
        assert actual == expected

    def test_expression_survives_coercion_to_a_registered_leaf(self, loader: ConfargLoader) -> None:
        """An env expression stays a str through coercion so the resolver can still see it.

        ``Path("${base}/logs")`` coerces *successfully*, so without the explicit
        expression check in ``_try_coerce`` env coercion turned the token into a
        ``Path`` that ``resolve_expressions`` never revisited — leaving a literal
        ``${base}/logs``, while the same value from a config file resolved.
        """
        cls = make_dataclass("WithLeafExpr", [("base", str, "/app"), ("log", Path, Path())])
        merged = loader.merge(
            cls,
            argv=[],
            env={"MYAPP_BASE": "/app", "MYAPP_LOG": "${base}/logs"},
            env_prefix="MYAPP_",
        )
        assert merged["log"] == "${base}/logs"
        assert isinstance(merged["log"], str)
        assert loader.load(
            cls,
            argv=[],
            env={"MYAPP_BASE": "/app", "MYAPP_LOG": "${base}/logs"},
            env_prefix="MYAPP_",
        ).log == Path(
            "/app/logs",
        )

    @pytest.mark.parametrize(
        "env_val",
        ["true", "True", "TRUE", "1", "yes", "on"],
        ids=["true", "True", "TRUE", "1", "yes", "on"],
    )
    def test_bool_true_values(self, loader: ConfargLoader, env_val: str) -> None:
        """Various truthy strings for bool."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": env_val}, env_prefix="MYAPP_")
        assert result.verbose is True, f"Expected True for {env_val!r}"

    @pytest.mark.parametrize(
        "env_val",
        ["false", "False", "FALSE", "0", "no", "off"],
        ids=["false", "False", "FALSE", "0", "no", "off"],
    )
    def test_bool_false_values(self, loader: ConfargLoader, env_val: str) -> None:
        """Various falsy strings for bool."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": env_val}, env_prefix="MYAPP_")
        assert result.verbose is False, f"Expected False for {env_val!r}"

    @pytest.mark.parametrize(
        ("target_cls", "env_val", "expected"),
        [
            (make_target("value", Optional[int], default=None), "99", 99),
            (make_target("value", int | None, default=None), "99", 99),
        ],
        ids=[
            "Optional[int]-value",
            "int|None-value",
        ],
    )
    def test_optional_coercion(self, loader: ConfargLoader, target_cls, env_val: str, expected) -> None:
        """Optional / pipe-none coercion from env var string."""
        result = loader.load(target_cls, argv=[], env={"MYAPP_VALUE": env_val}, env_prefix="MYAPP_")
        assert result.value == expected

    @pytest.mark.parametrize(
        "target_cls",
        [
            make_target("value", Optional[int], default=None),
            make_target("value", int | None, default=None),
        ],
        ids=["Optional[int]", "int|None"],
    )
    def test_optional_int_empty_env_raises(self, loader: ConfargLoader, target_cls) -> None:
        """Empty env VALUE= for int|None raises — use VALUE__NONE= to set None."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="To set this field to None"):
            loader.load(target_cls, argv=[], env={"MYAPP_VALUE": ""}, env_prefix="MYAPP_")

    def test_optional_str_empty_env_is_empty_string(self, loader: ConfargLoader) -> None:
        """Empty env VALUE= gives empty string for str | None, not None."""
        WithOptionalStr = make_target("value", str | None, default=None)
        result = loader.load(WithOptionalStr, argv=[], env={"MYAPP_VALUE": ""}, env_prefix="MYAPP_")
        assert result.value == ""


# ---------------------------------------------------------------------------
# NONE sentinel
# ---------------------------------------------------------------------------


class TestEnvNoneSentinel:
    """Passing 'none' or 'null' as env var value sets Optional fields to None."""

    @pytest.mark.parametrize(
        "target_cls",
        [
            make_target("value", Optional[int], default=99),
            make_target("value", int | None, default=99),
            make_target("value", str | None, default="hello"),
        ],
        ids=["Optional[int]", "int|None", "str|None"],
    )
    def test_none_sentinel_sets_optional_to_none(self, loader: ConfargLoader, target_cls) -> None:
        """Test that 'none' env var value sets an Optional field to None."""
        result = loader.load(target_cls, argv=[], env={"MYAPP_VALUE": "none"}, env_prefix="MYAPP_")
        assert result.value is None

    def test_none_sentinel_case_insensitive(self, loader: ConfargLoader) -> None:
        """Test that 'none'/'None'/'NONE'/'null'/'Null'/'NULL' all set Optional to None."""
        WithOpt = make_target("value", Optional[int], default=99)
        for val in ["none", "None", "NONE", "null", "Null", "NULL"]:
            result = loader.load(WithOpt, argv=[], env={"MYAPP_VALUE": val}, env_prefix="MYAPP_")
            assert result.value is None

    def test_none_sentinel_value_is_ignored(self, loader: ConfargLoader) -> None:
        """'null' is a case-insensitive alias for None alongside 'none'."""
        WithOpt = make_target("value", Optional[int], default=99)
        result = loader.load(WithOpt, argv=[], env={"MYAPP_VALUE": "null"}, env_prefix="MYAPP_")
        assert result.value is None

    def test_none_sentinel_with_prefix(self, loader: ConfargLoader) -> None:
        """Test that none sentinel works when an env_prefix is set."""
        WithOpt = make_target("value", Optional[int], default=99)
        result = loader.load(WithOpt, argv=[], env={"APP__VALUE": "none"}, env_prefix="APP")
        assert result.value is None

    def test_none_sentinel_nested(self, loader: ConfargLoader) -> None:
        """Test that none sentinel works for a nested optional dataclass field."""
        Inner = make_dataclass("Inner", [("x", int, field(default=1))])
        Outer = make_dataclass("Outer", [("inner", Inner | None, field(default=None))])
        result: Any = loader.load(Outer, argv=[], env={"MYAPP_INNER": "none"}, env_prefix="MYAPP_")
        assert result.inner is None


# ---------------------------------------------------------------------------
# Indexed collections from env
# ---------------------------------------------------------------------------


class TestEnvIndexedCollections:
    """Indexed collection items from env vars."""

    @pytest.mark.parametrize(
        ("target_cls", "env", "field", "expected"),
        [
            (
                make_target("items", list[int], default_factory=list),
                {"MYAPP_ITEMS__0": "10", "MYAPP_ITEMS__1": "20"},
                "items",
                [10, 20],
            ),
            (
                make_target("tags", set[str], default_factory=set),
                {"MYAPP_TAGS__0": "a", "MYAPP_TAGS__1": "b"},
                "tags",
                {"a", "b"},
            ),
            (
                make_target("metadata", dict[str, int], default_factory=dict),
                {"MYAPP_METADATA__x": "1", "MYAPP_METADATA__y": "2"},
                "metadata",
                {"x": 1, "y": 2},
            ),
        ],
        ids=["list", "set", "dict"],
    )
    def test_indexed_collection(self, loader: ConfargLoader, target_cls, env, field, expected) -> None:
        """Collection items via indexed/keyed env vars."""
        result = loader.load(target_cls, argv=[], env=env, env_prefix="MYAPP_")
        assert getattr(result, field) == expected

    def test_list_indexed_with_prefix(self, loader: ConfargLoader) -> None:
        """List items with prefix and index."""
        WithList = make_target("items", list[int], default_factory=list)
        result = loader.load(
            WithList,
            argv=[],
            env={"P__ITEMS__0": "1", "P__ITEMS__1": "2"},
            env_prefix="P",
        )
        assert result.items == [1, 2]


# ---------------------------------------------------------------------------
# Env vars ignored when env={}
# ---------------------------------------------------------------------------


class TestEnvDisabled:
    """Env parsing disabled via empty dict."""

    def test_empty_env_ignores_vars(self, loader: ConfargLoader) -> None:
        """Passing env={} means no env vars are read."""
        result = loader.load(WithDefaults, argv=[], env={})
        assert result.name == "default"
        assert result.count == 0


# ---------------------------------------------------------------------------
# Unrecognized env vars
# ---------------------------------------------------------------------------


class TestEnvUnrecognized:
    """Unrecognized env vars emit ConfargWarning and are ignored."""

    def test_extra_env_vars_warn(self, loader: ConfargLoader) -> None:
        """Env vars not matching any field emit ConfargWarning and are ignored."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.load(
                WithDefaults,
                argv=[],
                env={"MYAPP_UNKNOWN": "val", "MYAPP_NAME": "ok"},
                env_prefix="MYAPP_",
            )
        assert result.name == "ok"
        assert len(caught) == 1
        assert issubclass(caught[0].category, confarg.exceptions.ConfargWarning)
        assert "UNKNOWN" in str(caught[0].message)
        assert "unknown" in str(caught[0].message)

    def test_extra_env_vars_with_prefix_warn(self, loader: ConfargLoader) -> None:
        """Only prefixed vars are considered; unrecognised prefixed vars warn."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.load(WithDefaults, argv=[], env={"X__NAME": "ok", "X__BOGUS": "no"}, env_prefix="X")
        assert result.name == "ok"
        assert any(
            "BOGUS" in str(w.message) for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)
        )


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEnvEdgeCases:
    """Edge cases for env var handling."""

    def test_empty_string_value(self, loader: ConfargLoader) -> None:
        """Empty string env var is treated as the value."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP_NAME": ""}, env_prefix="MYAPP_")
        assert result.name == ""

    def test_all_fields_from_env(self, loader: ConfargLoader) -> None:
        """All fields of a flat dataclass from env vars."""
        result = loader.load(
            Flat,
            argv=[],
            env={"MYAPP_NAME": "n", "MYAPP_COUNT": "1", "MYAPP_RATE": "2.0", "MYAPP_VERBOSE": "true"},
            env_prefix="MYAPP_",
        )
        assert result.name == "n"
        assert result.count == 1
        assert result.rate == pytest.approx(2.0)
        assert result.verbose is True

    def test_nested_all_from_env(self, loader: ConfargLoader) -> None:
        """All nested fields from env vars."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={
                "MYAPP_DB__HOST": "h",
                "MYAPP_DB__PORT": "3306",
                "MYAPP_DB__NAME": "db",
                "MYAPP_CACHE__ENABLED": "false",
                "MYAPP_CACHE__TTL": "60",
                "MYAPP_DEBUG": "true",
            },
            env_prefix="MYAPP_",
        )
        assert result.db.host == "h"
        assert result.db.port == 3306
        assert result.cache.enabled is False
        assert result.cache.ttl == 60
        assert result.debug is True


# ---------------------------------------------------------------------------
# JSON values in env vars
# ---------------------------------------------------------------------------


class TestEnvJsonValues:
    """JSON arrays and objects passed as env var values."""

    def test_json_array_for_list(self, loader: ConfargLoader) -> None:
        """A JSON array string is decoded into a list field."""
        WithList = make_target("items", list[int])
        result = loader.load(WithList, argv=[], env={"MYAPP_ITEMS": "[1, 2, 3]"}, env_prefix="MYAPP_")
        assert result.items == [1, 2, 3]

    def test_json_array_for_tuple(self, loader: ConfargLoader) -> None:
        """A JSON array string is decoded into a fixed-length tuple field."""
        WithTuple = make_target("point", tuple[float, float])
        result = loader.load(WithTuple, argv=[], env={"MYAPP_POINT": "[1.5, 2.5]"}, env_prefix="MYAPP_")
        assert result.point == (1.5, 2.5)

    def test_json_array_with_prefix(self, loader: ConfargLoader) -> None:
        """JSON array env var respects env_prefix."""
        WithList = make_target("tags", list[str])
        result = loader.load(WithList, argv=[], env={"APP__TAGS": '["x", "y"]'}, env_prefix="APP")
        assert result.tags == ["x", "y"]

    def test_json_array_wrong_length_raises(self, loader: ConfargLoader) -> None:
        """A JSON array with wrong length raises a TypeCoercionError."""
        WithTuple = make_target("point", tuple[int, int, int])
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="expected 3 elements, got 2"):
            loader.load(WithTuple, argv=[], env={"MYAPP_POINT": "[1, 2]"}, env_prefix="MYAPP_")

    def test_json_array_invalid_json_falls_back_to_string(self, loader: ConfargLoader) -> None:
        """Malformed JSON starting with '[' is treated as a plain string."""
        WithStr = make_target("val", str, default="")
        result = loader.load(WithStr, argv=[], env={"MYAPP_VAL": "[not json"}, env_prefix="MYAPP_")
        assert result.val == "[not json"

    def test_json_object_for_dataclass(self, loader: ConfargLoader) -> None:
        """A JSON object string is decoded into a nested dataclass field."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={
                "MYAPP_DB": '{"host": "localhost", "port": 5432, "name": "mydb"}',
                "MYAPP_CACHE__ENABLED": "true",
                "MYAPP_CACHE__TTL": "60",
            },
            env_prefix="MYAPP_",
        )
        assert result.db.host == "localhost"
        assert result.db.port == 5432
        assert result.db.name == "mydb"

    def test_json_object_with_prefix(self, loader: ConfargLoader) -> None:
        """JSON object env var respects env_prefix."""
        result = loader.load(
            AppConfig,
            argv=[],
            env={
                "APP__DB": '{"host": "h", "port": 1, "name": "n"}',
                "APP__CACHE__ENABLED": "false",
                "APP__CACHE__TTL": "10",
            },
            env_prefix="APP",
        )
        assert result.db.host == "h"
        assert result.db.port == 1

    def test_json_object_for_dict(self, loader: ConfargLoader) -> None:
        """A JSON object string is decoded into a dict field."""
        WithDict = make_target("env", dict[str, str], default_factory=dict)
        result = loader.load(WithDict, argv=[], env={"MYAPP_ENV": '{"a": "b"}'}, env_prefix="MYAPP_")
        assert result.env == {"a": "b"}

    def test_json_object_for_optional_dict(self, loader: ConfargLoader) -> None:
        """An optional dict decodes the whole mapping its non-optional peer decodes."""
        WithOptDict = make_target("env", dict[str, str] | None, default=None)
        result = loader.load(WithOptDict, argv=[], env={"MYAPP_ENV": '{"a": "b"}'}, env_prefix="MYAPP_")
        assert result.env == {"a": "b"}

    def test_json_object_invalid_json_falls_back_to_string(self, loader: ConfargLoader) -> None:
        """Malformed JSON starting with '{' is treated as a plain string."""
        WithStr = make_target("val", str, default="")
        result = loader.load(WithStr, argv=[], env={"MYAPP_VAL": "{not json"}, env_prefix="MYAPP_")
        assert result.val == "{not json"

    def test_json_object_not_parsed_for_str_field(self, loader: ConfargLoader) -> None:
        """A valid JSON object string is stored verbatim in a str field."""
        WithStr = make_target("val", str, default="")
        result = loader.load(WithStr, argv=[], env={"MYAPP_VAL": '{"key":"val"}'}, env_prefix="MYAPP_")
        assert result.val == '{"key":"val"}'

    def test_json_array_not_parsed_for_str_field(self, loader: ConfargLoader) -> None:
        """A valid JSON array string is stored verbatim in a str field."""
        WithStr = make_target("val", str, default="")
        result = loader.load(WithStr, argv=[], env={"MYAPP_VAL": "[1,2,3]"}, env_prefix="MYAPP_")
        assert result.val == "[1,2,3]"


# ---------------------------------------------------------------------------
# env_prefix=None
# ---------------------------------------------------------------------------


class TestEnvPrefixNone:
    """env_prefix=None skips all env var parsing."""

    def test_none_prefix_ignores_env(self, loader: ConfargLoader) -> None:
        """When env_prefix=None no env vars are processed."""
        result = loader.load(
            WithDefaults,
            argv=[],
            env={"NAME": "from_env"},
            env_prefix=None,
        )
        assert result.name == "default"

    def test_none_prefix_no_warnings(self, loader: ConfargLoader) -> None:
        """env_prefix=None emits no ConfargWarning even with unrecognised vars."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            loader.load(
                WithDefaults,
                argv=[],
                env={"TOTALLY_UNKNOWN": "x"},
                env_prefix=None,
            )
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)


# ---------------------------------------------------------------------------
# ConfargWarning for unrecognised env vars
# ---------------------------------------------------------------------------


class TestConfargWarning:
    """ConfargWarning is emitted for env vars that match the prefix but have no field."""

    def test_typo_in_field_name_warns(self, loader: ConfargLoader) -> None:
        """A prefixed var with an unknown field name emits ConfargWarning."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.load(
                WithDefaults,
                argv=[],
                env={"APP_NAEM": "oops"},
                env_prefix="APP_",
            )
        assert result.name == "default"
        warns = [w for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert len(warns) == 1
        msg = str(warns[0].message)
        assert "APP_NAEM" in msg
        assert "naem" in msg
        assert "name" in msg  # known fields listed

    @pytest.mark.parametrize("var", ["APP_NAEM-", "APP_NAEM__1-"])
    def test_typo_in_deleted_field_name_warns(self, loader: ConfargLoader, var: str) -> None:
        """A delete naming no field is warned about and ignored, as the value variable is (BUG-182)."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(WithDefaults, argv=[], env={var: ""}, env_prefix="APP_")
        assert result == {}
        warns = [w for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert len(warns) == 1
        msg = str(warns[0].message)
        assert repr(var) in msg
        assert "'naem'" in msg

    @pytest.mark.parametrize(
        ("target", "env_prefix", "var"),
        [
            pytest.param(WithDefaults, "APP_", "APP_", id="struct"),
            pytest.param(WithDefaults | AppConfig, "APP_", "APP_", id="union"),
            pytest.param(WithDefaults, "APP", "APP", id="prefix-without-underscore"),
            pytest.param(WithDefaults, "APP", "APP__", id="trailing-separator"),
        ],
    )
    def test_bare_prefix_on_struct_root_warns_with_its_cause(
        self,
        loader: ConfargLoader,
        target: Any,
        env_prefix: str,
        var: str,
    ) -> None:
        """The bare prefix variable on a struct-like root is told why it names nothing (BUG-183).

        It used to be warned about as a failed field lookup of the empty segment (``segment ''
        not found``), where the CLI's bare flag gets the cause, which both now share.
        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(target, argv=[], env={var: "8080"}, env_prefix=env_prefix)
        assert result == {}
        warns = [str(w.message) for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert warns == [
            (
                f"Environment variable {var!r} has no matching field: the bare {env_prefix} variable sets a root"
                f" whole, and this root is set field by field; set one of its fields ({env_prefix}<FIELD>) instead."
                " The variable will be ignored."
            ),
        ]

    @pytest.mark.parametrize(
        ("target", "var", "says"),
        [
            pytest.param(
                list[int],
                "APP_+",
                "the root is set whole, so nothing appends onto it; spell its whole value with APP_JSON",
                id="append-list",
            ),
            pytest.param(
                list[int],
                "APP_-",
                "the root is set whole, so nothing deletes from it; spell its whole value with APP_JSON",
                id="delete-list",
            ),
            pytest.param(
                WithDefaults,
                "APP_+",
                "the root has fields, so nothing appends onto it; append onto one of them (APP_<FIELD>+) instead",
                id="append-struct",
            ),
            pytest.param(
                WithDefaults,
                "APP_-",
                "the root has fields, so nothing deletes from it; delete one of them (APP_<FIELD>-) instead",
                id="delete-struct",
            ),
            pytest.param(
                list[int] | WithDefaults,
                "APP_-",
                "the root is set whole or by field, so nothing deletes from it; delete one of its fields"
                " (APP_<FIELD>-), or spell its whole value with APP_JSON",
                id="delete-mixed",
            ),
        ],
    )
    def test_bare_prefix_with_a_merge_suffix_warns_with_its_cause(
        self,
        loader: ConfargLoader,
        target: Any,
        var: str,
        says: str,
    ) -> None:
        """A merge suffix on the bare prefix variable is warned about as one onto the root (BUG-178).

        The suffix used to read as a segment below the root (``segment '+' is below the list
        root``) or as a field of a struct root, as ``--app+`` was read as a flag outside ``--app``.
        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(target, argv=[], env={var: "1"}, env_prefix="APP_")
        assert result == {}
        warns = [str(w.message) for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert warns == [f"Environment variable {var!r} has no matching field: {says}. The variable will be ignored."]

    def test_correct_field_no_warning(self, loader: ConfargLoader) -> None:
        """A correctly spelled prefixed var produces no warning."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.load(
                WithDefaults,
                argv=[],
                env={"APP_NAME": "hello"},
                env_prefix="APP_",
            )
        assert result.name == "hello"
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)

    def test_warning_is_a_user_warning_subclass(self) -> None:
        """ConfargWarning is a UserWarning so standard warning filters apply."""
        assert issubclass(confarg.exceptions.ConfargWarning, UserWarning)


# ---------------------------------------------------------------------------
# ConfargWarning for plain-class (non-dataclass) and union targets
# ---------------------------------------------------------------------------


class PlainTarget:
    """Plain class (non-dataclass) struct target for env var tests."""

    def __init__(self, host: str = "localhost", port: int = 5432) -> None:
        """Initialize PlainTarget with host and port."""
        self.host = host
        self.port = port


class TestConfargWarningPlainClass:
    """ConfargWarning is emitted for plain-class (non-DC) targets with unknown env vars.

    Plain-class targets trigger recursion in the CLI integration namespace collectors
    (they attempt to recurse into leaf-type fields like ``str``), so these tests use
    the vanilla loader only.
    """

    def test_unknown_field_warns_on_plain_class_target(self) -> None:
        """Unknown env var on a plain-class target emits ConfargWarning.

        Previously the guard used _is_dc which returned False for plain classes,
        so unknown fields were silently accepted instead of triggering a warning.
        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            confarg.load(
                PlainTarget,
                argv=[],
                env={"APP_HOTS": "oops"},  # typo: HOTS instead of HOST
                env_prefix="APP_",
            )
        warns = [w for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert len(warns) == 1
        msg = str(warns[0].message)
        assert "APP_HOTS" in msg
        assert "hots" in msg
        assert "host" in msg  # known fields listed

    def test_valid_field_no_warning_on_plain_class_target(self) -> None:
        """Correctly named env var on a plain-class target produces no warning."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = confarg.load(
                PlainTarget,
                argv=[],
                env={"APP_HOST": "db.local"},
                env_prefix="APP_",
            )
        assert result.host == "db.local"
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)


@_dc
class _DCVariant:
    x: str = ""


class _PlainVariant:
    def __init__(self, y: str = "") -> None:
        self.y = y


class TestConfargWarningUnionWithPlainVariant:
    """Union targets: plain-class variant fields must suppress the warning."""

    def test_field_only_in_plain_variant_no_warning(self) -> None:
        """A field that exists only in the plain-class union variant must not warn.

        Previously only DC variants were checked, so a field exclusive to a plain
        class in the union was falsely treated as unknown and silently dropped.
        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            confarg.merge(
                Union[_DCVariant, _PlainVariant],
                argv=[],
                env={"APP_Y": "hello"},  # 'y' only exists on _PlainVariant
                env_prefix="APP_",
            )
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)

    def test_unknown_field_in_union_warns(self) -> None:
        """An env var matching no variant in the union still warns."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            confarg.merge(
                Union[_DCVariant, _PlainVariant],
                argv=[],
                env={"APP_Z": "oops"},  # 'z' exists in neither variant
                env_prefix="APP_",
            )
        warns = [w for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]
        assert len(warns) == 1
        msg = str(warns[0].message)
        assert "APP_Z" in msg


# ---------------------------------------------------------------------------
# A root-level tag segment is a real member, whatever the root shape
# ---------------------------------------------------------------------------


@_dc
class _EnvTagBase:
    host: str = "localhost"


@_dc
class _EnvTagSub(_EnvTagBase):
    extra: str = "e"


class TestEnvRootTagSegment:
    """A root-level tag segment names a real member, as the CLI and file channels accept it (BUG-90).

    The env channel's first-segment check asked only ``parts[0] in _struct_fields(root)``,
    so the tag — not a field — was warned away and dropped on every struct-walked root,
    while the same configuration built from argv or a file.
    """

    def test_tag_on_registered_leaf_root(
        self,
        loader: ConfargLoader,
    ) -> None:
        """CLASS and HEX build a registered leaf as the root target, with no warning."""
        hex_text = "12345678123456781234567812345678"
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            cfg = loader.load(
                UUID,
                argv=[],
                env={"APP_CLASS": "uuid.UUID", "APP_HEX": hex_text},
                env_prefix="APP_",
            )
        assert cfg == UUID(hex_text)
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)

    def test_tag_on_registered_leaf_root_merges_like_the_repro(
        self,
        loader: ConfargLoader,
    ) -> None:
        """The ticket's repro: env merges to the same dict the CLI channel gives (BUG-90)."""
        hex_text = "12345678123456781234567812345678"
        merged = loader.merge(
            UUID,
            argv=[],
            env={"APP_CLASS": "uuid.UUID", "APP_HEX": hex_text},
            env_prefix="APP_",
        )
        assert merged == {"class": "uuid.UUID", "hex": hex_text}

    def test_tag_on_union_root(self, loader: ConfargLoader) -> None:
        """CLASS reaches the merged dict on a union root, with a variant field beside it."""
        merged = loader.merge(
            Union[_DCVariant, _PlainVariant],
            argv=[],
            env={"APP_CLASS": f"{__name__}._PlainVariant", "APP_Y": "hello"},
            env_prefix="APP_",
        )
        assert merged == {"class": f"{__name__}._PlainVariant", "y": "hello"}

    def test_tag_on_inheritance_dispatch_root(self, loader: ConfargLoader) -> None:
        """CLASS naming a subclass builds the subclass on an inheritance-dispatch root."""
        cfg = loader.load(
            _EnvTagBase,
            argv=[],
            env={"APP_CLASS": f"{__name__}._EnvTagSub", "APP_EXTRA": "x"},
            env_prefix="APP_",
        )
        assert cfg == _EnvTagSub(host="localhost", extra="x")

    def test_subclass_field_on_inheritance_dispatch_root(self, loader: ConfargLoader) -> None:
        """A subclass-only field merges without the unknown-field warning, as the CLI accepts it."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            merged = loader.merge(
                _EnvTagBase,
                argv=[],
                env={"APP_EXTRA": "x"},
                env_prefix="APP_",
            )
        assert merged == {"extra": "x"}
        assert not any(issubclass(w.category, confarg.exceptions.ConfargWarning) for w in caught)


# ---------------------------------------------------------------------------
# Deletion syntax: FIELD- and list index FIELD__N-
# ---------------------------------------------------------------------------


#: The two iteration orders a pair of variables can come in.
_ORDERS = ["as given", "reversed"]


def _ordered(env: dict[str, str], order: str) -> dict[str, str]:
    """Return *env* in *order*: as given, or with its iteration order reversed."""
    return dict(reversed(env.items())) if order == "reversed" else env


@_dc
class _DefaultDb:
    """Database section whose every field has a default."""

    host: str = "dflthost"
    port: int = 0


@_dc
class _WithDefaultDb:
    """Root holding a defaulted struct field."""

    db: _DefaultDb = field(default_factory=_DefaultDb)


class TestEnvDelete:
    """Tests for the env var deletion suffix: FIELD- (dict key) and FIELD__N- (list index)."""

    def test_delete_field_resets_to_default(self, loader: ConfargLoader, tmp_toml) -> None:
        """NAME-=anything removes the name field, letting the default take over."""
        path = tmp_toml("name = 'from_config'\n")
        result = loader.load(
            WithDefaults,
            argv=[],
            env={"MYAPP_NAME-": "anything"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.name == "default"

    def test_delete_required_field_raises(self, loader: ConfargLoader, tmp_toml) -> None:
        """Deleting a required (no-default) field via env var causes MissingFieldError."""
        path = tmp_toml("name = 'from_config'\ncount = 5\nrate = 1.0\nverbose = false\n")
        with pytest.raises(confarg.exceptions.MissingFieldError):
            loader.load(
                Flat,
                argv=[],
                env={"MYAPP_NAME-": "anything"},
                env_prefix="MYAPP_",
                files=[path],
            )

    def test_delete_nested_field(self, loader: ConfargLoader, tmp_toml) -> None:
        """DB__HOST-=anything removes a nested field; raises MissingFieldError if required."""
        path = tmp_toml("[db]\nhost = 'myhost'\nport = 5432\nname = 'mydb'\n")
        with pytest.raises(confarg.exceptions.MissingFieldError):
            loader.load(
                AppConfig,
                argv=[],
                env={"MYAPP_DB__HOST-": "anything"},
                env_prefix="MYAPP_",
                files=[path],
            )

    def test_delete_list_index(self, loader: ConfargLoader, tmp_toml) -> None:
        """ITEMS__1-=anything removes element at original index 1."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        result = loader.load(
            WithList,
            argv=[],
            env={"MYAPP_ITEMS__1-": "anything"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.items == ["a", "c"]

    def test_delete_indices_use_original_positions(self, loader: ConfargLoader, tmp_toml) -> None:
        """ITEMS__1- and ITEMS__2- use original indices (both removed before re-indexing)."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c", "d"]\n')
        result = loader.load(
            WithList,
            argv=[],
            env={"MYAPP_ITEMS__1-": "x", "MYAPP_ITEMS__2-": "x"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.items == ["a", "d"]

    def test_delete_duplicate_index_raises(self, loader: ConfargLoader, tmp_toml) -> None:
        """Two env vars deleting the same list index raises ConfargError."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        with pytest.raises(confarg.exceptions.ConfargError, match=r"[Dd]uplicate"):
            loader.load(
                WithList,
                argv=[],
                env={"MYAPP_ITEMS__1-": "x", "MYAPP_items__1-": "x"},
                env_prefix="MYAPP_",
                files=[path],
            )

    @pytest.mark.parametrize("order", _ORDERS)
    def test_delete_list_index_after_whole_field_delete(self, loader: ConfargLoader, tmp_toml, order: str) -> None:
        """An index delete beside a whole-field delete has no list left to delete from (BUG-116).

        The broader variable applies first, as ``--items- --items.0-``: the whole-field
        delete cuts the field off from the file, so the index delete meets no base list,
        whichever of the two the mapping yields first.  Its descent once read the delete
        sentinel as a dict (BUG-77).
        """
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        env = _ordered({"MYAPP_ITEMS-": "x", "MYAPP_ITEMS__0-": "x"}, order)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="requires a base list"):
            loader.load(WithList, argv=[], env=env, env_prefix="MYAPP_", files=[path])

    @pytest.mark.parametrize("order", _ORDERS)
    def test_index_set_beside_a_whole_field_delete_builds_from_nothing(
        self,
        loader: ConfargLoader,
        tmp_toml,
        order: str,
    ) -> None:
        """An index set beside a whole-field delete builds the list as if no file held it (BUG-116)."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        env = _ordered({"MYAPP_ITEMS-": "x", "MYAPP_ITEMS__0": "x"}, order)
        assert loader.load(WithList, argv=[], env=env, env_prefix="MYAPP_", files=[path]).items == ["x"]

    @pytest.mark.parametrize("order", _ORDERS)
    def test_sub_field_beside_a_whole_struct_delete_keeps_the_delete(
        self,
        loader: ConfargLoader,
        tmp_toml,
        order: str,
    ) -> None:
        """A field set beside a whole-struct delete refines the default, not the file (BUG-116)."""
        path = tmp_toml("[db]\nhost = 'filehost'\nport = 1\n")
        env = _ordered({"MYAPP_DB-": "x", "MYAPP_DB__HOST": "envhost"}, order)
        db = loader.load(_WithDefaultDb, argv=[], env=env, env_prefix="MYAPP_", files=[path]).db
        assert db == _DefaultDb(host="envhost", port=0)

    @pytest.mark.parametrize("order", _ORDERS)
    def test_whole_value_beside_a_sub_path_is_refined_by_it(self, loader: ConfargLoader, order: str) -> None:
        """A sub-path variable refines a whole value set at its parent, in either mapping order (BUG-116)."""
        WithList = make_target("items", list[str], default_factory=list)
        env = _ordered({"MYAPP_ITEMS": '["q", "r"]', "MYAPP_ITEMS__0": "x"}, order)
        assert loader.load(WithList, argv=[], env=env, env_prefix="MYAPP_").items == ["x", "r"]

    @pytest.mark.parametrize("order", _ORDERS)
    def test_json_cast_beside_a_sub_path_is_refined_by_it(self, loader: ConfargLoader, order: str) -> None:
        """A sub-path variable refines a nested ``json`` cast at its parent, in either mapping order (BUG-116)."""
        env = _ordered({"MYAPP_DB__json": '{"host": "h", "port": 1}', "MYAPP_DB__PORT": "2"}, order)
        assert loader.load(_WithDefaultDb, argv=[], env=env, env_prefix="MYAPP_").db == _DefaultDb(host="h", port=2)

    def test_delete_out_of_range_raises(self, loader: ConfargLoader, tmp_toml) -> None:
        """Deleting an out-of-range list index raises ConfargError."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        with pytest.raises(confarg.exceptions.ConfargError):
            loader.load(
                WithList,
                argv=[],
                env={"MYAPP_ITEMS__5-": "x"},
                env_prefix="MYAPP_",
                files=[path],
            )

    def test_negative_index_update(self, loader: ConfargLoader, tmp_toml) -> None:
        """ITEMS__-1=value updates the last element."""
        WithList = make_target("items", list[int], default_factory=list)
        path = tmp_toml("items = [1, 2, 3]\n")
        result = loader.load(
            WithList,
            argv=[],
            env={"MYAPP_ITEMS__-1": "99"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.items == [1, 2, 99]

    def test_negative_index_delete(self, loader: ConfargLoader, tmp_toml) -> None:
        """ITEMS__-1-=anything deletes the last element."""
        WithList = make_target("items", list[str], default_factory=list)
        path = tmp_toml('items = ["a", "b", "c"]\n')
        result = loader.load(
            WithList,
            argv=[],
            env={"MYAPP_ITEMS__-1-": "x"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.items == ["a", "b"]

    def test_delete_of_a_dict_key_spelled_like_an_index_deletes_that_key(self, loader: ConfargLoader, tmp_json) -> None:
        """``D__1-`` deletes the key ``1`` of a dict, as ``D__A-`` deletes ``a`` (BUG-174)."""
        WithMap = make_target("d", dict[str, int], default_factory=dict)
        path = tmp_json('{"d": {"1": 5, "a": 6}}')
        result = loader.load(WithMap, argv=[], env={"MYAPP_D__1-": "x"}, env_prefix="MYAPP_", files=[path])
        assert result.d == {"a": 6}

    def test_index_delete_on_an_any_holding_a_list_removes_the_item(self, loader: ConfargLoader, tmp_json) -> None:
        """Where the type cannot tell, a segment spelling an index is an index delete (BUG-174)."""
        WithAny = make_target("a", Any, default=None)
        path = tmp_json('{"a": [10, 20, 30]}')
        result = loader.load(WithAny, argv=[], env={"MYAPP_A__1-": "x"}, env_prefix="MYAPP_", files=[path])
        assert result.a == [10, 30]

    def test_env_delete_overrides_config(self, loader: ConfargLoader, tmp_toml) -> None:
        """Env deletion (higher priority) wins over a config-file value."""
        path = tmp_toml("name = 'from_config'\n")
        result = loader.load(
            WithDefaults,
            argv=[],
            env={"MYAPP_NAME-": "1"},
            env_prefix="MYAPP_",
            files=[path],
        )
        assert result.name == "default"

    @pytest.mark.parametrize("root_json", ['{"name": "q"}', '{"count": 3}'], ids=["field-in-json", "field-not-in-json"])
    def test_delete_beside_a_root_json_cast_deletes_in_the_files_too(
        self,
        loader: ConfargLoader,
        tmp_toml,
        root_json: str,
    ) -> None:
        """NAME- beside the root JSON cast still deletes the file's name (BUG-186)."""
        path = tmp_toml("name = 'from_config'\n")
        env = {"MYAPP_JSON": root_json, "MYAPP_NAME-": "1"}
        result = loader.load(WithDefaults, argv=[], env=env, env_prefix="MYAPP_", files=[path])
        assert result.name == "default"


@_dc
class _EnvAppendable:
    """A list at the root and one below a dict, a scalar, and the file each starts from."""

    xs: list[int] = field(default_factory=list)
    d: dict[str, list[int]] = field(default_factory=dict)
    name: str = "default"


class TestEnvAppend:
    """A variable whose name ends in ``+`` appends, as the flag of the same path does (FEAT-18).

    The environment had no append: ``APP_XS+`` was warned about as naming no field, while
    ``APP_D__K+`` appended, as its key reached the merge and was read there as a file's ``k+:``
    (BUG-201).
    """

    @pytest.fixture
    def base(self, tmp_yaml) -> Path:
        """A file the variables apply over."""
        return tmp_yaml("xs: [1, 2]\nd: {k: [1]}\n")

    @pytest.mark.parametrize(
        ("name", "value", "flag"),
        [
            pytest.param("APP_XS+", "9", ["--xs+", "9"], id="root-field"),
            pytest.param("APP_D__K+", "9", ["--d.k+", "9"], id="below-a-dict"),
            pytest.param("APP_XS+", "[3, 4]", ["--xs+", "[3, 4]"], id="json-array"),
        ],
    )
    def test_appends_as_its_flag_does(
        self,
        loader: ConfargLoader,
        base: Path,
        name: str,
        value: str,
        flag: list[str],
    ) -> None:
        """The variable merges what the flag of the same path merges, over the file."""
        from_env = loader.load(_EnvAppendable, argv=[], env={name: value}, env_prefix="APP_", files=[base])
        from_cli = loader.load(_EnvAppendable, argv=flag, env={}, files=[base])
        assert from_env == from_cli != loader.load(_EnvAppendable, argv=[], env={}, files=[base])

    @pytest.mark.parametrize("order", ["given", "reversed"])
    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            pytest.param({"APP_XS": "[5]", "APP_XS+": "6"}, [5, 6], id="after-a-whole-value"),
            pytest.param({"APP_XS-": "1", "APP_XS+": "6"}, [6], id="after-a-whole-field-delete"),
        ],
    )
    def test_applies_after_the_other_variables_of_its_path(
        self,
        loader: ConfargLoader,
        base: Path,
        env: dict[str, str],
        expected: list[int],
        order: str,
    ) -> None:
        """An append refines what the path's whole value or delete left, whatever the mapping's order."""
        env = dict(reversed(env.items())) if order == "reversed" else env
        assert loader.load(_EnvAppendable, argv=[], env=env, env_prefix="APP_", files=[base]).xs == expected

    def test_append_to_a_field_holding_no_collection_is_refused(self, loader: ConfargLoader) -> None:
        """A scalar takes no append, from the environment as from argv."""
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape("'APP_NAME+'")):
            loader.load(_EnvAppendable, argv=[], env={"APP_NAME+": "x"}, env_prefix="APP_")

    def test_append_to_an_unknown_field_is_warned_about(self, loader: ConfargLoader) -> None:
        """A first segment naming no field is warned about and ignored, as for any other variable."""
        with pytest.warns(confarg.exceptions.ConfargWarning, match=re.escape("'APP_ZZ+'")):
            result = loader.load(_EnvAppendable, argv=[], env={"APP_ZZ+": "1"}, env_prefix="APP_")
        assert result == _EnvAppendable()

    def test_config_pointer_appends(self, loader: ConfargLoader, base: Path, tmp_yaml) -> None:
        """``CONFIG__XS+`` appends the items a fragment holds, as ``--config.xs+`` does."""
        items = tmp_yaml("- 7\n- 8\n", "items.yaml")
        env = {"APP_CONFIG__XS+": str(items)}
        from_env = loader.load(_EnvAppendable, argv=[], env=env, env_prefix="APP_", files=[base])
        assert from_env.xs == [1, 2, 7, 8]
        assert from_env == loader.load(_EnvAppendable, argv=["--config.xs+", str(items)], env={}, files=[base])

    def test_config_pointer_append_needs_a_field(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``CONFIG+`` names no field to append to, as ``--config+`` does not."""
        items = tmp_yaml("- 7\n", "items.yaml")
        with pytest.raises(confarg.exceptions.ConfargError, match="requires a field path") as exc_info:
            loader.load(_EnvAppendable, argv=[], env={"APP_CONFIG+": str(items)}, env_prefix="APP_")
        assert str(exc_info.value) == (
            "Environment variable 'APP_CONFIG+' requires a field path to append to."
            " Use APP_CONFIG__<FIELD>+=/path/to/file."
        )


@_dc
class _EnvDecodedInto:
    """A scalar, a dict, an ``Any`` and a list, each with a file value below, and a text-or-dict union."""

    name: str = "default"
    d: dict[str, int] = field(default_factory=dict)
    anything: Any = None
    xs: list[int] = field(default_factory=list)
    either: str | dict[str, int] = ""


class TestEnvDecodedValueIsData:
    """A JSON value in the environment is data: its keys never spell a merge op (Q-7, BUG-228)."""

    @pytest.fixture
    def base(self, tmp_yaml) -> Path:
        """The file every variable applies over."""
        return tmp_yaml("name: file\nd: {k: 1}\nxs: [1]\n")

    @pytest.mark.parametrize(
        "env",
        [
            pytest.param({"APP_D": '{"k-": 5, "z+": 6}'}, id="whole-value"),
            pytest.param({"APP_JSON": '{"d": {"k-": 5, "z+": 6}}'}, id="root-cast"),
        ],
    )
    def test_suffixed_keys_are_a_dicts_keys(self, loader: ConfargLoader, base: Path, env: dict[str, str]) -> None:
        """``k-`` and ``z+`` are two more keys of the dict, beside the file's ``k``."""
        result = loader.load(_EnvDecodedInto, argv=[], env=env, env_prefix="APP_", files=[base])
        assert result.d == {"k": 1, "k-": 5, "z+": 6}

    @pytest.mark.parametrize(
        "env",
        [
            pytest.param({"APP_JSON": '{"name-": null}'}, id="root-cast"),
            pytest.param({"APP_JSON": '{"xs+": [9]}'}, id="root-cast-append"),
        ],
    )
    def test_a_suffixed_key_at_the_root_struct_is_an_unknown_field(
        self,
        loader: ConfargLoader,
        base: Path,
        env: dict[str, str],
    ) -> None:
        """The root cast neither deletes the file's ``name`` nor appends to its ``xs`` (BUG-228)."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("Unknown field(s)")):
            loader.load(_EnvDecodedInto, argv=[], env=env, env_prefix="APP_", files=[base])

    @pytest.mark.parametrize(
        ("name", "value", "key"),
        [
            pytest.param("APP_JSON", '{"xs": {"__append__": [9]}}', "__append__", id="op-in-root-cast"),
            pytest.param("APP_D", '{"__base__": 1}', "__base__", id="op-in-whole-value"),
            pytest.param("APP_ANYTHING__JSON", '{"__cast__": "int", "__value__": "5"}', "__cast__", id="pin-in-cast"),
            pytest.param("APP_ANYTHING__JSON", '[{"__include__": "x.yaml"}]', "__include__", id="in-a-list"),
            pytest.param("APP_XS+", '[{"__root__": 1}]', "__root__", id="appended-item"),
        ],
    )
    def test_a_reserved_key_in_a_decoded_value_is_refused(
        self,
        loader: ConfargLoader,
        name: str,
        value: str,
        key: str,
    ) -> None:
        """A key confarg reserves is refused in a value as in a variable's name: only a file writes one."""
        with pytest.raises(
            confarg.exceptions.ConfargError,
            match=re.escape(f"Cannot set {name!r}: {key!r} is a key confarg reserves"),
        ):
            loader.load(_EnvDecodedInto, argv=[], env={name: value}, env_prefix="APP_")

    @pytest.mark.parametrize(
        ("name", "value", "reason"),
        [
            pytest.param(
                "APP_D",
                '{"k": 1, "k": 2}',
                "key 'k' is written twice in the object at 'd'",
                id="whole-value",
            ),
            pytest.param(
                "APP_JSON",
                '{"name": "a", "name": "b"}',
                "key 'name' is written twice in the top-level object",
                id="root-cast",
            ),
            pytest.param(
                "APP_ANYTHING__JSON",
                '{"x": {"k": 1, "k": 1}}',
                "key 'k' is written twice in the object at 'anything.x'",
                id="field-cast",
            ),
            # The environment reads text where a union holding it meets no JSON: the value must not fall back to it.
            pytest.param(
                "APP_EITHER",
                '{"k": 1, "k": 2}',
                "key 'k' is written twice in the object at 'either'",
                id="text-or-dict",
            ),
        ],
    )
    def test_a_key_written_twice_in_a_decoded_value_is_refused(
        self,
        loader: ConfargLoader,
        name: str,
        value: str,
        reason: str,
    ) -> None:
        """A JSON object writing one key twice is refused, never read as text nor kept last (BUG-313)."""
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape(f"Cannot set {name!r}: {reason}.")):
            loader.load(_EnvDecodedInto, argv=[], env={name: value}, env_prefix="APP_")


@_dc
class _EnvSection:
    a: int = 0


@_dc
class _EnvIllFormedInto:
    """Fields taking nothing but an object or a list, unions holding another variant beside one, and lists of items."""

    d: dict[str, int] = field(default_factory=dict)
    sec: _EnvSection = field(default_factory=_EnvSection)
    maybe_d: Optional[dict[str, int]] = None  # the spelling an Optional annotation also takes
    text_or_d: str | dict[str, int] = ""
    int_or_d: int | dict[str, int] = 0
    path_or_d: Path | dict[str, int] = Path()
    ints: list[int] = field(default_factory=list)
    strs: list[str] = field(default_factory=list)
    anys: list[Any] = field(default_factory=list)
    dicts: list[dict[str, int]] = field(default_factory=list)
    pair: tuple[int, int] = (0, 0)
    flag_or_strs: bool | list[str] = False


_OBJECT_ERROR = "Expecting property name enclosed in double quotes: line 1 column 9 (char 8)"
_ARRAY_ERROR = "Expecting value: line 1 column 4 (char 3)"
_WORDS_ERROR = "Expecting value: line 1 column 2 (char 1)"


class TestEnvIllFormedJson:
    """A ``{``/``[``-led variable that is no JSON reads as its flag does (BUG-323)."""

    @pytest.mark.parametrize(
        ("name", "value", "error"),
        [
            pytest.param("APP_D", '{"x": 1,', _OBJECT_ERROR, id="dict"),
            pytest.param("APP_SEC", '{"x": 1,', _OBJECT_ERROR, id="struct"),
            pytest.param("APP_MAYBE_D", '{"x": 1,', _OBJECT_ERROR, id="optional-dict"),
            pytest.param("APP_INTS", "[1,", _ARRAY_ERROR, id="list"),
            pytest.param("APP_STRS", "[a b]", _WORDS_ERROR, id="list-of-text"),
            pytest.param("APP_PAIR", "[1,", _ARRAY_ERROR, id="fixed-length"),
            pytest.param("APP_DICTS+", '{"x": 1,', _OBJECT_ERROR, id="appended-item"),
        ],
    )
    def test_it_is_refused_where_the_type_takes_nothing_else(
        self,
        loader: ConfargLoader,
        name: str,
        value: str,
        error: str,
    ) -> None:
        """The parse proves it wrong, naming the variable as the flag's refusal names the flag."""
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            loader.load(_EnvIllFormedInto, argv=[], env={name: value}, env_prefix="APP_")
        assert str(excinfo.value) == f"Invalid JSON for {name}: {error}"

    def test_a_variant_taking_text_takes_it(self, loader: ConfargLoader) -> None:
        """Construction picks the variant, as it does for any text: a ``str``, a ``Path``."""
        env = {"APP_TEXT_OR_D": '{"x": 1,', "APP_PATH_OR_D": '{"x": 1,'}
        cfg = loader.load(_EnvIllFormedInto, argv=[], env=env, env_prefix="APP_")
        assert cfg.text_or_d == '{"x": 1,'
        assert type(cfg.text_or_d) is str
        assert cfg.path_or_d == Path('{"x": 1,')

    @pytest.mark.parametrize(
        ("name", "value", "reason"),
        [
            pytest.param("APP_INT_OR_D", '{"x": 1,', f"dict[str, int]: invalid JSON: {_OBJECT_ERROR}", id="object"),
            pytest.param("APP_FLAG_OR_STRS", "[a b]", f"list[str]: invalid JSON: {_WORDS_ERROR}", id="array"),
        ],
    )
    def test_a_union_refusing_it_names_the_decode_error(
        self,
        loader: ConfargLoader,
        name: str,
        value: str,
        reason: str,
    ) -> None:
        """No variant takes the text: the variant reading its shape gives the decode error as its reason."""
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            loader.load(_EnvIllFormedInto, argv=[], env={name: value}, env_prefix="APP_")
        assert f"\n  {reason}" in str(excinfo.value)

    @pytest.mark.parametrize(
        ("name", "value", "field_name", "expected"),
        [
            pytest.param("APP_STRS+", "[a b]", "strs", ["[a b]"], id="ill-formed-array-is-a-text-item"),
            pytest.param("APP_STRS+", '{"x": 1}', "strs", ['{"x": 1}'], id="object-at-a-text-item"),
            pytest.param("APP_ANYS+", '{"x": 1}', "anys", ['{"x": 1}'], id="object-at-an-any-item"),
            pytest.param("APP_DICTS+", '{"x": 1}', "dicts", [{"x": 1}], id="object-at-a-dict-item"),
        ],
    )
    def test_an_appended_item_is_decoded_where_its_type_takes_the_shape(
        self,
        loader: ConfargLoader,
        name: str,
        value: str,
        field_name: str,
        expected: list[Any],
    ) -> None:
        """An item is read as a whole value of the item type is: JSON only where that type takes the shape."""
        cfg = loader.load(_EnvIllFormedInto, argv=[], env={name: value}, env_prefix="APP_")
        assert getattr(cfg, field_name) == expected


class _EnvSeqPt(NamedTuple):
    x: int
    y: int


@_dc
class _EnvSequenceSegments:
    """A field of each sequence kind, a list below a dict, and a struct (BUG-170)."""

    xs: list[int] = field(default_factory=list)
    s: set[int] = field(default_factory=set)
    t: tuple[int, ...] = ()
    pair: tuple[int, int] = (0, 0)
    pt: _EnvSeqPt = field(default_factory=lambda: _EnvSeqPt(0, 0))
    d: dict[str, list[int]] = field(default_factory=dict)
    sub: WithDefaults = field(default_factory=WithDefaults)


@_dc
class _EnvListBelow:
    """A struct holding a list one level down."""

    b: list[int] = field(default_factory=list)


@_dc
class _EnvListDeep:
    """``u.a.b`` is a list: it refuses the segment below it."""

    a: _EnvListBelow = field(default_factory=_EnvListBelow)


@_dc
class _EnvListShallow:
    """``u.a`` is a list: it refuses ``b`` already."""

    a: list[int] = field(default_factory=list)


@_dc
class _EnvTwoRefusals:
    """Each variant refuses a path standing on a list, at a different segment."""

    u: _EnvListDeep | _EnvListShallow = field(default_factory=_EnvListDeep)


class TestEnvSequenceSegment:
    """Below a sequence an env segment is an index as ``str()`` writes one, or is refused at parse (BUG-170).

    The segment was stored as written, so ``APP_XS__+`` appended, ``APP_XS__-`` deleted and
    ``APP_PAIR__*=12`` built ``(1, 2)``: the user's segment landed in the merge's own patch
    vocabulary, where no build can tell it apart from a patch.
    """

    @pytest.mark.parametrize(
        ("path", "segment"),
        [
            *[(path, seg) for path in ("XS", "S", "T", "PAIR", "PT", "D__K") for seg in ("+", "*", "-", "~", "FOO")],
            # A fixed tuple reads its position by the namedtuple's canonical rule (BUG-108).
            *[(path, seg) for path in ("XS", "S", "T", "PAIR", "PT", "D__K") for seg in ("01", "+1", "-0", "1_0")],
        ],
    )
    def test_segment_spelling_no_index_is_refused(self, loader: ConfargLoader, path: str, segment: str) -> None:
        """The variable is refused, naming the segment, whatever value it holds."""
        name = f"APP_{path}__{segment}"
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape(f"Environment variable {name!r}")):
            loader.merge(_EnvSequenceSegments, argv=[], env={name: "12"}, env_prefix="APP_")

    def test_the_shallowest_refusal_is_named(self, loader: ConfargLoader) -> None:
        """Two variants refuse at different segments: the message names the earlier one (BUG-260).

        The walk keeps the states each segment reaches, not each variant's history, so the first
        refusal it meets is the shallowest, whichever variant is declared first.
        """
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape("segment 'b' names no element of 'u.a'")):
            loader.merge(_EnvTwoRefusals, argv=[], env={"APP_U__A__B__C": "1"}, env_prefix="APP_")

    @pytest.mark.parametrize("name", ["APP_XS__*-", "APP_XS__01-", "APP_PAIR__+-", "APP_D__K__~-"])
    def test_delete_of_a_segment_spelling_no_index_is_refused(self, loader: ConfargLoader, name: str) -> None:
        """A delete names an index ``str()`` writes, as a patch does."""
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape(f"Environment variable {name!r}")):
            loader.merge(_EnvSequenceSegments, argv=[], env={name: "1"}, env_prefix="APP_")

    def test_canonical_index_still_patches(self, loader: ConfargLoader) -> None:
        """An index as ``str()`` writes one patches its element."""
        env = {"APP_XS__0": "5", "APP_PAIR__-1": "6", "APP_PT__Y": "7", "APP_D__K__0": "8"}
        assert loader.merge(_EnvSequenceSegments, argv=[], env=env, env_prefix="APP_") == {
            "xs": {"0": 5},
            "pair": {"-1": 6},
            "pt": {"y": 7},
            "d": {"k": {"0": 8}},
        }


@_dc
class _EnvDeepDb:
    port: int = 5


@_dc
class _EnvDeepPaths:
    """A leaf, a struct, a list, a dict of leaves, a dict of structs, an ``Any``, and a struct a tag subclasses."""

    port: int = 5
    db: _EnvDeepDb = field(default_factory=_EnvDeepDb)
    xs: list[int] = field(default_factory=list)
    d: dict[str, int] = field(default_factory=dict)
    dd: dict[str, _EnvDeepDb] = field(default_factory=dict)
    a: Any = None
    tagged: _EnvTagBase = field(default_factory=_EnvTagBase)


class TestEnvUnknownPathBelowTheFirstSegment:
    """Below its first segment, a variable no flag reaches is refused at parse, with the flag's cause (BUG-265).

    It was stored as spelled and left for ``build()``: the error blamed the value below a
    leaf (``Cannot coerce dict {'': '1'} to int``), and a delete naming no member was dropped
    without a word, where its flag is refused. The first segment is still warned about.
    """

    @pytest.mark.parametrize(
        ("name", "cause"),
        [
            pytest.param("APP_PORT__", "missing field name after 'APP_PORT__'", id="empty-below-a-leaf"),
            pytest.param("APP_DB__", "missing field name after 'APP_DB__'", id="empty-below-a-struct"),
            pytest.param("APP_DB__PORT__", "missing field name after 'APP_DB__PORT__'", id="empty-two-deep"),
            pytest.param("APP_XS__0__", "missing field name after 'APP_XS__0__'", id="empty-below-an-element"),
            pytest.param("APP_XS__", "missing field name after 'APP_XS__'", id="empty-below-a-list"),
            pytest.param("APP_PORT__+", "missing field name after 'APP_PORT__'", id="lone-append-suffix"),
            pytest.param("APP_PORT__-", "missing field name after 'APP_PORT__'", id="lone-delete-suffix"),
            pytest.param("APP_PORT__ZZ", "field 'port.zz' not found", id="below-a-leaf"),
            pytest.param("APP_DB__ZZ", "field 'db.zz' not found", id="unknown-struct-field"),
            pytest.param("APP_DB____PORT", "field 'db..port' not found", id="empty-in-the-middle"),
            pytest.param("APP_XS__ZZ", "segment 'zz' names no element of 'xs'", id="below-a-sequence"),
            pytest.param("APP_PORT__X-", "field 'port.x' not found", id="delete-below-a-leaf"),
            pytest.param("APP_DB__ZZ-", "field 'db.zz' not found", id="delete-of-an-unknown-field"),
        ],
    )
    def test_refused_with_the_flags_cause(self, loader: ConfargLoader, name: str, cause: str) -> None:
        """The refusal names the variable and the cause the flag of the same path is refused with."""
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            loader.merge(_EnvDeepPaths, argv=[], env={name: "1"}, env_prefix="APP_")
        assert str(excinfo.value) == f"Environment variable {name!r} has no matching field ({cause})."

    @pytest.mark.parametrize(
        ("name", "merged"),
        [
            pytest.param("APP_D__", {"d": {"": 1}}, id="empty-dict-key"),
            pytest.param("APP_D__+", {"d": {"+": 1}}, id="dict-key-plus"),
            pytest.param("APP_D__-", {"d": {"-": 1}}, id="dict-key-minus"),
            pytest.param("APP_DD____PORT", {"dd": {"": {"port": 1}}}, id="empty-key-of-a-dict-of-structs"),
            # Below a dict a path is a key path, left to build() as its flag's is (BUG-161).
            pytest.param("APP_DD__K__ZZ", {"dd": {"k": {"zz": "1"}}}, id="key-path-below-a-dict"),
            pytest.param("APP_A__", {"a": {"": "1"}}, id="empty-key-below-any"),
            pytest.param("APP_A__X__Y", {"a": {"x": {"y": "1"}}}, id="path-below-any"),
            pytest.param("APP_TAGGED__EXTRA", {"tagged": {"extra": "1"}}, id="subclass-only-field"),
        ],
    )
    def test_a_path_a_flag_reaches_is_kept(self, loader: ConfargLoader, name: str, merged: dict[str, Any]) -> None:
        """A key below a dict or an ``Any``, and a subclass's field, are written, as their flags write them."""
        assert loader.merge(_EnvDeepPaths, argv=[], env={name: "1"}, env_prefix="APP_") == merged

    def test_a_field_of_the_class_a_file_names_is_kept(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """A variable below a node the config level names is typed by that class, so its field is no unknown path."""
        base = tmp_path / "base.json"
        base.write_text(f'{{"tagged": {{"class": "{_EnvTagSub.__module__}._EnvTagSub"}}}}')
        result = loader.load(_EnvDeepPaths, argv=[], env={"APP_TAGGED__EXTRA": "x"}, env_prefix="APP_", files=[base])
        assert result.tagged == _EnvTagSub(extra="x")

    def test_the_first_segment_is_still_warned_about(self, loader: ConfargLoader) -> None:
        """An unknown first segment is ambient noise: warned about and ignored, the deeper ones refused."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(_EnvDeepPaths, argv=[], env={"APP_NOPE__": "1"}, env_prefix="APP_")
        assert result == {}
        [msg] = _confarg_warnings(caught)
        assert "'APP_NOPE__'" in msg


class _EnvOne(NamedTuple):
    x: int


class _EnvTwo(NamedTuple):
    x: int
    y: int


def _env_run(loader: ConfargLoader, tp: Any, value: str, *, files: list[str] | None = None) -> Any:
    """Return what ``APP_P=<value>`` builds at a field ``p`` of type *tp*, beside a list ``other`` a file may set."""
    target = make_dataclass("EnvRun", [("p", tp, None), ("other", list[str], field(default_factory=list))])
    return loader.load(target, files=files or [], argv=[], env={"APP_P": value}, env_prefix="APP_").p


class TestEnvLoneValueIsARun:
    """A variable at a list-like field is the run of one token the flag reads, or of none when empty (BUG-325).

    (docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token)
    """

    @pytest.mark.parametrize(
        ("tp", "value", "expected"),
        [
            (list[str], "a", ["a"]),
            (set[str], "a", {"a"}),
            (tuple[str, ...], "a", ("a",)),
            (list[int], "3", [3]),
            (list[str] | None, "a", ["a"]),
            (bool | list[str], "hello", ["hello"]),
            (bool | list[str], "true", True),
            (str | list[str], "a", "a"),
            (list[str], "a b", ["a b"]),
            (list[str], "none", ["none"]),
            (list[str] | None, "none", None),
            (tuple[str], "7", ("7",)),
            (_EnvOne, "7", _EnvOne(x=7)),
            (list[dict[str, int]], '{"a": 1}', [{"a": 1}]),
            (list[int] | dict[str, int], '{"a": 1}', {"a": 1}),
        ],
        ids=lambda v: repr(v) if isinstance(v, str) else None,
    )
    def test_lone_value_is_one_token(self, loader: ConfargLoader, tp: Any, value: str, expected: object) -> None:
        """``APP_P=a`` builds what ``--p a`` builds: one item where no scalar variant takes it."""
        assert _env_run(loader, tp, value) == expected

    @pytest.mark.parametrize(
        ("tp", "expected"),
        [
            (list[str], []),
            (list[int], []),
            (list[str] | None, []),
            (bool | list[str], [""]),
            (str | list[str], ""),
            (str | tuple[str, str], ""),
        ],
    )
    def test_empty_value(self, loader: ConfargLoader, tp: Any, expected: object) -> None:
        """An empty variable is the bare flag where no scalar variant is held, else the empty token ``--p ''``."""
        assert _env_run(loader, tp, "") == expected

    def test_empty_value_beside_a_scalar_that_refuses_it(self, loader: ConfargLoader) -> None:
        """``int | list[int]`` reads ``''`` as ``--p ''`` does, which neither variant takes."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            _env_run(loader, int | list[int], "")

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("a-${other[0]}", ["a-x"]), ("$${x}", ["${x}"])],
        ids=["interpolation", "escape"],
    )
    def test_computed_lone_value_is_one_item(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        value: str,
        expected: list[str],
    ) -> None:
        """``APP_P='a-${...}'`` keeps the one-item fallback ``APP_P=hello`` has at ``bool | list[str]`` (BUG-366)."""
        files = [str(tmp_yaml("other: [x]\n"))]
        assert _env_run(loader, bool | list[str], value, files=files) == expected

    @pytest.mark.parametrize(
        ("tp", "value", "refusal"),
        [
            (tuple[str, str], "7", "expected 2 elements, got 1"),
            (tuple[str, str], "", "expected 2 elements, got 0"),
            (_EnvTwo, "7", "Missing required field 'p.y'"),
        ],
    )
    def test_short_fixed_arity_is_refused_by_construction(
        self,
        loader: ConfargLoader,
        tp: Any,
        value: str,
        refusal: str,
    ) -> None:
        """A variable fills as many positions as it has tokens; construction refuses the short run as a file's."""
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape(refusal)):
            _env_run(loader, tp, value)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("${other}", ["p", "q"]), ("pre-${other[0]}", ["pre-p"]), ("$${other}", ["${other}"])],
        ids=["whole", "interpolation", "escape"],
    )
    def test_expression(self, loader: ConfargLoader, tmp_yaml, value: str, expected: list[str]) -> None:
        """A whole ``${...}`` is the whole value; an interpolation and an escape are one item, as on argv."""
        src = tmp_yaml("other: [p, q]\n")
        assert _env_run(loader, list[str], value, files=[str(src)]) == expected

    def test_indexed_builds_singleton_list(self, loader: ConfargLoader) -> None:
        """INPUT__0=hello is the explicit way to get ['hello'] from env."""
        WithUnion = make_target("input", bool | list[str], default=True)
        result = loader.load(WithUnion, argv=[], env={"MYAPP_INPUT__0": "hello"}, env_prefix="MYAPP_")
        assert result.input == ["hello"]

    def test_json_builds_list(self, loader: ConfargLoader) -> None:
        """A JSON-array env value builds ['hello'] from env."""
        WithUnion = make_target("input", bool | list[str], default=True)
        result = loader.load(WithUnion, argv=[], env={"MYAPP_INPUT": '["hello"]'}, env_prefix="MYAPP_")
        assert result.input == ["hello"]

    def test_bare_scalar_still_matches_scalar_variant(self, loader: ConfargLoader) -> None:
        """INPUT=true still coerces to the bool variant."""
        WithUnion = make_target("input", bool | list[str], default=False)
        result = loader.load(WithUnion, argv=[], env={"MYAPP_INPUT": "true"}, env_prefix="MYAPP_")
        assert result.input is True

    def test_a_file_scalar_stays_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file carries native values: its scalar at a list is no one-item list (approved divergence)."""
        src = tmp_yaml("p: a\n")
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="expected list"):
            loader.load(make_target("p", list[str], default=None), files=[str(src)], argv=[], env={})


class TestEnvScalarThenSubkey:
    """A scalar env var beside a deeper one for the same field resolves, never crashes.

    The deeper variable applies after the broader one, whichever the mapping yields first
    (BUG-116), so it opens the scalar away as ``--db oops --db.host db1`` does; neither
    order escapes a bare ``TypeError`` out of the merge core.
    """

    @pytest.mark.parametrize("order", _ORDERS)
    def test_struct_field_scalar_beside_subkey(self, loader: ConfargLoader, order: str) -> None:
        """A dataclass field has no scalar shorthand: the subkey opens the scalar away."""
        result = loader.merge(
            AppConfig,
            argv=[],
            env=_ordered({"APP_DB": "oops", "APP_DB__HOST": "db1"}, order),
            env_prefix="APP_",
        )
        assert result == {"db": {"host": "db1"}}


# ---------------------------------------------------------------------------
# The env channel spells a segment, the canonical walk types the path (REF-73)
# ---------------------------------------------------------------------------


@_dc
class _EnvLowerKindBase:
    pass


@_dc
class _EnvLowerKindSub(_EnvLowerKindBase):
    kind: str = "f"


class _EnvPt(NamedTuple):
    x: int
    y: int


@_dc
class _EnvHostA:
    Host: int = 0


@_dc
class _EnvDbA:
    Host: int = 0


@_dc
class _EnvDbB:
    Host: str = ""


@_dc
class _EnvVariantA:
    db: _EnvDbA = field(default_factory=_EnvDbA)


@_dc
class _EnvVariantB:
    db: _EnvDbB = field(default_factory=_EnvDbB)


@_dc
class _EnvWalked:
    pt: _EnvPt = field(default_factory=lambda: _EnvPt(0, 0))
    pair: tuple[int, int] = (0, 0)
    u: _EnvHostA | dict[str, int] = field(default_factory=_EnvHostA)
    v: _EnvVariantA | _EnvVariantB = field(default_factory=_EnvVariantA)
    sub: _EnvLowerKindBase = field(default_factory=_EnvLowerKindBase)


@_dc
class _EnvLowerHost:
    host: str = ""


@_dc
class _EnvUpperHost:
    Host: str = ""


@_dc
class _EnvCaseHolder:
    db: _EnvLowerHost | _EnvUpperHost = field(default_factory=_EnvLowerHost)


@_dc
class _EnvHostBase:
    host: str = ""


@_dc
class _EnvHostSub(_EnvHostBase):
    Host: str = ""


_HOST_AMBIGUOUS = r"Ambiguous env var segment 'HOST'.*\['Host', 'host'\]"


class TestEnvSpellsWhatTheWalkReaches:
    """An env variable merges what the CLI flag of the same path merges.

    The env channel's own rule is case-insensitivity: a segment takes the exact spelling of
    the member it names, and the path is then typed by the CLI channel's walk. A second walk
    kept beside it lagged every rule the canonical one gained: it dropped a namedtuple's
    negative index, skipped the non-struct variants of a union, lowercased a field below
    variants that disagree, and could not see a subclass-only field (REF-73, BUG-104).
    """

    @pytest.mark.parametrize(
        ("flag", "var"),
        [
            pytest.param("pt.y", "PT__Y", id="namedtuple-field"),
            pytest.param("pt.1", "PT__1", id="namedtuple-index"),
            pytest.param("pt.-1", "PT__-1", id="namedtuple-negative-index"),
            pytest.param("pair.1", "PAIR__1", id="tuple-index"),
            pytest.param("u.Host", "U__HOST", id="union-struct-variant"),
            pytest.param("u.foo", "U__FOO", id="union-dict-variant"),
            pytest.param("v.db.Host", "V__DB__HOST", id="below-disagreeing-variants"),
            pytest.param("sub.kind", "SUB__KIND", id="subclass-only-field"),
        ],
    )
    def test_env_merges_what_the_flag_merges(self, loader: ConfargLoader, flag: str, var: str) -> None:
        """The variable and the flag spelling the same path merge the same dict."""
        from_cli = loader.merge(_EnvWalked, argv=[f"--{flag}", "5"], env={})
        from_env = loader.merge(_EnvWalked, argv=[], env={f"APP_{var}": "5"}, env_prefix="APP_")
        assert from_env == from_cli

    def test_odd_namedtuple_index_is_not_respelled(self, loader: ConfargLoader) -> None:
        """PT__01 keeps its spelling, which the walk refuses, rather than becoming index 1 (BUG-170)."""
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape("segment '01' names no element of 'pt'")):
            loader.merge(_EnvWalked, argv=[], env={"APP_PT__01": "5"}, env_prefix="APP_")

    def test_spellings_differing_by_case_across_variants_are_ambiguous(self) -> None:
        """A segment two variants spell differently cannot pick one of them."""
        with pytest.raises(
            confarg.exceptions.ConfargError,
            match=_HOST_AMBIGUOUS,
        ):
            confarg.merge(_EnvCaseHolder, argv=[], env={"APP_DB__HOST": "x"}, env_prefix="APP_")

    def test_declared_and_subclass_only_spellings_differing_by_case_are_ambiguous(self) -> None:
        """A subclass-only field is a member, so it collides with a declared one as a variant's would."""
        with pytest.raises(
            confarg.exceptions.ConfargError,
            match=_HOST_AMBIGUOUS,
        ):
            confarg.merge(_EnvHostBase, argv=[], env={"APP_HOST": "x"}, env_prefix="APP_")

    def test_field_and_locals_namespace_differing_by_case_are_ambiguous(self) -> None:
        """The namespace is a member the walk reaches at the root, so `Locals` and `locals` collide."""
        target = make_dataclass("_EnvLocalsField", [("Locals", int, field(default=0))])
        with pytest.raises(confarg.exceptions.ConfargError, match=r"Ambiguous env var segment 'LOCALS'"):
            confarg.merge(target, argv=[], env={"APP_LOCALS": "1"}, env_prefix="APP_")


# ---------------------------------------------------------------------------
# A non-struct root is set whole
# ---------------------------------------------------------------------------


def _confarg_warnings(caught: list[warnings.WarningMessage]) -> list[str]:
    return [str(w.message) for w in caught if issubclass(w.category, confarg.exceptions.ConfargWarning)]


class TestEnvNonStructRoot:
    """Only the bare prefix and its ``json`` cast address a non-struct root (BUG-115).

    Any other variable names a path below a root that is set whole, which no flag reaches
    (docs-dev/architecture/cli-parsing/cli-prefix.md#a-non-struct-root-is-set-whole): it is
    warned about and ignored, as an unknown field of a struct root is.
    """

    @pytest.mark.parametrize(
        "env",
        [{"APP_": "3", "APP_DEBUG": "1"}, {"APP_DEBUG": "1", "APP_": "3"}],
    )
    def test_sub_path_variable_does_not_replace_the_root(self, loader: ConfargLoader, env: dict[str, str]) -> None:
        """BUG-115's repro: APP_DEBUG is warned about and ignored, whatever the mapping's order."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(int, argv=[], env=env, env_prefix="APP_")
        assert result == {"__root__": 3}
        [msg] = _confarg_warnings(caught)
        assert "'APP_DEBUG'" in msg

    @pytest.mark.parametrize(
        ("target", "var"),
        [
            (int, "APP_CLASS"),  # the class key: no class is dispatched on a value root
            (list[int], "APP_0"),
            (dict[str, int], "APP_A"),
            (_EnvSeqPt, "APP_X"),
            # A delete goes through the same check (BUG-182).
            (int, "APP_DEBUG-"),
            (list[int], "APP_0-"),
            (dict[str, int], "APP_A-"),
            (_EnvSeqPt, "APP_X-"),
        ],
    )
    def test_variable_below_a_value_root_is_ignored(self, loader: ConfargLoader, target: Any, var: str) -> None:
        """No variable reaches an element, a key, a field or the tag below the root, as no flag does."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = loader.merge(target, argv=[], env={var: "1"}, env_prefix="APP_")
        assert result == {}
        [msg] = _confarg_warnings(caught)
        assert f"{var!r}" in msg
        assert "set whole" in msg

    @pytest.mark.parametrize(
        ("target", "value", "expected"),
        [
            pytest.param(list[int], "[1, 2]", [1, 2], id="list"),
            pytest.param(tuple[int, str], '[1, "a"]', (1, "a"), id="fixed-tuple"),
            pytest.param(_EnvSeqPt, '{"x": 1, "y": 2}', _EnvSeqPt(1, 2), id="namedtuple-object"),
            pytest.param(_EnvSeqPt, "[1, 2]", _EnvSeqPt(1, 2), id="namedtuple-array"),
            pytest.param(dict[str, int], '{"a": 1}', {"a": 1}, id="dict"),
            pytest.param(int | list[int], "[1, 2]", [1, 2], id="union-with-a-list"),
            pytest.param(int | list[int], "3", 3, id="union-scalar"),
            pytest.param(list[int] | None, "none", None, id="optional-none"),
        ],
    )
    def test_bare_variable_is_read_as_a_field_variable_of_its_type(
        self,
        loader: ConfargLoader,
        target: Any,
        value: str,
        expected: Any,
    ) -> None:
        """``APP_='[1, 2]'`` sets a collection root as ``APP_XS='[1, 2]'`` sets a field of its type (BUG-177).

        The bare variable was stored as a token, never decoded, so construction refused the string.
        """
        assert loader.load(target, argv=[], env={"APP_": value}, env_prefix="APP_") == expected

    def test_bare_variable_on_a_list_root_is_a_run_of_one_token(self, loader: ConfargLoader) -> None:
        """A lone value is a one-item list at the root as at a field (``APP_XS=1``), as ``--app 1`` is (BUG-325)."""
        from_env = loader.load(list[int], argv=[], env={"APP_": "1"}, env_prefix="APP_")
        assert from_env == loader.load(list[int], argv=["--app", "1"], env={}, cli_prefix="app") == [1]

    def test_dict_root_json_is_the_root_cast(self, loader: ConfargLoader) -> None:
        """No key of a dict root is a member, so APP_JSON is its cast, as --app.json is."""
        from_cli = loader.load(dict[str, int], argv=["--app.json", '{"a": 1}'], env={}, cli_prefix="app")
        from_env = loader.load(dict[str, int], argv=[], env={"APP_JSON": '{"a": 1}'}, env_prefix="APP_")
        assert from_env == from_cli == {"a": 1}


class TestEnvReservedKey:
    """A key confarg reserves is no variable's to write, as it is no flag's (FEAT-3)."""

    def test_reserved_key_below_a_dict_is_refused(self) -> None:
        """A separator that lets a variable spell a dunder still cannot write ``__cast__``."""
        WithDict = make_target("d", dict[str, int], default_factory=dict)
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            confarg.merge(WithDict, argv=[], env={"APP_d.__cast__": "int"}, env_prefix="APP_", env_separator=".")
        assert str(excinfo.value) == (
            "Cannot set 'APP_d.__cast__': '__cast__' is a key confarg reserves,"
            " which only a configuration file may write."
        )
