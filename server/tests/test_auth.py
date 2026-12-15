import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.api import auth
from app.core.config import Settings, settings
from app.database.client import get_session

PROJECT_KEY = ec.generate_private_key(ec.SECP256R1())
ATTACKER_KEY = ec.generate_private_key(ec.SECP256R1())


def claims(**changes) -> dict:
    base = {
        "sub": str(uuid.uuid4()),
        "aud": "authenticated",
        "exp": int(time.time()) + 300,
        "email": "user@example.com",
    }
    return {k: v for k, v in (base | changes).items() if v is not None}


class FakeJWKS:
    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=PROJECT_KEY.public_key())


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "get_jwks_client", lambda: FakeJWKS())
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)

    def session():
        with Session(engine) as s:
            yield s

    app = FastAPI()
    app.dependency_overrides[get_session] = session

    @app.get("/me")
    def me(user=Depends(auth.get_current_user)):
        return {"id": str(user.id)}

    return TestClient(app)


def call(client, token):
    return client.get("/me", headers={"Authorization": f"Bearer {token}"})


def test_accepts_token_signed_by_the_project(client):
    c = claims()
    r = call(client, jwt.encode(c, PROJECT_KEY, algorithm="ES256"))
    assert r.status_code == 200
    assert r.json()["id"] == c["sub"]


def test_accepts_token_in_query_for_event_source(client):
    token = jwt.encode(claims(), PROJECT_KEY, algorithm="ES256")
    assert client.get("/me", params={"token": token}).status_code == 200


def test_accepts_legacy_shared_secret_token(client):
    assert call(client, jwt.encode(claims(), settings.supabase_jwt_secret, algorithm="HS256")).status_code == 200


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(lambda: jwt.encode(claims(), ATTACKER_KEY, algorithm="ES256"), id="forged-es256"),
        pytest.param(lambda: jwt.encode(claims(), "attacker-secret-at-least-32-characters", algorithm="HS256"), id="forged-hs256"),
        pytest.param(lambda: jwt.encode(claims(), "attacker-secret-" * 4, algorithm="HS512"), id="unexpected-algorithm"),
        pytest.param(lambda: jwt.encode(claims(), None, algorithm="none"), id="unsigned"),
        pytest.param(lambda: jwt.encode(claims(exp=int(time.time()) - 60), PROJECT_KEY, algorithm="ES256"), id="expired"),
        pytest.param(lambda: jwt.encode(claims(exp=None), PROJECT_KEY, algorithm="ES256"), id="no-expiry"),
        pytest.param(lambda: jwt.encode(claims(aud="other"), PROJECT_KEY, algorithm="ES256"), id="wrong-audience"),
        pytest.param(lambda: "not-a-token", id="garbage"),
    ],
)
def test_rejects_tokens_it_cannot_verify(client, token):
    assert call(client, token()).status_code == 401


def test_rejects_hs256_when_no_secret_is_configured(client, monkeypatch):
    token = jwt.encode(claims(), settings.supabase_jwt_secret, algorithm="HS256")
    monkeypatch.setattr(settings, "supabase_jwt_secret", None)
    assert call(client, token).status_code == 401


def test_missing_token_is_rejected(client):
    assert client.get("/me").status_code == 401


def test_key_server_outage_is_not_reported_as_a_bad_login(client, monkeypatch):
    class Down:
        def get_signing_key_from_jwt(self, token):
            raise jwt.PyJWKClientConnectionError("down")

    monkeypatch.setattr(auth, "get_jwks_client", lambda: Down())
    assert call(client, jwt.encode(claims(), PROJECT_KEY, algorithm="ES256")).status_code == 503


def test_token_contents_are_not_printed(client, capsys, caplog):
    call(client, jwt.encode(claims(email="private@example.com"), ATTACKER_KEY, algorithm="ES256"))
    out = capsys.readouterr()
    assert "private@example.com" not in out.out + out.err + caplog.text


def test_server_refuses_to_start_without_a_way_to_verify(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL")
    monkeypatch.delenv("SUPABASE_JWT_SECRET")
    with pytest.raises(ValidationError, match="SUPABASE_URL or SUPABASE_JWT_SECRET"):
        Settings(_env_file=None)
