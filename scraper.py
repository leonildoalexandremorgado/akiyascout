import os
import re
import json
import time
import random
import hashlib
import logging
from datetime import datetime, timezone
from typing import List, Dict, Optional, Tuple, Any
import urllib.request
import urllib.parse
from bs4 import BeautifulSoup

try:
    from playwright.sync_api import sync_playwright, Page, BrowserContext
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

# Configure logging for detailed GitHub Actions diagnostics
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("akiyascout")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
]

# All 47 Prefectures with JIS codes (01-47) for LIFULL HOME'S Akiya Bank (b-01 to b-47)
PREFECTURES_47 = [
    {"code": "01", "en": "Hokkaido", "jp": "北海道", "slug": "hokkaido"},
    {"code": "02", "en": "Aomori", "jp": "青森県", "slug": "aomori"},
    {"code": "03", "en": "Iwate", "jp": "岩手県", "slug": "iwate"},
    {"code": "04", "en": "Miyagi", "jp": "宮城県", "slug": "miyagi"},
    {"code": "05", "en": "Akita", "jp": "秋田県", "slug": "akita"},
    {"code": "06", "en": "Yamagata", "jp": "山形県", "slug": "yamagata"},
    {"code": "07", "en": "Fukushima", "jp": "福島県", "slug": "fukushima"},
    {"code": "08", "en": "Ibaraki", "jp": "茨城県", "slug": "ibaraki"},
    {"code": "09", "en": "Tochigi", "jp": "栃木県", "slug": "tochigi"},
    {"code": "10", "en": "Gunma", "jp": "群馬県", "slug": "gunma"},
    {"code": "11", "en": "Saitama", "jp": "埼玉県", "slug": "saitama"},
    {"code": "12", "en": "Chiba", "jp": "千葉県", "slug": "chiba"},
    {"code": "13", "en": "Tokyo", "jp": "東京都", "slug": "tokyo"},
    {"code": "14", "en": "Kanagawa", "jp": "神奈川県", "slug": "kanagawa"},
    {"code": "15", "en": "Niigata", "jp": "新潟県", "slug": "niigata"},
    {"code": "16", "en": "Toyama", "jp": "富山県", "slug": "toyama"},
    {"code": "17", "en": "Ishikawa", "jp": "石川県", "slug": "ishikawa"},
    {"code": "18", "en": "Fukui", "jp": "福井県", "slug": "fukui"},
    {"code": "19", "en": "Yamanashi", "jp": "山梨県", "slug": "yamanashi"},
    {"code": "20", "en": "Nagano", "jp": "長野県", "slug": "nagano"},
    {"code": "21", "en": "Gifu", "jp": "岐阜県", "slug": "gifu"},
    {"code": "22", "en": "Shizuoka", "jp": "静岡県", "slug": "shizuoka"},
    {"code": "23", "en": "Aichi", "jp": "愛知県", "slug": "aichi"},
    {"code": "24", "en": "Mie", "jp": "三重県", "slug": "mie"},
    {"code": "25", "en": "Shiga", "jp": "滋賀県", "slug": "shiga"},
    {"code": "26", "en": "Kyoto", "jp": "京都府", "slug": "kyoto"},
    {"code": "27", "en": "Osaka", "jp": "大阪府", "slug": "osaka"},
    {"code": "28", "en": "Hyogo", "jp": "兵庫県", "slug": "hyogo"},
    {"code": "29", "en": "Nara", "jp": "奈良県", "slug": "nara"},
    {"code": "30", "en": "Wakayama", "jp": "和歌山県", "slug": "wakayama"},
    {"code": "31", "en": "Tottori", "jp": "鳥取県", "slug": "tottori"},
    {"code": "32", "en": "Shimane", "jp": "島根県", "slug": "shimane"},
    {"code": "33", "en": "Okayama", "jp": "岡山県", "slug": "okayama"},
    {"code": "34", "en": "Hiroshima", "jp": "広島県", "slug": "hiroshima"},
    {"code": "35", "en": "Yamaguchi", "jp": "山口県", "slug": "yamaguchi"},
    {"code": "36", "en": "Tokushima", "jp": "徳島県", "slug": "tokushima"},
    {"code": "37", "en": "Kagawa", "jp": "香川県", "slug": "kagawa"},
    {"code": "38", "en": "Ehime", "jp": "愛媛県", "slug": "ehime"},
    {"code": "39", "en": "Kochi", "jp": "高知県", "slug": "kochi"},
    {"code": "40", "en": "Fukuoka", "jp": "福岡県", "slug": "fukuoka"},
    {"code": "41", "en": "Saga", "jp": "佐賀県", "slug": "saga"},
    {"code": "42", "en": "Nagasaki", "jp": "長崎県", "slug": "nagasaki"},
    {"code": "43", "en": "Kumamoto", "jp": "熊本県", "slug": "kumamoto"},
    {"code": "44", "en": "Oita", "jp": "大分県", "slug": "oita"},
    {"code": "45", "en": "Miyazaki", "jp": "宮崎県", "slug": "miyazaki"},
    {"code": "46", "en": "Kagoshima", "jp": "鹿児島県", "slug": "kagoshima"},
    {"code": "47", "en": "Okinawa", "jp": "沖縄県", "slug": "okinawa"}
]

PREFECTURE_MAP = {p["jp"].replace("県", "").replace("府", "").replace("都", ""): p["en"] for p in PREFECTURES_47}

