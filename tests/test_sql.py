from decimal import Decimal
import pytest
from fabric_lakehouse_mcp.sql import Parameter, ProcedureError, build_execution, quote_identifier, sql_literal


def p(name="@Year", type="int", length=4, precision=10, scale=0, output=False):
    return Parameter(name, type, length, precision, scale, output)


def test_values_cannot_become_sql():
    attack = "'; DROP TABLE dbo.Sales; --"
    sql = build_execution("dbo", "Report", [p("@Name", "nvarchar", 200)], {"Name": attack}, "marker")
    assert "DECLARE @__mcp_arg_0 nvarchar(100) = N'''; DROP TABLE dbo.Sales; --';" in sql
    assert "@Name = @__mcp_arg_0" in sql


def test_identifier_quoting():
    assert quote_identifier("x]; DROP TABLE y;--") == "[x]]; DROP TABLE y;--]"


def test_output_bindings_follow_actual_placeholder_order():
    specs = [p("@Year"), p("@Total", output=True), p("@Month")]
    sql = build_execution("dbo", "Report", specs, {"Year": 2026, "Month": 11, "Total": 2}, "marker")
    assert "DECLARE @__mcp_arg_0 int = 2026" in sql
    assert "DECLARE @__mcp_arg_1 int = 2" in sql
    assert "DECLARE @__mcp_arg_2 int = 11" in sql
    assert "@Total = @__mcp_arg_1 OUTPUT" in sql


def test_omitted_input_uses_database_default():
    sql = build_execution("dbo", "Report", [p()], {}, "marker")
    assert "@Year =" not in sql


def test_null_is_not_omission():
    sql = build_execution("dbo", "Report", [p()], {"Year": None}, "marker")
    assert "DECLARE @__mcp_arg_0 int = NULL" in sql


@pytest.mark.parametrize("arguments", [{"@Year": 1, "Year": 2}, {"@Year; DROP": 1}, {"Unknown": 1}])
def test_rejects_unknown_and_duplicate_parameters(arguments):
    with pytest.raises(ProcedureError):
        build_execution("dbo", "Report", [p()], arguments, "marker")


@pytest.mark.parametrize("value", [True, 1.2, "2026", 2**31, -2**31-1])
def test_rejects_invalid_integer_values(value):
    with pytest.raises(ProcedureError):
        p().bind(value)


@pytest.mark.parametrize("type,value", [("date", "2026-02-30"), ("datetimeoffset", "2026-01-01T10:00:00"),
                                       ("datetime2", "2026-01-01T10:00:00Z"), ("bit", 1), ("varbinary", "not-base64!")])
def test_rejects_bad_typed_values(type, value):
    with pytest.raises(ProcedureError):
        p(type=type).bind(value)


def test_decimal_preserves_precision():
    assert p(type="decimal", precision=25, scale=4).bind("12345678901234567890.1234") == Decimal("12345678901234567890.1234")


@pytest.mark.parametrize("value", ["123.456", "1234.00", "NaN", "Infinity"])
def test_decimal_rejects_overflow_and_rounding(value):
    with pytest.raises(ProcedureError):
        p(type="decimal", precision=5, scale=2).bind(value)


def test_unicode_lengths_count_utf16_bytes():
    with pytest.raises(ProcedureError):
        p(type="nvarchar", length=2).bind("😀")
    assert p(type="nvarchar", length=4).bind("😀") == "😀"


def test_rejects_catalog_type_injection():
    with pytest.raises(ProcedureError):
        p(type="int; DROP TABLE x").sql_type()


@pytest.mark.parametrize("value", ["O'Brien", "'; SELECT 1; --", "a\\b", "😀", "line\nnext", "x]y", '"quoted"'])
def test_literal_round_trip(value):
    rendered = sql_literal(value)
    assert rendered.startswith("N'") and rendered.endswith("'")
    body = rendered[2:-1]
    assert "'" not in body.replace("''", "")
    assert body.replace("''", "'") == value


def test_binary_is_hex_and_null_character_is_rejected():
    assert sql_literal(b"\x00\xff") == "0x00ff"
    with pytest.raises(ProcedureError):
        sql_literal("a\x00b")

