#!/usr/bin/env python3
"""
akiyascout scraper -- LIFULL HOME'S 空き家バンク (national akiya bank)

Design notes
------------
* Unknown values are stored as null (None). Nothing is ever invented.
* Listings are discovered by their links (/akiyabank/b-<id>/), the one URL pattern
  that is confirmed on the live site, then fields are parsed by Japanese labels
  (価格, 土地面積, 建物面積, 築年月, 間取り, 交通...) rather than guessed CSS classes.
* Prefectures are crawled in a rotating order and the position is saved in
  data/crawl_state.json, so a time-limited run picks up where the last one stopped.
* Honest user agent, robots.txt respected, polite delays, and the crawl stops
  if the site starts answering 403/429/503.
* Env vars (all optional): TIME_BUDGET_SEC, MAX_PAGES_PER_PREF, DETAIL_BUDGET,
  GEMINI_API_KEY, GEMINI_MODEL, GEMINI_MAX_PER_RUN, INCLUDE_RENTALS, PREFS, DEBUG_DIR.
  Example for a quick test:  PREFS=yamanashi MAX_PAGES_PER_PREF=2 python scraper.py
"""
import os
import re
import sys
import json
import time
import random
import logging
import unicodedata
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover
    PLAYWRIGHT_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("akiyascout")

BASE = "https://www.homes.co.jp"
REPO = os.environ.get("GITHUB_REPOSITORY", "akiyascout")
USER_AGENT = f"akiyascout/2.0 (+https://github.com/{REPO}; hobby akiya aggregator)"
SOURCE_CODE = "LIFULL"
SOURCE_NAME = "LIFULL HOME'S Akiya Bank"
CARD_LINK_SEL = 'a[href*="/akiyabank/b-"]'
ID_RE = re.compile(r"^LIFULL-b\d+$")

# (region slug, prefecture slug, English, Japanese) -- URL pattern /akiyabank/<region>/<pref>/
# taken from the live LIFULL 空き家バンク homepage.
_REGIONS = {
    "tohoku": [("hokkaido", "Hokkaido", "北海道"), ("aomori", "Aomori", "青森県"), ("iwate", "Iwate", "岩手県"),
               ("miyagi", "Miyagi", "宮城県"), ("akita", "Akita", "秋田県"), ("yamagata", "Yamagata", "山形県"),
               ("fukushima", "Fukushima", "福島県")],
    "kanto": [("tokyo", "Tokyo", "東京都"), ("kanagawa", "Kanagawa", "神奈川県"), ("saitama", "Saitama", "埼玉県"),
              ("chiba", "Chiba", "千葉県"), ("ibaraki", "Ibaraki", "茨城県"), ("tochigi", "Tochigi", "栃木県"),
              ("gunma", "Gunma", "群馬県")],
    "hokuriku": [("niigata", "Niigata", "新潟県"), ("toyama", "Toyama", "富山県"), ("ishikawa", "Ishikawa", "石川県"),
                 ("fukui", "Fukui", "福井県"), ("yamanashi", "Yamanashi", "山梨県"), ("nagano", "Nagano", "長野県")],
    "tokai": [("aichi", "Aichi", "愛知県"), ("gifu", "Gifu", "岐阜県"), ("shizuoka", "Shizuoka", "静岡県"),
              ("mie", "Mie", "三重県")],
    "kinki": [("osaka", "Osaka", "大阪府"), ("hyogo", "Hyogo", "兵庫県"), ("kyoto", "Kyoto", "京都府"),
              ("shiga", "Shiga", "滋賀県"), ("nara", "Nara", "奈良県"), ("wakayama", "Wakayama", "和歌山県")],
    "chugoku": [("tottori", "Tottori", "鳥取県"), ("shimane", "Shimane", "島根県"), ("okayama", "Okayama", "岡山県"),
                ("hiroshima", "Hiroshima", "広島県"), ("yamaguchi", "Yamaguchi", "山口県"),
                ("tokushima", "Tokushima", "徳島県"), ("kagawa", "Kagawa", "香川県"), ("ehime", "Ehime", "愛媛県"),
                ("kochi", "Kochi", "高知県")],
    "kyushu": [("fukuoka", "Fukuoka", "福岡県"), ("saga", "Saga", "佐賀県"), ("nagasaki", "Nagasaki", "長崎県"),
               ("kumamoto", "Kumamoto", "熊本県"), ("oita", "Oita", "大分県"), ("miyazaki", "Miyazaki", "宮崎県"),
               ("kagoshima", "Kagoshima", "鹿児島県"), ("okinawa", "Okinawa", "沖縄県")],
}
PREFECTURES: List[Dict[str, str]] = [
    {"region": r, "slug": s, "en": en, "jp": jp} for r, items in _REGIONS.items() for (s, en, jp) in items
]
PREF_BY_JP = {p["jp"]: p for p in PREFECTURES}
assert len(PREFECTURES) == 47