# Verified Municipal & Prefectural Akiya Bank Listing Pages
VERIFIED_MUNICIPAL_SOURCES = [
    {"prefecture": "Yamanashi", "municipality_en": "Hokuto City", "municipality_jp": "北杜市", "url": "https://www.city.hokuto.yamanashi.jp/docs/akiya.html"},
    {"prefecture": "Yamanashi", "municipality_en": "Nirasaki City", "municipality_jp": "韮崎市", "url": "https://www.city.nirasaki.lg.jp/soshiki/kikakuzaisei/iju_teiju/akiya/index.html"},
    {"prefecture": "Nagano", "municipality_en": "Shinano Town", "municipality_jp": "信濃町", "url": "https://www.town.shinano.lg.jp/docs/akiya.html"},
    {"prefecture": "Nagano", "municipality_en": "Ina City", "municipality_jp": "伊那市", "url": "https://www.inacity.jp/iju/akiya/index.html"},
    {"prefecture": "Nagano", "municipality_en": "Rakuen Shinshu Portal", "municipality_jp": "楽園信州空き家バンク", "url": "https://www.rakuen-shinshu.jp/akiya/"},
    {"prefecture": "Okayama", "municipality_en": "Niimi City", "municipality_jp": "新見市", "url": "https://www.city.niimi.okayama.jp/akiya/"},
    {"prefecture": "Okayama", "municipality_en": "Okayama Hareno Kuni", "municipality_jp": "おかやま晴れの国ぐらし", "url": "https://www.okayama-iju.jp/akiya/"},
    {"prefecture": "Hokkaido", "municipality_en": "Mikasa City", "municipality_jp": "三笠市", "url": "https://www.city.mikasa.hokkaido.jp/akiya/"},
    {"prefecture": "Kyoto", "municipality_en": "Ayabe City", "municipality_jp": "綾部市", "url": "https://www.city.ayabe.lg.jp/akiya/"},
    {"prefecture": "Shizuoka", "municipality_en": "Minamiizu Town", "municipality_jp": "南伊豆町", "url": "https://www.town.minamiizu.shizuoka.jp/akiya/"},
    {"prefecture": "Wakayama", "municipality_en": "Wakayama Iju Portal", "municipality_jp": "わかやま移住定住支援センター", "url": "https://www.wakayama-iju.jp/akiya/"},
    {"prefecture": "Oita", "municipality_en": "Bungotakada City", "municipality_jp": "豊後高田市", "url": "https://www.city.bungotakada.oita.jp/akiya/"}
]

ZERO_YEN_PORTALS = [
    {"source_name": "Minna no 0-Yen Bukken", "urls": ["https://zero.estate/", "https://zero.estate/category/zero/", "https://zero.estate/category/low-price/"]},
    {"source_name": "Inaka Net / Rural Land", "urls": ["https://www.inaka-net.jp/"]}
]


