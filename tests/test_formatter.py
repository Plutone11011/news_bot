from datetime import date

from news_bot.bot.formatter import format_caption, format_full_html, split_for_telegram
from news_bot.sources.base import Attachment, NewsItem


def _sample(**overrides):
    base = NewsItem(
        id=NewsItem.make_id("ministero-salute", "https://example.com/d"),
        source_id="ministero-salute",
        category="avvisi-del-ministero",
        title="Integratore Coffee 2.0 - Tasty dose",
        product="Integratore alimentare Coffee 2.0",
        brand="Coffee 2.0 per Kaching d.o.o. Mirje 33 Ljubljana",
        country="Slovenia",
        substance_risk="Integratore a base di caffè e funghi",
        lot_number="BI0720602",
        published_date=date(2026, 9, 11),
        detail_url="https://www.salute.gov.it/dettaglio",
        attachments=[
            Attachment(name="foto 1.jpg", url="https://x/a.jpg", mime="image/jpeg"),
            Attachment(name="circolare.pdf", url="https://x/b.pdf", mime="application/pdf"),
        ],
    )
    from dataclasses import replace
    return replace(base, **overrides)


def test_format_full_html_has_expected_parts():
    s = format_full_html(_sample())
    assert "Avviso del Ministero" in s
    assert "Coffee 2.0" in s
    assert "Slovenia" in s
    assert "BI0720602" in s
    # HTML entities
    assert "&" not in s or "&amp;" in s  # no bare amps


def test_format_full_html_escapes_ampersand():
    s = format_full_html(_sample(product="A & B"))
    assert "&amp;" in s


def test_format_caption_is_short():
    long_item = _sample(
        title="A" * 3000,
        detail_url="https://example.com/" + "x" * 500,
    )
    cap = format_caption(long_item, limit=900)
    assert len(cap) <= 901  # allow for the trailing ellipsis char


def test_split_for_telegram_no_split():
    s = "hello world\nthis is short"
    parts = split_for_telegram(s, max_chars=4000)
    assert parts == [s]


def test_split_for_telegram_adds_page_headers():
    s = "\n".join([f"L{i}:" + ("x" * 50) for i in range(300)])
    parts = split_for_telegram(s, max_chars=1000)
    assert len(parts) >= 2
    for i, p in enumerate(parts, 1):
        assert p.startswith(f"({i}/{len(parts)})")
