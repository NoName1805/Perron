"""Shared fixtures: every test gets its own database and a fresh client."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ADMIN = {"email": "admin@example.com", "password": "correct horse battery", "display_name": "Admin"}
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True, scope="session")
def _no_background_downloads():
    """Tests never touch the network.

    On a cold data directory the app's lifespan starts a thread that downloads
    the OGD stop CSV. That thread raced the frame tests (a fresh clone failed
    one of them at random) and made "no network in tests" untrue.
    """
    from app.config import settings

    settings().auto_sync_stops = False
    yield


@pytest.fixture()
def client(tmp_path):
    from app import db as database

    database.reset_for_tests(f"sqlite:///{tmp_path / 'test.db'}")
    database.create_all()

    from app.auth import throttle
    from app.device_auth import nonces
    from app.ratelimit import anon_limiter, device_limiter, enroll_limiter

    # module state must not leak between tests
    throttle._fails.clear()
    throttle._locked_until.clear()
    enroll_limiter.reset()
    device_limiter.reset()
    anon_limiter.reset()
    nonces.reset()
    from app.routes_web import claim_limiter

    claim_limiter.reset()

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin(client):
    """A client with an admin account already created and logged in."""
    response = client.post("/setup", data=ADMIN, follow_redirects=False)
    assert response.status_code == 303
    return client
