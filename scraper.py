import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup
from flask import Flask, jsonify, render_template, request
from playwright.async_api import async_playwright

RAW_DATA_DIR = Path(__file__).resolve().parent / "raw-data"


# ── Data extraction ────────────────────────────────────────────────────────────

def _text(el, sep="\n"):
    return el.get_text(separator=sep, strip=True) if el else ""


def _section(soup, sid):
    return soup.find(attrs={"data-section-id": sid})


def _parse_jsonld(soup):
    """Return VacationRental JSON-LD block, or {}."""
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(s.string or "")
            if d.get("@type") == "VacationRental":
                return d
        except Exception:
            pass
    return {}


def _parse_overview(soup):
    """Entire serviced apartment in Islamabad · 6 guests · 2 bedrooms · 2 beds · 2 baths"""
    sec = _section(soup, "OVERVIEW_DEFAULT_V2")
    if not sec:
        return {}
    text = _text(sec)
    result = {}

    # property type is the first line before the bullets
    lines = [l.strip() for l in text.splitlines() if l.strip() and l.strip() != "·"]
    if lines:
        result["property_type"] = lines[0]

    nums = {"guests": r"(\d+)\s+guests?",
            "bedrooms": r"(\d+)\s+bedrooms?",
            "beds": r"(\d+)\s+beds?",
            "bathrooms": r"(\d+)\s+baths?"}
    for key, pattern in nums.items():
        m = re.search(pattern, text, re.I)
        if m:
            result[key] = int(m.group(1))
    return result


def _parse_host(soup):
    sec = _section(soup, "HOST_OVERVIEW_DEFAULT")
    if not sec:
        return {}
    text = _text(sec)
    host = {}

    # "Hosted by Mohammad Umar"
    m = re.search(r"Hosted by\s+(.+)", text, re.I)
    if m:
        host["name"] = m.group(1).strip()

    host["is_superhost"] = bool(re.search(r"superhost", text, re.I))

    m = re.search(r"(\d+)\s+years?\s+hosting", text, re.I)
    if m:
        host["years_hosting"] = int(m.group(1))

    # More detail from MEET_YOUR_HOST
    meet = _section(soup, "MEET_YOUR_HOST")
    if meet:
        meet_text = _text(meet)
        m = re.search(r"(\d+)\s+Reviews?", meet_text, re.I)
        if m:
            host["total_reviews"] = int(m.group(1))
        m = re.search(r"([\d.]+)\s+(?:out of 5|Rating)", meet_text, re.I)
        if m:
            host["rating"] = float(m.group(1))
        # bio: everything after "Not just a stay" or after the stats block
        bio_match = re.search(
            r"(?:Years of hosting|Years hosting).{0,60}\n+(.*)", meet_text, re.I | re.S
        )
        if bio_match:
            host["bio"] = bio_match.group(1).strip()[:1000]
    return host


def _parse_highlights(soup):
    sec = _section(soup, "HIGHLIGHTS_DEFAULT")
    if not sec:
        return []
    parts = [p.strip() for p in _text(sec, sep="|").split("|") if p.strip()]
    # Format: "Listing highlights | Title | Description | Title | Description …"
    # Descriptions end with a period; titles don't.
    highlights = []
    i = 0
    while i < len(parts):
        p = parts[i]
        if p.lower() == "listing highlights":
            i += 1
            continue
        desc = parts[i + 1] if i + 1 < len(parts) else ""
        if desc and desc.endswith("."):
            highlights.append({"feature": p, "description": desc})
            i += 2
        else:
            highlights.append({"feature": p})
            i += 1
    return highlights


def _parse_amenities(soup):
    sec = _section(soup, "AMENITIES_DEFAULT")
    if not sec:
        return [], 0
    text = _text(sec, sep="|")

    # Total count from "Show all N amenities"
    total = 0
    m = re.search(r"Show all (\d+) amenities", text, re.I)
    if m:
        total = int(m.group(1))

    # Parse individual lines: strip header, footer, "Unavailable:" prefix
    raw = [t.strip() for t in text.split("|") if t.strip()]
    skip = {"what this place offers", "show all amenities", "amenities"}
    items = []
    for r in raw:
        low = r.lower()
        if any(s in low for s in skip):
            continue
        if re.match(r"show all \d+", low):
            continue
        items.append(r)
    return items, total


