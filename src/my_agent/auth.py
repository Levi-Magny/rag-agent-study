"""Cognito access-token authentication for FastAPI.

Set ``COGNITO_ISSUER`` to the HTTPS user-pool issuer, for example
``https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example``, and
``COGNITO_CLIENT_ID`` to the app client ID. When ``COGNITO_AUDIENCE`` is set,
tokens must contain a matching ``aud``. When unset, tokens with ``aud`` are
rejected. Invalid or missing settings return a generic 503.

Use ``user_id: str = Depends(get_current_user)`` in a route. Clients send
``Authorization: Bearer <access token>``; the result encodes verified issuer
and subject as an unambiguous JSON pair.
This module does not automatically protect any routes. Invalid tokens return a
generic 401; unavailable or malformed JWKS return a generic 503. JWKS is
cached in memory for up to five minutes, with a bounded refresh rate and
storage. A new key may take up to 30 seconds to become visible.
"""

import json
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from http.client import HTTPException as HTTPClientError
from typing import Any
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, build_opener

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError
from pydantic import ValidationError

from my_agent.config import get_settings

_ISSUER_RE = re.compile(
    r"https://cognito-idp\.([a-z0-9-]+)\.amazonaws\.com"
    r"(\.cn)?/([a-z0-9-]+_[A-Za-z0-9]+)\Z"
)
_TIMEOUT_SECONDS = 3
_MAX_JWKS_BYTES = 1024 * 1024
_MAX_KEYS = 100
_MAX_CACHE_ENTRIES = 8
_CACHE_TTL_SECONDS = 300
_REFRESH_INTERVAL_SECONDS = 30
_MAX_TOKEN_LENGTH = 16384
_bearer = HTTPBearer(auto_error=False)
_cache_lock = threading.Lock()


@dataclass
class _CacheEntry:
    keys: dict[str, Any]
    fetched_at: float
    last_attempt: float
    failed: bool = False


_cache: OrderedDict[str, _CacheEntry] = OrderedDict()


