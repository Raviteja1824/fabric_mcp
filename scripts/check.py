"""Check the official Fabric SQL MCP, with no ODBC or direct SQL fallback."""
import argparse
import asyncio
import json
from pathlib import Path

from pydantic import ValidationError
from fabric_lakehouse_mcp.config import Settings
from fabric_lakehouse_mcp.fabric import FabricSQLMCP, FabricError


async def run(settings, args):
    backend = FabricSQLMCP(settings)
    try:
        result = await (backend.probe() if args.probe or args.execute_demo else backend.inspect())
        print(json.dumps(result, indent=2))
        if args.probe or args.execute_demo:
            print(json.dumps(await backend.list_procedures(limit=10), indent=2))
        if args.execute_demo:
            result = await backend.execute_procedure("dbo", "GetMonthlySales", {"Year": 2026, "Month": 11})
            print(json.dumps(result, indent=2))
            if not result["execution_complete"]:
                raise FabricError("Demo call returned without verified completion. Do not automatically retry.")
    finally:
        backend.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=str(Path(__file__).resolve().parents[1] / ".env"))
    parser.add_argument("--connect", action="store_true", help="Initialize official MCP and print executeSQL input schema; no SQL execution")
    parser.add_argument("--probe", action="store_true", help="Also verify a constant SELECT and list visible procedures")
    parser.add_argument("--execute-demo", action="store_true", help="Also execute allowlisted dbo.GetMonthlySales for November 2026")
    args = parser.parse_args()
    try:
        settings = Settings(_env_file=args.env_file, transport="stdio")
        settings.require_live_credentials()
    except ValidationError as error:
        for item in error.errors():
            print("Configuration:", ".".join(map(str, item["loc"])), item["msg"])
        raise SystemExit(2) from None
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print("Configuration: OK. Backend: Microsoft's official Fabric SQL MCP.")
    if args.connect or args.probe or args.execute_demo:
        try:
            asyncio.run(run(settings, args))
        except FabricError as error:
            raise SystemExit(str(error)) from None
        except Exception:
            raise SystemExit("Check failed. Details withheld to protect credentials and query values; verify configuration and network access.") from None


if __name__ == "__main__":
    main()