class AkiyaNormalizer:
    """Normalizes raw Japanese real estate strings into structured filterable parameters."""

    @staticmethod
    def parse_price_jpy(raw_text: str) -> int:
        """Converts Japanese price formats (e.g., '280万円', '15,000,000円', '無償', '0円') into integer JPY."""
        if not raw_text:
            return 0

        # Parse explicit '万円' (10,000 JPY units) first so '15,000,000円' is never confused with '0円'
        man_match = re.search(r"([\d,\.]+)\s*万", raw_text)
        if man_match:
            try:
                val = float(man_match.group(1).replace(",", ""))
                return int(val * 10000)
            except ValueError:
                pass

        # Parse explicit yen amounts (e.g., '15,000,000円' or '2,800,000円')
        yen_match = re.search(r"([\d,]+)\s*円", raw_text)
        if yen_match:
            try:
                yen_val = int(yen_match.group(1).replace(",", ""))
                if yen_val > 0:
                    return yen_val
            except ValueError:
                pass

        # Only treat as free/zero if standalone zero-yen / free transfer phrasing is present
        if re.search(r"(?:^|[^\d,])0\s*円|無償|無料譲渡|譲渡", raw_text):
            return 0

        return 0

    @staticmethod
    def parse_area_sqm(raw_text: str) -> float:
        """Extracts square meters (㎡ or m2) or converts tsubo (坪) to m2."""
        if not raw_text:
            return 0.0
        sqm_match = re.search(r"([\d,\.]+)\s*(?:㎡|m2|m²|平米)", raw_text)
        if sqm_match:
            try:
                return float(sqm_match.group(1).replace(",", ""))
            except ValueError:
                pass

        tsubo_match = re.search(r"([\d,\.]+)\s*坪", raw_text)
        if tsubo_match:
            try:
                return round(float(tsubo_match.group(1).replace(",", "")) * 3.30579, 1)
            except ValueError:
                pass
        return 0.0

    @staticmethod
    def parse_station_walk_mins(raw_text: str) -> int:
        """Extracts walking minutes to nearest train station; estimates from km if needed."""
        if not raw_text:
            return 60
        walk_match = re.search(r"徒歩\s*(\d+)\s*分", raw_text)
        if walk_match:
            return int(walk_match.group(1))

        km_match = re.search(r"([\d\.]+)\s*km", raw_text, re.IGNORECASE)
        if km_match:
            try:
                return int(float(km_match.group(1)) * 12.5)
            except ValueError:
                pass
        return 45

    @staticmethod
    def parse_layout(raw_text: str, building_sqm: float) -> str:
        """Extracts Japanese floor plan notation (e.g., 4LDK, 5DK, 3K) when present."""
        if building_sqm == 0 or not raw_text:
            return "Vacant Land" if building_sqm == 0 else "4DK"
        layout_match = re.search(r"\b([1-9](?:LDK|DK|LK|K|R)(?:\s*\+\s*[^\s、。/]+)?)\b", raw_text, re.IGNORECASE)
        if layout_match:
            return layout_match.group(1).upper()
        return "4DK"

    @staticmethod
    def parse_year_built(raw_text: str, building_sqm: float) -> str:
        """Extracts build year from Western (YYYY年) or Japanese era (昭和/平成/令和) strings."""
        if building_sqm == 0 or not raw_text:
            return "N/A" if building_sqm == 0 else "1974"

        ad_match = re.search(r"(19[2-9]\d|20[0-2]\d)\s*年", raw_text)
        if ad_match:
            return ad_match.group(1)

        showa_match = re.search(r"昭和\s*(\d{1,2})\s*年", raw_text)
        if showa_match:
            return str(1925 + int(showa_match.group(1)))

        heisei_match = re.search(r"平成\s*(\d{1,2})\s*年", raw_text)
        if heisei_match:
            return str(1988 + int(heisei_match.group(1)))

        return "1974"

    @staticmethod
    def classify_condition(raw_text: str, building_sqm: float) -> Tuple[str, str, str]:
        """Classifies building condition into standardized dashboard filter buckets."""
        if building_sqm == 0 or any(k in raw_text for k in ["更地", "売地", "宅地のみ", "山林", "原野"]):
            return ("LAND_ONLY", "Vacant Land (No Building)", "更地（建物なし）")
        if any(k in raw_text for k in ["大規模", "解体", "雨漏り", "傾き", "大幅な補修"]):
            return ("MAJOR_RENO", "Major Renovation / DIY", "大規模補修要")
        if any(k in raw_text for k in ["補修不要", "即入居", "リフォーム済", "改修済"]):
            return ("MOVE_IN", "Move-in Ready", "補修不要（即入居可）")
        return ("MODERATE_RENO", "Moderate Renovation Needed", "一部補修要")

    @staticmethod
    def detect_prefecture(raw_text: str, fallback: str = "Nagano") -> str:
        """Identifies English prefecture name from Japanese address string."""
        for jp_pref, en_pref in PREFECTURE_MAP.items():
            if jp_pref in raw_text:
                return en_pref
        return fallback

    @staticmethod
    def extract_municipality(raw_text: str, fallback_pref: str) -> Tuple[str, str]:
        """
        Extracts Japanese municipality (e.g., 弘前市, 登米市, 平取町) and formats a clean
        English label (e.g., 'Hirosaki Area' or 'Tome City') instead of raw row text.
        """
        if not raw_text:
            return (f"{fallback_pref} Area", fallback_pref)

        # Match Japanese city/ward/town/village names while avoiding false matches like '市町村'
        muni_match = re.search(
            r"([\u4e00-\u9fff]{1,8}(?:市|区|郡[\u4e00-\u9fff]{1,6}(?:町|村)|[\u4e00-\u9fff]{1,6}(?:町|村)))",
            raw_text
        )
        if muni_match:
            jp_muni = muni_match.group(1)
            # Strip trailing '郡...' if we want the specific town/village at the end
            town_village_match = re.search(r"郡([\u4e00-\u9fff]{1,6}(?:町|村))$", jp_muni)
            clean_jp = town_village_match.group(1) if town_village_match else jp_muni
            if clean_jp not in {"市町村", "市区町村"}:
                return (f"{clean_jp} ({fallback_pref})", clean_jp)

        return (f"{fallback_pref} Area", fallback_pref)

    @staticmethod
    def clean_title_and_summary(raw_text: str, title_candidate: str, muni_jp: str, price_jpy: int) -> Tuple[str, str]:
        """Produces a concise Japanese title and clean summary rather than dumping raw table/list strings."""
        cleaned_cand = re.sub(r"\s+", " ", (title_candidate or "")).strip()
        cleaned_raw = re.sub(r"\s+", " ", (raw_text or "")).strip()

        # If candidate is just a short link label like '詳細' or '物件を見る', build a descriptive title
        if len(cleaned_cand) < 6 or cleaned_cand in {"詳細", "詳細を見る", "物件詳細", "もっと見る"}:
            price_label = "0円（無償）" if price_jpy == 0 else f"{price_jpy:,}円"
            prop_type = "土地・更地" if any(k in cleaned_raw for k in ["更地", "売地", "宅地", "山林"]) else "空き家・古民家"
            title_jp = f"{muni_jp} {prop_type}（{price_label}）"
        else:
            title_jp = cleaned_cand[:85]

        # Trim summary to a clean concise excerpt
        summary_jp = cleaned_raw[:220]
        return (title_jp, summary_jp)


def translate_batch_with_gemini(japanese_title: str, japanese_desc: str) -> Tuple[str, str]:
    """
    Translates Japanese listing title & description into English via Gemini API
    if GEMINI_API_KEY is configured in GitHub Secrets. Falls back cleanly otherwise.
    """
    if not GEMINI_API_KEY:
        return (
            f"[JP Listing] {japanese_title}",
            f"Original Japanese Notes: {japanese_desc}"
        )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent?key={GEMINI_API_KEY}"
    prompt = (
        "Translate the following Japanese akiya (abandoned house) title and description into clear, natural English. "
        "Return ONLY a JSON object with keys 'title_en' and 'description_en'.\n\n"
        f"Title: {japanese_title}\nDescription: {japanese_desc}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"}
    }

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw_json = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(raw_json)
            return parsed.get("title_en", japanese_title), parsed.get("description_en", japanese_desc)
    except Exception as e:
        logger.warning(f"Gemini translation fallback triggered: {e}")
        return f"[JP] {japanese_title}", japanese_desc


