"""Validate caller OAuth JWTs. These tokens are never forwarded to Fabric."""
import anyio
import jwt
from mcp.server.auth.provider import AccessToken

from .config import Settings


class JWTVerifier:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.keys = jwt.PyJWKClient(settings.oauth_jwks_url, cache_keys=False, lifespan=300, timeout=10)

    def _verify(self, token: str):
        s = self.settings
        try:
            key = self.keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"],
                                audience=s.oauth_audience, issuer=s.oauth_issuer,
                                options={"require": ["exp", "iat", "sub", "iss", "aud"]})
            scopes = claims.get("scope", claims.get("scp", ""))
            scopes = scopes.split() if isinstance(scopes, str) else []
            if s.oauth_scope not in scopes or claims["sub"] not in s.oauth_allowed_subjects:
                return None
            return AccessToken(token=token, client_id=str(claims.get("azp", claims.get("client_id", claims["sub"]))),
                               scopes=scopes, expires_at=int(claims["exp"]), subject=claims["sub"])
        except (jwt.PyJWTError, ValueError, TypeError):
            return None

    async def verify_token(self, token: str):
        return await anyio.to_thread.run_sync(self._verify, token)

