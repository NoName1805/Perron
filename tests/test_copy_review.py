"""T10: copy review of the German UI.

Every user-visible string is either a real German sentence or a correctly cased
label. Three things are checked on the copy itself:

* the placeholder blocklist (TODO / FIXME / Lorem) is absent;
* no English label from before the review creeps back in — the list below is
  exactly the copy this task replaced, so it fails on the old templates;
* the reader is addressed with "du", never with "Sie".

The copy is read the way a reader sees it: Jinja comments and `<script>` blocks
are dropped (code comments stay English by design), tags become whitespace, and
the attributes that carry prose — `title`, `placeholder`, `alt` — are kept,
because those are just as visible as the text between the tags.

On top of the file check, the rendered pages are inspected: a page that ships a
German frame but an English button would still be a mixed UI, and a label that
only appears after a redirect (a flash message) never shows up in a template.
"""

from __future__ import annotations

import re
import uuid
from html import unescape
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}
ROOT = Path(__file__).resolve().parent.parent
HTML_FILES = [
    *sorted((ROOT / "app" / "templates").glob("*.html")),
    ROOT / "app" / "static" / "offline.html",
]

# Placeholders that must never reach a user.
BLOCKLIST = ("TODO", "FIXME", "Lorem", "XXX")

# English copy this task replaced. Matched as whole words, so a German sentence
# that merely contains "Add" or "Save" as a substring is not flagged.
ENGLISH_LEFTOVERS = (
    "Sign in", "Sign out", "Sign up", "Pair a board", "Pairing code", "Pair it",
    "Save", "Remove", "Delete", "Configure", "Create", "Add", "Use", "Preview",
    "Language", "Battery", "Refresh", "Rows", "Direction", "Symbols", "Chance",
    "Days", "Repeat", "Title", "Email", "Password", "Expires", "Role", "Plans",
    "Invites", "Sources", "Station", "Line", "Date", "Time", "Active", "Paused",
    "Available", "Unavailable", "Nothing planned yet", "No station found",
    "Nothing found", "First run", "What happens next", "Who can use this",
    "Your plans", "New plan", "Open invites", "Create an invite", "None.",
    "unknown chip", "last seen", "never seen", "daily", "one-off", "every day",
)

SIE_FORMS = ("Sie", "Ihnen", "Ihre", "Ihrem", "Ihren", "Ihrer", "Ihr")

# Values the server stores as English machine words and used to print as they
# were: a device's state, a user's role. A reader gets the German word.
MACHINE_WORDS = ("pending", "claimed", "revoked", "lost", "admin", "user")

# Everything the templates have to hand back in German. Each entry is a string a
# reader sees on one of the pages below.
GERMAN_COPY = (
    "Abmelden", "Board koppeln", "Konto", "Pläne", "Einrichten", "Erste Schritte",
    "Seite hinzufügen", "Widget hinzufügen", "Duplizieren", "Entfernen",
    "Speichern", "Vorschau", "Übernehmen", "Größe",
)


def _visible_text(path: Path) -> str:
    """The copy a reader sees in `path`, comments and code stripped out."""
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"\{#.*?#\}", "", raw, flags=re.S)  # Jinja comments: English
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)  # HTML comments: English
    raw = re.sub(r"<script\b.*?</script>", "", raw, flags=re.S | re.I)
    # `onsubmit` holds the confirm() dialogs — a sentence like any other
    prose = re.findall(r'(?:title|placeholder|alt|aria-label|onsubmit)="([^"]*)"', raw)
    body = re.sub(r"<[^>]+>", " ", raw)
    body = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " ", body, flags=re.S)
    return unescape(" ".join(prose) + " " + body)


VISIBLE = {path: _visible_text(path) for path in HTML_FILES}


def _english_copy(text: str) -> list[str]:
    """Every English leftover phrase in `text`, as whole words."""
    found: list[str] = []
    for phrase in ENGLISH_LEFTOVERS:
        pattern = r"\b" + re.escape(phrase) + r"\b" if phrase[0].isalpha() else re.escape(phrase)
        found += [match.group(0) for match in re.finditer(pattern, text)]
    return found


def _enrolled_device(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"COPY-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post(
        "/enroll", data={"code": started["code"]}, headers=ORIGIN, follow_redirects=False
    )
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3,
            "locale": "de",
            "schedule": {"power": "battery", "refresh_s": 300},
            "rotation": {"enabled": False, "dwell_s": 60},
            "pages": [{"id": "home", "name": "Küche", "layout": "tiles", "widgets": [
                {"slot": "tile1", "type": "clock.time", "options": {}},
                {"slot": "tile2", "type": "countdown", "options": {"date": "2026-12-24"}},
            ]}],
        }
        device.config_version += 1
        db.commit()
    return device_id


# --------------------------------------------------------------- the copy itself


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_no_placeholder_junk_in_the_templates(path):
    text = path.read_text(encoding="utf-8")
    for word in BLOCKLIST:
        assert word not in text, f"{path.name} still carries {word!r}"


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_no_english_label_is_left_in_the_template(path):
    left = _english_copy(VISIBLE[path])
    assert not left, f"{path.name} still shows English copy: {left}"


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_the_reader_is_addressed_with_du(path):
    text = VISIBLE[path]
    for form in SIE_FORMS:
        assert not re.search(rf"\b{form}\b", text), f"{path.name} uses the Sie form"


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_no_weekday_name_comes_from_the_server_locale(path):
    """`strftime('%a')` prints "Mon" on a German page: the server runs in the C
    locale, so weekday and month names have to come from the template."""
    text = re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.S)
    match = re.search(r"strftime\(\s*['\"][^'\"]*%[aAbB]", text)
    assert not match, f"{path.name} formats a locale-dependent name: {match.group(0)!r}"


