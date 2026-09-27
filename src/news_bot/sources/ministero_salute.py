from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import date
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from news_bot.config import Config
from news_bot.sources.base import Attachment, NewsItem, NewsSource
from news_bot.toolkits.browser.base import BrowserClient
from news_bot.utils.dates import parse_italian_date

BASE_URL = (
    "https://www.salute.gov.it/new/it/avvisi/"
    "avvisi-e-richiami-di-prodotti-alimentari/"
)

TABS: list[tuple[str, str]] = [
    ("avvisi-del-ministero", "Avvisi del Ministero"),
    ("richiami-degli-operatori", "Richiami degli operatori"),
]

TAB_ROLE_LABELS = {
    "avvisi-del-ministero": "Avvisi Ministero",
    "richiami-degli-operatori": "Richiami operatori",
}


class MinisteroSaluteSource(NewsSource):
    source_id = "ministero-salute"

    def __init__(self, cfg: Config, browser: BrowserClient) -> None:
        self.cfg = cfg
        self.browser = browser

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def fetch_latest(self, since: date | None = None) -> list[NewsItem]:
        await self.browser.goto(
            BASE_URL,
            wait_selector="nav[aria-label='breadcrumb'], nav.breadcrumb, main, section, article, .view",
            wait_until="networkidle",
            timeout_ms=60_000,
        )
        await asyncio.sleep(1.0)

        stubs: list[NewsItem] = []
        for category, tab_label in TABS:
            await self._switch_to_tab(tab_label)
            await asyncio.sleep(0.8)
            await self._set_items_per_page(50)
            await asyncio.sleep(0.8)

            oldest: date | None = None
            page_num = 0
            while page_num < 30:
                page_num += 1
                await asyncio.sleep(0.5)
                html = await self.browser.content_html()
                page_stubs, has_next, page_oldest = self._parse_list_page(
                    html, category
                )
                stubs.extend(page_stubs)
                if page_oldest is not None:
                    if oldest is None or page_oldest < oldest:
                        oldest = page_oldest
                if since is not None and oldest is not None and oldest < since:
                    break
                if not has_next:
                    break
                if not await self._click_next():
                    break

        # Enrich detail pages + attachments
        enriched: list[NewsItem] = []
        for s in stubs:
            if since is not None and s.published_date is not None and s.published_date < since:
                continue
            try:
                enriched.append(await self._enrich(s))
            except Exception:
                enriched.append(s)
            await asyncio.sleep(0.2)
        return enriched

    # ------------------------------------------------------------------
    # Tab + pagination helpers
    # ------------------------------------------------------------------
    async def _switch_to_tab(self, tab_label: str) -> None:
        # Case-insensitive button match; prefer exact label, then contains, then role tab with name
        for sel in [
            f"button:has-text('{tab_label}')",
            f"button:has-text('{tab_label.upper()}')",
            f"a:has-text('{tab_label}')",
            f"[role='tab']:has-text('{tab_label}')",
            f"[data-drupal-tabs-target*='{tab_label.lower().replace(' ', '-').replace('ò','o')}']",
        ]:
            try:
                await self.browser.click(sel, timeout_ms=2_500)
                return
            except Exception:
                continue
        # Fallback: evaluate JS to find + click any element containing the label
        html = await self.browser.content_html()
        soup = BeautifulSoup(html, "html.parser")
        match = soup.find(
            lambda t: (isinstance(t, Tag) and
                       t.name in ("button", "a", "div", "li") and
                       tab_label.lower() in (t.get_text(" ", strip=True) or "").lower())
        )
        if match is None:
            raise RuntimeError(f"Could not locate tab label: {tab_label!r}")
        await self.browser.click(f"#{match.get('id', 'none')}")

    async def _set_items_per_page(self, value: int) -> None:
        for sel in [
            "select[id*='items-per-page' i]",
            "select[aria-label*='per pagina' i]",
            "select[aria-label*='Items per page' i]",
            "select[name*='items_per_page' i]",
        ]:
            try:
                await self.browser.select_option(sel, str(value), timeout_ms=3_000)
                # Some Drupals require a submit press after select
                for submit_sel in [
                    "input[type='submit'][id*='edit-submit' i]",
                    "button[type='submit'][id*='edit-submit' i]",
                ]:
                    try:
                        await self.browser.click(submit_sel, timeout_ms=2_000)
                    except Exception:
                        pass
                return
            except Exception:
                continue

    async def _click_next(self) -> bool:
        for sel in [
            "li.pager__item--next a",
            "nav.pager a[rel='next']",
            "a[rel='next']",
            "a:has-text('Successivo')",
            "li.next a",
            "a.page-link[aria-label*='Next' i]",
        ]:
            try:
                await self.browser.click(sel, timeout_ms=3_000)
                return True
            except Exception:
                continue
        return False

    # ------------------------------------------------------------------
    # List parser
    # ------------------------------------------------------------------
    _CARD_SEL_CANDIDATES = [
        "article.avviso", "article.avvisi",
        "article[class*='avviso' i]",
        "article[class*='richiamo' i]",
        "article",
        "div.view-content div.views-row",
        "div.item-list li",
        "div.teaser", "div.card",
    ]

    def _parse_list_page(
        self, html: str, category: str
    ) -> tuple[list[NewsItem], bool, date | None]:
        soup = BeautifulSoup(html, "html.parser")
        items: list[NewsItem] = []
        cards_found: list[Tag] = []
        for sel in self._CARD_SEL_CANDIDATES:
            hit = soup.select(sel)
            if len(hit) >= 3:  # reasonable list length
                cards_found = [h for h in hit if h.find("a")]
                break
        if not cards_found:
            # Fallback: pick every element containing a link to detail subpath
            detail_link_re = re.compile(r"/avvisi-sicurezza-alimentare/[^/\s]+/?$")
            for a in soup.find_all("a", href=True):
                if detail_link_re.search(a["href"]) and a.parent is not None:
                    cards_found.append(a.parent if isinstance(a.parent, Tag) else a)
            seen: set[int] = set()
            dedup: list[Tag] = []
            for c in cards_found:
                if id(c) in seen:
                    continue
                seen.add(id(c))
                dedup.append(c)
            cards_found = dedup

        oldest: date | None = None
        for c in cards_found:
            link = c.find("a", href=re.compile(r"avvisi-sicurezza-alimentare"))
            if link is None:
                link = c.find("a", href=True)
                if link is None:
                    continue
            href = link.get("href", "")
            if href.startswith("#") or href == "":
                continue
            detail_url = urljoin(BASE_URL, href)
            title = (link.get_text(" ", strip=True) or "").strip()
            if not title:
                title = (c.get_text(" ", strip=True) or "").strip()[:160]
            published = self._extract_published_date(c, soup)
            if published is not None:
                if oldest is None or published < oldest:
                    oldest = published

            items.append(
                NewsItem(
                    id=NewsItem.make_id(self.source_id, detail_url),
                    source_id=self.source_id,
                    category=category,
                    title=title,
                    product=title,
                    published_date=published,
                    detail_url=detail_url,
                    attachments=[],
                )
            )

        # has_next?
        has_next = False
        for sel in [
            "li.pager__item--next a", "nav.pager a[rel='next']", "a[rel='next']",
            "a:has-text('Successivo')", "li.next a",
        ]:
            if soup.select_one(sel) is not None:
                has_next = True
                break
        return items, has_next, oldest

    _ITALIAN_DATE_RE = re.compile(
        r"(\d{1,2})\s+(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|"
        r"agosto|settembre|ottobre|novembre|dicembre)\s+(\d{4})",
        re.I,
    )
    _ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")

    def _extract_published_date(self, card: Tag, page_soup: BeautifulSoup) -> date | None:
        blob = card.get_text(" ", strip=True) or ""
        m = self._ITALIAN_DATE_RE.search(blob)
        if m:
            return parse_italian_date(f"{m.group(1)} {m.group(2)} {m.group(3)}")
        m2 = self._ISO_DATE_RE.search(blob)
        if m2:
            y, mo, d = m2.group(1).split("-")
            return date(int(y), int(mo), int(d))
        # Search nearest <time datetime=…> element
        t = card.find("time") if isinstance(card, Tag) else None
        if isinstance(t, Tag) and t.get("datetime"):
            return parse_italian_date(t["datetime"])  # may be ISO
        return None

    # ------------------------------------------------------------------
    # Detail + Allegati enrichment
    # ------------------------------------------------------------------
    async def _enrich(self, stub: NewsItem) -> NewsItem:
        await self.browser.goto(stub.detail_url, wait_until="domcontentloaded", timeout_ms=45_000)
        await asyncio.sleep(0.5)
        html = await self.browser.content_html()
        soup = BeautifulSoup(html, "html.parser")

        fields = {
            "product": _parse_label(soup, ["Prodotto"]),
            "brand": _parse_label(soup, ["Marca"]),
            "substance_risk": _parse_label(soup, ["Sostanza/Rischio", "Sostanza", "Rischio"]),
            "country": _parse_label(soup, ["Paese di origine", "Paese"]),
            "lot_number": _parse_label(soup, ["Numero lotto", "Lotto", "N. lotto"]),
        }
        news_url = _parse_news_link(soup, stub.detail_url)
        allegati = _parse_allegati(soup, stub.detail_url)

        product = fields["product"] or stub.product or stub.title
        title = stub.title or product
        published = stub.published_date or self._extract_published_date(soup, soup)

        return replace(
            stub,
            title=title,
            product=product,
            brand=fields["brand"],
            substance_risk=fields["substance_risk"],
            country=fields["country"],
            lot_number=fields["lot_number"],
            news_url=news_url,
            published_date=published,
            attachments=allegati,
        )


