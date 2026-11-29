"""Rate limiting: the window itself, and one 429 through the real endpoint."""

from __future__ import annotations

from app.ratelimit import SlidingWindow, enroll_limiter

ORIGIN = {"origin": "http://testserver"}


def test_window_allows_up_to_the_limit_and_then_refuses():
    limiter = SlidingWindow(limit=3, window_s=60)
    assert [limiter.allow("k")[0] for _ in range(3)] == [True, True, True]
    allowed, retry = limiter.allow("k")
    assert allowed is False
    assert retry >= 1


def test_windows_are_per_key():
    limiter = SlidingWindow(limit=1, window_s=60)
    assert limiter.allow("a")[0] is True
    assert limiter.allow("a")[0] is False
    assert limiter.allow("b")[0] is True


def test_reset_clears_the_window():
    limiter = SlidingWindow(limit=1, window_s=60)
    limiter.allow("k")
    assert limiter.allow("k")[0] is False
    limiter.reset("k")
    assert limiter.allow("k")[0] is True


def test_enrollment_endpoint_refuses_after_ten_attempts(client, monkeypatch):
    """The limit is per IP; TestClient always comes from the same one."""
    monkeypatch.setattr(enroll_limiter, "limit", 3)
    codes = []
    for i in range(5):
        response = client.post("/api/v1/device/enroll", json={"hardware_id": f"RATE-LIMIT-{i:02d}"})
        codes.append(response.status_code)

    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    assert codes[4] == 429


def test_frame_endpoint_is_limited_per_token(client, admin, monkeypatch):
    import app.routes_device as routes
    from app.ratelimit import SlidingWindow

    monkeypatch.setattr(routes, "device_limiter", SlidingWindow(limit=2, window_s=60))
    started = client.post("/api/v1/device/enroll", json={"hardware_id": "RATE-TOKEN-01"}).json()
    client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN, follow_redirects=False)
    token = client.post("/api/v1/device/enroll/poll", json={"token": started["poll_token"]}).json()[
        "device_token"
    ]

    headers = {"Authorization": f"Bearer {token}"}
    statuses = [client.get("/api/v1/device/frame", headers=headers).status_code for _ in range(3)]
    assert statuses[:2] == [200, 200]
    assert statuses[2] == 429
