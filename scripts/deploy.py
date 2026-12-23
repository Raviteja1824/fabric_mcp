"""Run explicitly after az login. Builds in ACR; no local Docker daemon is required."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import uuid4

from fabric_lakehouse_mcp.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def az(*args, capture=False):
    return subprocess.run(["az", *args, "--only-show-errors"], check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def deploy(group, name, template, parameters):
    # Keep secrets out of argv, shell history, stdout and the Docker build context.
    with tempfile.TemporaryDirectory(prefix="fabric-mcp-") as tmp:
        path = Path(tmp) / "parameters.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump({"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
                       "contentVersion": "1.0.0.0",
                       "parameters": {key: {"value": value} for key, value in parameters.items()}}, output)
        result = az("deployment", "group", "create", "--resource-group", group, "--name", name,
                    "--template-file", str(ROOT / "deploy" / template), "--parameters", "@" + str(path),
                    "--query", "properties.outputs", "--output", "json", capture=True)
        return {key: value["value"] for key, value in json.loads(result).items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--resource-group", required=True)
    parser.add_argument("--location", default="eastus")
    parser.add_argument("--name", default="fabric-lakehouse-mcp")
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}[a-z0-9]", args.name) or "--" in args.name:
        parser.error("--name must be 2–32 lowercase letters, numbers or single hyphens")
    if not shutil.which("az"):
        parser.error("Install Azure CLI and run az login first")
    # Validate before creating any Azure resources. The final hostname is assigned below.
    try:
        settings = Settings(_env_file=args.env_file, transport="streamable-http",
                            public_base_url="https://pending.example", host="0.0.0.0")
    except Exception:
        parser.error("Complete Fabric and OAuth settings in .env first; see .env.example and README")
    try:
        settings.require_live_credentials()
    except ValueError as error:
        parser.error(str(error))
    az("account", "show", "--output", "none")
    az("group", "create", "--name", args.resource_group, "--location", args.location, "--output", "none")
    infra = deploy(args.resource_group, args.name + "-infra", "infra.bicep", {"name": args.name, "location": args.location})
    image_tag = "fabric-lakehouse-mcp:" + uuid4().hex[:12]
    az("acr", "build", "--registry", infra["registryName"], "--image", image_tag,
       "--platform", "linux/amd64", "--file", str(ROOT / "Dockerfile"), str(ROOT))
    settings.public_base_url = infra["publicBaseUrl"]
    environment = []
    for key, value in settings.model_dump(mode="json").items():
        if key == "azure_client_secret" or value is None:
            continue
        environment.append({"name": key.upper(), "value": json.dumps(value) if isinstance(value, (list, dict)) else str(value)})
    result = deploy(args.resource_group, args.name + "-app", "app.bicep", {
        "name": args.name, "location": args.location, "environmentId": infra["environmentId"],
        "identityId": infra["identityId"], "registryServer": infra["registryServer"],
        "image": infra["registryServer"] + "/" + image_tag, "settings": environment,
        "fabricClientSecret": settings.azure_client_secret.get_secret_value(),
    })
    print("MCP endpoint:", result["mcpUrl"])
    print("Next: check /healthz, verify unauthenticated /mcp returns 401, then connect ChatGPT with OAuth.")


if __name__ == "__main__":
    main()