# ======================================================================
# Parsing helpers (pure; used inside detail page + tests)
# ======================================================================
def _parse_label(soup: BeautifulSoup, labels: list[str]) -> str | None:
    for label in labels:
        for ignorecase in (True, False):
            pattern = re.compile(
                rf"^\s*{re.escape(label)}\s*:?\s*$",
                re.I if ignorecase else 0,
            )
            # Case 1: <dt>Prodotto</dt><dd>…</dd>
            dt = soup.find(lambda t: t.name == "dt" and pattern.match(t.get_text(" ", strip=True) or ""))
            if isinstance(dt, Tag) and dt.parent is not None:
                dd = dt.find_next_sibling("dd")
                if isinstance(dd, Tag):
                    txt = dd.get_text(" ", strip=True)
                    if txt:
                        return txt
            # Case 2: <div> <span>Prodotto:</span> <span>Caffè 2.0</span> </div>
            label_el = soup.find(
                lambda t: (isinstance(t, Tag) and
                           t.name in ("span", "strong", "em", "div", "label", "th") and
                           pattern.match(t.get_text(" ", strip=True) or ""))
            )
            if isinstance(label_el, Tag):
                sib = label_el.find_next_sibling()
                if isinstance(sib, Tag):
                    txt = sib.get_text(" ", strip=True)
                    if txt:
                        return txt
                # inline "Label: value" within same parent
                parent = label_el.parent
                if isinstance(parent, Tag):
                    txt = parent.get_text(" ", strip=True)
                    m = re.search(rf"{re.escape(label)}\s*:?\s*(.+?)(?:\n|$)", txt, re.I)
                    if m:
                        return m.group(1).strip() or None
            # Case 3: bare text inside <li> or paragraph
            txt_blob = soup.get_text(" ", strip=True)
            m = re.search(
                rf"(?mi)^{re.escape(label)}\s*:?\s*(.+?)$",
                txt_blob,
            )
            if m:
                v = m.group(1).strip()
                if v:
                    return v or None
    return None