# --------------------------------------------------------------------------------------
# Parsing helpers (pure functions, unit-testable without a browser)
# --------------------------------------------------------------------------------------
def norm(text: str) -> str:
    """NFKC-normalise (full-width digits -> ASCII, '㎡' -> 'm2') and collapse whitespace."""
    t = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", t).strip()


def after_label(text: str, labels: List[str], span: int = 40) -> Optional[str]:
    m = re.search(r"(?:%s)\s*[:|]?\s*(.{0,%d})" % ("|".join(labels), span), text)
    return m.group(1) if m else None


def parse_price_jpy(text: Optional[str]) -> Optional[int]:
    """'1億2,000万円' / '280万円' / '1,500,000円' / '0円' / '無償' -> int yen. None if not stated."""
    if not text:
        return None
    t = text.replace(",", "")
    m = re.search(r"(?:(\d+(?:\.\d+)?)\s*億\s*)?(\d+(?:\.\d+)?)\s*万\s*円", t)
    if m:
        oku = float(m.group(1)) if m.group(1) else 0.0
        return int(round(oku * 1e8 + float(m.group(2)) * 1e4))
    m = re.search(r"(\d+(?:\.\d+)?)\s*億\s*円", t)
    if m:
        return int(round(float(m.group(1)) * 1e8))
    m = re.search(r"(?<![\d.])(\d+)\s*円(?!\s*/\s*(?:m|坪|月))", t)
    if m:
        return int(m.group(1))
    if re.search(r"無償|無料", t):
        return 0
    return None


AREA_UNIT = r"(m2|平米|平方メートル|坪)"


def _area(num: str, unit: str) -> float:
    v = float(num.replace(",", ""))
    return round(v * 3.30579, 1) if unit == "坪" else round(v, 1)


def parse_labeled_area(text: str, labels: str) -> Optional[float]:
    m = re.search(r"(?:%s)[^\d]{0,8}?(\d[\d,]*(?:\.\d+)?)\s*%s" % (labels, AREA_UNIT), text)
    return _area(m.group(1), m.group(2)) if m else None


LAND_LABELS = "土地面積|敷地面積|土地|敷地"
BLDG_LABELS = "建物面積|延床面積|延べ床面積|延べ面積|建築面積|床面積|建物"
STATION_RE = re.compile(
    r"([^\s|/、,()（）【】\[\]]{1,14}?駅)\s*[|:]?\s*(?:から)?\s*(?:徒歩|歩)\s*(\d{1,3})\s*分"
)
LAYOUT_RE = re.compile(r"(?<![A-Za-z0-9])(\d{1,2}(?:S?LDK|S?DK|S?LK|S?K|R))(?![A-Za-z])")
ERA_BASE = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988, "令和": 2018}