def _parse_sleeping(soup):
    sec = _section(soup, "SLEEPING_ARRANGEMENT_WITH_IMAGES")
    if not sec:
        return []
    text = _text(sec, sep="|")
    rooms = []
    parts = [p.strip() for p in text.split("|") if p.strip()]
    i = 0
    while i < len(parts):
        p = parts[i]
        if re.match(r"bedroom\s*\d+", p, re.I):
            bed_info = parts[i + 1] if i + 1 < len(parts) else ""
            rooms.append({"room": p, "beds": bed_info})
            i += 2
        else:
            i += 1
    return rooms


def _parse_policies(soup):
    sec = _section(soup, "POLICIES_DEFAULT")
    if not sec:
        return {}
    text = _text(sec, sep="|")
    parts = [p.strip() for p in text.split("|") if p.strip()]
    policies = {}

    # Cancellation
    ci = next((i for i, p in enumerate(parts) if "cancellation policy" in p.lower()), -1)
    if ci >= 0 and ci + 1 < len(parts):
        policies["cancellation_policy"] = parts[ci + 1]

    # Check-in / checkout
    for p in parts:
        m = re.search(r"check.?in[:\s]+([\d:]+\s*[AP]M.*)", p, re.I)
        if m:
            policies["checkin"] = m.group(1).strip()
        m = re.search(r"checkout?\s+before\s+([\d:]+\s*[AP]M)", p, re.I)
        if m:
            policies["checkout"] = m.group(1).strip()

    # Max guests
    m = re.search(r"(\d+)\s+guests?\s+maximum", text, re.I)
    if m:
        policies["max_guests"] = int(m.group(1))

    # Safety items
    safety = [p for p in parts if any(k in p.lower()
              for k in ["smoke alarm", "carbon monoxide", "security camera", "pool", "weapon", "dangerous"])]
    if safety:
        policies["safety_info"] = safety

    return policies


def _parse_reviews(soup):
    sec = _section(soup, "REVIEWS_DEFAULT")
    if not sec:
        return {}
    text = _text(sec, sep="|")
    reviews = {}

    # Overall
    m = re.search(r"([\d.]+)\s+out of 5\s+from\s+(\d+)\s+reviews?", text, re.I)
    if m:
        reviews["overall"] = float(m.group(1))
        reviews["count"] = int(m.group(2))

    # Star distribution
    dist = {}
    for n in range(1, 6):
        m = re.search(rf"{n}\s+stars?,\s+([\d]+)%", text, re.I)
        if m:
            dist[f"{n}_star_pct"] = int(m.group(1))
    if dist:
        reviews["star_distribution"] = dist

    # Category scores: "Cleanliness4.9" — decimal point required to exclude integer mention counts
    categories = {}
    for div in sec.find_all("div"):
        t = div.get_text(strip=True)
        m = re.match(r"^(Cleanliness|Accuracy|Check-in|Communication|Location|Value)(\d+\.\d+)$", t)
        if m:
            categories[m.group(1).lower()] = float(m.group(2))
    if categories:
        reviews["categories"] = categories

    guest_reviews = _parse_review_cards(sec)
    if guest_reviews:
        reviews["guest_reviews"] = guest_reviews

    return reviews