def test_the_blocklist_test_would_notice_a_planted_todo(tmp_path):
    """The pattern above must actually match — a green test on a broken regex is
    worse than no test."""
    planted = tmp_path / "planted.html"
    planted.write_text("<p>TODO: write this page</p>", encoding="utf-8")
    assert BLOCKLIST[0] in planted.read_text(encoding="utf-8")


# ------------------------------------------------------------------ what renders


def _page_text(html: str) -> str:
    """The copy a reader sees on a rendered page: tags and code stripped."""
    html = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"[\w.+-]+@[\w.-]+", " ", text)  # an address is not copy


def _machine_words(text: str) -> list[str]:
    return [word for word in MACHINE_WORDS if re.search(rf"\b{word}\b", text)]


def _labels(html: str) -> list[str]:
    """Every clickable label on the page: buttons and `.btn` links."""
    found = []
    for match in re.finditer(r"<(button|a)\b([^>]*)>(.*?)</\1>", html, flags=re.S):
        tag, attrs, inner = match.groups()
        if tag == "a" and "btn" not in attrs:
            continue
        text = unescape(" ".join(re.sub(r"<[^>]+>", " ", inner).split()))
        found.append(text)
    return found


def _pages(admin) -> dict[str, str]:
    device_id = _enrolled_device(admin)
    urls = {
        "dashboard": "/",
        "device": f"/devices/{device_id}",
        "plans": "/plans",
        "invites": "/invites",
        "sources": "/sources",
        "account": "/account",
        "enroll": "/enroll",
    }
    return {name: admin.get(url).text for name, url in urls.items()}


def test_the_rendered_pages_speak_german(admin):
    pages = _pages(admin)
    for name, html in pages.items():
        left = _english_copy(html)
        assert not left, f"{name} renders English copy: {left}"
    joined = "\n".join(pages.values())
    for phrase in GERMAN_COPY:
        assert phrase in joined, f"no page shows {phrase!r}"


def test_every_label_on_a_page_starts_with_a_capital(admin):
    for name, html in _pages(admin).items():
        labels = _labels(html)
        assert labels, f"{name} renders no buttons at all"
        for label in labels:
            letters = [char for char in label if char.isalpha()]
            if not letters:  # an icon-only control, nothing to case
                continue
            assert letters[0].isupper(), f"{name}: label starts lower case: {label!r}"


def test_the_login_and_setup_pages_are_german(client):
    """These two only exist before an account is signed in."""
    setup = client.get("/setup")
    assert setup.status_code == 200
    assert "Erster Start" in setup.text
    assert "Konto anlegen" in setup.text
    assert "Create account" not in setup.text

    login = client.get("/login")
    assert login.status_code == 200
    assert "Anmelden" in login.text
    assert "Password" not in login.text


def test_the_flash_messages_are_german(admin):
    """A save is confirmed in the UI, not in the shell — so it is copy too."""
    device_id = _enrolled_device(admin)
    response = admin.post(
        f"/devices/{device_id}/label", data={"label": "Küche"}, headers=ORIGIN
    )
    assert "Name gespeichert." in response.text

    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        assert device.label == "Küche"


def test_a_bad_pairing_code_explains_itself_in_german(admin):
    response = admin.post(
        "/enroll", data={"code": "ZZZZZZZZ"}, headers=ORIGIN, follow_redirects=False
    )
    assert response.status_code == 200
    assert "kennt der Server nicht" in response.text
    assert "code_unknown" not in response.text


# --------------------------------------------- values that are not copy at all


def test_a_stored_state_is_shown_as_a_german_word(admin):
    """`Device.state` is "claimed" in the database. Printed as it is, the device
    page and the dashboard badge would read English."""
    device_id = _enrolled_device(admin)

    device_page = _page_text(admin.get(f"/devices/{device_id}").text)
    assert "gekoppelt" in device_page, "the device page lost its status line"
    assert not _machine_words(device_page), _machine_words(device_page)

    admin.post(f"/devices/{device_id}/revoke", headers=ORIGIN)
    dashboard = _page_text(admin.get("/").text)
    assert "gesperrt" in dashboard, "a revoked board is not labelled at all"
    assert not _machine_words(dashboard), _machine_words(dashboard)


def test_the_invite_list_names_the_role_in_german(admin):
    admin.post("/invites", data={"email": "", "role": "admin"}, headers=ORIGIN)
    invites = _page_text(admin.get("/invites").text)
    assert "Verwaltung" in invites
    assert not _machine_words(invites), _machine_words(invites)


def test_a_wrong_widget_explains_itself_in_german(admin):
    """The controller that adds a station answers a widget that takes none."""
    device_id = _enrolled_device(admin)
    with session_scope() as db:
        page_id = db.get(Device, uuid.UUID(device_id)).config["pages"][0]["id"]

    response = admin.post(
        f"/devices/{device_id}/page/{page_id}/station/add",
        data={"widget": "0", "stop_id": "60200916", "label": "Volkstheater"},
        headers=ORIGIN,
    )
    text = _page_text(response.text)
    assert "nimmt keine Haltestellen" in text, text


def test_a_missing_plan_is_reported_in_german(admin):
    """404 details of web routes become the `?err=` flash on the dashboard."""
    response = admin.post(f"/plans/{uuid.uuid4()}/delete", headers=ORIGIN)
    text = _page_text(response.text)
    assert "Plan nicht gefunden" in text, text
