#!/usr/bin/env python3
"""
akiyascout scraper -- source: 空き家バンク横断 (akiya-bank.navi-index.com)

A public compilation (by Agentic株式会社) of ~24,000 akiya-bank listings from ~300 municipal and
regional sources. Its pages declare a CC BY 4.0 license, state that only facts are taken from the
originals (no photos/descriptions), and link back to each original source.

What this scraper does
* Seeds: /bukken/, five sale-price pages, and each of the 47 prefecture pages.
* The site shows only the cheapest ~100 rows per page and a note "ほか N 件". When a prefecture page
  is truncated, the crawler drills into that prefecture's municipality pages (adaptive; nothing is
  hardcoded about page sizes).
* Parses the list tables by their header labels (所在地 / 種別 / 価格・賃料 / 土地 / 建物 / 築年 / 原典の更新).
* Unknown values are stored as null. Nothing is invented.
* Polite: honest user agent, robots.txt respected, 2-4 s between requests, stops on 403/429/503,
  and skips the whole crawl when /api/collection-status has not changed since the last full pass.
* Resumable: the crawl queue is saved in data/crawl_state.json, so a time-limited run continues
  where the previous one stopped.

Env (all optional): BASE_URL, TIME_BUDGET_SEC, MAX_REQUESTS_PER_RUN, MIN_DAYS_BETWEEN_PASSES,
INCLUDE_RENTALS, INCLUDE_COMMERCIAL, FORCE_PASS, PREFS (comma-separated Japanese prefecture names, for
testing), DELAY_MIN, DELAY_MAX, DEBUG_DIR, GEMINI_API_KEY, GEMINI_MODEL, GEMINI_MAX_PER_RUN
"""
import os
import re
import sys
import json
import time
import random
import hashlib
import logging
import unicodedata
import uuid
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("akiyascout")

BASE = os.environ.get("BASE_URL", "https://akiya-bank.navi-index.com").rstrip("/")
REPO = os.environ.get("GITHUB_REPOSITORY", "akiyascout")
USER_AGENT = f"akiyascout/3.0 (+https://github.com/{REPO}; hobby akiya aggregator; polite crawler)"
SOURCE_CODE = "NAVI_INDEX"
SOURCE_NAME = "空き家バンク横断 (aggregated from municipal akiya banks)"
ATTRIBUTION = ("Listing data: 空き家バンク横断 (akiya-bank.navi-index.com, Agentic株式会社), CC BY 4.0 as declared "
               "by the site; compiled from the municipal akiya banks linked on each listing.")
ID_RE = re.compile(r"^NAVI-.+$")
RESERVED_SLUGS = {"pref", "kind", "price"}
PRICE_SEEDS = ["under-50", "under-100", "under-300", "under-500", "under-1000"]  # sale-only pages

PREFECTURES: List[Tuple[str, str]] = [
    ("北海道", "Hokkaido"), ("青森県", "Aomori"), ("岩手県", "Iwate"), ("宮城県", "Miyagi"), ("秋田県", "Akita"),
    ("山形県", "Yamagata"), ("福島県", "Fukushima"), ("茨城県", "Ibaraki"), ("栃木県", "Tochigi"), ("群馬県", "Gunma"),
    ("埼玉県", "Saitama"), ("千葉県", "Chiba"), ("東京都", "Tokyo"), ("神奈川県", "Kanagawa"), ("新潟県", "Niigata"),
    ("富山県", "Toyama"), ("石川県", "Ishikawa"), ("福井県", "Fukui"), ("山梨県", "Yamanashi"), ("長野県", "Nagano"),
    ("岐阜県", "Gifu"), ("静岡県", "Shizuoka"), ("愛知県", "Aichi"), ("三重県", "Mie"), ("滋賀県", "Shiga"),
    ("京都府", "Kyoto"), ("大阪府", "Osaka"), ("兵庫県", "Hyogo"), ("奈良県", "Nara"), ("和歌山県", "Wakayama"),
    ("鳥取県", "Tottori"), ("島根県", "Shimane"), ("岡山県", "Okayama"), ("広島県", "Hiroshima"), ("山口県", "Yamaguchi"),
    ("徳島県", "Tokushima"), ("香川県", "Kagawa"), ("愛媛県", "Ehime"), ("高知県", "Kochi"), ("福岡県", "Fukuoka"),
    ("佐賀県", "Saga"), ("長崎県", "Nagasaki"), ("熊本県", "Kumamoto"), ("大分県", "Oita"), ("宮崎県", "Miyazaki"),
    ("鹿児島県", "Kagoshima"), ("沖縄県", "Okinawa"),
]
assert len(PREFECTURES) == 47
PREF_EN = dict(PREFECTURES)