def parse_year_built(text: str, labeled_only: bool = False) -> Optional[str]:
    seg = after_label(text, ["築年月", "築年数", "築年", "建築年月", "建築年", "建築時期"], 30)
    pools = [seg] if seg else []
    if not labeled_only:
        pools.append(text)
    for pool in pools:
        m = re.search(r"(明治|大正|昭和|平成|令和)\s*(元|\d{1,2})\s*年", pool)
        if m:
            n = 1 if m.group(2) == "元" else int(m.group(2))
            return str(ERA_BASE[m.group(1)] + n)
        if pool is seg:
            m = re.search(r"(?<!\d)(1[89]\d{2}|20[0-3]\d)\s*年", pool)
            if m:
                return m.group(1)
            m = re.search(r"築\s*(?:約)?\s*(\d{1,3})\s*年", pool) or re.search(r"^\s*(?:約)?(\d{1,3})\s*年", pool)
            if m and 0 <= int(m.group(1)) <= 150:
                return str(datetime.now(timezone.utc).year - int(m.group(1)))
        else:
            m = re.search(r"築\s*(?:約)?\s*(\d{1,3})\s*年", pool)
            if m and 0 <= int(m.group(1)) <= 150:
                return str(datetime.now(timezone.utc).year - int(m.group(1)))
    return None


def parse_fields(text: str, labeled_only: bool = False) -> Dict[str, Any]:
    """
    Parse listing facts from normalised text. labeled_only=True is used for full detail pages,
    where sidebars/recommendations could otherwise leak other listings' numbers into this one.
    """
    t = norm(text)
    out: Dict[str, Any] = {}

    seg = after_label(t, ["販売価格", "売買価格", "価格"], 40)
    price = parse_price_jpy(seg) if seg else None
    if price is None and not labeled_only:
        price = parse_price_jpy(t)
    out["price_jpy"] = price

    out["land_sqm"] = parse_labeled_area(t, LAND_LABELS)
    out["building_sqm"] = parse_labeled_area(t, BLDG_LABELS)

    seg = after_label(t, ["間取り", "間取"], 20) if labeled_only else t
    m = LAYOUT_RE.search(seg or "")
    out["layout"] = m.group(1).replace(" ", "") if m else None

    out["year_built"] = parse_year_built(t, labeled_only)

    seg = after_label(t, ["交通", "最寄駅", "最寄り駅", "アクセス"], 60) if labeled_only else t
    m = STATION_RE.search(seg or "")
    out["station_name_jp"] = m.group(1) if m else None
    out["station_walk_mins"] = int(m.group(2)) if m else None
    return out


def detect_prefecture(text: str) -> Optional[Dict[str, str]]:
    """Full names only ('京都府' vs '東京都'); returns the earliest match in the text."""
    best, best_pos = None, None
    for jp, p in PREF_BY_JP.items():
        pos = text.find(jp)
        if pos >= 0 and (best_pos is None or pos < best_pos):
            best, best_pos = p, pos
    return best


def extract_municipality(text: str, pref_jp: str) -> Optional[str]:
    idx = text.find(pref_jp)
    if idx < 0:
        return None
    tail = text[idx + len(pref_jp):].lstrip()
    m = re.match(r"(?:[一-龥々ヶ]{1,4}郡)?([一-龥々ヶ]{1,5}?(?:市|町|村))", tail)
    if not m:
        return None
    name = m.group(1)
    if name.endswith(("町", "村")) and tail[m.end(): m.end() + 1] == "市":
        name += "市"
    return name


def detect_property_type(text: str, f: Dict[str, Any]) -> Optional[str]:
    if f.get("building_sqm") or f.get("layout") or f.get("year_built"):
        return "HOUSE"
    if re.search(r"戸建|古民家|家屋", text):
        return "HOUSE"
    if re.search(r"売土地|売地|更地|土地(?!面積)|宅地|農地|山林|原野|分譲地", text):
        return "LAND"
    return None


