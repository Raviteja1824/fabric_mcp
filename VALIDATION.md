# Version 0.2 validation — official Fabric SQL MCP backend

## Local connection check — 23 December 2026

- Installed locked dependencies on Python 3.14.4; 63 tests pass. The existing Starlette test-client deprecation warning remains.
- Authenticated to the configured Microsoft SQL MCP using the service principal. Initialization and tool discovery succeeded.
- The real server advertises `execute_query` with required `workspaceId`, `itemId`, and `query` arguments. Added support while retaining `executeSQL`; conflicting target overrides are rejected.
- Added parsing for JSON cells in embedded `text/csv` resources, the observed live result format.
- The nonce-tagged constant SELECT passed and procedure discovery returned allowlisted `dbo.GetMonthlySales`.
- Verified the installed gateway over a real stdio MCP session: all three tools were discovered, `list_procedures` succeeded, and `describe_procedure` returned `Year`, `Month`, and `City` inputs for `dbo.GetMonthlySales`.
- No stored procedure was executed. ChatGPT connection remains pending a tunnel or authenticated HTTPS setup. No Azure resources were deployed.

## Docker image check — 23 December 2026

- Built `fabric-lakehouse-mcp:0.2.0` and `fabric-lakehouse-mcp:latest` for `linux/amd64`, suitable for Azure Container Apps.
- Changed the Dockerfile to build the wheel and export locked requirements on the build host architecture after `uv` crashed under amd64 emulation on Apple Silicon. The target image installs dependencies with hash verification.
- An isolated container using dummy settings passed startup, `/healthz` HTTP 200, and unauthenticated `/mcp` HTTP 401 with OAuth resource metadata. Confirmed UID 10001 and no bundled `/app/.env`.
- The image is local only; it has not been pushed to a registry or deployed. This smoke test does not verify a live OAuth provider.

The sections below record earlier migration checks; placeholder-credential statements describe that earlier run.

## Passed locally

- **59 tests passed on Python 3.12.13**, after installing version 0.2 from its frozen dependency lockfile without editable imports. One upstream Starlette test-client deprecation warning remains.
- Real SDK client/server HTTP initialization, tool discovery and tool calls passed against a local mock official SQL MCP. The mock was served through ASGI, with token acquisition and SQL execution mocked. This is a protocol/integration test, not evidence of Microsoft service principal support.
- Verified the client requests the Fabric API token scope and supplies it only to the fixed Microsoft endpoint, with redirects disabled.
- Verified schema-driven executeSQL arguments, static context validation, rejection of SQL-field overrides, catalog result sentinels, exact allowlists, metadata-first parameter checking and completion markers.
- Verified unknown parameters or incomplete metadata prevent procedure execution; errors are redacted and calls are not automatically retried.
- Verified typed SQL variables, escaped string/identifier construction, NULL/default handling, outputs, integer/decimal/type validation and oversized response omission.
- Existing gateway tests passed for caller JWTs, HTTP authentication/discovery, Host/Origin checks, MCP tool calls and a real stdio subprocess handshake.
- Both Azure Bicep templates compiled successfully with their outputs written under work/.
- Source distribution and wheel built successfully; the dependency lockfile check passed. pyodbc was removed from the lockfile and the test installation.

## Real Microsoft endpoint check

An unauthenticated request to `https://api.fabric.microsoft.com/v1/mcp/dataPlane/sqlEndpoint` returned **HTTP 401**. This confirms reachability and an authentication gate only. It does not establish app-only identity support, the executeSQL schema, target-item access, or stored-procedure execution.

The project's `scripts/check.py --connect` was attempted and stopped locally with `Replace FABRIC_WORKSPACE_ID in .env before connecting`. The workspace/item IDs and service principal credentials remain placeholders. No service principal token was requested with those placeholders and no SQL was executed against Fabric.

## Still requires your environment

1. Fill the five target/identity settings in `.env`, and allowlist the test procedure.
2. Run `scripts/check.py --connect` to verify authentication and inspect the real tool schema.
3. Run `scripts/check.py --probe` to verify SQL access and catalog decoding.
4. Load the sample data/procedure and run `scripts/check.py --execute-demo`.
5. Check the actual rows and completion marker; do not infer completion from a handshake or tool response alone.
6. Configure hosted caller OAuth and deploy the gateway only after the upstream checks succeed.

No Azure resources were deployed, no Fabric procedures were executed, and no global Codex MCP configuration was changed. The updated distribution ZIP excludes `.env`. Live service principal compatibility with the official SQL MCP remains unverified.
