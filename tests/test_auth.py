import time
from types import SimpleNamespace
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError
from fabric_lakehouse_mcp.auth import JWTVerifier
from fabric_lakehouse_mcp.config import Settings


@pytest.fixture
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def verify_setup(settings, key, monkeypatch):
    verifier = JWTVerifier(settings)
    monkeypatch.setattr(verifier.keys, "get_signing_key_from_jwt", lambda token: SimpleNamespace(key=key.public_key()))
    claims = {"sub": "ravi-subject", "aud": settings.oauth_audience, "iss": settings.oauth_issuer,
              "iat": int(time.time()), "exp": int(time.time())+300, "scope": "lakehouse.execute"}
    return verifier, claims


async def test_valid_jwt(http_settings, key, monkeypatch):
    verifier, claims = verify_setup(http_settings, key, monkeypatch)
    token = await verifier.verify_token(jwt.encode(claims, key, algorithm="RS256"))
    assert token.subject == "ravi-subject"


@pytest.mark.parametrize("changes", [{"aud": "wrong"}, {"iss": "https://attacker.example"},
                                     {"exp": 1}, {"sub": "other-user"}, {"scope": "wrong"}, {"iat": 9999999999}])
async def test_invalid_jwt(http_settings, key, monkeypatch, changes):
    verifier, claims = verify_setup(http_settings, key, monkeypatch)
    claims.update(changes)
    assert await verifier.verify_token(jwt.encode(claims, key, algorithm="RS256")) is None


async def test_unsigned_and_missing_claim_tokens_fail(http_settings, key, monkeypatch):
    verifier, claims = verify_setup(http_settings, key, monkeypatch)
    assert await verifier.verify_token(jwt.encode(claims, key="", algorithm="none")) is None
    claims.pop("sub")
    assert await verifier.verify_token(jwt.encode(claims, key, algorithm="RS256")) is None


@pytest.mark.parametrize("changes", [{"transport": "streamable-http"},
                                     {"fabric_sql_item_id": "not-a-uuid"},
                                     {"allowed_procedures": ["dbo.*"]}])
def test_configuration_fails_closed(settings, changes):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**settings.model_dump(), **changes})