def classify_condition(text: str, ptype: Optional[str]) -> Tuple[str, str, str]:
    if ptype == "LAND":
        return ("LAND_ONLY", "Vacant Land (No Building)", "更地（建物なし）")
    if re.search(r"解体|雨漏|傾き|大規模|老朽|荒廃|現況渡し", text):
        return ("MAJOR_RENO", "Major Renovation / DIY", "大規模補修要")
    if re.search(r"リフォーム済|改修済|リノベ(?:ーション)?済|即入居|入居可(?!能時期)|築浅", text):
        return ("MOVE_IN", "Move-in Ready", "補修不要（即入居可）")
    if re.search(r"要修繕|修繕要|補修|一部改修|要リフォーム|要改修", text):
        return ("MODERATE_RENO", "Moderate Renovation Needed", "一部補修要")
    return ("UNKNOWN", "Condition not stated", "状態不明")


def is_rental(text: str) -> bool:
    return bool(re.search(r"賃貸|賃料|家賃|月額", text)) and not re.search(r"売買|購入|売(?!却)", text)


def listing_id_from_href(href: str) -> Optional[str]:
    m = re.search(r"/akiyabank/b-(\d+)", href or "")
    return m.group(1) if m else None


def extract_cards(soup: BeautifulSoup, page_url: str) -> List[Dict[str, Any]]:
    """
    Find listing cards without relying on CSS classes: for each link to /akiyabank/b-<id>/,
    climb to the largest ancestor that still contains links to only that one listing.
    """
    cards: Dict[str, Dict[str, Any]] = {}
    for a in soup.select(CARD_LINK_SEL):
        lid = listing_id_from_href(a.get("href", ""))
        if not lid:
            continue
        node = a
        while node.parent is not None and node.parent.name not in ("body", "html", "[document]"):
            ids = {listing_id_from_href(x.get("href", "")) for x in node.parent.select(CARD_LINK_SEL)}
            ids.discard(None)
            if len(ids) > 1:
                break
            node = node.parent
        text = node.get_text(" ", strip=True)
        prev = cards.get(lid)
        if prev is None or len(text) > len(prev["text"]):
            link_texts = [x.get_text(" ", strip=True) for x in node.select(CARD_LINK_SEL)
                          if listing_id_from_href(x.get("href", "")) == lid]
            cards[lid] = {"id": lid, "node": node, "text": text, "link_texts": link_texts}
    return list(cards.values())


def card_image(node: Any, page_url: str) -> Optional[str]:
    for img in node.select("img"):
        for attr in ("src", "data-src", "data-original", "data-lazy-src"):
            v = img.get(attr)
            if v and not v.startswith("data:"):
                return urllib.parse.urljoin(page_url, v)
    return None


def find_next_url(soup: BeautifulSoup, page_url: str) -> Optional[str]:
    el = soup.select_one('a[rel~="next"], link[rel~="next"]')
    cands = [el] if el else []
    for a in soup.select("a[href]"):
        label = (a.get_text(strip=True) or a.get("aria-label") or a.get("title") or "").strip()
        if re.fullmatch(r"(次へ|次のページ|次|›|»|>|Next|NEXT)", label):
            cands.append(a)
    for a in cands:
        href = a.get("href", "")
        if href and not href.startswith(("#", "javascript:")):
            url = urllib.parse.urljoin(page_url, href)
            if url != page_url:
                return url
    return None


def with_page_param(url: str, n: int) -> str:
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    q["page"] = str(n)
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q)))


def translate_with_gemini(title_jp: str, desc_jp: str, api_key: str, model: str) -> Tuple[Optional[str], Optional[str]]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    prompt = ("Translate this Japanese akiya listing title and description into clear natural English. "
              "Return ONLY JSON with keys 'title_en' and 'description_en'.\n\n"
              f"Title: {title_jp}\nDescription: {desc_jp}")
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"responseMimeType": "application/json"}}
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parsed = json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
        return parsed.get("title_en"), parsed.get("description_en")
    except Exception as e:
        logger.warning(f"Gemini translation failed: {e}")
        return None, None


