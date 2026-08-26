"""Named API keys: one caller can be revoked without disturbing the others.

The API previously trusted a single shared secret. That works until a key has
to change: every caller breaks at once, so in practice it never changes. It
also cannot answer "who called this", which is the first question asked when
traffic looks wrong.
"""

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from api.security import CLIENT_ATTRIBUTE, identify, require_api_key
from config.settings import Settings, settings

CRM_KEY = "crm-key-long-enough-to-be-unguessable-01"
REPORTS_KEY = "reports-key-long-enough-to-be-unguessable"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "", raising=False)
    monkeypatch.setattr(
        settings,
        "api_keys",
        f"crm:{CRM_KEY},reports:{REPORTS_KEY}",
        raising=False,
    )

    app = FastAPI()

    @app.get("/who", dependencies=[Depends(require_api_key)])
    def who(request: Request) -> dict:
        return {"client": getattr(request.state, CLIENT_ATTRIBUTE, None)}

    return TestClient(app, raise_server_exceptions=False)


def test_a_request_with_no_key_is_refused(client):
    assert client.get("/who").status_code == 401


def test_an_unrecognised_key_is_refused(client):
    response = client.get("/who", headers={"X-API-Key": "not-a-key"})
    assert response.status_code == 401


def test_each_key_is_accepted_and_names_its_caller(client):
    for name, key in (("crm", CRM_KEY), ("reports", REPORTS_KEY)):
        response = client.get("/who", headers={"X-API-Key": key})
        assert response.status_code == 200
        assert response.json()["client"] == name


def test_revoking_one_key_leaves_the_others_working(client, monkeypatch):
    """The whole point: rotating the CRM's key is not an outage for reports."""
    monkeypatch.setattr(settings, "api_keys", f"reports:{REPORTS_KEY}")

    assert client.get("/who", headers={"X-API-Key": CRM_KEY}).status_code == 401
    assert client.get("/who", headers={"X-API-Key": REPORTS_KEY}).status_code == 200


def test_no_configured_keys_leaves_the_endpoint_open(client, monkeypatch):
    """Local dev convenience. Production refuses to start in this state —
    see settings.assert_production_ready."""
    monkeypatch.setattr(settings, "api_keys", "")
    assert client.get("/who").status_code == 200


def test_a_prefix_of_a_valid_key_is_refused(client):
    assert client.get("/who", headers={"X-API-Key": CRM_KEY[:-1]}).status_code == 401


def test_identify_returns_none_rather_than_raising_on_an_unknown_key(client):
    assert identify("nonsense") is None


def test_the_legacy_single_key_still_works(monkeypatch):
    """Existing deployments set API_KEY and must keep working across this change."""
    monkeypatch.setattr(settings, "api_keys", "")
    monkeypatch.setattr(settings, "api_key", CRM_KEY)
    assert identify(CRM_KEY) == "default"


def test_an_unnamed_entry_is_rejected_at_construction():
    """Fail at start-up, not at the first request that needed the name."""
    with pytest.raises(ValueError, match="is not 'client:key'"):
        Settings(api_keys="sk_a_key_with_no_owner")
