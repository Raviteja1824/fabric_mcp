import pytest
from fabric_lakehouse_mcp.config import Settings


@pytest.fixture
def settings():
    return Settings(_env_file=None, fabric_workspace_id="00000000-0000-0000-0000-000000000003",
                    fabric_sql_item_id="00000000-0000-0000-0000-000000000004", azure_tenant_id="00000000-0000-0000-0000-000000000001",
                    azure_client_id="00000000-0000-0000-0000-000000000002", azure_client_secret="test-secret",
                    allowed_procedures=["dbo.Report"])


@pytest.fixture
def http_settings(settings):
    return Settings(_env_file=None, **{**settings.model_dump(), "transport": "streamable-http",
                    "public_base_url": "https://mcp.example.com", "oauth_issuer": "https://auth.example.com/",
                    "oauth_audience": "lakehouse-mcp-api", "oauth_jwks_url": "https://auth.example.com/jwks",
                    "oauth_allowed_subjects": ["ravi-subject"]})

