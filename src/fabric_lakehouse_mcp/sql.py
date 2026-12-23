"""Render catalog-validated values as T-SQL literals for the official executeSQL tool."""
import base64
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from uuid import UUID


class ProcedureError(ValueError):
    """A safe, actionable error that can be returned to the MCP client."""


def quote_identifier(value: str) -> str:
    if not value or len(value) > 128 or "\x00" in value:
        raise ProcedureError("Invalid SQL identifier")
    return "[" + value.replace("]", "]]") + "]"


@dataclass(frozen=True)
class Parameter:
    name: str
    type: str
    max_length: int
    precision: int
    scale: int
    output: bool = False
    user_defined: bool = False

    def sql_type(self) -> str:
        if self.user_defined:
            raise ProcedureError(f"{self.name}: user-defined parameter types are not supported")
        t = self.type.lower()
        if t in {"varchar", "nvarchar", "char", "nchar", "binary", "varbinary"}:
            size = "max" if self.max_length == -1 else str(self.max_length // (2 if t.startswith("n") else 1))
            return f"{t}({size})"
        if t in {"decimal", "numeric"}:
            return f"{t}({self.precision},{self.scale})"
        if t in {"datetime2", "datetimeoffset", "time"}:
            return f"{t}({self.scale})"
        if t in {"bigint", "int", "smallint", "tinyint", "bit", "float", "real", "date", "datetime", "smalldatetime", "money", "smallmoney", "uniqueidentifier"}:
            return t
        raise ProcedureError(f"{self.name}: unsupported SQL parameter type {t}")

    def bind(self, value):
        self.sql_type()  # Reject unsupported types even when the value is NULL.
        if value is None:
            return None
        t = self.type.lower()
        try:
            if t in {"bigint", "int", "smallint", "tinyint"}:
                bounds = {"bigint": (-2**63, 2**63-1), "int": (-2**31, 2**31-1), "smallint": (-32768, 32767), "tinyint": (0, 255)}
                if type(value) is not int or not bounds[t][0] <= value <= bounds[t][1]:
                    raise ValueError()
                return value
            if t == "bit":
                if type(value) is not bool:
                    raise ValueError()
                return value
            if t in {"decimal", "numeric", "money", "smallmoney"}:
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    raise ValueError()
                number = Decimal(str(value))
                precision, scale = ((19, 4) if t == "money" else (10, 4)) if t in {"money", "smallmoney"} else (self.precision, self.scale)
                if not number.is_finite() or number.as_tuple().exponent < -scale or abs(number) >= Decimal(10) ** (precision-scale):
                    raise ValueError()
                return number
            if t in {"float", "real"}:
                if type(value) not in (int, float) or not math.isfinite(float(value)):
                    raise ValueError()
                return float(value)
            if t in {"varchar", "nvarchar", "char", "nchar"}:
                if not isinstance(value, str):
                    raise ValueError()
                # UTF-8 is conservative for non-Unicode parameters; SQL applies the actual collation.
                size = len(value.encode("utf-16-le" if t.startswith("n") else "utf-8"))
                if self.max_length != -1 and size > self.max_length:
                    raise ValueError()
                return value
            if t in {"binary", "varbinary"}:
                if not isinstance(value, str):
                    raise ValueError()
                decoded = base64.b64decode(value, validate=True)
                if self.max_length != -1 and len(decoded) > self.max_length:
                    raise ValueError()
                return decoded
            if not isinstance(value, str):
                raise ValueError()
            if t == "uniqueidentifier":
                return str(UUID(value))
            if t == "date":
                return date.fromisoformat(value)
            if t == "time":
                parsed = time.fromisoformat(value)
                if parsed.tzinfo is not None:
                    raise ValueError()
                return value  # Preserve fractional seconds through SQL conversion.
            if t in {"datetime", "datetime2", "smalldatetime", "datetimeoffset"}:
                parsed = datetime.fromisoformat(value)
                if (t == "datetimeoffset") != (parsed.tzinfo is not None):
                    raise ValueError()
                return value
        except (ValueError, TypeError, OverflowError, InvalidOperation):
            raise ProcedureError(f"{self.name}: invalid value for {self.sql_type()}") from None
        raise ProcedureError(f"{self.name}: unsupported parameter type")


def sql_literal(value) -> str:
    """The remote tool accepts SQL text, not ODBC placeholders."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ProcedureError("Non-finite decimal")
        return format(value, "f")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProcedureError("Non-finite float")
        return repr(value)
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, (date, datetime, time)):
        value = value.isoformat()
    if isinstance(value, str):
        if "\x00" in value:
            raise ProcedureError("NUL characters are not supported")
        return "N'" + value.replace("'", "''") + "'"
    raise ProcedureError("Unsupported SQL value")


def build_execution(schema: str, name: str, specs: list[Parameter], arguments: dict, marker: str) -> str:
    normalized = {}
    for key, value in arguments.items():
        key = key if key.startswith("@") else "@" + key
        if key in normalized:
            raise ProcedureError("Duplicate parameter name")
        normalized[key] = value
    if set(normalized) - {p.name for p in specs}:
        raise ProcedureError("Unknown procedure parameters")
    declarations, assignments, outputs = [], [], []
    for i, p in enumerate(specs):
        if not re.fullmatch(r"@[A-Za-z_][A-Za-z0-9_]*", p.name):
            raise ProcedureError("Unsupported parameter identifier")
        if p.output or p.name in normalized:
            variable = f"@__mcp_arg_{i}"
            value = p.bind(normalized.get(p.name))
            declarations.append(f"DECLARE {variable} {p.sql_type()} = {sql_literal(value)};")
            assignments.append(f"{p.name} = {variable}" + (" OUTPUT" if p.output else ""))
            if p.output:
                outputs.append(f"{variable} AS {quote_identifier(p.name)}")
    sql = "\n".join(declarations) + "\nDECLARE @__mcp_return int;\n"
    sql += f"EXEC @__mcp_return = {quote_identifier(schema)}.{quote_identifier(name)} " + ", ".join(assignments) + ";\n"
    sql += f"SELECT {sql_literal(marker)} AS __mcp_marker, N'completion' AS row_kind, @__mcp_return AS return_code"
    if outputs:
        sql += ", " + ", ".join(outputs)
    return sql + " FOR JSON PATH, INCLUDE_NULL_VALUES;"
