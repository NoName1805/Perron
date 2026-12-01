"""The version a deployment reports must tell deployments apart.

`0.10.0` was still `0.10.0` after six deploys. The string is now
`<release>+<commit>`, where the commit comes from the image (build arg) or from
`git rev-parse` in a checkout, and `PERRON_VERSION` overrides the whole thing.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from app import version

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clear_commit_cache():
    version.git_commit.cache_clear()
    yield
    version.git_commit.cache_clear()


def test_the_package_version_matches_pyproject():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == version.VERSION


def test_the_commit_is_appended(monkeypatch):
    monkeypatch.setenv("PERRON_COMMIT", "abc1234")
    assert version.version_string() == f"{version.VERSION}+abc1234"


def test_perron_version_overrides_everything(monkeypatch):
    monkeypatch.setenv("PERRON_COMMIT", "abc1234")
    monkeypatch.setenv("PERRON_VERSION", "9.9.9-test")
    assert version.version_string() == "9.9.9-test"


def test_without_a_commit_the_release_stands_alone(monkeypatch):
    monkeypatch.delenv("PERRON_COMMIT", raising=False)
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    monkeypatch.setattr(version, "git_commit", lambda: "")
    assert version.version_string() == version.VERSION


def test_version_info_names_the_base_and_the_commit(monkeypatch):
    monkeypatch.setenv("PERRON_COMMIT", "deadbee")
    info = version.version_info()
    assert info["version"] == f"{version.VERSION}+deadbee"
    assert info["base"] == version.VERSION
    assert info["commit"] == "deadbee"


def test_health_reports_the_version(client, monkeypatch):
    monkeypatch.setenv("PERRON_VERSION", "9.9.9-health")

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["version"] == "9.9.9-health"


def test_detailed_health_reports_the_commit(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings(), "health_detail", True)
    monkeypatch.setenv("PERRON_COMMIT", "c0ffee1")

    body = client.get("/health").json()

    assert body["commit"] == "c0ffee1"
    assert body["version_base"] == version.VERSION
    assert body["version"].endswith("+c0ffee1")