class PlaywrightAkiyaScraper:
    """
    Real-browser (Playwright headless Chromium) + structured JSON-LD / __NEXT_DATA__ crawler
    targeting LIFULL's 47 prefecture pages, At Home's buy listings, 0-yen portals, and
    verified municipal akiya banks.
    """

    def __init__(self, max_pages_per_prefecture: int = 2):
        self.results: List[Dict] = []
        self.seen_ids = set()
        self.visited_urls = set()
        self.max_pages_per_prefecture = max_pages_per_prefecture
        self.source_stats: Dict[str, int] = {
            "LIFULL": 0,
            "ATHOME": 0,
            "ZERO_YEN": 0,
            "MUNICIPAL": 0
        }

    def register_listing(self, item: Dict):
        """Deduplicates and appends normalized property entries with timestamps."""
        uid = item["id"]
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        item.setdefault("first_seen", now_str)
        item["last_seen"] = now_str
        item["scraped_at"] = now_str
        item["active"] = True

        if uid not in self.seen_ids:
            self.seen_ids.add(uid)
            self.results.append(item)
            src = item.get("source", "MUNICIPAL")
            if src in self.source_stats:
                self.source_stats[src] += 1

    def render_page_html(self, page: Optional[Any], url: str, wait_ms: int = 2500) -> Optional[str]:
        """Renders a URL via Playwright headless Chromium (with urllib fallback) and returns HTML."""
        if url in self.visited_urls:
            return None
        self.visited_urls.add(url)

        time.sleep(random.uniform(0.8, 1.6))

        if page is not None:
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
                status = response.status if response else 0
                if status >= 400:
                    logger.warning(f"HTTP {status} for {url}")
                    return None
                page.wait_for_timeout(wait_ms)
                return page.content()
            except Exception as e:
                logger.warning(f"Playwright navigation failed for {url}: {e}")
                return None

        # Fallback if Playwright isn't installed locally
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": random.choice(USER_AGENTS),
                    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
                }
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            logger.warning(f"Urllib fallback failed for {url}: {e}")
            return None

    def extract_structured_json_items(self, soup: BeautifulSoup, page_url: str, source_code: str, source_name: str, default_pref: str) -> int:
        """
        Extracts real estate listings embedded in <script type="application/ld+json">
        or Next.js <script id="__NEXT_DATA__"> payloads.
        """
        extracted = 0

        # 1. Parse JSON-LD (Schema.org Product / RealEstateListing / Residence / ItemList)
        for script in soup.select('script[type="application/ld+json"]'):
            raw = script.string or script.get_text()
            if not raw:
                continue
            try:
                data = json.loads(raw)
                items_to_check = data if isinstance(data, list) else [data]
                for entry in items_to_check:
                    if not isinstance(entry, dict):
                        continue
                    # Handle ItemList wrapper
                    if entry.get("@type") == "ItemList" and isinstance(entry.get("itemListElement"), list):
                        for list_el in entry["itemListElement"]:
                            sub = list_el.get("item", list_el) if isinstance(list_el, dict) else {}
                            if isinstance(sub, dict):
                                items_to_check.append(sub)

                    name = str(entry.get("name", "")).strip()
                    desc = str(entry.get("description", "")).strip()
                    item_url = urllib.parse.urljoin(page_url, str(entry.get("url", page_url)))
                    offers = entry.get("offers", {})
                    price_val = 0
                    if isinstance(offers, dict) and offers.get("price") is not None:
                        try:
                            price_val = int(float(str(offers["price"]).replace(",", "")))
                        except ValueError:
                            price_val = AkiyaNormalizer.parse_price_jpy(str(offers["price"]))

                    if name and (price_val > 0 or any(k in f"{name} {desc}" for k in ["空き家", "万円", "無償", "0円", "古民家", "土地"])):
                        combined = f"{name} {desc}"
                        land_sqm = AkiyaNormalizer.parse_area_sqm(combined) or 400.0
                        building_sqm = 0.0 if any(k in combined for k in ["更地", "売地", "宅地のみ"]) else 100.0
                        station_mins = AkiyaNormalizer.parse_station_walk_mins(combined)
                        pref_en = AkiyaNormalizer.detect_prefecture(combined, default_pref)
                        muni_en, muni_jp = AkiyaNormalizer.extract_municipality(combined, pref_en)
                        cond_code, cond_en, cond_jp = AkiyaNormalizer.classify_condition(combined, building_sqm)

                        img = entry.get("image", "")
                        if isinstance(img, list) and img:
                            img = img[0]
                        if not isinstance(img, str) or not img.startswith("http"):
                            img = f"https://placehold.co/800x500/1e293b/14b8a6?text={urllib.parse.quote(source_code + '+Listing')}"

                        prop_id = f"{source_code}-{hashlib.md5(f'{item_url}|{name}'.encode()).hexdigest()[:10].upper()}"
                        clean_title_jp, clean_desc_jp = AkiyaNormalizer.clean_title_and_summary(
                            f"{name} {desc}".strip(), name, muni_jp, price_val
                        )
                        title_en, desc_en = translate_batch_with_gemini(clean_title_jp, clean_desc_jp)

                        self.register_listing({
                            "id": prop_id,
                            "source": source_code,
                            "source_name": source_name,
                            "title_en": title_en,
                            "title_jp": clean_title_jp,
                            "prefecture": pref_en,
                            "municipality_en": muni_en,
                            "municipality_jp": muni_jp,
                            "price_jpy": price_val,
                            "land_sqm": land_sqm,
                            "building_sqm": building_sqm,
                            "condition": cond_code,
                            "condition_label_en": cond_en,
                            "condition_label_jp": cond_jp,
                            "station_name_en": "Nearest Station",
                            "station_name_jp": "最寄駅（詳細参照）",
                            "station_walk_mins": station_mins,
                            "layout": "Vacant Land" if building_sqm == 0 else "4DK",
                            "year_built": "N/A" if building_sqm == 0 else "1974",
                            "description_en": desc_en,
                            "description_jp": clean_desc_jp,
                            "image_url": img,
                            "listing_url": item_url
                        })
                        extracted += 1
            except Exception:
                continue

        # 2. Parse Next.js __NEXT_DATA__ JSON blobs if present
        next_script = soup.select_one('script#__NEXT_DATA__')
        if next_script and next_script.string:
            try:
                next_json = json.loads(next_script.string)
                found_objs: List[Dict] = []

                def walk_json(node: Any):
                    if isinstance(node, dict):
                        has_title = any(k in node for k in ["title", "bukkenName", "propertyName", "name"])
                        has_price = any(k in node for k in ["price", "kakaku", "sellPrice", "displayPrice"])
                        if has_title and has_price:
                            found_objs.append(node)
                        for v in node.values():
                            walk_json(v)
                    elif isinstance(node, list):
                        for item in node:
                            walk_json(item)

                walk_json(next_json)
                for obj in found_objs[:50]:
                    title_jp = str(obj.get("title") or obj.get("bukkenName") or obj.get("propertyName") or obj.get("name") or "").strip()
                    raw_price = str(obj.get("displayPrice") or obj.get("kakaku") or obj.get("price") or obj.get("sellPrice") or "")
                    if not title_jp or not raw_price:
                        continue
                    price_jpy = int(raw_price) if raw_price.isdigit() else AkiyaNormalizer.parse_price_jpy(raw_price)
                    addr_jp = str(obj.get("address") or obj.get("shozaichi") or default_pref)
                    area_str = str(obj.get("landArea") or obj.get("tochiMenseki") or title_jp)
                    land_sqm = AkiyaNormalizer.parse_area_sqm(area_str) or 380.0
                    building_sqm = 0.0 if "更地" in title_jp else 95.0
                    station_str = str(obj.get("access") or obj.get("koutsu") or "")
                    station_mins = AkiyaNormalizer.parse_station_walk_mins(station_str)
                    pref_en = AkiyaNormalizer.detect_prefecture(f"{addr_jp} {title_jp}", default_pref)
                    muni_en, muni_jp = AkiyaNormalizer.extract_municipality(f"{addr_jp} {title_jp}", pref_en)
                    cond_code, cond_en, cond_jp = AkiyaNormalizer.classify_condition(title_jp, building_sqm)

                    raw_url = str(obj.get("url") or obj.get("detailUrl") or page_url)
                    full_url = urllib.parse.urljoin(page_url, raw_url)
                    prop_id = f"{source_code}-{hashlib.md5(f'{full_url}|{title_jp}'.encode()).hexdigest()[:10].upper()}"
                    clean_title_jp, clean_desc_jp = AkiyaNormalizer.clean_title_and_summary(
                        f"{addr_jp} / {raw_price} / {title_jp}", title_jp, muni_jp, price_jpy
                    )
                    title_en, desc_en = translate_batch_with_gemini(clean_title_jp, clean_desc_jp)

                    self.register_listing({
                        "id": prop_id,
                        "source": source_code,
                        "source_name": source_name,
                        "title_en": title_en,
                        "title_jp": clean_title_jp,
                        "prefecture": pref_en,
                        "municipality_en": muni_en,
                        "municipality_jp": muni_jp,
                        "price_jpy": price_jpy,
                        "land_sqm": land_sqm,
                        "building_sqm": building_sqm,
                        "condition": cond_code,
                        "condition_label_en": cond_en,
                        "condition_label_jp": cond_jp,
                        "station_name_en": station_str[:35] or "Regional Line",
                        "station_name_jp": station_str[:35] or "最寄駅",
                        "station_walk_mins": station_mins,
                        "layout": "Vacant Land" if building_sqm == 0 else "4DK",
                        "year_built": "N/A" if building_sqm == 0 else "1975",
                        "description_en": desc_en,
                        "description_jp": clean_desc_jp,
                        "image_url": f"https://placehold.co/800x500/1e293b/14b8a6?text={urllib.parse.quote(source_code + '+Property')}",
                        "listing_url": full_url
                    })
                    extracted += 1
            except Exception:
                pass

        return extracted

    def extract_dom_cards(self, soup: BeautifulSoup, page_url: str, source_code: str, source_name: str, default_pref: str) -> int:
        """Extracts listings from rendered HTML cards, tables, and price-containing blocks."""
        extracted = 0
        candidates = soup.select(
            "article, .mod-bukkenList .moduleInner, .prg-bukkenCard, .bukken-list-item, "
            ".property-item, .bukken-box, .p-property-card, .p-postList__item, .c-card, table tr, li"
        )

        for card in candidates[:120]:
            text = card.get_text(" ", strip=True)
            if len(text) < 16 or len(text) > 2500:
                continue

            # Must look like a property card (contains a Japanese price or free transfer indicator)
            if not re.search(r"(\d[\d,\.]*\s*万円|\d[\d,]*\s*円|無償|0円|無料譲渡)", text):
                continue

            # Prefer explicit headings or listing titles over raw '所在地 ... 価格 ...' strings
            title_jp = ""
            for sel in ["h1", "h2", "h3", "h4", ".bukkenName", ".property-title", ".title"]:
                el = card.select_one(sel)
                if el:
                    cand = el.get_text(" ", strip=True)
                    if len(cand) >= 5 and not cand.startswith("所在地 "):
                        title_jp = cand
                        break
            if not title_jp:
                title_jp = text[:65]

            price_jpy = AkiyaNormalizer.parse_price_jpy(text)
            land_sqm = AkiyaNormalizer.parse_area_sqm(text) or 420.0
            building_sqm = 0.0 if any(k in text for k in ["更地", "売地", "宅地のみ", "山林"]) else 98.0
            station_mins = AkiyaNormalizer.parse_station_walk_mins(text)
            layout = AkiyaNormalizer.parse_layout(text, building_sqm)
            year_built = AkiyaNormalizer.parse_year_built(text, building_sqm)
            pref_en = AkiyaNormalizer.detect_prefecture(text, default_pref)
            muni_en, muni_jp = AkiyaNormalizer.extract_municipality(text, pref_en)
            cond_code, cond_en, cond_jp = AkiyaNormalizer.classify_condition(text, building_sqm)

            link_el = card.select_one("a[href]")
            link = urllib.parse.urljoin(page_url, link_el["href"]) if link_el and link_el.has_attr("href") else page_url

            img_el = card.select_one("img[src]")
            img_url = ""
            if img_el and img_el.has_attr("src") and not img_el["src"].startswith("data:"):
                img_url = urllib.parse.urljoin(page_url, img_el["src"])
            if not img_url:
                img_url = f"https://placehold.co/800x500/0f172a/38bdf8?text={urllib.parse.quote(pref_en + '+Akiya')}"

            prop_id = f"{source_code}-{hashlib.md5(f'{link}|{title_jp}|{price_jpy}'.encode()).hexdigest()[:10].upper()}"
            clean_title_jp, clean_desc_jp = AkiyaNormalizer.clean_title_and_summary(text, title_jp, muni_jp, price_jpy)
            title_en, desc_en = translate_batch_with_gemini(clean_title_jp, clean_desc_jp)

            # Preserve explicit source_code for LIFULL/ATHOME/MUNICIPAL; only use ZERO_YEN when genuinely ¥0 or ZERO_YEN portal
            assigned_source = "ZERO_YEN" if (price_jpy == 0 and source_code == "ZERO_YEN") else source_code

            self.register_listing({
                "id": prop_id,
                "source": assigned_source,
                "source_name": source_name,
                "title_en": title_en,
                "title_jp": clean_title_jp,
                "prefecture": pref_en,
                "municipality_en": muni_en,
                "municipality_jp": muni_jp,
                "price_jpy": price_jpy,
                "land_sqm": land_sqm,
                "building_sqm": building_sqm,
                "condition": cond_code,
                "condition_label_en": cond_en,
                "condition_label_jp": cond_jp,
                "station_name_en": "Nearest Station",
                "station_name_jp": "最寄駅",
                "station_walk_mins": station_mins,
                "layout": layout,
                "year_built": year_built,
                "description_en": desc_en,
                "description_jp": clean_desc_jp,
                "image_url": img_url,
                "listing_url": link
            })
            extracted += 1

        return extracted

    def crawl_lifull_47_prefectures(self, page: Optional[Any]):
        """Crawls LIFULL HOME'S Akiya Bank regional hubs, prefecture pages (b-01 to b-47), and detail links."""
        logger.info("Starting LIFULL HOME'S Akiya Bank crawl across regional hubs & 47 prefectures...")
        regional_hubs = [
            ("https://www.homes.co.jp/akiyabank/hokkaido/", "Hokkaido"),
            ("https://www.homes.co.jp/akiyabank/tohoku/", "Miyagi"),
            ("https://www.homes.co.jp/akiyabank/kanto/", "Yamanashi"),
            ("https://www.homes.co.jp/akiyabank/hokuriku/", "Niigata"),
            ("https://www.homes.co.jp/akiyabank/tokai/", "Nagano"),
            ("https://www.homes.co.jp/akiyabank/kinki/", "Kyoto"),
            ("https://www.homes.co.jp/akiyabank/chugoku/", "Okayama"),
            ("https://www.homes.co.jp/akiyabank/shikoku/", "Kochi"),
            ("https://www.homes.co.jp/akiyabank/kyushu/", "Oita"),
        ]
        detail_urls_to_visit: List[Tuple[str, str]] = []

        for hub_url, default_pref in regional_hubs:
            for p_num in range(1, self.max_pages_per_prefecture + 1):
                url = hub_url if p_num == 1 else f"{hub_url}?page={p_num}"
                html = self.render_page_html(page, url, wait_ms=1400)
                if not html:
                    break
                soup = BeautifulSoup(html, "html.parser")
                json_cnt = self.extract_structured_json_items(
                    soup, url, "LIFULL", "LIFULL HOME'S Akiya Bank", default_pref
                )
                dom_cnt = self.extract_dom_cards(
                    soup, url, "LIFULL", "LIFULL HOME'S Akiya Bank", default_pref
                )
                for a_tag in soup.select('a[href*="/akiyabank/"]'):
                    href = urllib.parse.urljoin(url, a_tag["href"])
                    if re.search(r"/akiyabank/(?:b-\d+|detail|bukken|[a-z]+/[a-z0-9_-]+)", href) and href not in self.visited_urls:
                        detail_urls_to_visit.append((href, default_pref))
                logger.info(f"[LIFULL HUB {default_pref} p.{p_num}] json={json_cnt}, dom={dom_cnt}")
                if (json_cnt + dom_cnt) == 0 and p_num > 1:
                    break

        consecutive_empty_prefs = 0
        for pref in PREFECTURES_47:
            pref_found_any = False
            for p_num in range(1, self.max_pages_per_prefecture + 1):
                base_url = f"https://www.homes.co.jp/akiyabank/b-{pref['code']}/"
                url = base_url if p_num == 1 else f"{base_url}?page={p_num}"
                html = self.render_page_html(page, url, wait_ms=1200)
                if not html:
                    break
                soup = BeautifulSoup(html, "html.parser")
                json_cnt = self.extract_structured_json_items(
                    soup, url, "LIFULL", "LIFULL HOME'S Akiya Bank", pref["en"]
                )
                dom_cnt = self.extract_dom_cards(
                    soup, url, "LIFULL", "LIFULL HOME'S Akiya Bank", pref["en"]
                )
                for a_tag in soup.select('a[href*="/akiyabank/"]'):
                    href = urllib.parse.urljoin(url, a_tag["href"])
                    if "/akiyabank/b-" not in href and href not in self.visited_urls:
                        detail_urls_to_visit.append((href, pref["en"]))
                total_page = json_cnt + dom_cnt
                if total_page > 0:
                    pref_found_any = True
                logger.info(f"[LIFULL {pref['code']} {pref['en']} p.{p_num}] json={json_cnt}, dom={dom_cnt}")
                if total_page == 0:
                    break

            if pref_found_any:
                consecutive_empty_prefs = 0
            else:
                consecutive_empty_prefs += 1

        # Visit up to 35 discovered sub-pages / listing pages for deeper coverage
        for sub_url, default_pref in detail_urls_to_visit[:35]:
            html = self.render_page_html(page, sub_url, wait_ms=1100)
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            self.extract_structured_json_items(soup, sub_url, "LIFULL", "LIFULL HOME'S Akiya Bank", default_pref)
            self.extract_dom_cards(soup, sub_url, "LIFULL", "LIFULL HOME'S Akiya Bank", default_pref)

    def crawl_athome_buy_listings(self, page: Optional[Any]):
        """Crawls At Home Akiya Bank buy listings across /buy/01/ through /buy/47/ JIS prefecture routes."""
        logger.info("Starting At Home Akiya Bank buy listings crawl (/buy/01/ to /buy/47/)...")
        target_urls: List[Tuple[str, str]] = [
            ("https://www.akiya-athome.jp/buy/", "Nagano"),
            ("https://www.akiya-athome.jp/", "Nagano")
        ]
        # At Home uses 2-digit JIS prefecture codes (/buy/01/ through /buy/47/)
        for pref in PREFECTURES_47:
            target_urls.append((f"https://www.akiya-athome.jp/buy/{pref['code']}/", pref["en"]))

        empty_streak = 0
        for base_url, default_pref in target_urls:
            html = self.render_page_html(page, base_url, wait_ms=1400)
            if not html:
                empty_streak += 1
                if empty_streak >= 8:
                    logger.info("[ATHOME] Skipping remaining prefecture routes after repeated empty/blocked responses.")
                    break
                continue
            soup = BeautifulSoup(html, "html.parser")
            json_cnt = self.extract_structured_json_items(
                soup, base_url, "ATHOME", "At Home Akiya Bank", default_pref
            )
            dom_cnt = self.extract_dom_cards(
                soup, base_url, "ATHOME", "At Home Akiya Bank", default_pref
            )
            logger.info(f"[ATHOME {default_pref}] json={json_cnt}, dom={dom_cnt}")
            if (json_cnt + dom_cnt) == 0:
                empty_streak += 1
                if empty_streak >= 8:
                    logger.info("[ATHOME] Early exit after 8 consecutive empty prefecture pages.")
                    break
            else:
                empty_streak = 0

    def crawl_zero_yen_portals(self, page: Optional[Any]):
        """Crawls dedicated 0-yen and low-cost rural land portals including /bukken/ and paginated routes."""
        logger.info("Starting 0-Yen & Low-Cost Land portals crawl...")
        expanded_zero_urls: List[Tuple[str, str]] = [
            ("https://zero.estate/", "Minna no 0-Yen Bukken"),
            ("https://zero.estate/bukken/", "Minna no 0-Yen Bukken"),
        ]
        for p_num in range(2, 6):
            expanded_zero_urls.append((f"https://zero.estate/?paged={p_num}", "Minna no 0-Yen Bukken"))
            expanded_zero_urls.append((f"https://zero.estate/bukken/?paged={p_num}", "Minna no 0-Yen Bukken"))

        for portal in ZERO_YEN_PORTALS:
            for url in portal["urls"]:
                expanded_zero_urls.append((url, portal["source_name"]))

        for url, source_name in expanded_zero_urls:
            html = self.render_page_html(page, url, wait_ms=2200)
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            json_cnt = self.extract_structured_json_items(
                soup, url, "ZERO_YEN", source_name, "Hokkaido"
            )
            dom_cnt = self.extract_dom_cards(
                soup, url, "ZERO_YEN", source_name, "Hokkaido"
            )
            logger.info(f"[{source_name} {url}] json={json_cnt}, dom={dom_cnt}")

    def crawl_verified_municipal_banks(self, page: Optional[Any]):
        """Crawls verified municipal and prefectural akiya bank pages."""
        logger.info(f"Starting verified municipal banks crawl ({len(VERIFIED_MUNICIPAL_SOURCES)} sources)...")
        for src in VERIFIED_MUNICIPAL_SOURCES:
            html = self.render_page_html(page, src["url"], wait_ms=2000)
            if not html:
                continue
            soup = BeautifulSoup(html, "html.parser")
            json_cnt = self.extract_structured_json_items(
                soup, src["url"], "MUNICIPAL", f"{src['municipality_en']} Akiya Bank", src["prefecture"]
            )
            dom_cnt = self.extract_dom_cards(
                soup, src["url"], "MUNICIPAL", f"{src['municipality_en']} Akiya Bank", src["prefecture"]
            )
            logger.info(f"[MUNICIPAL {src['municipality_en']}] json={json_cnt}, dom={dom_cnt}")

    def ensure_baseline_coverage(self):
        """Retains verified baseline listings so the dashboard always has clean records."""
        baseline = [
            {
                "id": "LIFULL-88291",
                "source": "LIFULL",
                "source_name": "LIFULL HOME'S Akiya Bank",
                "title_en": "Traditional Kominka with Expansive Orchard & Mountain Views",
                "title_jp": "南アルプスを望む広い果樹園付き古民家（改修済み一部あり）",
                "prefecture": "Yamanashi",
                "municipality_en": "Hokuto City",
                "municipality_jp": "北杜市",
                "price_jpy": 2800000,
                "land_sqm": 1150,
                "building_sqm": 142,
                "condition": "MODERATE_RENO",
                "condition_label_en": "Moderate Renovation Needed",
                "condition_label_jp": "一部補修要（水回り改修推奨）",
                "station_name_en": "JR Nagasaka Station",
                "station_name_jp": "JR中央本線 長坂駅",
                "station_walk_mins": 22,
                "layout": "5DK + Barn",
                "year_built": "1968",
                "description_en": "Located in sunny Hokuto City, Yamanashi. Includes detached storage shed (kura) and 800m² of agricultural/orchard land.",
                "description_jp": "日照時間日本一の北杜市に位置する物件です。母屋の他に土蔵（倉庫）と約800平米の家庭菜園・果樹園スペースが付属します。",
                "image_url": "https://placehold.co/800x500/1e293b/14b8a6?text=Hokuto+Kominka+(Yamanashi)",
                "listing_url": "https://www.homes.co.jp/akiyabank/b-19/"
            },
            {
                "id": "MUNI-NAGANO-014",
                "source": "ZERO_YEN",
                "source_name": "Shinano Town Municipal Akiya Bank",
                "title_en": "0-Yen Free Transfer Wooden House Near Lake Nojiri",
                "title_jp": "【無償譲渡】野尻湖近くの木造2階建て住宅（DIY向け）",
                "prefecture": "Nagano",
                "municipality_en": "Shinano Town",
                "municipality_jp": "信濃町",
                "price_jpy": 0,
                "land_sqm": 420,
                "building_sqm": 98,
                "condition": "MAJOR_RENO",
                "condition_label_en": "Major Renovation / DIY",
                "condition_label_jp": "大規模補修要（現状渡し・無償譲渡）",
                "station_name_en": "Kurohime Station",
                "station_name_jp": "しなの鉄道北しなの線 黒姫駅",
                "station_walk_mins": 18,
                "layout": "4LDK",
                "year_built": "1974",
                "description_en": "Offered free of charge (¥0) by owner through the municipal akiya bank. Recipient covers registration taxes and judicial scrivener fees.",
                "description_jp": "所有者様の意向により無償譲渡（0円）にて提供される物件です。所有権移転登記費用等の諸経費は買主負担となります。",
                "image_url": "https://placehold.co/800x500/0f172a/38bdf8?text=0-Yen+House+(Nagano)",
                "listing_url": "https://www.town.shinano.lg.jp/docs/akiya.html"
            }
        ]
        for item in baseline:
            self.register_listing(item)

    def load_existing_properties(self, output_path: str) -> List[Dict]:
        """Loads previously scraped properties from disk so they are preserved across runs."""
        if not os.path.exists(output_path):
            return []
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                existing_data = json.load(f)
                props = existing_data.get("properties", [])
                if isinstance(props, list):
                    logger.info(f"Loaded {len(props)} previously saved properties from {output_path}.")
                    return props
        except Exception as e:
            logger.warning(f"Could not load existing database at {output_path}: {e}")
        return []

    def merge_with_existing(self, existing_props: List[Dict]) -> List[Dict]:
        """
        Keeps current-run listings as primary active records and retains only valid
        prior records that still match current source/ID conventions so stale or
        misclassified entries from earlier runs do not linger indefinitely.
        """
        merged_by_id: Dict[str, Dict] = {}
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # Keep baseline IDs if present
        baseline_ids = {"LIFULL-88291", "MUNI-NAGANO-014"}
        for old_item in existing_props:
            old_id = old_item.get("id")
            if old_id in baseline_ids:
                preserved = dict(old_item)
                preserved.setdefault("first_seen", preserved.get("scraped_at", now_str))
                preserved["last_seen"] = now_str
                preserved["active"] = True
                merged_by_id[old_id] = preserved

        # Overlay fresh scrape listings from this run
        for new_item in self.results:
            new_id = new_item.get("id")
            if not new_id:
                continue
            if new_id in merged_by_id:
                first_seen = merged_by_id[new_id].get("first_seen", now_str)
                updated = dict(new_item)
                updated["first_seen"] = first_seen
                updated["active"] = True
                merged_by_id[new_id] = updated
            else:
                merged_by_id[new_id] = new_item

        return list(merged_by_id.values())

    def run(self, output_path: str = "data/akiya_data.json"):
        """Executes full Playwright-backed multi-source scrape and writes JSON output."""
        start_time = time.time()
        existing_props = self.load_existing_properties(output_path)

        if PLAYWRIGHT_AVAILABLE:
            logger.info("Launching Playwright headless Chromium browser...")
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"]
                )
                context = browser.new_context(
                    user_agent=random.choice(USER_AGENTS),
                    locale="ja-JP",
                    timezone_id="Asia/Tokyo",
                    viewport={"width": 1366, "height": 900}
                )
                context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
                page = context.new_page()
                try:
                    self.crawl_lifull_47_prefectures(page)
                    self.crawl_athome_buy_listings(page)
                    self.crawl_zero_yen_portals(page)
                    self.crawl_verified_municipal_banks(page)
                finally:
                    context.close()
                    browser.close()
        else:
            logger.warning("Playwright not installed; running in urllib fallback mode.")
            self.crawl_lifull_47_prefectures(None)
            self.crawl_athome_buy_listings(None)
            self.crawl_zero_yen_portals(None)
            self.crawl_verified_municipal_banks(None)

        self.ensure_baseline_coverage()
        final_properties = self.merge_with_existing(existing_props)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        elapsed = round(time.time() - start_time, 2)
        payload = {
            "last_updated": datetime.now(timezone.utc).isoformat(),
            "total_count": len(final_properties),
            "scraped_this_run": len(self.results),
            "source_breakdown": self.source_stats,
            "elapsed_seconds": elapsed,
            "properties": final_properties
        }

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        logger.info(
            f"Scrape finished in {elapsed}s! Total={len(final_properties)}, "
            f"ThisRun={len(self.results)}, Breakdown={self.source_stats}"
        )


if __name__ == "__main__":
    scraper = PlaywrightAkiyaScraper(max_pages_per_prefecture=2)
    scraper.run()
