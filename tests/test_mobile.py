"""T9: the small-screen pass for a phone held in one hand (390 px).

No browser runs in this suite, so the stylesheet itself is the artefact under
test. The file is parsed into (condition, selector, declarations) triples, the
media query that applies at 390 px is located, and the values a phone would end
up with are read back out of it:

* forms are one column — the next control is below the one you just used;
* every tap target is at least 44 px, including the `small` buttons and tabs
  that drop to 36 px on a desktop;
* the drag-only slot map is replaced by the "Größe" dropdown, because HTML5
  drag & drop has no touch equivalent.

Selectors are matched literally: the rules under test are written as plain
selectors, and a literal match is all these assertions need. `width=1200` is
used as the counter-check, so a rule that leaked out of the media query (and
would restyle the desktop) fails too.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from app.db import session_scope
from app.models import Device

ORIGIN = {"origin": "http://testserver"}
STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

PHONE_WIDTH = 390
DESKTOP_WIDTH = 1200
TAP_TARGET = 44  # px, the same number as --tap


def _uncommented(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _declarations(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in body.split(";"):
        prop, sep, value = part.partition(":")
        if sep:
            out[prop.strip().lower()] = value.strip()
    return out


def _parse(css: str) -> list[tuple[str, str, dict[str, str]]]:
    """Every rule as (media condition, selector list, declarations)."""
    rules: list[tuple[str, str, dict[str, str]]] = []
    conditions: list[str] = []
    buffer = ""
    index = 0
    while index < len(css):
        char = css[index]
        if char == "{":
            prelude, buffer = buffer.strip(), ""
            if prelude.startswith("@"):  # @media / @supports: push and keep going
                conditions.append(prelude)
            else:  # a declaration block: no nesting inside, so the first } closes it
                end = css.index("}", index)
                rules.append((" and ".join(conditions), prelude,
                              _declarations(css[index + 1:end])))
                index = end
        elif char == "}":
            buffer = ""
            if conditions:
                conditions.pop()
        else:
            buffer += char
        index += 1
    return rules


CSS = _uncommented((STATIC / "style.css").read_text(encoding="utf-8"))
RULES = _parse(CSS)


def _selectors(selector_list: str) -> list[str]:
    return [s.strip() for s in selector_list.split(",")]


def _applies_at(condition: str, width: int) -> bool:
    """True when the media query is in force at `width` (conditions without a
    width, like prefers-color-scheme, count as in force)."""
    for inner in re.findall(r"\(([^)]*)\)", condition):
        match = re.fullmatch(r"\s*(max|min)-width:\s*(\d+)px\s*", inner)
        if not match:
            continue
        bound = int(match.group(2))
        if match.group(1) == "max" and width > bound:
            return False
        if match.group(1) == "min" and width < bound:
            return False
    return True


def _effective(selector: str, width: int = PHONE_WIDTH) -> dict[str, str]:
    """What `selector` ends up with at `width`, base rules first."""
    out: dict[str, str] = {}
    for condition, selector_list, declarations in RULES:
        if selector in _selectors(selector_list) and _applies_at(condition, width):
            out.update(declarations)
    return out


def _is_phone_query(condition: str) -> bool:
    """A query that covers 390 px and nothing wider than a phone in portrait."""
    match = re.search(r"max-width:\s*(\d+)px", condition)
    return bool(match) and PHONE_WIDTH <= int(match.group(1)) <= 480 \
        and "min-width" not in condition


def _phone_rules() -> list[tuple[str, dict[str, str]]]:
    return [(s, d) for c, s, d in RULES if _is_phone_query(c)]


def _px(value: str, width: int = PHONE_WIDTH) -> float:
    """A length in px, with var(--tap) resolved the way the browser would."""
    value = value.strip()
    variable = re.fullmatch(r"var\(\s*(--[\w-]+)\s*\)", value)
    if variable:
        value = _effective(":root", width).get(variable.group(1), "")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)px", value.strip())
    assert match, f"no pixel value in {value!r}"
    return float(match.group(1))


def test_the_stylesheet_has_a_phone_pass():
    assert _phone_rules(), f"no media query applies at {PHONE_WIDTH} px"


def test_forms_stack_into_one_column():
    assert _effective(".row").get("flex-direction") == "column"
    assert _effective(".row > button").get("width") == "100%"
    assert _effective(".row > select").get("width") == "100%"


def test_the_stacking_leaves_the_desktop_layout_alone():
    """A rule that escaped the media query would restyle every wide screen."""
    assert _effective(".row", DESKTOP_WIDTH).get("flex-direction") is None
    assert _effective(".row > button", DESKTOP_WIDTH).get("width") is None


@pytest.mark.parametrize("selector", [
    "button",            # base rule already gives the tap target
    "button.small",      # 36 px on a desktop
    ".btn.small",
    ".tabs a",           # a tab is a link, not a button: 36 px on a desktop
    "summary",           # the widget editor's header: 32 px on a desktop
    "input[type=text]",
    "select",
    "label.check",       # the checkbox itself stays small, its label is the target
])
def test_every_tap_target_is_at_least_44_px(selector):
    declarations = _effective(selector)
    assert "min-height" in declarations, f"{selector} has no min-height at 390 px"
    assert _px(declarations["min-height"]) >= TAP_TARGET, selector


def test_the_44_px_is_the_phone_pass_and_not_the_density():
    """.small is deliberately 36 px on a wide screen — the phone grows it back."""
    narrow = _effective(".btn.small")
    wide = _effective(".btn.small", DESKTOP_WIDTH)
    assert _px(wide["min-height"]) < TAP_TARGET
    assert _px(narrow["min-height"]) >= TAP_TARGET


def test_nothing_in_the_phone_pass_goes_below_the_tap_target():
    for selector, declarations in _phone_rules():
        if "min-height" in declarations:
            assert _px(declarations["min-height"]) >= TAP_TARGET, selector


def test_the_checkbox_grows_with_its_label():
    """A checkbox glyph may stay small — its label is the 44 px target — but at
    thumb size it grows from the 20 px desktop square."""
    narrow = _px(_effective("label.check input")["width"])
    wide = _px(_effective("label.check input", DESKTOP_WIDTH)["width"])
    assert wide < narrow <= _px(_effective("label.check")["min-height"])


def test_the_drag_map_gives_way_to_the_slot_dropdown():
    """Drag & drop is a mouse gesture; the phone picks the slot by name."""
    assert _effective(".slot-map").get("display") == "none"
    assert _effective(".drag-hint").get("display") == "none"
    assert _effective(".touch-note").get("display") == "block"
    # …and neither the map nor the hint is hidden on a wide screen
    assert _effective(".slot-map", DESKTOP_WIDTH).get("display") is None
    assert _effective(".touch-note", DESKTOP_WIDTH).get("display") == "none"


def test_the_widget_actions_are_a_row_of_reachable_targets():
    actions = _effective(".widget-actions")
    assert actions.get("width") == "100%"
    assert actions.get("margin-left") == "0"  # the desktop push-right is dropped
    # the two buttons share the line evenly; both are the .small variant that
    # test_every_tap_target_is_at_least_44_px already measured
    assert _effective(".widget-actions form").get("flex") == "1 1 120px"
    assert _effective(".widget-actions button").get("width") == "100%"


# ------------------------------------------------------------------ the markup


def _enrolled_device(client) -> str:
    started = client.post(
        "/api/v1/device/enroll", json={"hardware_id": f"MOBILE-{uuid.uuid4().hex[:6]}"}
    ).json()
    response = client.post("/enroll", data={"code": started["code"]}, headers=ORIGIN,
                           follow_redirects=False)
    device_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    with session_scope() as db:
        device = db.get(Device, uuid.UUID(device_id))
        device.config = {
            "schema": 3,
            "locale": "de",
            "schedule": {"power": "battery", "refresh_s": 300},
            "rotation": {"enabled": False, "dwell_s": 60},
            "pages": [{"id": "home", "name": "Küche", "layout": "board", "widgets": [
                {"slot": "main", "type": "clock.time", "options": {}},
            ]}],
        }
        device.config_version += 1
        db.commit()
    return device_id


def test_the_device_page_carries_the_phone_hint(admin):
    """The rules above need something to switch: the phone hint is in the page
    (hidden by default) and the widget actions carry the class they style."""
    device_id = _enrolled_device(admin)

    html = admin.get(f"/devices/{device_id}").text

    assert 'class="help touch-note"' in html
    assert 'class="help drag-hint"' in html
    assert 'class="slot-map"' in html           # still there for a mouse
    assert 'class="widget-actions"' in html
    assert "Größe" in html                      # what the hint points at