# --------------------------------------------------------------------------------------
# Crawler
# --------------------------------------------------------------------------------------
class Scraper:
    def __init__(self, page: Any = None):
        env = os.environ.get
        self.page = page
        self.time_budget = float(env("TIME_BUDGET_SEC", "1380"))
        self.max_pages = int(env("MAX_PAGES_PER_PREF", "80"))
        self.detail_budget = int(env("DETAIL_BUDGET", "100"))
        self.gemini_key = env("GEMINI_API_KEY", "").strip()
        self.gemini_model = env("GEMINI_MODEL", "gemini-3-flash-preview")
        self.gemini_max = int(env("GEMINI_MAX_PER_RUN", "60"))
        self.include_rentals = env("INCLUDE_RENTALS", "").lower() in ("1", "true", "yes")
        self.only_prefs = {s.strip() for s in env("PREFS", "").split(",") if s.strip()}
        self.debug_dir = env("DEBUG_DIR", "debug")
        self.delay = (float(env("DELAY_MIN", "2.0")), float(env("DELAY_MAX", "4.0")))
        self.deadline = time.time() + self.time_budget
        self.results: Dict[str, Dict[str, Any]] = {}
        self.robots: Optional[RobotFileParser] = None
        self.blocked = False
        self.consec_blocks = 0
        self.last_status = 0
        self.rentals_skipped = 0
        self.today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._dumped_list = False
        self._dumped_detail = False

    # ---------------- politeness / fetching ----------------
    def load_robots(self):
        rp = RobotFileParser()
        try:
            req = urllib.request.Request(f"{BASE}/robots.txt", headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as r:
                rp.parse(r.read().decode("utf-8", "ignore").splitlines())
            logger.info("robots.txt loaded.")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                rp.disallow_all = True
                logger.error(f"robots.txt returned {e.code}; treating the site as off-limits.")
            else:
                rp.allow_all = True
                logger.info(f"robots.txt returned {e.code}; no restrictions published.")
        except Exception as e:
            rp.allow_all = True
            logger.warning(f"Could not read robots.txt ({e}); continuing cautiously.")
        self.robots = rp

    def allowed(self, url: str) -> bool:
        return self.robots is None or self.robots.can_fetch("akiyascout", url)

    def time_left(self) -> float:
        return self.deadline - time.time()

    def fetch(self, url: str, wait_selector: Optional[str] = None) -> Optional[str]:
        if self.blocked or self.time_left() <= 0:
            return None
        if not self.allowed(url):
            logger.warning(f"robots.txt disallows {url}; skipping.")
            return None
        time.sleep(random.uniform(*self.delay))
        self.last_status = 0
        try:
            resp = self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
            status = resp.status if resp else 0
            self.last_status = status
            if status in (403, 429, 503):
                self.consec_blocks += 1
                logger.warning(f"HTTP {status} for {url} ({self.consec_blocks}/3)")
                if self.consec_blocks >= 3:
                    self.blocked = True
                    logger.error("Site is refusing requests (403/429/503 x3). Stopping crawl; will retry next run.")
                return None
            self.consec_blocks = 0
            if status >= 400:
                logger.warning(f"HTTP {status} for {url}")
                return None
            if wait_selector:
                try:
                    self.page.wait_for_selector(wait_selector, timeout=8000, state="attached")
                except Exception:
                    pass
            else:
                self.page.wait_for_timeout(1200)
            return self.page.content()
        except Exception as e:
            logger.warning(f"Navigation failed for {url}: {e}")
            return None

    def dump(self, name: str, content: str):
        try:
            os.makedirs(self.debug_dir, exist_ok=True)
            with open(os.path.join(self.debug_dir, name), "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            logger.warning(f"Could not write debug file {name}: {e}")

    # ---------------- record building ----------------
    def build_record(self, card: Dict[str, Any], page_url: str, crawl_pref: Dict[str, str]) -> Optional[Dict[str, Any]]:
        text = norm(card["text"])
        if is_rental(text) and not self.include_rentals:
            self.rentals_skipped += 1
            return None
        f = parse_fields(text)
        ptype = detect_property_type(text, f)
        if ptype == "LAND":
            f["building_sqm"] = 0.0
            f["layout"] = None
            f["year_built"] = None
            if f["land_sqm"] is None:
                areas = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*%s" % AREA_UNIT, text)
                if len(areas) == 1:
                    f["land_sqm"] = _area(areas[0][0], areas[0][1])
        pref = detect_prefecture(text) or crawl_pref
        muni_jp = extract_municipality(text, pref["jp"])
        cond_code, cond_en, cond_jp = classify_condition(text, ptype)

        title = ""
        for t in sorted(card["link_texts"], key=len, reverse=True):
            if len(norm(t)) >= 6:
                title = norm(t)
                break
        if not title:
            h = card["node"].select_one("h1, h2, h3, h4")
            title = norm(h.get_text(" ", strip=True)) if h else ""
        title = (title or text)[:90]

        lid = card["id"]
        img = card_image(card["node"], page_url) or "https://placehold.co/800x500/1e293b/94a3b8?text=Akiya+Property"
        return {
            "id": f"LIFULL-b{lid}",
            "source": SOURCE_CODE,
            "source_name": SOURCE_NAME,
            "title_en": None,
            "title_jp": title,
            "prefecture": pref["en"],
            "municipality_en": None,
            "municipality_jp": muni_jp,
            "price_jpy": f["price_jpy"],
            "land_sqm": f["land_sqm"],
            "building_sqm": f["building_sqm"],
            "condition": cond_code,
            "condition_label_en": cond_en,
            "condition_label_jp": cond_jp,
            "station_name_en": f["station_name_jp"],
            "station_name_jp": f["station_name_jp"],
            "station_walk_mins": f["station_walk_mins"],
            "layout": f["layout"],
            "year_built": f["year_built"],
            "property_type": ptype,
            "description_en": None,
            "description_jp": text[:300],
            "image_url": img,
            "listing_url": f"{BASE}/akiyabank/b-{lid}/",
            "first_seen": self.today,
            "last_seen": self.today,
            "scraped_at": self.today,
            "active": True,
        }

    # ---------------- list crawl ----------------
    def crawl_prefecture(self, pref: Dict[str, str]) -> str:
        """Returns: complete | capped | empty | error | interrupted"""
        url = f"{BASE}/akiyabank/{pref['region']}/{pref['slug']}/"
        seen_ids: set = set()
        pages_with_cards = 0
        guessed = False
        for page_no in range(1, self.max_pages + 1):
            html = self.fetch(url, wait_selector=CARD_LINK_SEL)
            if html is None:
                if self.blocked or self.time_left() <= 0:
                    return "interrupted"
                if page_no == 1:
                    return "empty"
                if guessed and self.last_status == 404 and pages_with_cards:
                    return "complete"
                return "error"
            soup = BeautifulSoup(html, "html.parser")
            cards = extract_cards(soup, url)
            if not self._dumped_list:
                self._dumped_list = True
                self.dump("sample_list_page.html", html)
                for i, c in enumerate(cards[:3]):
                    self.dump(f"sample_card_{i + 1}.html", str(c["node"]))
            new_cards = [c for c in cards if c["id"] not in seen_ids]
            logger.info(f"[{pref['en']} p.{page_no}] cards={len(cards)} new={len(new_cards)}")
            if page_no == 1 and not cards:
                logger.error(f"[{pref['en']}] 0 listing links on page 1 -- URL pattern or markup may have changed.")
                self.dump(f"empty_{pref['slug']}.html", html)
                return "empty"
            if not new_cards:
                return "complete" if pages_with_cards else "empty"
            pages_with_cards += 1
            for c in new_cards:
                seen_ids.add(c["id"])
                rec = self.build_record(c, url, pref)
                if rec:
                    self.results[rec["id"]] = rec
            nxt = find_next_url(soup, url)
            guessed = nxt is None
            url = nxt or with_page_param(url, page_no + 1)
        return "capped"

    # ---------------- detail enrichment ----------------
    @staticmethod
    def needs_detail(r: Dict[str, Any]) -> bool:
        if r.get("details_fetched") is True:
            return False
        keys = ["price_jpy", "land_sqm"] if r.get("property_type") == "LAND" else \
               ["price_jpy", "land_sqm", "building_sqm", "layout", "year_built"]
        return any(r.get(k) is None for k in keys)

    def enrich_detail(self, rec: Dict[str, Any]):
        html = self.fetch(rec["listing_url"])
        if html is None:
            return
        if not self._dumped_detail:
            self._dumped_detail = True
            self.dump("sample_detail_page.html", html)
        soup = BeautifulSoup(html, "html.parser")
        for junk in soup.select("aside, nav, header, footer, script, style, [class*=recommend], [class*=related], [class*=side]"):
            junk.decompose()
        root = soup.select_one("main, #main, article") or soup.body or soup
        f = parse_fields(root.get_text(" ", strip=True), labeled_only=True)
        for k in ("price_jpy", "land_sqm", "building_sqm", "layout", "year_built", "station_walk_mins", "station_name_jp"):
            if rec.get(k) is None and f.get(k) is not None:
                rec[k] = f[k]
        if rec.get("station_name_jp") and not rec.get("station_name_en"):
            rec["station_name_en"] = rec["station_name_jp"]
        rec["details_fetched"] = True

    # ---------------- persistence ----------------
    @staticmethod
    def load_json(path: str, default: Any) -> Any:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except Exception as e:
            logger.warning(f"Could not read {path}: {e}")
            return default

    def merge(self, existing: List[Dict], completed_prefs: set) -> List[Dict]:
        merged: Dict[str, Dict] = {}
        legacy = 0
        for old in existing:
            if ID_RE.match(str(old.get("id", ""))):
                merged[old["id"]] = old
            else:
                legacy += 1
        if legacy:
            logger.info(f"Dropped {legacy} legacy/placeholder records from earlier scraper versions.")
        for rid, new in self.results.items():
            old = merged.get(rid)
            if old is None:
                merged[rid] = new
                continue
            rec = dict(old)
            for k, v in new.items():
                if v is not None or k not in rec:
                    rec[k] = v
            rec["first_seen"] = old.get("first_seen", self.today)
            rec["active"] = True
            if old.get("title_jp") != new.get("title_jp"):
                rec["title_en"] = None
                rec["description_en"] = None
            merged[rid] = rec
        deactivated = 0
        for rid, rec in merged.items():
            if rid not in self.results and rec.get("prefecture") in completed_prefs and rec.get("active", True):
                rec["active"] = False
                deactivated += 1
        if deactivated:
            logger.info(f"Marked {deactivated} listings inactive (no longer listed in fully-crawled prefectures).")
        return list(merged.values())

    def translate_new(self, props: List[Dict]):
        if not self.gemini_key:
            return
        done = 0
        for r in props:
            if done >= self.gemini_max or self.time_left() <= 20:
                break
            if r.get("title_en") is None and r.get("active", True):
                t, d = translate_with_gemini(r["title_jp"], r.get("description_jp") or "", self.gemini_key, self.gemini_model)
                if t:
                    r["title_en"], r["description_en"] = t, d
                done += 1
        logger.info(f"Translated {done} listings this run.")

    def fill_report(self) -> Dict[str, Any]:
        rows = list(self.results.values())
        n = len(rows) or 1
        rep = {"listings_this_run": len(rows)}
        for k in ("price_jpy", "land_sqm", "building_sqm", "station_walk_mins", "layout", "year_built", "municipality_jp"):
            rep[f"{k}_filled_pct"] = round(100 * sum(1 for r in rows if r.get(k) is not None) / n)
        return rep

    # ---------------- main flow ----------------
    def run(self, output_path: str = "data/akiya_data.json", state_path: str = "data/crawl_state.json") -> int:
        start = time.time()
        existing = self.load_json(output_path, {}).get("properties", [])
        state = self.load_json(state_path, {})
        start_idx = int(state.get("next_index", 0)) % len(PREFECTURES)

        if self.only_prefs:
            order = [(i, p) for i, p in enumerate(PREFECTURES) if p["slug"] in self.only_prefs]
        else:
            order = [((start_idx + k) % 47, PREFECTURES[(start_idx + k) % 47]) for k in range(47)]

        completed_prefs: set = set()
        next_index = start_idx
        stopped = "all_prefectures_visited"

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(user_agent=USER_AGENT, locale="ja-JP", timezone_id="Asia/Tokyo",
                                          viewport={"width": 1366, "height": 900})
            self.page = context.new_page()
            try:
                self.load_robots()
                if self.robots and self.robots.disallow_all:
                    stopped = "robots_disallow"
                else:
                    for idx, pref in order:
                        if self.blocked or self.time_left() < 90:
                            stopped = "blocked" if self.blocked else "time_budget"
                            break
                        status = self.crawl_prefecture(pref)
                        logger.info(f"== {pref['en']}: {status}; total listings so far {len(self.results)}")
                        if status == "interrupted":
                            stopped = "blocked" if self.blocked else "time_budget"
                            break
                        if status == "complete":
                            completed_prefs.add(pref["en"])
                        next_index = (idx + 1) % 47
                merged = self.merge(existing, completed_prefs)
                # Detail-page enrichment with whatever time is left
                if not self.blocked and self.detail_budget > 0 and stopped != "robots_disallow":
                    cands = [r for r in merged if r.get("active", True) and self.needs_detail(r)]
                    cands.sort(key=lambda r: (r["id"] not in self.results, r.get("first_seen", "")), reverse=False)
                    fetched = 0
                    for r in cands:
                        if fetched >= self.detail_budget or self.time_left() < 30 or self.blocked:
                            break
                        self.enrich_detail(r)
                        fetched += 1
                    logger.info(f"Detail pages fetched: {fetched} (candidates: {len(cands)})")
            finally:
                context.close()
                browser.close()

        self.translate_new(merged)
        if not self.only_prefs:
            state = {"next_index": next_index, "last_run": datetime.now(timezone.utc).isoformat(),
                     "stopped_reason": stopped}
            os.makedirs(os.path.dirname(state_path) or ".", exist_ok=True)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)

        report = self.fill_report()
        report.update({"stopped_reason": stopped, "prefectures_completed": sorted(completed_prefs),
                       "rentals_skipped": self.rentals_skipped})
        self.dump("parse_report.json", json.dumps(report, ensure_ascii=False, indent=2))
        logger.info(f"Parse report: {report}")

        elapsed = round(time.time() - start, 1)
        payload = {
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "total_count": len(merged),
            "active_count": sum(1 for r in merged if r.get("active", True)),
            "scraped_this_run": len(self.results),
            "source_breakdown": {SOURCE_CODE: len(merged)},
            "elapsed_seconds": elapsed,
            "properties": merged,
        }
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        logger.info(f"Done in {elapsed}s. total={len(merged)} this_run={len(self.results)} stopped={stopped}")

        if not self.results:
            logger.error("No listings were scraped this run. Failing the job so this is visible.")
            return 1
        return 0


def main() -> int:
    if not PLAYWRIGHT_AVAILABLE:
        logger.error("Playwright is not installed (pip install playwright && playwright install chromium).")
        return 2
    return Scraper().run()


if __name__ == "__main__":
    sys.exit(main())
