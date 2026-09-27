from datetime import date

from news_bot.utils.dates import parse_italian_date, today_rome


def test_parse_italian_long_form():
    assert parse_italian_date("11 settembre 2026") == date(2026, 9, 11)
    assert parse_italian_date("1 gennaio 2025") == date(2025, 1, 1)
    assert parse_italian_date("31 dicembre 2024") == date(2024, 12, 31)


def test_parse_italian_short_form():
    assert parse_italian_date("11 set 2026") == date(2026, 9, 11)
    assert parse_italian_date("15 ago 1999") == date(1999, 8, 15)


def test_parse_iso_fallback():
    assert parse_italian_date("2026-09-11") == date(2026, 9, 11)


def test_parse_nonsense_returns_none():
    assert parse_italian_date(None) is None
    assert parse_italian_date("") is None
    assert parse_italian_date("not a date") is None


def test_today_rome_reasonable():
    d = today_rome()
    # Should never be more than +/- 1 calendar day from UTC today
    import datetime as _dt
    diff = abs((d - _dt.date.today()).days)
    assert diff <= 1
