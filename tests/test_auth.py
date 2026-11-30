"""Cognito authentication tests with real signatures and no network."""

import io
import json
import time
from urllib.error import URLError

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from my_agent import auth
from my_agent.config import get_settings

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example"
OTHER_ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Other"
CLIENT_ID = "app-client"


@pytest.fixture(scope="module")
def signing_keys():
    return [
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for _ in range(2)
    ]


@pytest.fixture
def setup_auth(monkeypatch, signing_keys):
    settings = get_settings().model_copy(update={
        "cognito_issuer": ISSUER,
        "cognito_client_id": CLIENT_ID,
        "cognito_audience": None,
    })
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    auth._cache.clear()
    state = {"keys": [0], "calls": 0, "error": False, "body": None}

    def public_key(index):
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(
            signing_keys[index].public_key()
        ))
        jwk.update(kid=f"key-{index}", alg="RS256", use="sig")
        return jwk

    class Opener:
        def open(self, url, timeout):
            assert url == f"{settings.cognito_issuer}/.well-known/jwks.json"
            assert timeout == auth._TIMEOUT_SECONDS
            state["calls"] += 1
            if state["error"]:
                raise URLError("unavailable")
            body = state["body"]
            if body is None:
                body = json.dumps({
                    "keys": [public_key(i) for i in state["keys"]]
                }).encode()
            return io.BytesIO(body)

    monkeypatch.setattr(auth, "build_opener", lambda *args: Opener())
    app = FastAPI()

    @app.get("/")
    def route(owner: str = Depends(auth.get_current_user)):
        return {"owner": owner}

    with TestClient(app) as client:
        yield client, state, settings
    auth._cache.clear()


def make_token(key, *, overrides=None, remove=(), headers=None):
    claims = {
        "iss": ISSUER,
        "sub": "user-123",
        "client_id": CLIENT_ID,
        "token_use": "access",
        "exp": int(time.time()) + 600,
        "nbf": int(time.time()) - 10,
    }
    claims.update(overrides or {})
    for name in remove:
        claims.pop(name, None)
    return jwt.encode(
        claims, key, algorithm="RS256", headers=headers or {"kid": "key-0"}
    )


def request(client, token):
    return client.get("/", headers={"Authorization": f"Bearer {token}"})


def test_valid_token_and_cached_key(setup_auth, signing_keys):
    client, state, _ = setup_auth
    token = make_token(signing_keys[0])
    expected_owner = json.dumps([ISSUER, "user-123"], separators=(",", ":"))
    assert request(client, token).json() == {"owner": expected_owner}
    assert request(client, token).status_code == 200
    assert state["calls"] == 1


def test_same_subject_from_different_issuers_has_distinct_owner(
    setup_auth, signing_keys
):
    client, _, settings = setup_auth
    first_owner = json.dumps([ISSUER, "user-123"], separators=(",", ":"))
    first_token = make_token(signing_keys[0])
    assert request(client, first_token).json() == {"owner": first_owner}

    settings.cognito_issuer = OTHER_ISSUER
    auth._cache.clear()
    second_owner = json.dumps(
        [OTHER_ISSUER, "user-123"], separators=(",", ":")
    )
    second_token = make_token(
        signing_keys[0], overrides={"iss": OTHER_ISSUER}
    )
    assert request(client, second_token).json() == {"owner": second_owner}
    assert first_owner != second_owner


@pytest.mark.parametrize(
    "header", [None, "", "Basic token", "Bearer", "Bearer "]
)
def test_missing_or_invalid_bearer(setup_auth, header):
    client, state, _ = setup_auth
    headers = {"Authorization": header} if header is not None else {}
    response = client.get("/", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert state["calls"] == 0


@pytest.mark.parametrize(
    "overrides,remove",
    [
        ({"iss": ISSUER + "/"}, ()),
        ({"iss": "https://evil.example"}, ()),
        ({"exp": int(time.time()) - 60}, ()),
        ({"nbf": int(time.time()) + 600}, ()),
        ({"exp": "123"}, ()),
        ({"exp": True}, ()),
        ({"token_use": "id"}, ()),
        ({"client_id": "other"}, ()),
        ({"sub": ""}, ()),
        ({"sub": "   "}, ()),
        ({"sub": CLIENT_ID}, ()),
        ({"sub": 1}, ()),
        ({}, ("iss",)),
        ({}, ("exp",)),
        ({}, ("sub",)),
        ({}, ("token_use",)),
        ({}, ("client_id",)),
    ],
)
def test_invalid_claims(setup_auth, signing_keys, overrides, remove):
    client, _, _ = setup_auth
    token = make_token(signing_keys[0], overrides=overrides, remove=remove)
    response = request(client, token)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication credentials"}


def test_audience_optional_and_validated(setup_auth, signing_keys):
    client, _, settings = setup_auth
    key = signing_keys[0]
    assert request(client, make_token(key)).status_code == 200
    for aud in ("service", None, [], ["service", 7]):
        assert request(
            client, make_token(key, overrides={"aud": aud})
        ).status_code == 401
    settings.cognito_audience = "service"
    # Configuring an audience requires the token to contain it.
    assert request(client, make_token(key)).status_code == 401
    for aud in ("service", ["other", "service"]):
        assert request(
            client, make_token(key, overrides={"aud": aud})
        ).status_code == 200
    for aud in ("other", None, [], ["service", 7]):
        assert request(
            client, make_token(key, overrides={"aud": aud})
        ).status_code == 401


def test_invalid_signature_algorithm_and_key_id(setup_auth, signing_keys):
    client, state, _ = setup_auth
    assert request(client, "not-a-jwt").status_code == 401
    assert request(client, jwt.encode(
        {"sub": "user"}, "s" * 32, algorithm="HS256",
        headers={"kid": "key-0"},
    )).status_code == 401
    assert request(
        client, make_token(signing_keys[1])
    ).status_code == 401
    assert request(
        client, make_token(signing_keys[0], headers={"kid": "unknown"})
    ).status_code == 401
    assert state["calls"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("cognito_issuer", None),
        ("cognito_issuer", "http://example.com"),
        ("cognito_issuer", ISSUER + "/"),
        ("cognito_issuer", ISSUER.replace("us-east-1_", "us-west-2_")),
        ("cognito_client_id", ""),
        ("cognito_client_id", " client "),
        ("cognito_audience", ""),
    ],
)
def test_invalid_configuration_returns_503(
    setup_auth, signing_keys, field, value
):
    client, state, settings = setup_auth
    setattr(settings, field, value)
    response = request(client, make_token(signing_keys[0]))
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication unavailable"}
    assert state["calls"] == 0