class _JwksError(Exception):
    """The trusted JWKS endpoint failed or returned unusable keys."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


def _configuration() -> tuple[str, str, str | None]:
    try:
        settings = get_settings()
        issuer = settings.cognito_issuer
        client_id = settings.cognito_client_id
        audience = settings.cognito_audience
        match = _ISSUER_RE.fullmatch(issuer or "")
        if (
            not match
            or match.group(3).split("_", 1)[0] != match.group(1)
            or not client_id
            or client_id != client_id.strip()
            or (audience is not None and (
                not audience or audience != audience.strip()
            ))
        ):
            raise ValueError("Invalid Cognito configuration")
        return issuer, client_id, audience
    except (ValidationError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication unavailable",
        ) from None


def _fetch_jwks(issuer: str) -> dict[str, Any]:
    """Download a size-limited JWKS without following redirects."""
    try:
        opener = build_opener(_NoRedirect())
        with opener.open(
            f"{issuer}/.well-known/jwks.json", timeout=_TIMEOUT_SECONDS
        ) as response:
            data = response.read(_MAX_JWKS_BYTES + 1)
        if len(data) > _MAX_JWKS_BYTES:
            raise _JwksError
        document = json.loads(data)
        raw_keys = document["keys"]
        if (
            not isinstance(raw_keys, list)
            or not 1 <= len(raw_keys) <= _MAX_KEYS
        ):
            raise _JwksError
        keys: dict[str, Any] = {}
        for item in raw_keys:
            if not isinstance(item, dict):
                raise _JwksError
            if (
                item.get("kty") != "RSA"
                or item.get("use", "sig") != "sig"
                or item.get("alg", "RS256") != "RS256"
                or ("key_ops" in item and item["key_ops"] != ["verify"])
            ):
                continue
            modulus, exponent = item.get("n"), item.get("e")
            if (
                any(name in item for name in ("d", "p", "q", "dp", "dq",
                                              "qi", "oth"))
                or not isinstance(modulus, str)
                or not 1 <= len(modulus) <= 1366
                or not isinstance(exponent, str)
                or not 1 <= len(exponent) <= 16
            ):
                raise _JwksError
            kid = item.get("kid")
            if not isinstance(kid, str) or not kid or len(kid) > 256:
                raise _JwksError
            if kid in keys:
                raise _JwksError
            key = jwt.PyJWK.from_dict(item, algorithm="RS256").key
            if not 2048 <= key.key_size <= 8192:
                raise _JwksError
            keys[kid] = key
        if not keys:
            raise _JwksError
        return keys
    except _JwksError:
        raise
    except (
        URLError, OSError, HTTPClientError, ValueError, TypeError, KeyError,
        AttributeError, jwt.PyJWTError, OverflowError,
    ) as exc:
        raise _JwksError from exc


def _key_for(issuer: str, kid: str, *, refresh: bool = False) -> Any:
    """Get a key, refreshing on expiry or a rate-limited key miss."""
    with _cache_lock:
        now = time.monotonic()
        entry = _cache.get(issuer)
        if entry:
            _cache.move_to_end(issuer)
        expired = entry is None or now - entry.fetched_at >= _CACHE_TTL_SECONDS
        needs_refresh = expired or kid not in entry.keys or refresh
        if needs_refresh:
            if (
                entry is not None
                and now - entry.last_attempt < _REFRESH_INTERVAL_SECONDS
            ):
                if entry.failed:
                    raise _JwksError
                return entry.keys.get(kid)
            if entry is None:
                entry = _CacheEntry(keys={}, fetched_at=now, last_attempt=now)
            _cache[issuer] = entry
            _cache.move_to_end(issuer)
            while len(_cache) > _MAX_CACHE_ENTRIES:
                _cache.popitem(last=False)
            entry.last_attempt = now
            try:
                entry.keys = _fetch_jwks(issuer)
            except _JwksError:
                entry.failed = True
                raise
            entry.fetched_at = time.monotonic()
            entry.last_attempt = entry.fetched_at
            entry.failed = False
        return entry.keys.get(kid) if entry else None


def _invalid_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _decode(token: str, key: Any, issuer: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        issuer=issuer,
        options={
            "require": ["exp", "iss", "sub", "token_use", "client_id"],
            "verify_aud": False,
        },
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    """Return the verified issuer and subject as a compact JSON pair.

    Args:
        credentials: Bearer credentials supplied by FastAPI.

    Returns:
        A deterministic identifier binding issuer and non-empty subject.

    Raises:
        HTTPException: 401 for invalid credentials, 503 for invalid
            configuration or a failed JWKS request.
    """
    if credentials is None or len(credentials.credentials) > _MAX_TOKEN_LENGTH:
        raise _invalid_token()
    issuer, client_id, audience = _configuration()
    token = credentials.credentials
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if (
            header.get("alg") != "RS256"
            or "crit" in header
            or not isinstance(kid, str)
            or not kid
            or len(kid) > 256
        ):
            raise _invalid_token()
        key = _key_for(issuer, kid)
        if key is None:
            raise _invalid_token()
        try:
            claims = _decode(token, key, issuer)
        except jwt.InvalidSignatureError:
            key = _key_for(issuer, kid, refresh=True)
            if key is None:
                raise _invalid_token()
            claims = _decode(token, key, issuer)
        for name in ("exp", "nbf", "iat"):
            if name in claims and (
                isinstance(claims[name], bool)
                or not isinstance(claims[name], (int, float))
                or not math.isfinite(claims[name])
            ):
                raise _invalid_token()
        now = time.time()
        if claims["exp"] <= now or claims.get("nbf", now) > now:
            raise _invalid_token()
        subject = claims.get("sub")
        token_audience = claims.get("aud")
        if (
            claims.get("token_use") != "access"
            or claims.get("client_id") != client_id
            or not isinstance(subject, str)
            or not subject.strip()
            or subject == client_id
            or (audience is not None and "aud" not in claims)
            or (
                "aud" in claims
                and (
                    audience is None
                    or not (
                        token_audience == audience
                        or (
                            isinstance(token_audience, list)
                            and bool(token_audience)
                            and all(
                                isinstance(item, str) and item
                                for item in token_audience
                            )
                            and audience in token_audience
                        )
                    )
                )
            )
        ):
            raise _invalid_token()
        return json.dumps([issuer, subject], separators=(",", ":"))
    except _JwksError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication unavailable",
        ) from None
    except (InvalidTokenError, ValueError, TypeError, OverflowError):
        raise _invalid_token() from None