def _parse_review_cards(container) -> list:
    """Extract review cards from a BeautifulSoup container.

    Supports two layouts:
    - Modal: div[data-review-id] wrappers (confirmed from modal HTML)
    - Page section: role="listitem" wrappers (used in the inline preview)
    """
    # ── Modal layout: div[data-review-id] ─────────────────────────────────────
    modal_cards = container.find_all("div", attrs={"data-review-id": True})
    if modal_cards:
        cards = []
        for card in modal_cards:
            rev = {}
            title_div = card.find("div", id=re.compile(r"_title$"))
            if title_div:
                h2 = title_div.find("h2")
                if h2:
                    rev["reviewer"] = h2.get_text(strip=True)
                loc_div = title_div.find("div", class_="s15w4qkt")
                if loc_div:
                    rev["location"] = loc_div.get_text(strip=True)
            for span in card.find_all("span"):
                m = re.match(r"Rating,\s*(\d)\s*stars?", span.get_text(strip=True), re.I)
                if m:
                    rev["rating"] = int(m.group(1))
                    break
            for div in card.find_all("div"):
                if div.get("aria-hidden"):
                    continue
                txt = div.get_text(strip=True)
                if re.match(
                    r"\d+\s+(?:week|month|day)s?\s+ago"
                    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d{4}",
                    txt, re.I,
                ):
                    rev["date"] = txt
                    break
            for div in card.find_all("div"):
                if div.get("aria-hidden"):
                    continue
                txt = div.get_text(strip=True)
                if re.match(r"stayed\b", txt, re.I):
                    rev["trip_type"] = txt
                    break
            text_el = card.find("span", class_="ljci3ej")
            if text_el:
                rev["text"] = text_el.get_text(separator="\n", strip=True)
            if rev.get("reviewer") or rev.get("text"):
                cards.append(rev)
        return cards

    # ── Page-section layout: role="listitem" ──────────────────────────────────
    cards = []
    for li in container.find_all(attrs={"role": "listitem"}):
        parts = [p.strip() for p in li.get_text(separator="|", strip=True).split("|") if p.strip()]
        if not parts:
            continue
        rev = {}
        rev["reviewer"] = parts[0]
        if len(parts) > 1:
            rev["location"] = parts[1]
        for p in parts:
            m = re.search(r"Rating,\s*(\d)\s*stars?", p, re.I)
            if m:
                rev["rating"] = int(m.group(1))
                break
        for p in parts:
            if re.search(
                r"\d+\s+(?:week|month|day)s?\s+ago"
                r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d{4}",
                p, re.I,
            ):
                rev["date"] = p
                break
        for p in parts:
            if "stayed" in p.lower():
                rev["trip_type"] = p
                break
        noise = {rev.get("reviewer"), rev.get("location"), rev.get("date"),
                 rev.get("trip_type"), "Show more", ",", "·"}
        candidates = [p for p in parts if p not in noise
                      and not re.match(r"Rating,", p, re.I)
                      and len(p) > 20]
        if candidates:
            rev["text"] = max(candidates, key=len)
        cards.append(rev)
    return cards


def _parse_location(soup):
    sec = _section(soup, "LOCATION_DEFAULT")
    if not sec:
        return {}
    text = _text(sec, sep="\n")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    addr = next((l for l in lines if "," in l and len(l) > 10), "")
    return {"address": addr} if addr else {}


def _parse_pricing(soup):
    el = soup.find(attrs={"aria-label": re.compile(r"\$[\d,]+ for \d+ night", re.I)})
    if not el:
        return {}
    label = el["aria-label"]
    pricing = {"raw": label}
    m = re.search(r"\$([\d,]+) for (\d+) night", label)
    if m:
        pricing["price_per_night_usd"] = m.group(1).replace(",", "")
        pricing["nights"] = int(m.group(2))
    m = re.search(r"originally \$([\d,]+)", label)
    if m:
        pricing["original_price_usd"] = m.group(1).replace(",", "")
    return pricing


def _parse_amenities_modal(html: str) -> dict:
    """Parse the 'What this place offers' modal HTML.
    Returns {category: [{name, note?}]} with unavailable items flagged."""
    soup = BeautifulSoup(html, "html.parser")

    def _make_item(li):
        title_el = li.find("div", id=re.compile(r"-row-title$"))
        if not title_el:
            return None
        name = title_el.get_text(strip=True)
        if not name:
            return None
        item: dict = {"name": name}
        note_el = li.find("div", class_=re.compile(r"s9gst5p|subtitle|note", re.I))
        if note_el and note_el.get_text(strip=True) != name:
            item["note"] = note_el.get_text(strip=True)
        if li.find(style=re.compile("line-through", re.I)):
            item["unavailable"] = True
        return item

    def _count_items(result: dict) -> int:
        return sum(len(items) for items in result.values())

    candidates: list[dict] = []

    # Strategy 1: Airbnb's component wrapper class (one block per category)
    by_section: dict = {}
    for section in soup.find_all("div", class_="_11jhslp"):
        h2 = section.find("h2")
        category = h2.get_text(strip=True) if h2 else "Other"
        items = [_make_item(li) for li in section.find_all("li")]
        items = [i for i in items if i]
        if items:
            by_section[category] = items
    if by_section:
        candidates.append(by_section)

    # Strategy 2: walk h2 tags as dividers, collect following li items
    by_h2: dict = {}
    current_cat = "Other"
    for tag in soup.find_all(["h2", "li"]):
        if tag.name == "h2":
            text = tag.get_text(strip=True)
            if text and len(text) < 80:
                current_cat = text
        else:
            item = _make_item(tag)
            if item:
                by_h2.setdefault(current_cat, []).append(item)
    if by_h2:
        candidates.append(by_h2)

    # Strategy 3: flat list — no categories
    flat_items = [_make_item(li) for li in soup.find_all("li")]
    flat_items = [i for i in flat_items if i]
    if flat_items:
        candidates.append({"Amenities": flat_items})

    if not candidates:
        return {}

    # Prefer the parse that yields the most amenity rows (avoids early partial matches)
    return max(candidates, key=_count_items)