def test_real_api_configuration_failure_never_initializes_runtime(
    monkeypatch, signing_keys
):
    from my_agent import api

    settings = get_settings().model_copy(update={
        "cognito_issuer": None,
        "cognito_client_id": CLIENT_ID,
        "cognito_audience": None,
    })
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    calls = []
    api.app.dependency_overrides[api.get_runtime] = lambda: calls.append(True)
    try:
        with TestClient(api.app) as client:
            response = client.get(
                "/api/v1/documents",
                headers={"Authorization": f"Bearer {make_token(signing_keys[0])}"},
            )
        assert response.status_code == 503
        assert response.json() == {"detail": "Authentication unavailable"}
        assert calls == []
    finally:
        api.app.dependency_overrides.pop(api.get_runtime, None)


@pytest.mark.parametrize(
    "body", [b"invalid", b"{}", b'{"keys":[]}', b"x" * (1024 * 1024 + 1)]
)
def test_bad_jwks_fails_closed(setup_auth, signing_keys, body):
    client, state, _ = setup_auth
    state["body"] = body
    response = request(client, make_token(signing_keys[0]))
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication unavailable"}


def test_private_jwk_is_rejected(setup_auth, signing_keys):
    client, state, _ = setup_auth
    private_jwk = json.loads(
        jwt.algorithms.RSAAlgorithm.to_jwk(signing_keys[0])
    )
    private_jwk.update(kid="key-0", alg="RS256", use="sig")
    state["body"] = json.dumps({"keys": [private_jwk]}).encode()
    assert request(client, make_token(signing_keys[0])).status_code == 503


def test_fractional_future_nbf_is_rejected(
    setup_auth, signing_keys, monkeypatch
):
    client, _, _ = setup_auth
    now = int(time.time()) + 0.2
    future = int(now) + 0.8
    monkeypatch.setattr(auth.time, "time", lambda: now)
    token = make_token(signing_keys[0], overrides={"nbf": future})
    assert request(client, token).status_code == 401


def test_jwks_network_failure(setup_auth, signing_keys):
    client, state, _ = setup_auth
    state["error"] = True
    response = request(client, make_token(signing_keys[0]))
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication unavailable"}
    assert request(client, make_token(signing_keys[0])).status_code == 503
    assert state["calls"] == 1


def test_rotation_and_rate_limit(setup_auth, signing_keys, monkeypatch):
    client, state, _ = setup_auth
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    assert request(client, make_token(signing_keys[0])).status_code == 200
    state["keys"] = [1]
    new_token = make_token(signing_keys[1], headers={"kid": "key-1"})
    assert request(client, new_token).status_code == 401
    assert state["calls"] == 1
    clock[0] += auth._REFRESH_INTERVAL_SECONDS
    assert request(client, new_token).status_code == 200
    assert state["calls"] == 2
    assert request(client, make_token(signing_keys[0])).status_code == 401


def test_expired_cache_does_not_use_stale_keys_on_failure(
    setup_auth, signing_keys, monkeypatch
):
    client, state, _ = setup_auth
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    token = make_token(signing_keys[0])
    assert request(client, token).status_code == 200
    clock[0] += auth._CACHE_TTL_SECONDS
    state["error"] = True
    assert request(client, token).status_code == 503


def test_same_kid_rotation(setup_auth, signing_keys, monkeypatch):
    client, state, _ = setup_auth
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    assert request(client, make_token(signing_keys[0])).status_code == 200
    replacement = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(
        signing_keys[1].public_key()
    ))
    replacement.update(kid="key-0", alg="RS256", use="sig")
    state["body"] = json.dumps({"keys": [replacement]}).encode()
    clock[0] += auth._REFRESH_INTERVAL_SECONDS
    assert request(client, make_token(signing_keys[1])).status_code == 200


def test_failed_fetch_retries_after_cooldown(
    setup_auth, signing_keys, monkeypatch
):
    client, state, _ = setup_auth
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    state["error"] = True
    token = make_token(signing_keys[0])
    assert request(client, token).status_code == 503
    state["error"] = False
    assert request(client, token).status_code == 503
    clock[0] += auth._REFRESH_INTERVAL_SECONDS
    assert request(client, token).status_code == 200
    assert state["calls"] == 2


def test_cache_is_bounded(monkeypatch):
    auth._cache.clear()
    monkeypatch.setattr(auth, "_fetch_jwks", lambda issuer: {"kid": issuer})
    for index in range(auth._MAX_CACHE_ENTRIES + 2):
        assert auth._key_for(str(index), "kid") == str(index)
    assert len(auth._cache) == auth._MAX_CACHE_ENTRIES
    assert "0" not in auth._cache
    auth._cache.clear()
