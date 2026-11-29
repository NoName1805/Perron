"""i18n: parity between locales, formatting, fallbacks."""

from __future__ import annotations

from app.i18n import LOCALES, missing, normalize_locale, t


def test_no_locale_is_missing_keys() -> None:
    for locale in LOCALES:
        assert missing(locale) == set(), f"{locale}.json is missing keys"


def test_counts_in_format() -> None:
    assert t("leave_in", "en", n=7) == "leave in 7 min"
    assert t("leave_in", "de", n=7) == "in 7 Min. losgehen"
    assert t("updated", "de", time="07:42") == "Stand 07:42"


def test_viennese_countdown_kept_in_both_locales() -> None:
    assert t("countdown", "de", n=2) == "2'"
    assert t("countdown", "en", n=2) == "2'"
    assert t("countdown_minutes", "en", n=2) == "2 min"


def test_unknown_key_returns_key_and_does_not_raise() -> None:
    assert t("does.not.exist", "de") == "does.not.exist"


def test_missing_locale_falls_back_to_english() -> None:
    assert t("next", "fr") == "next"


def test_normalize_locale() -> None:
    assert normalize_locale("de-AT") == "de"
    assert normalize_locale("DE_at") == "de"
    assert normalize_locale("en-GB") == "en"
    assert normalize_locale(None) == "en"
    assert normalize_locale("xx") == "en"