def _build_ratings(ld, soup):
    reviews = _parse_reviews(soup)
    ag = ld.get("aggregateRating") or {}
    overall = ag.get("ratingValue") or reviews.pop("overall", None)
    review_count = int(ag.get("ratingCount") or 0) or reviews.pop("count", 0)
    # rename "count" -> already removed above; keep rest
    reviews.pop("count", None)
    return {"overall": overall, "review_count": review_count, **reviews}


def parse_html(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    ld = _parse_jsonld(soup)
    overview = _parse_overview(soup)
    amenities, amenity_total = _parse_amenities(soup)

    data = {
        "url": url,
        "scraped_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "title": ld.get("name", ""),
        "description": ld.get("description", ""),
        "property_type": overview.get("property_type", ""),
        "location": {
            **_parse_location(soup),
            "city": (ld.get("address") or {}).get("addressLocality", ""),
            "latitude": ld.get("latitude"),
            "longitude": ld.get("longitude"),
        },
        "capacity": {
            k: overview[k]
            for k in ("guests", "bedrooms", "beds", "bathrooms")
            if k in overview
        },
        "sleeping_arrangements": _parse_sleeping(soup),
        "host": _parse_host(soup),
        "highlights": _parse_highlights(soup),
        "amenities": {
            "listed": amenities,
            "total_count": amenity_total,
        },
        "ratings": _build_ratings(ld, soup),
        "pricing": _parse_pricing(soup),
        "policies": _parse_policies(soup),
        "images": ld.get("image", []),
    }

    return data


# ── URL helpers ────────────────────────────────────────────────────────────────

def parse_property_urls(text: str) -> list[str]:
    """Parse Airbnb room URLs from a text file (one per line, comma-separated, or quoted)."""
    urls: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[\n,]+", text):
        url = raw.strip().strip('"').strip("'").rstrip(",")
        if not url or url.startswith("#"):
            continue
        if not url.startswith("http") or "airbnb" not in url.lower():
            continue
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def property_id_from_url(url: str) -> str | None:
    m = re.search(r"/rooms/(\d+)", url)
    return m.group(1) if m else None


# ── Browser automation ─────────────────────────────────────────────────────────

async def _scrape_page(page, url: str) -> dict:
    await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    # Let JS hydrate the page
    await page.wait_for_timeout(3_500)

    # Scroll down gradually so lazy-loaded sections (reviews, host) render
    for y in range(0, 8000, 600):
        await page.evaluate(f"window.scrollTo(0, {y})")
        await page.wait_for_timeout(200)

    # Wait for at least one review card to appear (up to 8 s)
    try:
        await page.wait_for_selector(
            '[data-section-id="REVIEWS_DEFAULT"] [role="listitem"]',
            timeout=8_000,
        )
    except Exception:
        pass  # no reviews on this listing, continue anyway

    # Scroll back to top before grabbing amenities button
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(400)

    # ── Amenities modal ───────────────────────────────────────────
    all_amenities = None
    try:
        # Scroll amenities section into view
        await page.evaluate("""
            () => {
                const sec = document.querySelector('[data-section-id="AMENITIES_DEFAULT"]');
                if (sec) sec.scrollIntoView({behavior:'instant', block:'center'});
            }
        """)
        await page.wait_for_timeout(600)

        clicked_am = await page.evaluate("""
            () => {
                const btn = Array.from(document.querySelectorAll('button'))
                    .find(b => /show all.*amenities/i.test(b.innerText || b.textContent || ''));
                if (btn) { btn.scrollIntoView(); btn.click(); return true; }
                return false;
            }
        """)
        if clicked_am:
            await page.wait_for_selector(
                '[data-testid="modal-container"] [id$="-row-title"]',
                timeout=8_000,
            )
            await page.wait_for_timeout(600)

            amenities_html = await page.evaluate("""
                () => {
                    const panel = document.querySelector('[data-testid="modal-container"]');
                    if (panel) return panel.outerHTML;

                    const rows = document.querySelectorAll('[id$="-row-title"]');
                    if (!rows.length) return '';
                    let el = rows[0];
                    while (el && el.parentElement && el.tagName !== 'BODY') {
                        el = el.parentElement;
                        if (el.querySelectorAll('[id$="-row-title"]').length >= rows.length) break;
                    }
                    return el ? el.outerHTML : '';
                }
            """)
            row_count = amenities_html.count('-row-title')
            h2_count = amenities_html.count('<h2')
            print(f"[amenities-modal] captured HTML: {row_count} row-title refs, {h2_count} h2 tags", flush=True)
            all_amenities = _parse_amenities_modal(amenities_html)
            print(f"[amenities-modal] parsed {sum(len(v) for v in all_amenities.values())} items across {len(all_amenities)} categories", flush=True)

            await page.evaluate("""
                () => {
                    const btn = document.querySelector('[data-testid="modal-container"] button[aria-label="Close"]')
                        || document.querySelector('button[aria-label="Close"]');
                    if (btn) btn.click();
                }
            """)
            await page.wait_for_timeout(500)
        else:
            print("[amenities-modal] button not found", flush=True)
    except Exception as exc:
        print(f"[amenities-modal] {exc}", flush=True)
        all_amenities = None

    # ── Reviews modal ─────────────────────────────────────────────
    all_reviews_html = None
    try:
        await page.wait_for_timeout(800)

        await page.evaluate("""
            () => {
                const sec = document.querySelector('[data-section-id="REVIEWS_DEFAULT"]');
                if (sec) sec.scrollIntoView({behavior:'instant', block:'center'});
            }
        """)
        await page.wait_for_timeout(800)

        rev_btns = await page.evaluate("""
            () => Array.from(document.querySelectorAll('button, a'))
                .filter(e => /review/i.test(e.innerText || e.textContent))
                .map(e => (e.innerText || e.textContent).trim().slice(0, 80))
        """)
        print(f"[reviews-modal] candidate elements: {rev_btns}", flush=True)

        clicked_rev = await page.evaluate("""
            () => {
                const el = Array.from(document.querySelectorAll('button, a, [role="button"]'))
                    .find(e => /show all.*review/i.test(e.innerText || e.textContent));
                if (el) { el.scrollIntoView(); el.click(); return true; }
                return false;
            }
        """)

        if clicked_rev:
            await page.wait_for_selector('[role="dialog"]', timeout=10_000)

            try:
                await page.wait_for_selector('[data-review-id]', timeout=8_000)
            except Exception:
                print("[reviews-modal] no [data-review-id] cards appeared", flush=True)
            await page.wait_for_timeout(800)

            prev_count = 0
            stable = 0
            for i in range(60):
                count = await page.evaluate(
                    "() => document.querySelectorAll('[data-review-id]').length"
                )
                print(f"[reviews-modal] scroll {i+1}, review count={count}", flush=True)
                if count > 0 and count == prev_count:
                    stable += 1
                    if stable >= 3:
                        break
                else:
                    stable = 0
                prev_count = count
                await page.evaluate("""
                    () => {
                        const panel = document.querySelector(
                            '[data-testid="pdp-reviews-modal-scrollable-panel"]');
                        const target = panel || document.querySelector('[role="dialog"]');
                        if (target) target.scrollTop += 2000;
                    }
                """)
                await page.wait_for_timeout(1000)

            all_reviews_html = await page.evaluate("""
                () => {
                    const panel = document.querySelector(
                        '[data-testid="pdp-reviews-modal-scrollable-panel"]');
                    if (panel) return panel.outerHTML;
                    const cards = document.querySelectorAll('[data-review-id]');
                    if (cards.length) {
                        const wrap = document.createElement('div');
                        cards.forEach(c => wrap.appendChild(c.cloneNode(true)));
                        return wrap.innerHTML;
                    }
                    const d = document.querySelector('[role="dialog"]');
                    return d ? d.innerHTML : '';
                }
            """)
            await page.evaluate("""
                () => {
                    const btn = document.querySelector('[role="dialog"] button[aria-label="Close"]');
                    if (btn) btn.click();
                }
            """)
            await page.wait_for_timeout(400)
        else:
            print("[reviews-modal] button not found — no element matched /show all.*review/i", flush=True)
    except Exception as exc:
        print(f"[reviews-modal] {exc}", flush=True)
        all_reviews_html = None

    html = await page.content()
    data = parse_html(html, url)

    if all_amenities:
        data["amenities"]["by_category"] = all_amenities
        data["amenities"]["listed"] = [
            item["name"]
            for items in all_amenities.values()
            for item in items
        ]

    if all_reviews_html:
        modal_soup = BeautifulSoup(all_reviews_html, "html.parser")
        by_id = modal_soup.find_all("div", attrs={"data-review-id": True})
        print(f"[parse] BS4 found {len(by_id)} data-review-id divs in captured HTML", flush=True)
        modal_reviews = _parse_review_cards(modal_soup)
        print(f"[parse] parsed {len(modal_reviews)} review cards from modal", flush=True)
        if modal_reviews:
            data["ratings"]["guest_reviews"] = modal_reviews

    return data


async def scrape_airbnb(url: str) -> dict:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--guest"],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()
        try:
            return await _scrape_page(page, url)
        finally:
            await browser.close()


async def scrape_properties_to_folder(urls: list[str], output_dir: Path | None = None) -> dict:
    """Scrape multiple listings and save each as raw-data/{property_id}.json."""
    out = output_dir or RAW_DATA_DIR
    out.mkdir(parents=True, exist_ok=True)

    summary = {
        "output_dir": str(out),
        "total": len(urls),
        "saved": [],
        "failed": [],
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--guest"],
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
        )
        try:
            for idx, url in enumerate(urls, start=1):
                prop_id = property_id_from_url(url)
                if not prop_id:
                    summary["failed"].append({
                        "url": url,
                        "error": "Could not extract property ID from URL",
                    })
                    continue

                print(f"[batch] {idx}/{len(urls)} scraping {prop_id} …", flush=True)
                page = await context.new_page()
                try:
                    data = await _scrape_page(page, url)
                    out_path = out / f"{prop_id}.json"
                    with open(out_path, "w", encoding="utf-8") as f:
                        json.dump(data, f, indent=2, ensure_ascii=False)
                    summary["saved"].append({
                        "property_id": prop_id,
                        "url": url,
                        "file": str(out_path),
                        "title": data.get("title", ""),
                    })
                    print(f"[batch] saved {out_path.name}", flush=True)
                except Exception as exc:
                    summary["failed"].append({
                        "property_id": prop_id,
                        "url": url,
                        "error": str(exc),
                    })
                    print(f"[batch] failed {prop_id}: {exc}", flush=True)
                finally:
                    await page.close()
        finally:
            await browser.close()

    return summary


# ── Flask web server ───────────────────────────────────────────────────────────

app = Flask(__name__)


@app.route("/")
def index():
    return render_template("index.html")

@app.route("/scrape-batch", methods=["POST"])
def scrape_batch():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"status": "error", "message": "No file uploaded"}), 400

    text = file.read().decode("utf-8", errors="replace")
    urls = parse_property_urls(text)
    if not urls:
        return jsonify({
            "status": "error",
            "message": "No valid Airbnb property URLs found in the uploaded file",
        }), 400

    try:
        summary = asyncio.run(scrape_properties_to_folder(urls))
        return jsonify({"status": "ok", "data": summary})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/scrape", methods=["POST"])
def scrape():
    data = request.get_json()
    url = (data or {}).get("url", "").strip()
    if not url:
        return jsonify({"status": "error", "message": "No URL provided"}), 400
    try:
        result = asyncio.run(scrape_airbnb(url))
        return jsonify({"status": "ok", "data": result})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


if __name__ == "__main__":
    import threading
    import webbrowser
    threading.Timer(1.0, lambda: webbrowser.open("http://localhost:5000")).start()
    app.run(host="127.0.0.1", port=5000, debug=False)