# --------------------------------------------------------------------------------------
# Pure parsing helpers
# --------------------------------------------------------------------------------------
def norm(text: str) -> str:
    """NFKC-normalise (full-width -> ASCII, '㎡' -> 'm2') and collapse whitespace."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def parse_price_jpy(text: Optional[str]) -> Optional[int]:
    """'1.05万円' / '1億2,000万円' / '1,500円' / '無償' -> int yen; None if not stated ('—')."""
    if not text:
        return None
    t = norm(text).replace(",", "")
    m = re.search(r"(?:(\d+(?:\.\d+)?)\s*億\s*)?(\d+(?:\.\d+)?)\s*万\s*円?", t)
    if m:
        oku = float(m.group(1)) if m.group(1) else 0.0
        return int(round(oku * 1e8 + float(m.group(2)) * 1e4))
    m = re.search(r"(\d+(?:\.\d+)?)\s*億\s*円?", t)
    if m:
        return int(round(float(m.group(1)) * 1e8))
    m = re.search(r"(?<![\d.])(\d+)\s*円", t)
    if m:
        return int(m.group(1))
    if re.search(r"無償|無料", t):
        return 0
    return None


def parse_area_sqm(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(m2|平米|坪)", norm(text))
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    return round(v * 3.30579, 1) if m.group(2) == "坪" else round(v, 1)


def parse_year(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    m = re.search(r"(?<!\d)(1[89]\d{2}|20[0-3]\d)\s*年", norm(text))
    return m.group(1) if m else None


def municipality_from_address(addr: str) -> Optional[str]:
    """'上伊那郡辰野町横川' -> '辰野町'; '福岡市中央区…' -> '福岡市'; '大町市大町' -> '大町市'."""
    a = norm(addr).replace(" ", "")
    m = re.match(r"(?:[一-龥々ヶ]{1,4}郡)?([一-龥々ヶぁ-んァ-ヶ]{1,5}?(?:市|町|村))", a)
    if not m:
        return None
    name = m.group(1)
    if name.endswith(("町", "村")) and a[m.end(): m.end() + 1] == "市":
        name += "市"
    return name


def extract_status(rest: str) -> Optional[str]:
    parts = re.findall(r"\(([^)]*)\)", norm(rest))
    return "; ".join(p.strip() for p in parts if p.strip()) or None


SOLD_RE = re.compile(r"成約済|売却済|契約済|取引済|取引終了|受付終了|募集終了")
RENT_RE = re.compile(r"賃貸|貸家|貸戸建|貸事務所|貸店舗|貸し|賃料")
SALE_RE = re.compile(r"売|土地|空き地|空地|宅地|山林|更地|中古")
LAND_RE = re.compile(r"土地|空き地|空地|売地|宅地|山林|更地|自然林|原野|農地")
HOUSEY_RE = re.compile(r"建物|住宅|戸建|家屋|古民家|町家|民家")
COMMERCIAL_RE = re.compile(r"店舗|事務所|工場|ビル|倉庫|ホテル|旅館|ペンション|アパート|一棟|マンション|寮|共同住宅|集合住宅|"
                           r"ハイツ|公営住宅|事業用|営業用|間借り|空き室")


def is_rental_kind(kind: str, extra: str = "") -> bool:
    t = f"{kind} {extra}"
    if re.search(r"売買.?賃貸|賃貸.?売|売却.?賃貸|賃貸.?売買", t):
        return False  # offered for both: not clearly a rental
    return bool(RENT_RE.search(t))


def is_commercial_kind(kind: str) -> bool:
    if HOUSEY_RE.search(kind) and not re.search(r"アパート|マンション|共同|集合|一棟", kind):
        return False
    return bool(COMMERCIAL_RE.search(kind)) or kind.strip() == "蔵"


def price_basis(kind: str, extra: str = "") -> str:
    """'rent' | 'sale' | 'unknown' -- the list table has one column for both sale prices and rents."""
    if is_rental_kind(kind, extra):
        return "rent"
    if RENT_RE.search(kind) and re.search(r"売", kind):
        return "unknown"  # offered for both sale and rent
    if SALE_RE.search(kind):
        return "sale"
    return "unknown"


def classify(kind: str, building_sqm: Optional[float]) -> Tuple[Optional[str], Tuple[str, str, str]]:
    if HOUSEY_RE.search(kind):
        ptype = "HOUSE"
    elif LAND_RE.search(kind) and not building_sqm:
        ptype = "LAND"
    elif building_sqm:
        ptype = "HOUSE"
    else:
        ptype = None
    if ptype == "LAND":
        return ptype, ("LAND_ONLY", "Vacant Land (No Building)", "更地（建物なし）")
    return ptype, ("UNKNOWN", "Condition not stated", "状態不明")


def slug_from_href(href: str) -> Optional[str]:
    path = urllib.parse.unquote(urllib.parse.urlsplit(href or "").path)
    m = re.match(r"^/bukken/([^/]+)/?$", path)
    if m and m.group(1) not in RESERVED_SLUGS:
        return m.group(1)
    return None


def parse_list_page(html: str, page_url: str) -> Dict[str, Any]:
    """Parse one /bukken/... page: table rows, 'ほか N 件' remainder, and municipality/prefecture links."""
    soup = BeautifulSoup(html, "html.parser")
    page_text = norm(soup.get_text(" ", strip=True))
    out: Dict[str, Any] = {"rows": [], "remainder": None, "muni_links": [], "pref_counts": {}, "aggregator_date": None}

    m = re.search(r"ほか\s*([\d,]+)\s*件", page_text)
    if m:
        out["remainder"] = int(m.group(1).replace(",", ""))
    m = re.search(r"取得\s*(\d{4}-\d{2}-\d{2})", page_text)
    if m:
        out["aggregator_date"] = m.group(1)

    for a in soup.select("a[href]"):
        path = urllib.parse.unquote(urllib.parse.urlsplit(a["href"]).path)
        text = norm(a.get_text(" ", strip=True))
        mm = re.match(r"^/bukken/pref/([^/]+)/([^/]+)/?$", path)
        if mm:
            out["muni_links"].append({"url": urllib.parse.urljoin(page_url, a["href"]),
                                      "pref_jp": mm.group(1), "muni_jp": mm.group(2)})
            continue
        mp = re.match(r"^/bukken/pref/([^/]+)/?$", path)
        if mp:
            c = re.search(r"\((\d[\d,]*)\)\s*$", text)
            if c:
                out["pref_counts"][mp.group(1)] = int(c.group(1).replace(",", ""))

    # find the listing table by header labels
    for tbl in soup.find_all("table"):
        trs = tbl.find_all("tr")
        if not trs:
            continue
        header = [norm(c.get_text(" ", strip=True)) for c in trs[0].find_all(["th", "td"])]

        def col(label: str) -> int:
            for i, h in enumerate(header):
                if label in h:
                    return i
            return -1

        ci = {k: col(v) for k, v in (("addr", "所在地"), ("kind", "種別"), ("price", "価格"), ("land", "土地"),
                                    ("bldg", "建物"), ("year", "築年"), ("upd", "原典"))}
        if ci["addr"] < 0 or ci["price"] < 0:
            continue
        for tr in trs[1:]:
            cells = tr.find_all(["td", "th"])
            if len(cells) <= max(ci.values()):
                continue

            def cell(k: str) -> str:
                return norm(cells[ci[k]].get_text(" ", strip=True)) if ci[k] >= 0 else ""

            addr_cell = cells[ci["addr"]]
            link = None
            for a in addr_cell.find_all("a", href=True):
                if slug_from_href(a["href"]):
                    link = a
                    break
            if not link:
                continue
            slug = slug_from_href(link["href"])
            addr = norm(link.get_text(" ", strip=True))
            rest = norm(addr_cell.get_text(" ", strip=True)).replace(addr, "", 1)
            out["rows"].append({
                "slug": slug,
                "url": f"{BASE}/bukken/{urllib.parse.quote(slug)}/",
                "address": addr,
                "status": extract_status(rest),
                "kind": cell("kind"),
                "price_text": cell("price"),
                "land_text": cell("land"),
                "bldg_text": cell("bldg"),
                "year_text": cell("year"),
                "source_updated": cell("upd") or None,
            })
        if out["rows"]:
            break
    return out


def translate_with_gemini(title_jp: str, desc_jp: str, api_key: str, model: str) -> Tuple[Optional[str], Optional[str]]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    prompt = ("Translate this Japanese akiya listing title and description into clear natural English. "
              "Return ONLY JSON with keys 'title_en' and 'description_en'.\n\n"
              f"Title: {title_jp}\nDescription: {desc_jp}")
    payload = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json"}}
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
    def __init__(self):
        env = os.environ.get
        self.time_budget = float(env("TIME_BUDGET_SEC", "1380"))
        self.max_requests = int(env("MAX_REQUESTS_PER_RUN", "600"))
        self.min_days = float(env("MIN_DAYS_BETWEEN_PASSES", "6"))
        self.include_rentals = env("INCLUDE_RENTALS", "").lower() in ("1", "true", "yes")
        self.include_commercial = env("INCLUDE_COMMERCIAL", "").lower() in ("1", "true", "yes")
        self.force = env("FORCE_PASS", "").lower() in ("1", "true", "yes")
        self.only_prefs = [s.strip() for s in env("PREFS", "").split(",") if s.strip()]
        self.delay = (float(env("DELAY_MIN", "2.0")), float(env("DELAY_MAX", "4.0")))
        self.debug_dir = env("DEBUG_DIR", "debug")
        self.gemini_key = env("GEMINI_API_KEY", "").strip()
        self.gemini_model = env("GEMINI_MODEL", "gemini-3-flash-preview")
        self.gemini_max = int(env("GEMINI_MAX_PER_RUN", "60"))
        self.deadline = time.time() + self.time_budget
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ja,en;q=0.8"})
        self.robots: Optional[RobotFileParser] = None
        self.requests_made = 0
        self.blocked = False
        self.consec_blocks = 0
        self.last_status = 0
        self.results: Dict[str, Dict[str, Any]] = {}
        self.sale_confirmed: set = set()
        self.expected: Dict[str, int] = {}
        self.aggregator_date: Optional[str] = None
        self.stats = {"pages": 0, "rows": 0, "rentals_skipped": 0, "commercial_skipped": 0, "sold_skipped": 0, "errors": 0}
        self.truncated: List[Dict[str, Any]] = []
        self.today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._dumped: set = set()

    # ---------- HTTP ----------
    def load_robots(self):
        rp = RobotFileParser()
        try:
            r = self.session.get(f"{BASE}/robots.txt", timeout=15)
            if r.status_code in (401, 403):
                rp.disallow_all = True
                logger.error(f"robots.txt returned {r.status_code}; treating the site as off-limits.")
            elif r.status_code >= 400:
                rp.allow_all = True
                logger.info(f"robots.txt returned {r.status_code}; no restrictions published.")
            else:
                rp.parse(r.text.splitlines())
                logger.info("robots.txt loaded.")
        except Exception as e:
            rp.allow_all = True
            logger.warning(f"Could not read robots.txt ({e}); continuing cautiously.")
        self.robots = rp

    def allowed(self, url: str) -> bool:
        return self.robots is None or self.robots.can_fetch("akiyascout", url)

    def time_left(self) -> float:
        return self.deadline - time.time()

    def can_continue(self) -> bool:
        return not self.blocked and self.time_left() > 15 and self.requests_made < self.max_requests

    def get(self, url: str, polite: bool = True) -> Optional[str]:
        if not self.can_continue():
            return None
        if not self.allowed(url):
            logger.warning(f"robots.txt disallows {url}; skipping.")
            return None
        if polite:
            time.sleep(random.uniform(*self.delay))
        self.requests_made += 1
        self.last_status = 0
        try:
            r = self.session.get(url, timeout=30)
            self.last_status = r.status_code
            if r.status_code in (403, 429, 503):
                self.consec_blocks += 1
                logger.warning(f"HTTP {r.status_code} for {url} ({self.consec_blocks}/3)")
                if self.consec_blocks >= 3:
                    self.blocked = True
                    logger.error("Site is refusing requests (403/429/503 x3). Stopping; will retry next run.")
                return None
            self.consec_blocks = 0
            if r.status_code >= 400:
                logger.warning(f"HTTP {r.status_code} for {url}")
                return None
            r.encoding = "utf-8"
            return r.text
        except Exception as e:
            logger.warning(f"Request failed for {url}: {e}")
            return None

    def dump(self, name: str, content: str):
        try:
            os.makedirs(self.debug_dir, exist_ok=True)
            with open(os.path.join(self.debug_dir, name), "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            logger.warning(f"Could not write debug file {name}: {e}")

    # ---------- IO ----------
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

    @staticmethod
    def save_json(path: str, obj: Any):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    # ---------- queue ----------
    @staticmethod
    def pref_url(pref_jp: str) -> str:
        return f"{BASE}/bukken/pref/{urllib.parse.quote(pref_jp, safe='')}/"

    def seed_queue(self) -> List[Dict[str, Any]]:
        q: List[Dict[str, Any]] = []
        if not self.only_prefs:
            q.append({"url": f"{BASE}/bukken/", "kind": "seed"})
            q += [{"url": f"{BASE}/bukken/price/{p}/", "kind": "seed", "sale": True} for p in PRICE_SEEDS]
        prefs = [p for p, _ in PREFECTURES if not self.only_prefs or p in self.only_prefs]
        q += [{"url": self.pref_url(p), "kind": "pref", "pref_jp": p} for p in prefs]
        return q

    # ---------- record building ----------
    def build_record(self, row: Dict[str, Any], ctx: Dict[str, Any], page_pref_jp: Optional[str]) -> Optional[Dict[str, Any]]:
        kind = row["kind"]
        status = row["status"] or ""
        if SOLD_RE.search(f"{status} {kind}"):
            self.stats["sold_skipped"] += 1
            return None
        basis = "sale" if (ctx.get("sale") or row["slug"] in self.sale_confirmed) else price_basis(kind, status)
        if basis == "rent" and not self.include_rentals:
            self.stats["rentals_skipped"] += 1
            return None
        if is_commercial_kind(kind) and not self.include_commercial:
            self.stats["commercial_skipped"] += 1
            return None
        price = parse_price_jpy(row["price_text"])
        land = parse_area_sqm(row["land_text"])
        bldg = parse_area_sqm(row["bldg_text"])
        year = parse_year(row["year_text"])
        ptype, (cc, cen, cjp) = classify(kind, bldg)
        if ptype == "LAND":
            bldg = 0.0
        pref_jp = ctx.get("pref_jp") or page_pref_jp
        muni = urllib.parse.unquote(ctx["muni_jp"]) if ctx.get("muni_jp") else municipality_from_address(row["address"])
        title = row["address"] + (f"（{kind}）" if kind and kind not in ("物件", "その他", "-", "—") else "")
        desc = " / ".join(x for x in (kind, f"状況: {status}" if status else "",
                                      f"原典の更新: {row['source_updated']}" if row["source_updated"] else "") if x)
        return {
            "id": f"NAVI-{row['slug']}",
            "source": SOURCE_CODE,
            "source_name": SOURCE_NAME,
            "title_en": None,
            "title_jp": title[:90],
            "prefecture": PREF_EN.get(pref_jp) if pref_jp else None,
            "municipality_en": None,
            "municipality_jp": muni,
            "price_jpy": price,
            "price_basis": basis,
            "land_sqm": land,
            "building_sqm": bldg,
            "condition": cc,
            "condition_label_en": cen,
            "condition_label_jp": cjp,
            "station_name_en": None,
            "station_name_jp": None,
            "station_walk_mins": None,
            "layout": None,
            "year_built": year,
            "property_type": ptype,
            "listing_status": status or None,
            "source_updated": row["source_updated"],
            "description_en": None,
            "description_jp": desc[:300],
            "image_url": "https://placehold.co/800x500/1e293b/94a3b8?text=Akiya+Property",
            "listing_url": row["url"],
            "first_seen": self.today,
            "last_seen": self.today,
            "scraped_at": self.today,
            "active": True,
        }

    # ---------- one page ----------
    def process_page(self, item: Dict[str, Any], pass_id: str) -> str:
        """Returns 'ok' | 'failed' | 'stop'."""
        url = item["url"]
        html = self.get(url)
        if html is None:
            if not self.can_continue():
                return "stop"
            if self.last_status == 404 and item.get("kind") == "muni":
                logger.info(f"   municipality page gone (404): {urllib.parse.unquote(url)}; treating as empty")
                return "ok"
            return "failed"
        self.stats["pages"] += 1
        kind = item.get("kind", "seed")
        if kind not in self._dumped:
            self._dumped.add(kind)
            self.dump(f"sample_{kind}_page.html", html)
        parsed = parse_list_page(html, url)
        if parsed["aggregator_date"]:
            self.aggregator_date = parsed["aggregator_date"]
        for p_jp, c in parsed["pref_counts"].items():
            self.expected[urllib.parse.unquote(p_jp)] = c

        page_pref = item.get("pref_jp")
        rows = parsed["rows"]
        for row in rows:
            if item.get("sale"):
                self.sale_confirmed.add(row["slug"])
            rec = self.build_record(row, item, page_pref)
            if rec:
                rec["seen_pass"] = pass_id
                prev = self.results.get(rec["id"])
                if prev:
                    for k, v in rec.items():
                        if prev.get(k) is None and v is not None:
                            prev[k] = v
                    if rec["price_basis"] == "sale":
                        prev["price_basis"] = "sale"
                else:
                    self.results[rec["id"]] = rec
        self.stats["rows"] += len(rows)

        remainder = parsed["remainder"]
        truncated = (remainder or 0) > 0 or (remainder is None and len(rows) >= 90)
        logger.info(f"[{kind} {urllib.parse.unquote(url).replace(BASE, '')}] rows={len(rows)} remainder={remainder}")
        if kind == "pref" and not rows:
            logger.error(f"0 table rows on {url} -- page markup may differ from what the parser expects.")
            self.dump(f"empty_{kind}.html", html)
        if truncated and kind == "pref":
            kids = []
            seen = set()
            for ml in parsed["muni_links"]:
                key = (ml["pref_jp"], ml["muni_jp"])
                if key in seen:
                    continue
                seen.add(key)
                kids.append({"url": ml["url"], "kind": "muni", "pref_jp": urllib.parse.unquote(ml["pref_jp"]),
                             "muni_jp": urllib.parse.unquote(ml["muni_jp"])})
            item["_children"] = kids
            logger.info(f"   truncated -> {len(kids)} municipality pages queued")
        elif truncated and kind == "muni":
            self.truncated.append({"url": url, "shown": len(rows), "remainder": remainder})
        return "ok"

    # ---------- finalize ----------
    def merge(self, existing: List[Dict], pass_complete: bool, pass_id: str, had_errors: bool) -> List[Dict]:
        merged: Dict[str, Dict] = {}
        dropped = 0
        for old in existing:
            if ID_RE.match(str(old.get("id", ""))):
                merged[old["id"]] = old
            else:
                dropped += 1
        if dropped:
            logger.info(f"Dropped {dropped} records from earlier scraper versions (different source/IDs).")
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
            if old.get("price_basis") == "sale":
                rec["price_basis"] = "sale"
            if old.get("title_jp") != new.get("title_jp"):
                rec["title_en"] = None
                rec["description_en"] = None
            merged[rid] = rec
        if pass_complete and not had_errors:
            n = 0
            for rid, rec in merged.items():
                if rec.get("seen_pass") != pass_id and rec.get("active", True):
                    rec["active"] = False
                    n += 1
            if n:
                logger.info(f"Pass complete: marked {n} listings inactive (no longer listed upstream).")
        elif pass_complete:
            logger.warning("Pass finished but some pages failed; not marking missing listings inactive.")
        return list(merged.values())

    @staticmethod
    def fill_in_prefectures(props: List[Dict]):
        """Rows seen only on seed pages (no prefecture context): infer from the municipality seen elsewhere."""
        muni_to_pref: Dict[str, str] = {}
        for p in props:
            if p.get("prefecture") and p.get("municipality_jp"):
                muni_to_pref.setdefault(p["municipality_jp"], p["prefecture"])
        for p in props:
            if not p.get("prefecture") and p.get("municipality_jp") in muni_to_pref:
                p["prefecture"] = muni_to_pref[p["municipality_jp"]]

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
        rep: Dict[str, Any] = {"listings_this_run": len(rows)}
        for k in ("price_jpy", "land_sqm", "building_sqm", "year_built", "municipality_jp", "prefecture"):
            rep[f"{k}_filled_pct"] = round(100 * sum(1 for r in rows if r.get(k) is not None) / n)
        rep["price_basis_counts"] = {b: sum(1 for r in rows if r.get("price_basis") == b) for b in ("sale", "rent", "unknown")}
        return rep

    # ---------- main flow ----------
    def run(self, output_path: str = "data/akiya_data.json", state_path: str = "data/crawl_state.json") -> int:
        start = time.time()
        state = self.load_json(state_path, {})
        data = self.load_json(output_path, {})
        existing = data.get("properties", [])

        self.load_robots()
        if self.robots and self.robots.disallow_all:
            return 0

        # 1) cheap upstream-change check (also a courtesy: avoids needless crawling)
        status_body = self.get(f"{BASE}/api/collection-status")
        status_hash = hashlib.sha256(status_body.encode("utf-8")).hexdigest() if status_body else None
        if status_body:
            self.dump("collection_status.json", status_body[:5000])
        pass_state = state.get("pass")
        last = state.get("last_complete") or {}

        if not pass_state:
            age_days = None
            if last.get("date"):
                age_days = (datetime.strptime(self.today, "%Y-%m-%d") - datetime.strptime(last["date"], "%Y-%m-%d")).days
            unchanged = status_hash is not None and last.get("status_hash") == status_hash
            if not self.force and last and (unchanged or (status_hash is None and age_days is not None and age_days < 7)
                                            or (age_days is not None and age_days < self.min_days)):
                why = "upstream status unchanged" if unchanged else f"last full pass was {age_days} day(s) ago"
                logger.info(f"Skipping crawl: {why}. (Set FORCE_PASS=1 to override.)")
                return 0
            pass_state = {"id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8], "started": self.today,
                          "status_hash": status_hash, "queue": self.seed_queue(), "visited": [], "errors": 0}
            logger.info(f"Starting a new full pass ({len(pass_state['queue'])} seed pages).")
        else:
            logger.info(f"Resuming pass {pass_state['id']}: {len(pass_state['queue'])} pages queued, "
                        f"{len(pass_state['visited'])} done.")

        pass_id = pass_state["id"]
        queue: List[Dict[str, Any]] = pass_state["queue"]
        visited = set(pass_state["visited"])
        errors = int(pass_state.get("errors", 0))

        while queue and self.can_continue():
            item = queue[0]
            key = urllib.parse.unquote(item["url"])
            if key in visited:
                queue.pop(0)
                continue
            result = self.process_page(item, pass_id)
            if result == "stop":
                break  # keep item at the head of the queue for next run
            queue.pop(0)
            visited.add(key)
            if result == "failed":
                errors += 1
            for child in item.get("_children", []):
                if urllib.parse.unquote(child["url"]) not in visited:
                    queue.append(child)

        pass_complete = not queue
        merged = self.merge(existing, pass_complete, pass_id, errors > 0)
        self.fill_in_prefectures(merged)
        self.translate_new(merged)

        if pass_complete:
            state = {"last_complete": {"date": self.today, "status_hash": pass_state.get("status_hash"), "pass_id": pass_id}}
            logger.info("Full pass complete.")
        else:
            pass_state.update({"queue": queue, "visited": sorted(visited), "errors": errors})
            state["pass"] = pass_state
            logger.info(f"Pass paused with {len(queue)} pages left; it will resume on the next run.")
        self.save_json(state_path, state)

        # coverage report
        found_by_pref: Dict[str, int] = {}
        for r in merged:
            if r.get("active", True) and r.get("prefecture"):
                found_by_pref[r["prefecture"]] = found_by_pref.get(r["prefecture"], 0) + 1
        report = self.fill_report()
        report.update({"requests": self.requests_made, "stats": self.stats, "pass_complete": pass_complete,
                       "pages_left": len(queue), "blocked": self.blocked,
                       "truncated_municipality_pages": self.truncated[:50],
                       "expected_vs_found": {p: {"site_total": self.expected.get(p), "ours": found_by_pref.get(PREF_EN.get(p, ''), 0)}
                                             for p, _ in PREFECTURES if p in self.expected}})
        self.dump("parse_report.json", json.dumps(report, ensure_ascii=False, indent=2))
        logger.info(f"Report: { {k: v for k, v in report.items() if k not in ('expected_vs_found', 'truncated_municipality_pages')} }")

        payload = {
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "total_count": len(merged),
            "active_count": sum(1 for r in merged if r.get("active", True)),
            "scraped_this_run": len(self.results),
            "source_breakdown": {SOURCE_CODE: len(merged)},
            "attribution": ATTRIBUTION,
            "aggregator_last_updated": self.aggregator_date or data.get("aggregator_last_updated"),
            "elapsed_seconds": round(time.time() - start, 1),
            "properties": merged,
        }
        self.save_json(output_path, payload)
        logger.info(f"Done. total={len(merged)} this_run={len(self.results)} requests={self.requests_made}")

        if not self.results:
            logger.error("No listings were parsed this run. Failing the job so this is visible.")
            return 1
        return 0


def main() -> int:
    return Scraper().run()


if __name__ == "__main__":
    sys.exit(main())
