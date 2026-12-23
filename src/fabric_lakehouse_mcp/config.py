from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    fabric_workspace_id: UUID
    fabric_sql_item_id: UUID
    fabric_sql_argument_name: str | None = None
    fabric_tool_arguments: dict = {}
    azure_tenant_id: UUID
    azure_client_id: UUID
    azure_client_secret: SecretStr
    allowed_procedures: list[str] = []
    upstream_timeout_seconds: int = Field(default=90, ge=1, le=600)
    max_result_bytes: int = Field(default=1_000_000, ge=1024, le=10_000_000)
    max_concurrent_queries: int = Field(default=4, ge=1, le=32)
    transport: Literal["stdio", "streamable-http"] = "stdio"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    public_base_url: str | None = None
    oauth_issuer: str | None = None
    oauth_audience: str | None = None
    oauth_jwks_url: str | None = None
    oauth_scope: str = "lakehouse.execute"
    oauth_allowed_subjects: list[str] = []

    @property
    def fabric_mcp_url(self) -> str:
        return ("https://api.fabric.microsoft.com/v1/mcp/dataPlane/workspaces/"
                f"{self.fabric_workspace_id}/items/{self.fabric_sql_item_id}/sqlEndpoint")

    def require_live_credentials(self):
        for key in ("fabric_workspace_id", "fabric_sql_item_id", "azure_tenant_id", "azure_client_id"):
            if str(getattr(self, key)).startswith("00000000-"):
                raise ValueError(f"Replace {key.upper()} in .env before connecting")
        if self.azure_client_secret.get_secret_value() in ("", "replace-me"):
            raise ValueError("Replace AZURE_CLIENT_SECRET in .env before connecting")

    @field_validator("allowed_procedures")
    @classmethod
    def procedure_names(cls, names: list[str]) -> list[str]:
        for name in names:
            if name.count(".") != 1 or any(not part or len(part) > 128 for part in name.split(".")) or "*" in name:
                raise ValueError("Each allowed procedure must be an exact schema.name, without wildcards")
        return names

    @model_validator(mode="after")
    def http_configuration(self):
        if self.transport == "streamable-http":
            for field in ("public_base_url", "oauth_issuer", "oauth_jwks_url"):
                value = getattr(self, field)
                parsed = urlparse(value or "")
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                    raise ValueError(f"{field} must be an HTTPS URL without credentials, query, or fragment")
            if urlparse(self.public_base_url).path not in ("", "/"):
                raise ValueError("public_base_url must be the origin only; /mcp is added automatically")
            if not self.oauth_audience or not self.oauth_allowed_subjects or not self.oauth_scope:
                raise ValueError("HTTP requires oauth_audience, oauth_scope and an explicit oauth_allowed_subjects list")
        return self

