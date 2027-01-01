from pathlib import Path

import pytest

from news_bot.sources.newsletter.prompt import parse_summary
from news_bot.sources.newsletter.render import render_section
from news_bot.sources.newsletter.split import (
    Section,
    content_sections,
    html_to_text,
    is_kicker,
    promo_reason,
)

FIXTURES = Path(__file__).parent / "fixtures" / "dds"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_synthetic_issue_keeps_topics_and_drops_promos():
    kept, skipped = content_sections(_fixture("synthetic.html"))
    assert [(s.kicker, s.title) for s in kept] == [
        ("HANDS-ON", "How to test Agents using Agents"),
        ("DEEP LEARNING", "A memory-efficient technique to train large models"),
        ("LLMs", "7 LLM generation parameters"),
    ]
    # CSS-uppercased kicker is recognized; the sale box is dropped; NO-FLUFF is past the wrap.
    assert [(s.kicker, r) for s, r in skipped] == [("IN CASE YOU MISSED IT", "lifetime access")]
    hands_on = kept[0].text
    assert "LangWatch Scenario" in hands_on and "[image: Test Agents Using Other Agents" in hands_on
    assert "Configure Crew for testing" in hands_on
    assert "In today's newsletter" not in "".join(s.text for s in kept)
    assert all("Succeed in AI Engineering" not in s.text for s in kept)


def test_kit_markup_h3_h2_pairs_win_over_uppercase_subheadings():
    # Real Kit layout: kicker <h3> + title <h2>; in-section <h4>/lone <h3> are not sections.
    box = ('<h3 class=""><strong>{k}</strong></h3>\n'
           '<h2><strong>{t}</strong></h2><p>{body}</p>')
    html = ("<h1>TODAY&#8217;S ISSUE</h1>"
            + box.format(k="RL", t="16 policy optimization methods",
                         body="PPO intro.</p><h4><strong>RLOO</strong></h4>"
                              "<p>RLOO obtains a baseline from other answers to the same prompt."
                              "</p><h3>GRPO</h3><p>GRPO compares rewards with the group average.")
            + box.format(k="LLMOps", t="KV cache-aware load balancing", body="Route by cache hits.")
            + "<h1>THAT'S A WRAP</h1>")
    kept, _ = content_sections(html)
    assert [(s.kicker, s.title) for s in kept] == [
        ("RL", "16 policy optimization methods"), ("LLMOps", "KV cache-aware load balancing")]
    assert "RLOO" in kept[0].text and "GRPO compares" in kept[0].text


@pytest.mark.parametrize("path", sorted(Path("data/newsletter_raw").glob("*.html")),
                         ids=lambda p: p.stem)
def test_real_dumps_split_sanely(path):
    """Local-only (dumps are gitignored): every real issue yields a few sane sections."""
    kept, _ = content_sections(path.read_text(encoding="utf-8"))
    assert 1 <= len(kept) <= 5
    assert all(len(s.title) < 120 and len(s.text) > 300 for s in kept)


def test_html_to_text_cleans_entities_and_invisibles():
    text = html_to_text("<p>That&#8217;s&nbsp;it&zwnj;</p><ul><li>a</li><li>b</li></ul><br><p>&lt;4h</p>")
    assert text.split("\n") == ["That's it", "- a", "- b", "<4h"]


@pytest.mark.parametrize("line,expected", [
    ("HANDS-ON", True), ("DEEP LEARNING", True), ("LLMs", True), ("IN CASE YOU MISSED IT", True),
    ("P.S.", False), ("How to test Agents", False), ("- RAG", False), ("TL;DR:", False),
    ("1) Max tokens", False),
])
def test_is_kicker(line, expected):
    assert is_kicker(line) is expected


@pytest.mark.parametrize("kicker,title,reason", [
    ("THANKSGIVING SALE", "Get 40% off", "sale"),
    ("NO-FLUFF RESOURCES TO...", "Succeed in AI Engineering roles", "no-fluff resources"),
    ("IN CASE YOU MISSED IT", "Black Friday deal", "black friday"),
    ("DEEP LEARNING", "Scaling laws, explained", None),
])
def test_promo_reason(kicker, title, reason):
    assert promo_reason(Section(kicker, title, "x")) == reason


def test_no_kicker_falls_back_to_single_section():
    kept, _ = content_sections("<p>TODAY'S ISSUE</p><p>Some title here</p><p>Body text.</p>")
    assert [(s.title, s.text) for s in kept] == [("Some title here", "Body text.")]


# ----------------------------------------------------------------------
# Model output parsing + rendering
# ----------------------------------------------------------------------
def test_parse_summary_lenient():
    raw = ("<think>hmm</think>\n**TITLE:** Activation checkpointing\n\n"
           "* Stores few activations.\n2) Recomputes the rest.\n• Costs 15-25% runtime.")
    s = parse_summary(raw)
    assert s.title == "Activation checkpointing"
    assert s.bullets == ["Stores few activations.", "Recomputes the rest.", "Costs 15-25% runtime."]


def test_parse_summary_skip_and_fallback_title():
    assert parse_summary("SKIP") is None
    assert parse_summary("**Skip.**") is None
    assert parse_summary("- only a bullet", fallback_title="T").title == "T"
    with pytest.raises(ValueError):
        parse_summary("Sorry, I can't help with that.")


def test_render_escapes_and_formats():
    html = render_section("A <b> title", ["Use `x<y` and **bold** & more"], name="Daily Dose of DS", kicker="DEEP LEARNING",
                          date="2026-11-27", url="https://mail.google.com/mail/u/0/#all/abc")
    assert html.splitlines() == [
        "<b>A &lt;b&gt; title</b>",
        "<i>Deep learning</i>",
        "",
        "• Use <code>x&lt;y</code> and <b>bold</b> &amp; more",
        "",
        '📬 <a href="https://mail.google.com/mail/u/0/#all/abc">Daily Dose of DS</a> · 2026-11-27',
    ]
