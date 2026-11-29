"""Enrollment state machine and the device frame contract."""

from __future__ import annotations

from app.config import settings

ORIGIN = {"origin": "http://testserver"}
FRAME_BYTES = 99 * 272


def enroll(client, hardware_id="AA:BB:CC:DD:EE:FF", **extra):
    response = client.post(
        "/api/v1/device/enroll",
        json={"hardware_id": hardware_id, "chip_model": "esp32-s3", "fw_version": "0.1.0", **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def claim(client, code, label="Küche"):
    return client.post(
        "/enroll", data={"code": code, "label": label}, headers=ORIGIN, follow_redirects=False
    )


def test_enrollment_happy_path(client, admin):
    started = enroll(client)
    assert started["expires_in"] == 900
    assert len(started["code"]) == 8

    pending = client.post(
        "/api/v1/device/enroll/poll", json={"token": started["poll_token"]}
    ).json()
    assert pending["status"] == "pending"

    claimed = claim(client, started["code"])
    assert claimed.status_code == 303
    assert "/devices/" in claimed.headers["location"]

    poll = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()
    assert poll["status"] == "claimed"
    assert poll["device_token"].startswith("p_")
    assert poll["label"] == "Küche"

    again = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()
    assert again["status"] == "claimed"
    assert "device_token" not in again  # delivered exactly once


def test_enrollment_code_cannot_be_used_twice(client, admin):
    started = enroll(client)
    assert claim(client, started["code"]).status_code == 303
    second = claim(client, started["code"])
    assert second.status_code == 200
    assert "schon benutzt" in second.text  # the German sentence on the pairing page


def test_wrong_code_is_rejected(client, admin):
    started = enroll(client)
    wrong = claim(client, "ZZZZZZZZ")
    assert wrong.status_code == 200
    assert "kennt der Server nicht" in wrong.text
    still = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()
    assert still["status"] == "pending"


def test_claimed_device_cannot_be_enrolled_again(client, admin):
    started = enroll(client)
    claim(client, started["code"])
    response = client.post("/api/v1/device/enroll", json={"hardware_id": "AA:BB:CC:DD:EE:FF"})
    assert response.status_code == 409


def test_frame_requires_token_when_anon_is_off(client, admin, monkeypatch):
    started = enroll(client)
    claim(client, started["code"])
    token = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()[
        "device_token"
    ]

    monkeypatch.setattr(settings(), "allow_anon_frames", False)
    assert client.get("/api/v1/device/frame").status_code == 401

    headers = {"Authorization": f"Bearer {token}"}
    frame = client.get("/api/v1/device/frame", headers=headers)
    assert frame.status_code == 200
    assert frame.headers["content-type"] == "application/octet-stream"
    assert len(frame.content) == FRAME_BYTES
    assert frame.headers["X-Frame-Bytes"] == str(FRAME_BYTES)
    assert frame.headers["X-Next-Wake"].isdigit()

    cached = client.get(
        "/api/v1/device/frame", headers={**headers, "If-None-Match": frame.headers["ETag"]}
    )
    assert cached.status_code == 304
    assert cached.content == b""


def test_revoked_token_stops_working(client, admin, monkeypatch):
    started = enroll(client, hardware_id="AA:BB:CC:DD:EE:99")
    claim(client, started["code"])
    device_token = client.post(
        "/api/v1/device/enroll/poll", json={"token": started["poll_token"]}
    ).json()["device_token"]
    headers = {"Authorization": f"Bearer {device_token}"}

    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Device

    with session_scope() as db:
        device = db.scalar(select(Device).where(Device.hardware_id == "AA:BB:CC:DD:EE:99"))
        device_id = str(device.id)

    monkeypatch.setattr(settings(), "allow_anon_frames", False)
    client.post(f"/devices/{device_id}/revoke", headers=ORIGIN, follow_redirects=False)
    assert client.get("/api/v1/device/frame", headers=headers).status_code == 401


def test_heartbeat_returns_config_once(client, admin):
    started = enroll(client)
    claim(client, started["code"])
    token = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()[
        "device_token"
    ]
    headers = {"Authorization": f"Bearer {token}"}

    first = client.post(
        "/api/v1/device/heartbeat", headers=headers, json={"battery_mv": 3990, "rssi": -60}
    )
    assert first.status_code == 200
    payload = first.json()
    assert payload["config_changed"] is True
    assert payload["config_version"] == 1
    assert payload["config"]["pages"]

    second = client.post(
        "/api/v1/device/heartbeat",
        headers=headers,
        json={"battery_mv": 3990, "rssi": -60, "config_version": 1},
    )
    assert second.json()["config_changed"] is False
    assert "config" not in second.json()


def test_frames_are_denied_by_default(client):
    """Device frames are device data: no token, no frame (finding A-07)."""
    assert client.get("/api/v1/device/frame").status_code == 401


def test_anonymous_frames_are_opt_in(client, monkeypatch):
    monkeypatch.setattr(settings(), "allow_anon_frames", True)
    response = client.get("/api/v1/device/frame")
    assert response.status_code == 200
    assert len(response.content) == FRAME_BYTES


def test_invalid_token_is_rejected(client):
    response = client.get("/api/v1/device/frame", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


def test_heartbeat_without_a_reading_clears_the_stored_voltage(client, admin):
    """A board that cannot measure its cell must not keep showing the last number.

    Unit 01 has no battery divider (Elecrow schematic, 2026-11-29), so its
    heartbeat carries no battery_mv. Reporting the previous value would put a
    voltage on the dashboard that nobody measured.
    """
    from sqlalchemy import select

    started = enroll(client)
    claim(client, started["code"])
    token = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()[
        "device_token"
    ]
    headers = {"Authorization": f"Bearer {token}"}

    client.post("/api/v1/device/heartbeat", headers=headers, json={"battery_mv": 3990})
    client.post("/api/v1/device/heartbeat", headers=headers, json={"rssi": -70})

    from app.db import session_scope
    from app.models import Device

    with session_scope() as db:
        device = db.scalar(select(Device))
        assert device.last_battery_mv is None
        assert device.last_rssi == -70