def _parse_news_link(soup: BeautifulSoup, base: str) -> str | None:
    candidates = [
        a["href"]
        for a in soup.find_all("a", href=True)
        if ("notizie" in a["href"].lower()
            or "news" in a["href"].lower()
            or "avviso-" in a["href"].lower()
            or "sicurezza-alimentare" in a["href"].lower()
            and "http" in a["href"])
    ]
    for href in candidates:
        return urljoin(base, href)
    return None


_IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_PDF_EXT = {".pdf"}


def _mime_from_url(url: str, name: str = "") -> str:
    low = (name or url).lower()
    for ext in _IMG_EXT:
        if low.endswith(ext) or low[: -len(ext)].rstrip(".").endswith(ext[:-1]):
            pass
        if low.endswith(ext):
            if ext in {".jpg", ".jpeg"}:
                return "image/jpeg"
            if ext == ".png":
                return "image/png"
            if ext == ".webp":
                return "image/webp"
            return "image/gif"
    if low.endswith(".pdf"):
        return "application/pdf"
    return "application/octet-stream"


def _parse_allegati(soup: BeautifulSoup, base: str) -> list[Attachment]:
    out: list[Attachment] = []
    already: set[str] = set()

    # Allegati section: section/h2/h3/div containing the word
    parent: Tag | None = None
    for heading in soup.find_all(re.compile(r"^(h[1-6]|div|section|section|li)$")):
        txt = (heading.get_text(" ", strip=True) or "").lower()
        if "allegati" in txt or "allegato" in txt or "allegate" in txt:
            parent = heading if heading.name.startswith("h") else heading
            # if it's a heading, move to next block sibling or parent section
            if parent.name.startswith("h"):
                sib = parent.find_next_sibling()
                if isinstance(sib, Tag):
                    parent = sib
            break
    if parent is None:
        search_root = soup
    else:
        search_root = parent

    for a in search_root.find_all("a", href=True):
        href = a["href"]
        name = (a.get_text(" ", strip=True) or href.rsplit("/", 1)[-1] or "allegato").strip()
        full = urljoin(base, href)
        mime = _mime_from_url(full, name)
        if mime == "application/octet-stream":
            # include only if it looks like a known file
            continue
        if full in already:
            continue
        already.add(full)
        out.append(Attachment(name=name, url=full, mime=mime))

    # Also pick up inline <img> inside the article body (packaging photos shown inline)
    article = (
        soup.find("article")
        or soup.find("main")
        or soup.find(class_=re.compile(r"node|content|article", re.I))
    )
    if isinstance(article, Tag):
        for img in article.find_all("img", src=True):
            src = img["src"]
            if src.startswith("data:"):
                continue
            full = urljoin(base, src)
            if full in already:
                continue
            alt = (img.get("alt") or img.get("title") or "Immagine prodotto").strip()
            mime = _mime_from_url(full, alt)
            if not mime.startswith("image/"):
                mime = "image/jpeg"
            already.add(full)
            out.append(Attachment(name=alt, url=full, mime=mime))

    return out
