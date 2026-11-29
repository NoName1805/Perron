"""The captive portal's board name must reach the database.

A board that is fresh out of the box has no name. Rather than sending the owner to
the web UI to name it after pairing, the portal asks for it and the enrollment
request carries it — so the device shows up in the dashboard already called
"Küche". An owner-set label is never overwritten by a later re-enrollment.
"""

from __future__ import annotations

from sqlalchemy import select


def _device(hardware_id: str):
    from app.db import session_scope
    from app.models import Device

    with session_scope() as db:
        return db.scalar(select(Device).where(Device.hardware_id == hardware_id))


def test_label_from_the_portal_becomes_the_device_label(client):
    response = client.post(
        "/api/v1/device/enroll",
        json={"hardware_id": "HW-PORTAL-1", "chip_model": "esp32-s3",
              "fw_version": "0.1.0", "label": "Küche"},
    )
    assert response.status_code == 200
    assert _device("HW-PORTAL-1").label == "Küche"


def test_owner_label_survives_a_reenrollment(client):
    from app.db import session_scope
    from app.models import Device

    client.post("/api/v1/device/enroll", json={"hardware_id": "HW-PORTAL-2", "label": "Küche"})
    with session_scope() as db:
        device = db.scalar(select(Device).where(Device.hardware_id == "HW-PORTAL-2"))
        device.label = "Wohnzimmer"      # the owner renamed it in the UI
        db.commit()

    client.post("/api/v1/device/enroll", json={"hardware_id": "HW-PORTAL-2", "label": "Portal"})
    assert _device("HW-PORTAL-2").label == "Wohnzimmer"


def test_no_label_is_fine(client):
    response = client.post("/api/v1/device/enroll", json={"hardware_id": "HW-PORTAL-3"})
    assert response.status_code == 200
    assert _device("HW-PORTAL-3").label == ""
