# -*- coding: utf-8 -*-
"""
بوت ديسكورد: خَمّـن الدولة بالصورة — نسخة ثابتة ومحسّنة
======================================================
- يرسل صورة واقعية من داخل الدولة (بدون وجوه/فلاتر قدر الإمكان). وإن فشل، يسقط لخريطة.
- بعد نهاية الوقت: خريطة واحدة ملونة بألوان طبيعية (بحر أزرق، يابسة ببيئات)،
  مع أسهم من تخمينات اللاعبين إلى الدولة الصحيحة + أفاتارات + نصوص عربية.
- "Snap-to-land": أي نقطة فوق البحر تُسحب لأقرب يابسة، فلا تظهر نقاط خارج الخريطة.
- دعم العربية (arabic_reshaper + bidi) مع ظلال للنصوص.
- أوامر: /startpic ، /guess ، /leaderboard ، /rebuildmap ، /flushmapcache

التهيئة (داخل venv وبايثون 3.10+):
pip install -U discord.py python-dotenv rapidfuzz pillow aiohttp async-timeout numpy opencv-python-headless arabic-reshaper python-bidi

ملف .env (نفس مجلد السكربت):
DISCORD_TOKEN=ضع_توكن_البوت_هنا
PIXABAY_API_KEY=اختياري (لو عندك)
FONT_PATH=C:/Windows/Fonts/arial.ttf (اختياري)

ملاحظة: يمكنك وضع خريطة جاهزة محليًا في assets/world_base.png (اختياري).
"""

from __future__ import annotations
import os, io, re, glob, json, time, math, random, asyncio, unicodedata, hashlib
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.errors import NotFound
from dotenv import load_dotenv, find_dotenv
from rapidfuzz import fuzz
from PIL import Image, ImageDraw, ImageFont, ImageFilter

import numpy as np
import cv2

# =====================[ .env ]=====================
dotenv_path = find_dotenv(usecwd=True)
load_dotenv(dotenv_path=dotenv_path)
TOKEN = os.getenv("DISCORD_TOKEN")
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY")
FONT_PATH = os.getenv("FONT_PATH")
if not TOKEN:
    raise RuntimeError("الرجاء وضع DISCORD_TOKEN داخل .env")

# =====================[ Bot ]=====================
INTENTS = discord.Intents.default()
INTENTS.message_content = True
INTENTS.members = True
bot = commands.Bot(command_prefix="!", intents=INTENTS)

# =====================[ Arabic shaping ]=====================
try:
    import arabic_reshaper
    from bidi.algorithm import get_display
    _AR_READY = True
except Exception:
    _AR_READY = False

def ar_shape(text: str) -> str:
    if not text: return text
    if not re.search(r"[\u0600-\u06FF]", text): return text
    if not _AR_READY: return text
    try: return get_display(arabic_reshaper.reshape(text))
    except Exception: return text

RLI = "\u2067"; PDI = "\u2069"
def ar_msg(text: str) -> str:
    return f"{RLI}{text}{PDI}" if text else text

def load_font(size: int):
    candidates = [
        FONT_PATH,
        "fonts/NotoNaskhArabic-Regular.ttf",
        "fonts/NotoSansArabic-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try: return ImageFont.truetype(path, size)
            except Exception: pass
    return ImageFont.load_default()

# =====================[ Local storage ]=====================
SCORES_FILE = "scores.json"
SETTINGS_FILE = "settings.json"
CITY_CACHE_FILE = "city_cache.json"

def load_json(path, default):
    try:
        if not os.path.exists(path): return default
        with open(path, "r", encoding="utf-8") as f: return json.load(f)
    except Exception:
        return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=2)

SCORES: Dict[str, int] = load_json(SCORES_FILE, {})
GSET: Dict[str, dict] = load_json(SETTINGS_FILE, {})
CITY_CACHE: Dict[str, Dict[str, float]] = load_json(CITY_CACHE_FILE, {})

# =====================[ Countries ]=====================
@dataclass
class Country:
    name: str
    aka: List[str]
    continent: str
    capital: str
    iso2: str
    difficulty: str

def C(name, aka, cont, cap, iso, diff): return Country(name, aka, cont, cap, iso, diff)

COUNTRIES: List[Country] = [
    C("Saudi Arabia", ["السعودية","المملكة العربية السعودية","KSA","Saudi"], "Asia", "Riyadh", "SA","easy"),
    C("United Arab Emirates", ["الإمارات","الامارات","UAE","Emirates"], "Asia", "Abu Dhabi", "AE","easy"),
    C("Qatar", ["قطر"], "Asia", "Doha", "QA","easy"),
    C("Kuwait", ["الكويت"], "Asia", "Kuwait City", "KW","easy"),
    C("Bahrain", ["البحرين"], "Asia", "Manama", "BH","easy"),
    C("Oman", ["عُمان","عمان","سلطنة عمان"], "Asia", "Muscat", "OM","easy"),
    C("Egypt", ["مصر","جمهورية مصر العربية"], "Africa", "Cairo", "EG","easy"),
    C("Jordan", ["الأردن","الاردن"], "Asia", "Amman", "JO","easy"),
    C("Lebanon", ["لبنان"], "Asia", "Beirut", "LB","medium"),
    C("Morocco", ["المغرب","المملكة المغربية"], "Africa", "Rabat", "MA","easy"),
    C("Algeria", ["الجزائر"], "Africa", "Algiers", "DZ","medium"),
    C("Tunisia", ["تونس"], "Africa", "Tunis", "TN","medium"),
    C("Libya", ["ليبيا"], "Africa", "Tripoli", "LY","hard"),
    C("Iraq", ["العراق"], "Asia", "Baghdad", "IQ","medium"),
    C("Syria", ["سوريا","الجمهورية العربية السورية"], "Asia", "Damascus", "SY","medium"),
    C("Turkey", ["تركيا","Türkiye"], "Asia/Europe", "Ankara", "TR","easy"),
    C("Iran", ["إيران"], "Asia", "Tehran", "IR","medium"),
    C("India", ["الهند"], "Asia", "New Delhi", "IN","easy"),
    C("Pakistan", ["باكستان"], "Asia", "Islamabad", "PK","medium"),
    C("Japan", ["اليابان"], "Asia", "Tokyo", "JP","easy"),
    C("China", ["الصين"], "Asia", "Beijing", "CN","easy"),
    C("South Korea", ["كوريا الجنوبية"], "Asia", "Seoul", "KR","easy"),
    C("United States", ["الولايات المتحدة","امريكا","USA","US","America"], "North America", "Washington, D.C.", "US","easy"),
    C("Canada", ["كندا"], "North America", "Ottawa", "CA","easy"),
    C("Mexico", ["المكسيك"], "North America", "Mexico City", "MX","easy"),
    C("Brazil", ["البرازيل"], "South America", "Brasília", "BR","easy"),
    C("Argentina", ["الأرجنتين","الارجنتين"], "South America", "Buenos Aires", "AR","medium"),
    C("United Kingdom", ["المملكة المتحدة","بريطانيا","انجلترا","UK","Britain","England"], "Europe", "London", "GB","easy"),
    C("France", ["فرنسا"], "Europe", "Paris", "FR","easy"),
    C("Germany", ["ألمانيا","المانيا","Deutschland"], "Europe", "Berlin", "DE","easy"),
    C("Italy", ["إيطاليا","ايطاليا"], "Europe", "Rome", "IT","easy"),
    C("Spain", ["إسبانيا","اسبانيا"], "Europe", "Madrid", "ES","easy"),
    C("Portugal", ["البرتغال"], "Europe", "Lisbon", "PT","medium"),
    C("Netherlands", ["هولندا"], "Europe", "Amsterdam", "NL","medium"),
    C("Belgium", ["بلجيكا"], "Europe", "Brussels", "BE","medium"),
    C("Switzerland", ["سويسرا"], "Europe", "Bern", "CH","medium"),
    C("Sweden", ["السويد"], "Europe", "Stockholm", "SE","medium"),
    C("Norway", ["النرويج"], "Europe", "Oslo", "NO","medium"),
    C("Denmark", ["الدنمارك"], "Europe", "Copenhagen", "DK","medium"),
    C("Greece", ["اليونان"], "Europe", "Athens", "GR","medium"),
    C("Russia", ["روسيا"], "Europe/Asia", "Moscow", "RU","medium"),
    C("Australia", ["أستراليا","استراليا"], "Oceania", "Canberra", "AU","easy"),
    C("New Zealand", ["نيوزيلندا"], "Oceania", "Wellington", "NZ","medium"),
    C("South Africa", ["جنوب أفريقيا","جنوب افريقيا"], "Africa", "Pretoria (exec.)", "ZA","medium"),
    C("Ethiopia", ["إثيوبيا","اثيوبيا"], "Africa", "Addis Ababa", "ET","hard"),
    C("Nigeria", ["نيجيريا"], "Africa", "Abuja", "NG","medium"),
    C("Indonesia", ["إندونيسيا","اندونيسيا"], "Asia", "Jakarta", "ID","medium"),
    C("Singapore", ["سنغافورة"], "Asia", "Singapore", "SG","medium"),
    C("Malaysia", ["ماليزيا"], "Asia", "Kuala Lumpur", "MY","medium"),
    C("Philippines", ["الفلبين"], "Asia", "Manila", "PH","medium"),
    C("Poland", ["بولندا","Polska"], "Europe", "Warsaw", "PL", "medium"),
]

def get_arabic_name(country: Country) -> str:
    for alt in country.aka:
        if re.search(r"[\u0600-\u06FF]", alt):
            return alt
    return country.name

# =====================[ Matching ]=====================
def normalize(s:str)->str:
    s = s.lower().strip()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\s+", " ", s)
    return s

def _ar_norm_letters(s: str) -> str:
    return (s.replace("أ","ا").replace("إ","ا").replace("آ","ا")
              .replace("ى","ي").replace("ئ","ي").replace("ؤ","و")
              .replace("ة","ه"))

EXACT_NAMES: Dict[str, Country] = {}
for c in COUNTRIES:
    for nm in [c.name, *c.aka]:
        key = _ar_norm_letters(normalize(nm))
        EXACT_NAMES[key] = c

_AR_LATIN = re.compile(r"[A-Za-z\u0600-\u06FF]+")
def is_gibberish(s: str) -> bool:
    s = normalize(s)
    letters = "".join(_AR_LATIN.findall(s))
    if len(letters) < 3: return True
    if len(set(letters)) == 1 and len(letters) >= 3: return True
    return False

def guess_similarity(guess:str, target:Country)->int:
    if is_gibberish(guess): return 0
    g = normalize(guess)
    opts = [target.name, *target.aka]
    w = max(fuzz.WRatio(g, o) for o in opts)
    ts = max(fuzz.token_sort_ratio(g, o) for o in opts)
    pr = max(fuzz.partial_ratio(g, o) for o in opts)
    score = int(0.60*w + 0.30*ts + 0.10*pr)
    score = max(0, min(100, score))
    if len(g) <= 3: score = min(score, 15)
    return score

def match_country_by_text(text: str) -> Optional[Country]:
    key = _ar_norm_letters(normalize(text))
    if key in EXACT_NAMES:
        return EXACT_NAMES[key]
    g = normalize(text)
    best: Optional[Tuple[Country,int]] = None
    for c in COUNTRIES:
        for name in [c.name, *c.aka]:
            s = fuzz.WRatio(g, normalize(name))
            if (best is None) or (s > best[1]):
                best = (c, s)
    if best and best[1] >= 86:
        return best[0]
    return None

# =====================[ Guild settings ]=====================
DEFAULT_SETTINGS = {"mode_image":"photo","round_time":30,"max_hints":0,"fuzzy_cut":90,"difficulty":"mixed","image_size":640,"reveal_mode":"full"}
def get_gset(guild_id: int) -> dict:
    gid = str(guild_id); g = GSET.get(gid, {}); changed=False
    for k,v in DEFAULT_SETTINGS.items():
        if k not in g: g[k]=v; changed=True
    GSET[gid]=g
    if changed: save_json(SETTINGS_FILE, GSET)
    return g

# =====================[ HTTP utils + filters ]=====================
HEADERS = {"User-Agent": "CountryGuessBot/4.7 (+https://discordapp.com) Python aiohttp"}
IMG_EXT_OK = (".jpg", ".jpeg", ".png")

BAD_PEOPLE = (
    "person","people","man","woman","boy","girl","crowd",
    "hands","face","portrait","selfie","bride","groom","wedding",
    "couple","model","fashion","actor","singer","guitar","musician","student"
)
BAD_FILTERS = (
    "hdr","bokeh","cinematic","vintage","desaturated","preset",
    "teal and orange","teal","orange tone","film look","grain","long exposure",
    "motion blur","stylized","aesthetic","dramatic lighting","color graded",
    "ai-generated","ai generated","generative","render","3d","illustration",
    "vector","cartoon","sketch","watercolor","oil painting","anime"
)

def _looks_bad(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in BAD_PEOPLE) or any(w in t for w in BAD_FILTERS)

def _image_has_faces(b: bytes) -> bool:
    try:
        nparr = np.frombuffer(b, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return False
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
        if cascade.empty():
            return False
        faces = cascade.detectMultiScale(img, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
        return len(faces) >= 1
    except Exception:
        return False

def _too_blurry_or_dark(b: bytes) -> bool:
    try:
        nparr = np.frombuffer(b, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return True
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        sharp = cv2.Laplacian(gray, cv2.CV_64F).var()
        bright = float(gray.mean())
        if sharp < 80: return True
        if bright < 60 or bright > 235: return True
        return False
    except Exception:
        return False

def _reject_photo(b: bytes, src_text: str) -> bool:
    if _looks_bad(src_text): return True
    if _image_has_faces(b): return True
    if _too_blurry_or_dark(b): return True
    return False

async def _retry(coro_factory, tries=3, base_delay=0.6, jitter=0.3):
    last=None
    for i in range(tries):
        try: return await coro_factory()
        except Exception as e:
            last=e; await asyncio.sleep(base_delay*(i+1)+random.random()*jitter)
    raise last if last else RuntimeError("unknown retry error")

async def fetch_bytes(url: str, *, json_mode: bool = False, timeout_s: int = 12):
    import aiohttp, async_timeout
    async def _once():
        async with aiohttp.ClientSession(headers=HEADERS) as sess:
            async with async_timeout.timeout(timeout_s):
                async with sess.get(url, allow_redirects=True) as r:
                    if r.status != 200: raise RuntimeError(f"HTTP {r.status} for {url}")
                    return (await r.json()) if json_mode else (await r.read())
    return await _retry(_once, tries=3)

def _sha1(b: bytes) -> str: return hashlib.sha1(b).hexdigest()

# =====================[ Cache & assets ]=====================
PHOTOS_CACHE_DIR = os.path.join("cache","photos")
AVATAR_CACHE_DIR = os.path.join("cache","avatars")
MAPS_CACHE_DIR   = os.path.join("cache","maps")
ASSETS_DIR       = "assets"
os.makedirs(PHOTOS_CACHE_DIR, exist_ok=True)
os.makedirs(AVATAR_CACHE_DIR, exist_ok=True)
os.makedirs(MAPS_CACHE_DIR,   exist_ok=True)
os.makedirs(ASSETS_DIR,       exist_ok=True)

WORLD_LOCAL = os.path.join(ASSETS_DIR, "world_base.png")

LOCAL_USER_PHOTOS_DIR = "photos"
LOCAL_EXTS = (".jpg",".jpeg",".png",".webp")

def _cache_path_for(country_iso2: str, hint: str) -> str:
    name = f"{country_iso2.upper()}_{re.sub(r'[^a-zA-Z0-9]+','_',hint)[:40]}.jpg"
    return os.path.join(PHOTOS_CACHE_DIR, name)

def _save_cache(path: str, data: bytes):
    try: open(path, "wb").write(data)
    except Exception: pass

def _load_any_cached(country_iso2: str) -> Optional[bytes]:
    files = glob.glob(os.path.join(PHOTOS_CACHE_DIR, f"{country_iso2.upper()}_*.jpg"))
    if not files: return None
    try: return open(random.choice(files), "rb").read()
    except Exception: return None

def _load_user_local(country_iso2: str) -> Optional[bytes]:
    folder = os.path.join(LOCAL_USER_PHOTOS_DIR, country_iso2.upper())
    if not os.path.isdir(folder): return None
    files=[]
    for ext in LOCAL_EXTS: files.extend(glob.glob(os.path.join(folder,f"*{ext}")))
    if not files: return None
    try: return open(random.choice(files),"rb").read()
    except Exception: return None

# =====================[ Image providers ]=====================
CITY_TITLES_FOR_QUERIES = {
    "Mexico": ["Mexico City","Guadalajara","Monterrey","Puebla","Guanajuato","Tulum","Teotihuacan","Oaxaca","Cancún","Mérida"],
    "Saudi Arabia": ["Riyadh","Jeddah","AlUla","Diriyah","Dammam","Khobar"],
    "United Arab Emirates": ["Dubai","Abu Dhabi","Sharjah"],
    "Egypt": ["Cairo","Giza","Luxor","Aswan","Alexandria"],
    "Turkey": ["Istanbul","Cappadocia","Ankara","Antalya","Izmir"],
    "France": ["Paris","Nice","Lyon","Mont Saint-Michel","Marseille"],
    "Italy": ["Rome","Venice","Florence","Milan","Amalfi Coast"],
    "Spain": ["Barcelona","Madrid","Seville","Granada","Valencia"],
    "United States": ["New York City","San Francisco","Chicago","Los Angeles","Grand Canyon","Yosemite"],
    "Japan": ["Tokyo","Kyoto","Osaka","Mount Fuji"],
    "United Kingdom": ["London","Edinburgh","Oxford","Cambridge","Lake District"],
    "Poland": ["Warsaw","Kraków","Gdańsk","Wrocław","Gdynia","Poznań"],
}
async def _try_pixabay(country) -> Optional[bytes]:
    if not PIXABAY_API_KEY:
        return None
    base = "https://pixabay.com/api/"
    seeds = [country.name]
    if country.capital: seeds.append(country.capital)
    seeds += CITY_TITLES_FOR_QUERIES.get(country.name, [])[:6]
    random.shuffle(seeds)

    async def _one(qword: str):
        params = {
            "key": PIXABAY_API_KEY,
            "q": qword,
            "image_type": "photo",
            "safesearch": "true",
            "order": "popular",
            "per_page": 60,
            "orientation": "horizontal",
            "editors_choice": "true"
        }
        url = base + "?" + urlencode(params)
        data = await fetch_bytes(url, json_mode=True, timeout_s=12)
        hits = (data or {}).get("hits") or []
        if not hits: return None
        random.shuffle(hits)
        for h in hits[:24]:
            title = h.get("tags") or ""
            if _looks_bad(title):
                continue
            u = h.get("largeImageURL") or h.get("webformatURL")
            if not u: 
                continue
            try:
                b = await fetch_bytes(u, timeout_s=12)
                if _reject_photo(b, title + " " + u):
                    continue
                return b
            except Exception:
                continue
        return None

    for seed in seeds[:6]:
        try:
            b = await _one(f"{seed} city OR street OR interior OR market OR museum")
            if b: return b
        except Exception:
            continue
    return None

async def _try_openverse(country) -> Optional[bytes]:
    base = "https://api.openverse.engineering/v1/images"
    seeds = [country.name]
    if country.capital: seeds.append(country.capital)
    seeds += CITY_TITLES_FOR_QUERIES.get(country.name, [])[:6]
    random.shuffle(seeds)
    q_suffix = " city skyline OR cityscape OR street OR interior OR market OR museum"
    q_exclude = " -people -person -face -portrait -selfie -wedding -guitar -model -fashion -render -3d -illustration -anime"

    async def _one(qword: str):
        params = {
            "q": f"{qword}{q_suffix}{q_exclude}",
            "page_size": 40,
            "license_type": "all-cc",
            "mature": "false",
        }
        url = base + "?" + urlencode(params)
        data = await fetch_bytes(url, json_mode=True, timeout_s=12)
        results = (data or {}).get("results") or []
        if not results: return None
        random.shuffle(results)
        for it in results[:20]:
            url_i = it.get("url") or it.get("thumbnail")
            title = (it.get("title") or "")
            tags = it.get("tags") or []
            if _looks_bad(title + " " + " ".join(tags if isinstance(tags, list) else [])):
                continue
            if not url_i:
                continue
            try:
                b = await fetch_bytes(url_i, timeout_s=12)
                if _reject_photo(b, title + " " + url_i): continue
                return b
            except Exception:
                continue
        return None

    for seed in seeds[:6]:
        try:
            b = await _one(seed)
            if b: return b
        except Exception:
            continue
    return None

async def _try_wikipedia_media(title: str) -> Optional[bytes]:
    if not title:
        return None
    api = f"https://en.wikipedia.org/api/rest_v1/page/media-list/{quote(title)}"
    try:
        data = await fetch_bytes(api, json_mode=True)
    except Exception:
        return None

    items = (data.get("items") or [])
    if not items:
        return None

    POSITIVE = ("interior","shop","store","market","bazaar","souq","mall","station","terminal","concourse","museum",
                "cityscape","skyline","harbor","panorama","street","old town","historic center")

    def score_item(it) -> int:
        t = (it.get("title") or "").lower()
        s = 0
        if any(p in t for p in POSITIVE): s += 2
        if "interior" in t or "cityscape" in t or "skyline" in t: s += 2
        return s

    candidates=[]
    for it in items:
        if it.get("type") != "image": continue
        t = (it.get("title") or "")
        if _looks_bad(t): continue

        chosen = None
        for s in (it.get("srcset") or []):
            try: w = int(s.get("width") or 0)
            except Exception: w = 0
            u = s.get("src")
            if not u: continue
            if not u.lower().endswith(IMG_EXT_OK): continue
            if w >= 1000 and (not chosen or w > chosen[0]): chosen=(w,u)
        if not chosen:
            u = it.get("src")
            if u and u.lower().endswith(IMG_EXT_OK):
                chosen=(1200,u)
        if chosen:
            candidates.append((score_item(it), *chosen, t))

    if not candidates: return None
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)

    for _score, _w, url, title_text in candidates[:12]:
        if _looks_bad(title_text) or _looks_bad(url): continue
        try:
            b = await fetch_bytes(url)
            if _reject_photo(b, title_text + " " + url): continue
            return b
        except Exception:
            continue
    return None

async def _try_commons_search(q: str) -> Optional[bytes]:
    q2 = q + " (interior OR market OR souq OR bazaar OR mall OR station OR terminal OR museum OR cityscape OR skyline OR street) filetype:bitmap haslicense:free"
    api = ("https://commons.wikimedia.org/w/api.php"
           f"?action=query&format=json&origin=*&prop=imageinfo"
           f"&generator=search&gsrsearch={quote(q2)}"
           "&gsrnamespace=6&gsrlimit=30&iiprop=url|mime|size&iiurlwidth=1600")
    try:
        data = await fetch_bytes(api, json_mode=True, timeout_s=12)
    except Exception:
        return None

    pages = (data.get("query") or {}).get("pages") or {}
    good = []
    for _, pg in pages.items():
        title = (pg.get("title") or "")
        if _looks_bad(title): continue
        info = (pg.get("imageinfo") or [{}])[0]
        mime = (info.get("mime") or "").lower()
        if mime not in ("image/jpeg","image/png","image/jpg"): continue
        url = info.get("thumburl") or info.get("url")
        if not url or _looks_bad(url): continue
        w = int(info.get("thumbwidth") or info.get("width") or 0)
        h = int(info.get("thumbheight") or info.get("height") or 0)
        if min(w,h) < 1000: continue
        good.append((w, url, title))

    if not good: return None
    good.sort(key=lambda x:x[0], reverse=True)
    random.shuffle(good[:10])

    for w, url, tt in good[:10]:
        if _looks_bad(tt) or _looks_bad(url): continue
        try:
            b = await fetch_bytes(url)
            if _reject_photo(b, tt + " " + url): continue
            return b
        except Exception:
            continue
    return None

def _photo_queries(country: Country) -> List[str]:
    interior = [
        "supermarket interior", "grocery aisle", "bookstore interior",
        "shopping mall interior", "souq indoor", "bazaar indoor",
        "market hall interior", "coffee shop interior empty",
        "restaurant interior empty", "train station concourse",
        "metro station interior", "airport terminal interior",
        "museum interior gallery"
    ]
    city_far = [
        "city skyline", "cityscape panorama", "aerial city view",
        "harbor city view", "old town street", "historic center street",
        "bridge city view", "financial district skyline", "riverfront city"
    ]
    seeds = []
    for kw in interior + city_far:
        seeds.append(f"{country.name} {kw}")
    if country.capital:
        for kw in interior + city_far:
            seeds.append(f"{country.capital} {kw}")
    for ct in CITY_TITLES_FOR_QUERIES.get(country.name, [])[:8]:
        for kw in interior[:6] + city_far[:6]:
            seeds.append(f"{ct} {country.name} {kw}")
    seeds = [s + " documentary natural light no people architecture street" for s in seeds]
    uniq, seen = [], set()
    for s in seeds:
        sl = s.lower()
        if sl not in seen:
            uniq.append(s); seen.add(sl)
    random.shuffle(uniq)
    return uniq[:40]

async def fetch_photo_bytes_strict(country: Country) -> Optional[bytes]:
    b = _load_any_cached(country.iso2)
    if b: return b
    b = _load_user_local(country.iso2)
    if b:
        _save_cache(_cache_path_for(country.iso2,"user_local"), b)
        return b

    b = await _try_pixabay(country)
    if b:
        _save_cache(_cache_path_for(country.iso2, f"pixabay_{_sha1(b)[:8]}"), b)
        return b

    b = await _try_openverse(country)
    if b:
        _save_cache(_cache_path_for(country.iso2, f"openverse_{_sha1(b)[:8]}"), b)
        return b

    titles=[country.name]
    if country.capital: titles.append(country.capital)
    titles += CITY_TITLES_FOR_QUERIES.get(country.name, [])[:8]
    titles += [f"Tourism in {country.name}", f"List of tourist attractions in {country.name}", f"{country.name} landmarks"]
    random.shuffle(titles)
    for t in titles:
        b = await _try_wikipedia_media(t)
        if b:
            _save_cache(_cache_path_for(country.iso2, f"wiki_{_sha1(b)[:8]}"), b)
            return b

    for q in _photo_queries(country)[:12]:
        b = await _try_commons_search(q)
        if b:
            _save_cache(_cache_path_for(country.iso2, f"commons_{_sha1(b)[:8]}"), b)
            return b

    return None

# =====================[ Basemap (globe-like) + LAND MASK ]=====================
WORLD_SOURCES = [
    "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1a/World_map_blank_without_borders.svg/4096px-World_map_blank_without_borders.svg.png",
    "https://upload.wikimedia.org/wikipedia/commons/thumb/8/80/World_map_-_low_resolution.svg/4096px-World_map_-_low_resolution.svg.png",
]
BASEMAP_CACHE = os.path.join("cache", "maps", "world_natural_v1_2560x1280.png")
W, H = 2560, 1280

WORLD_LOCK = asyncio.Lock()
WORLD_BASE_MEMO: Optional[Image.Image] = None

# قناع اليابسة
LAND_MASK_MEMO: Optional[np.ndarray] = None
LAND_MASK_CACHE = os.path.join("cache", "maps", "world_land_mask.npy")

def _fractal_noise(h: int, w: int, *, base_scale: float = 0.018, octaves: int = 4,
                   persistence: float = 0.5, lacunarity: float = 2.0, seed: Optional[int] = None) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros((h, w), dtype=np.float32)
    amp = 1.0; freq = 1.0; norm = 0.0
    for _ in range(octaves):
        gh = max(2, int(h * base_scale * freq))
        gw = max(2, int(w * base_scale * freq))
        grid = rng.random((gh, gw)).astype(np.float32)
        layer = cv2.resize(grid, (w, h), interpolation=cv2.INTER_CUBIC)
        out += layer * amp
        norm += amp
        amp *= persistence
        freq *= lacunarity
    if norm > 0: out /= norm
    return np.clip(out, 0.0, 1.0)

def _compose_world_simple_biomes(src: Image.Image) -> Image.Image:
    img = src.convert("RGBA").resize((W, H), Image.LANCZOS)

    # بحر: تدرّج + تعميق تدريجي
    sea_top = np.array([24, 86, 168], dtype=np.uint8)
    sea_bot = np.array([160, 208, 252], dtype=np.uint8)
    v = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    sea_grad = (sea_top[None, :] * (1 - v) + sea_bot[None, :] * v).astype(np.uint8)

    # قناع اليابسة من ألفا أو سطوع
    r, g, b, a = img.split()
    amin, amax = a.getextrema()
    if amin == 0 and amax > 0:
        land_mask = a.point(lambda vv: 255 if vv > 10 else 0)
    else:
        gray = img.convert("L")
        land_mask = gray.point(lambda vv: 255 if vv > 200 else 0)

    land_np = np.array(land_mask)
    sea_mask = ((land_np == 0).astype(np.uint8)) * 255
    land_mask = ((land_np > 0).astype(np.uint8)) * 255

    # Bathymetry
    sea_dt = cv2.distanceTransform((sea_mask > 0).astype(np.uint8), cv2.DIST_L2, 3)
    sea_dt_norm = sea_dt / (sea_dt.max() + 1e-6)
    deep_boost = (sea_dt_norm ** 0.65) * 28.0
    sea = np.clip(sea_grad.astype(np.float32) - deep_boost[:, :, None], 0, 255).astype(np.uint8)
    sea_rgba = np.dstack([sea, np.full((H, W), 255, dtype=np.uint8)])
    out = Image.fromarray(sea_rgba, mode="RGBA")

    land_mask_img = Image.fromarray(land_mask, mode="L")
    try:
        land_mask_img = land_mask_img.filter(ImageFilter.MaxFilter(3))
        land_mask_soft = land_mask_img.filter(ImageFilter.GaussianBlur(0.9))
    except Exception:
        land_mask_soft = land_mask_img

    land_mask_np = np.array(land_mask_img) > 0

    lat_rows = np.linspace(90.0, -90.0, H, dtype=np.float32)[:, None]
    temp_lat = 1.0 - np.abs(lat_rows) / 90.0
    moist_lat = 0.55 * np.exp(-((np.abs(lat_rows) - 0.0) ** 2) / (2 * 14.0 ** 2)) \
              - 0.20 * np.exp(-((np.abs(lat_rows) - 25.0) ** 2) / (2 * 10.0 ** 2)) + 0.40
    temp_lat = np.clip(temp_lat, 0.0, 1.0)
    moist_lat = np.clip(moist_lat, 0.0, 1.0)

    noise_elev = _fractal_noise(H, W, base_scale=0.010, octaves=5, persistence=0.55, lacunarity=2.1)
    noise_mois = _fractal_noise(H, W, base_scale=0.018, octaves=4, persistence=0.5 , lacunarity=2.0)
    noise_temp = _fractal_noise(H, W, base_scale=0.020, octaves=3, persistence=0.55, lacunarity=2.0)

    land_dt = cv2.distanceTransform((land_mask_np.astype(np.uint8)), cv2.DIST_L2, 3)
    land_dt_norm = land_dt / (land_dt.max() + 1e-6)

    elev = (0.55 * noise_elev + 0.20 * land_dt_norm + 0.25 * (noise_elev ** 2)).astype(np.float32)
    elev = np.clip(elev, 0.0, 1.0)

    temp = np.clip(0.82 * temp_lat + 0.18 * noise_temp - 0.18 * (elev - 0.4), 0.0, 1.0)
    moist = np.clip(0.75 * moist_lat + 0.25 * noise_mois - 0.10 * (elev - 0.5), 0.0, 1.0)

    # ألوان بيئية طبيعية
    C_SNOW     = np.array([248, 252, 255], dtype=np.uint8)
    C_ICECAP   = np.array([235, 244, 250], dtype=np.uint8)
    C_ALPINE   = np.array([185, 182, 178], dtype=np.uint8)
    C_TUNDRA   = np.array([218, 228, 219], dtype=np.uint8)
    C_BOREAL   = np.array([ 84, 116,  97], dtype=np.uint8)
    C_TEMP_FOR = np.array([102, 160, 110], dtype=np.uint8)
    C_GRASS    = np.array([176, 206, 151], dtype=np.uint8)
    C_STEPPE   = np.array([221, 203, 170], dtype=np.uint8)
    C_SAVANNA  = np.array([235, 218, 160], dtype=np.uint8)
    C_DESERT   = np.array([240, 221, 182], dtype=np.uint8)
    C_TROP_FOR = np.array([ 78, 150,  98], dtype=np.uint8)

    land_rgb = np.zeros((H, W, 3), dtype=np.uint8)

    snow_mask   = (elev >= 0.86)
    ice_mask    = (~snow_mask) & (elev >= 0.80) & (temp < 0.35)
    alpine_mask = (~snow_mask) & (~ice_mask) & (elev >= 0.72)

    trop_for = (temp > 0.70) & (moist > 0.56) & (~snow_mask) & (~ice_mask) & (~alpine_mask)
    savanna  = (temp > 0.62) & (moist > 0.36) & (moist <= 0.56) & (~snow_mask) & (~ice_mask) & (~alpine_mask)
    desert   = (moist <= 0.28) & (temp > 0.38) & (~snow_mask) & (~ice_mask) & (~alpine_mask)

    boreal   = (temp <= 0.42) & (moist > 0.40) & (~snow_mask) & (~ice_mask) & (~alpine_mask)
    temp_for = (temp > 0.42) & (temp <= 0.70) & (moist > 0.50) & (~snow_mask) & (~ice_mask) & (~alpine_mask)
    grass    = (temp > 0.44) & (moist > 0.34) & (moist <= 0.50) & (~snow_mask) & (~ice_mask) & (~alpine_mask)
    steppe   = (~desert) & (~grass) & (~temp_for) & (~boreal) & (~trop_for) & (~savanna) & (~snow_mask) & (~ice_mask) & (~alpine_mask)

    land_rgb[snow_mask]   = C_SNOW
    land_rgb[ice_mask]    = C_ICECAP
    land_rgb[alpine_mask] = C_ALPINE
    land_rgb[boreal]      = C_BOREAL
    land_rgb[temp_for]    = C_TEMP_FOR
    land_rgb[grass]       = C_GRASS
    land_rgb[steppe]      = C_STEPPE
    land_rgb[savanna]     = C_SAVANNA
    land_rgb[desert]      = C_DESERT
    land_rgb[trop_for]    = C_TROP_FOR

    land_rgb = cv2.GaussianBlur(land_rgb, (3,3), 0.6)
    land_img = Image.fromarray(land_rgb, mode="RGB").convert("RGBA")
    out.paste(land_img, (0, 0), land_mask_soft)

    # Hillshade خفيف
    try:
        dzdx = cv2.Sobel(elev, cv2.CV_32F, 1, 0, ksize=3)
        dzdy = cv2.Sobel(elev, cv2.CV_32F, 0, 1, ksize=3)
        az, alt = math.radians(315), math.radians(40)
        slope = np.arctan(1.5 * np.hypot(dzdx, dzdy))
        aspect = np.arctan2(dzdy, -dzdx)
        hill = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
        hill = (hill - hill.min()) / (hill.max() - hill.min() + 1e-6)
        shade = (hill * 64).astype(np.uint8)
        shade_rgba = np.dstack([np.zeros_like(shade), np.zeros_like(shade), np.zeros_like(shade), shade])
        shade_img = Image.fromarray(shade_rgba, mode="RGBA")
        out.alpha_composite(shade_img)
    except Exception:
        pass

    # حدود ساحلية
    try:
        edges = cv2.Canny((np.array(land_mask_img) > 0).astype(np.uint8)*255, 50, 120)
        edges_img = Image.fromarray(edges, mode="L")
        coast_white = Image.new("RGBA", (W, H), (0,0,0,0))
        ImageDraw.Draw(coast_white).bitmap((0,0), edges_img, fill=(255,255,255,150))
        coast_white = coast_white.filter(ImageFilter.GaussianBlur(0.8))
        out.alpha_composite(coast_white)

        coast_shadow = Image.new("RGBA", (W, H), (0,0,0,0))
        ImageDraw.Draw(coast_shadow).bitmap((1,1), edges_img, fill=(0,0,0,70))
        coast_shadow = coast_shadow.filter(ImageFilter.GaussianBlur(1.2))
        out.alpha_composite(coast_shadow)
    except Exception:
        pass

    return out

def _synthetic_land_base() -> Image.Image:
    alpha = np.zeros((H, W), dtype=np.uint8)
    n = _fractal_noise(H, W, base_scale=0.0045, octaves=4, persistence=0.55, lacunarity=2.0, seed=42)
    lat = np.linspace(1.0, 0.35, H, dtype=np.float32)[:, None]
    score = 0.75*n + 0.25*lat
    mask = (score > 0.56).astype(np.uint8)*255
    mask = cv2.GaussianBlur(mask, (9,9), 0)
    kernel = np.ones((5,5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    alpha = np.clip(mask, 0, 255).astype(np.uint8)
    rgb = np.full((H, W, 3), 255, dtype=np.uint8)
    arr = np.dstack([rgb, alpha])
    return Image.fromarray(arr, mode="RGBA")

def _wrap_and_clamp_lonlat(lon: float, lat: float) -> Tuple[float, float]:
    lon = ((float(lon) + 180.0) % 360.0) - 180.0
    lat = max(-85.0, min(85.0, float(lat)))
    return lon, lat

def _land_mask_from_src(src: Image.Image) -> np.ndarray:
    im = src.convert("RGBA").resize((W, H), Image.LANCZOS)
    a = im.getchannel("A")
    amin, amax = a.getextrema()
    if amin == 0 and amax > 0:
        land = a.point(lambda v: 255 if v > 10 else 0)
    else:
        gray = im.convert("L")
        land = gray.point(lambda v: 255 if v > 200 else 0)
    lm = (np.array(land, dtype=np.uint8) > 0)
    return lm

def _snap_to_land_xy(x: int, y: int) -> Tuple[int, int]:
    global LAND_MASK_MEMO
    if LAND_MASK_MEMO is None:
        return x, y
    H_, W_ = LAND_MASK_MEMO.shape
    x = max(0, min(W_-1, int(x)))
    y = max(0, min(H_-1, int(y)))
    if LAND_MASK_MEMO[y, x]:
        return x, y
    for r in (6, 10, 16, 24, 36, 52, 72):
        x0, x1 = max(0, x-r), min(W_-1, x+r)
        y0, y1 = max(0, y-r), min(H_-1, y+r)
        sub = LAND_MASK_MEMO[y0:y1+1, x0:x1+1]
        ys, xs = np.where(sub)
        if len(xs):
            xs = xs + x0
            ys = ys + y0
            d = (xs - x)**2 + (ys - y)**2
            idx = int(np.argmin(d))
            return int(xs[idx]), int(ys[idx])
    return x, y

async def get_base_world() -> Image.Image:
    """
    يبني خريطة أساس بألوان طبيعية + يخزّن قناع اليابسة.
    لن يرمي استثناءات؛ دائمًا يعيد صورة صالحة.
    """
    global WORLD_BASE_MEMO, LAND_MASK_MEMO
    async with WORLD_LOCK:
        if WORLD_BASE_MEMO is not None:
            return WORLD_BASE_MEMO.copy()

        # من الكاش
        try:
            if os.path.exists(BASEMAP_CACHE):
                img = Image.open(BASEMAP_CACHE).convert("RGBA")
                WORLD_BASE_MEMO = img
                if os.path.exists(LAND_MASK_CACHE):
                    try:
                        lm = np.load(LAND_MASK_CACHE)
                        LAND_MASK_MEMO = (lm.astype(np.uint8) > 0)
                    except Exception:
                        LAND_MASK_MEMO = None
                return img.copy()
        except Exception:
            pass

        # من ملف محلي جاهز
        try:
            if os.path.exists(WORLD_LOCAL):
                src = Image.open(WORLD_LOCAL).convert("RGBA")
                LAND_MASK_MEMO = _land_mask_from_src(src)
                out = _compose_world_simple_biomes(src)
                os.makedirs(os.path.dirname(BASEMAP_CACHE), exist_ok=True)
                out.save(BASEMAP_CACHE, "PNG")
                if LAND_MASK_MEMO is not None:
                    np.save(LAND_MASK_CACHE, LAND_MASK_MEMO.astype(np.uint8))
                WORLD_BASE_MEMO = out
                return out.copy()
        except Exception:
            pass

        # من الإنترنت
        for url in WORLD_SOURCES:
            try:
                raw = await fetch_bytes(url)
                src = Image.open(io.BytesIO(raw)).convert("RGBA")
                LAND_MASK_MEMO = _land_mask_from_src(src)
                out = _compose_world_simple_biomes(src)
                os.makedirs(os.path.dirname(BASEMAP_CACHE), exist_ok=True)
                out.save(BASEMAP_CACHE, "PNG")
                if LAND_MASK_MEMO is not None:
                    np.save(LAND_MASK_CACHE, LAND_MASK_MEMO.astype(np.uint8))
                WORLD_BASE_MEMO = out
                return out.copy()
            except Exception:
                continue

        # آخر حل مضمون: خريطة تركيبية 100%
        try:
            synthetic = _synthetic_land_base()
            LAND_MASK_MEMO = (np.array(synthetic.getchannel("A")) > 0)
            out = _compose_world_simple_biomes(synthetic)
            os.makedirs(os.path.dirname(BASEMAP_CACHE), exist_ok=True)
            out.save(BASEMAP_CACHE, "PNG")
            if LAND_MASK_MEMO is not None:
                np.save(LAND_MASK_CACHE, LAND_MASK_MEMO.astype(np.uint8))
            WORLD_BASE_MEMO = out
            return out.copy()
        except Exception:
            base = Image.new("RGBA", (W, H), (28, 78, 140, 255))
            WORLD_BASE_MEMO = base
            LAND_MASK_MEMO = None
            return base.copy()

# =====================[ Geo helpers ]=====================
def _lonlat_to_xy(lon: float, lat: float, W_: int, H_: int) -> Tuple[int, int]:
    x = int((lon + 180.0) / 360.0 * W_)
    y = int((90.0 - lat) / 180.0 * H_)
    return max(0, min(W_-1, x)), max(0, min(H_-1, y))

COUNTRY_COORDS = {
    "SA": (23.8859, 45.0792), "AE": (24.4539, 54.3773), "QA": (25.2854, 51.5310),
    "KW": (29.3759, 47.9774), "BH": (26.0667, 50.5577), "OM": (23.6143, 58.5453),
    "EG": (26.8206, 30.8025), "JO": (31.24, 36.51), "LB": (33.8547, 35.8623),
    "MA": (31.7917, -7.0926), "DZ": (28.0339, 1.6596), "TN": (33.8869, 9.5375),
    "LY": (26.3351, 17.2283), "IQ": (33.2232, 43.6793), "SY": (34.8021, 38.9968),
    "TR": (39.9334, 32.8597), "IR": (32.4279, 53.6880), "IN": (20.5937, 78.9629),
    "PK": (30.3753, 69.3451), "JP": (36.2048, 138.2529), "CN": (35.8617, 104.1954),
    "KR": (36.5, 127.9), "US": (39.8283, -98.5795), "CA": (56.1304, -106.3468),
    "MX": (23.6345, -102.5528), "BR": (-14.2350, -51.9253), "AR": (-38.4161, -63.6167),
    "GB": (55.3781, -3.4360), "FR": (46.2276, 2.2137), "DE": (51.1657, 10.4515),
    "IT": (41.8719, 12.5674), "ES": (40.4637, -3.7492), "PT": (39.3999, -8.2245),
    "NL": (52.1326, 5.2913), "BE": (50.5039, 4.4699), "CH": (46.8182, 8.2275),
    "SE": (60.1282, 18.6435), "NO": (60.4720, 8.4689), "DK": (56.2639, 9.5018),
    "GR": (39.0742, 21.8243), "RU": (61.5240, 105.3188), "AU": (-25.2744, 133.7751),
    "NZ": (-40.9006, 174.8860), "ZA": (-30.5595, 22.9375), "ET": (9.145, 40.4897),
    "NG": (9.0820, 8.6753), "ID": (-0.7893, 113.9213), "SG": (1.3521, 103.8198),
    "MY": (4.2105, 101.9758), "PH": (12.8797, 121.7740), "PL": (51.9194, 19.1451),
}

async def get_country_center(country: Country) -> Tuple[float,float]:
    return COUNTRY_COORDS.get(country.iso2, (0.0, 0.0))

def haversine_km(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0
    p1 = math.radians(lat1); p2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dlmb/2)**2
    c = 2*math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c

# =====================[ Avatars & drawing ]=====================
AVATAR_SIZE = 40
AVATAR_OFFSET_Y = 70

async def fetch_avatar_circle_by_id(uid: int, guild: Optional[discord.Guild], size: int = AVATAR_SIZE) -> Optional[Image.Image]:
    member: Optional[discord.Member] = None
    if guild:
        member = guild.get_member(uid)
        if member is None:
            try: member = await guild.fetch_member(uid)
            except Exception: member = None

    user: Optional[discord.User] = None
    if member is None:
        user = bot.get_user(uid)
        if user is None:
            try: user = await bot.fetch_user(uid)
            except Exception: user = None

    avatar_url = None
    if member is not None:
        avatar_url = str(member.display_avatar.with_size(256).url)
    elif user is not None:
        avatar_url = str(user.display_avatar.with_size(256).url)
    else:
        return None

    os.makedirs(AVATAR_CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(AVATAR_CACHE_DIR, f"{uid}_{size}.png")
    if os.path.exists(cache_path):
        try: return Image.open(cache_path).convert("RGBA")
        except Exception: pass

    try:
        import aiohttp, async_timeout
        async with aiohttp.ClientSession(headers=HEADERS) as sess:
            async with async_timeout.timeout(8):
                async with sess.get(avatar_url) as r:
                    if r.status != 200: return None
                    b = await r.read()
    except Exception:
        return None

    try:
        img = Image.open(io.BytesIO(b)).convert("RGBA")
    except Exception:
        return None

    img = img.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask); md.ellipse((0, 0, size, size), fill=255)
    circle = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    circle.paste(img, (0, 0), mask)
    try: circle.save(cache_path, "PNG")
    except Exception: pass
    return circle

def _clamp_box(x: int, y: int, w: int, h: int, W_: int, H_: int) -> Tuple[int,int]:
    x = max(10, min(W_ - w - 10, x))
    y = max(10, min(H_ - h - 10, y))
    return x, y

def _draw_text_shadowed_center(draw, xy, text, font,
                               fg=(255,255,255,245), shadow=(0,0,0,210)):
    x, y = xy
    t = ar_shape(text)
    for dx in (-3,-2,-1,0,1,2,3):
        for dy in (-3,-2,-1,0,1,2,3):
            if dx or dy:
                draw.text((x+dx, y+dy), t, font=font, fill=shadow, anchor="mm")
    draw.text((x, y), t, font=font, fill=fg, anchor="mm")

def _draw_line_with_arrow(draw: ImageDraw.ImageDraw, x1:int, y1:int, x2:int, y2:int, color, width:int=3):
    draw.line((x1, y1, x2, y2), fill=(0, 0, 0, 110), width=width + 2)  # ظل
    draw.line((x1, y1, x2, y2), fill=color, width=width)               # خط
    ang = math.atan2(y2 - y1, x2 - x1)
    L  = max(14, width * 4)
    Wp = max(6,  width * 2)
    tip   = (x2, y2)
    left  = (x2 - int(L*math.cos(ang) - Wp*math.sin(ang)),
             y2 - int(L*math.sin(ang) + Wp*math.cos(ang)))
    right = (x2 - int(L*math.cos(ang) + Wp*math.sin(ang)),
             y2 - int(L*math.sin(ang) - Wp*math.cos(ang)))
    shadow = [(tip[0]+1, tip[1]+1), (left[0]+1, left[1]+1), (right[0]+1, right[1]+1)]
    draw.polygon(shadow, fill=(0, 0, 0, 110))
    draw.polygon([tip, left, right], fill=color)

# =====================[ Final result map ]=====================
async def build_final_result_map(country: Country, guild: discord.Guild,
                                ranked_points: List[Tuple[int, str, float, float]]) -> Optional[Tuple[discord.File,str]]:
    base = await get_base_world()
    base = base.copy()
    W_, H_ = base.size
    draw = ImageDraw.Draw(base)

    # موضع الدولة الصحيحة (مقيد ومثبت على اليابسة)
    lat_c, lon_c = await get_country_center(country)
    lon_c, lat_c = _wrap_and_clamp_lonlat(lon_c, lat_c)
    cx, cy = _lonlat_to_xy(lon_c, lat_c, W_, H_)
    cx, cy = _snap_to_land_xy(cx, cy)

    title_font = load_font(88)
    _draw_text_shadowed_center(draw, (cx, max(70, cy - 50)), get_arabic_name(country), title_font)

    COLORS = [
        (255,255,255,255), (30,144,255,255), (255,215,0,255),
        (144,238,144,255), (255,182,193,255), (173,216,230,255),
        (255,140,0,255), (186,85,211,255)
    ]
    label_font = load_font(48)

    for i, (uid, user_label_raw, lat, lon) in enumerate(ranked_points[:16]):
        lon, lat = _wrap_and_clamp_lonlat(lon, lat)
        px, py = _lonlat_to_xy(lon, lat, W_, H_)
        px, py = _snap_to_land_xy(px, py)

        color = COLORS[i % len(COLORS)]

        px_c = min(max(px, 0), W_-1)
        py_c = min(max(py, 0), H_-1)
        cx_c = min(max(cx, 0), W_-1)
        cy_c = min(max(cy, 0), H_-1)

        _draw_line_with_arrow(draw, px_c, py_c, cx_c, cy_c, color=color, width=3)

        r = 8
        draw.ellipse((px_c - r - 2, py_c - r - 2, px_c + r + 2, py_c + r + 2), outline=(0,0,0,255), width=3)
        draw.ellipse((px_c - r, py_c - r, px_c + r, py_c + r), fill=color)

        avatar = await fetch_avatar_circle_by_id(uid, guild, size=AVATAR_SIZE)
        if avatar:
            ax = int(px_c - AVATAR_SIZE/2)
            ay = int(py_c - AVATAR_OFFSET_Y)
            ax, ay = _clamp_box(ax, ay, AVATAR_SIZE, AVATAR_SIZE, W_, H_)
            base.alpha_composite(avatar, (ax, ay))

        user_label = user_label_raw
        tx = min(max(px_c, 80), W_ - 80)
        ty = min(max(py_c + 34, 60), H_ - 60)
        _draw_text_shadowed_center(draw, (tx, ty), f"{user_label[:34]}", label_font)

    out_name = f"final_result_map_{country.iso2}.png"
    out_path = os.path.join(MAPS_CACHE_DIR, out_name)
    base.save(out_path, "PNG")
    return discord.File(out_path, filename=out_name), out_name

async def safe_build_final_result_map(country: Country, guild: discord.Guild,
                                      ranked_points: List[Tuple[int, str, float, float]]) -> Tuple[discord.File, str]:
    """
    فallback قوي: لو أي شيء فشل، نبني خريطة (حقيقية أو تركيبية) ونكتب عليها اسم الدولة،
    بدل مستطيل أزرق فاضي.
    """
    try:
        res = await build_final_result_map(country, guild, ranked_points)
        if res:
            return res
        raise RuntimeError("build_final_result_map returned None")
    except Exception:
        try:
            base = await get_base_world()
        except Exception:
            synthetic = _synthetic_land_base()
            base = _compose_world_simple_biomes(synthetic)

        draw = ImageDraw.Draw(base)
        title_font = load_font(96)
        name = get_arabic_name(country)
        for dx in (-2,-1,1,2):
            for dy in (-2,-1,1,2):
                draw.text((base.width//2+dx, base.height//2-40+dy),
                          ar_shape(name), font=title_font, fill=(0,0,0,180), anchor="mm")
        draw.text((base.width//2, base.height//2-40),
                  ar_shape(name), font=title_font, fill=(255,255,255,240), anchor="mm")

        out_name = f"final_result_map_fallback2_{country.iso2}.png"
        out_path = os.path.join(MAPS_CACHE_DIR, out_name)
        base.save(out_path, "PNG")
        return discord.File(out_path, filename=out_name), out_name

# =====================[ Geocoding ]=====================
def _is_arabic_text(s: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", s or ""))

async def geocode_city_wikipedia(name: str) -> Optional[Tuple[float,float,str]]:
    q = (name or "").strip()
    if not q:
        return None

    key = normalize(q)
    if key in CITY_CACHE:
        d = CITY_CACHE[key]
        return (d["lat"], d["lon"], q)

    lang = "ar" if _is_arabic_text(q) else "en"
    try:
        url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(q)}"
        data = await fetch_bytes(url, json_mode=True, timeout_s=8)
        coords = (data or {}).get("coordinates")
        if coords and "lat" in coords and "lon" in coords:
            lat = float(coords["lat"]); lon = float(coords["lon"])
            CITY_CACHE[key] = {"lat":lat, "lon":lon}; save_json(CITY_CACHE_FILE, CITY_CACHE)
            return (lat, lon, q)
    except Exception:
        pass

    try:
        url2 = (f"https://{lang}.wikipedia.org/w/api.php"
                f"?action=opensearch&format=json&limit=1&search={quote(q)}")
        arr = await fetch_bytes(url2, json_mode=True, timeout_s=8)
        if isinstance(arr, list) and len(arr) >= 2 and arr[1]:
            cand = arr[1][0]
            url3 = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(cand)}"
            data2 = await fetch_bytes(url3, json_mode=True, timeout_s=8)
            coords2 = (data2 or {}).get("coordinates")
            if coords2 and "lat" in coords2 and "lon" in coords2:
                lat = float(coords2["lat"]); lon = float(coords2["lon"])
                CITY_CACHE[key] = {"lat":lat, "lon":lon}; save_json(CITY_CACHE_FILE, CITY_CACHE)
                return (lat, lon, q)
    except Exception:
        pass

    try:
        qs = quote(q)
        url_osm = f"https://nominatim.openstreetmap.org/search?format=json&limit=1&accept-language=ar,en&q={qs}"
        data_osm = await fetch_bytes(url_osm, json_mode=True, timeout_s=10)
        if isinstance(data_osm, list) and data_osm:
            lat = float(data_osm[0]["lat"]); lon = float(data_osm[0]["lon"])
            CITY_CACHE[key] = {"lat":lat, "lon":lon}; save_json(CITY_CACHE_FILE, CITY_CACHE)
            return (lat, lon, q)
    except Exception:
        pass

    return None

# =====================[ Round state ]=====================
@dataclass
class RoundState:
    country: Country
    started_at: float
    ends_at: float
    guesses: Dict[int, Tuple[str, int]]  # user_id -> (guess_text, best_score)
    controller_id: Optional[int] = None
    image_mode: str = "photo"

CHANNEL_ROUNDS: Dict[int, RoundState] = {}

def choose_country(difficulty:str)->Country:
    pool = COUNTRIES if difficulty=="mixed" else [c for c in COUNTRIES if c.difficulty==difficulty]
    return random.choice(pool)

# =====================[ Start/Conclude round ]=====================
CACHE_DIR = "cache"; os.makedirs(CACHE_DIR, exist_ok=True)

async def build_full_photo_image(country: Country) -> Tuple[discord.File, str]:
    raw = await fetch_photo_bytes_strict(country)
    if raw is None:
        raise RuntimeError("no_real_photo")
    img = Image.open(io.BytesIO(raw)).convert("RGBA")
    if img.width > 1920:
        new_h = int(img.height * (1920 / img.width))
        img = img.resize((1920, new_h), Image.LANCZOS)
    out_name = f"{country.iso2}_photo_full.png"
    out_path = os.path.join(CACHE_DIR, out_name)
    img.save(out_path, format="PNG")
    return discord.File(out_path, filename=out_name), out_name

async def start_picture_round(channel:discord.TextChannel, image_mode:str):
    g = get_gset(channel.guild.id)
    country_try = choose_country(g.get("difficulty","mixed"))
    picked_mode = image_mode
    file = None

    if picked_mode == "photo":
        try:
            file, _ = await build_full_photo_image(country_try)
        except Exception:
            file = None

    if file is None:
        try:
            tmp = await build_final_result_map(country_try, channel.guild, [])
            file = tmp[0] if tmp else None
            picked_mode = "map"
        except Exception:
            file = None

    if not file:
        # فfallback مضمون: خريطة تركيبية باسم الدولة
        file, _ = await safe_build_final_result_map(country_try, channel.guild, [])
        picked_mode = "map"

    now = time.time()
    st = RoundState(country=country_try, started_at=now, ends_at=now + int(g["round_time"]), guesses={}, image_mode=picked_mode)
    CHANNEL_ROUNDS[channel.id] = st

    await channel.send(file=file)
    human_mode = "صورة واقعية" if picked_mode=="photo" else "خريطة"
    await channel.send(
        f"🎯 **خمن الدولة من {human_mode}!**\n"
        f"✍️ اكتب اسم الدولة أو مدينة تراها بالصورة كرسالة عادية (أو استخدم /guess).\n"
        f"⏰ المتبقي: **{int(g['round_time'])} ثانية**"
    )

async def conclude_round(channel: discord.TextChannel, st: RoundState):
    ranked_points: List[Tuple[int, str, float, float]] = []

    for uid, (guess_text, _score) in sorted(st.guesses.items(), key=lambda kv: kv[1][1], reverse=True):
        found = None
        try:
            found = await geocode_city_wikipedia(guess_text)
        except Exception:
            found = None

        if found:
            lat, lon, _fixed = found
            ranked_points.append((uid, guess_text, lat, lon))
            continue

        c_try = match_country_by_text(guess_text)
        if c_try:
            lat, lon = await get_country_center(c_try)
            ranked_points.append((uid, guess_text, lat, lon))
            continue

    name_ar = ar_msg(get_arabic_name(st.country))
    lines = []
    has_geo = False
    geo_items = []  # (dist_km, uid, text, score)

    if ranked_points:
        has_geo = True
        lat_c, lon_c = await get_country_center(st.country)
        pos = {uid: (lat, lon, label) for uid, label, lat, lon in ranked_points}
        for uid, (text, score) in sorted(st.guesses.items(), key=lambda kv: kv[1][1], reverse=True):
            if uid in pos:
                lat, lon, _lbl = pos[uid]
                dist = haversine_km(lat, lon, lat_c, lon_c)
                geo_items.append((dist, uid, text, score))
        geo_items.sort(key=lambda x: x[0])

    if has_geo and geo_items:
        for i, (dist, uid, text, score) in enumerate(geo_items[:5], start=1):
            member = channel.guild.get_member(uid)
            if member is None:
                try: member = await channel.guild.fetch_member(uid)
                except Exception: member = None
            disp = member.display_name if member else f"User({uid})"
            pretty = text
            lines.append(f"**#{i}** {disp}: “{ar_msg(pretty)}” — {int(dist)} كم")
        await channel.send(f"⏱️ انتهى الوقت!\n✅ الدولة الصحيحة: **{name_ar}**\n\n**أقرب التخمينات (المسافة):**\n" + "\n".join(lines))
    else:
        if st.guesses:
            for i,(uid,(text,score)) in enumerate(sorted(st.guesses.items(), key=lambda kv: kv[1][1], reverse=True)[:5], start=1):
                member = channel.guild.get_member(uid)
                if member is None:
                    try: member = await channel.guild.fetch_member(uid)
                    except Exception: member = None
                disp = member.display_name if member else f"User({uid})"
                lines.append(f"**#{i}** {disp}: “{ar_msg(text)}” — {score}%")
            await channel.send(f"⏱️ انتهى الوقت!\n✅ الدولة الصحيحة: **{name_ar}**\n\n**أقرب التخمينات (تشابه الاسم):**\n"+"\n".join(lines))
        else:
            await channel.send(f"⏱️ انتهى الوقت!\n✅ الدولة الصحيحة: **{name_ar}**\n(لا يوجد تخمينات)")

    # خريطة نهائية واحدة دائمًا
    try:
        status_msg = await channel.send("🗺️ جاري تجهيز الخريطة النهائية …")
    except Exception:
        status_msg = None

    try:
        file_map, _ = await safe_build_final_result_map(st.country, channel.guild, ranked_points)
        await channel.send(file=file_map)
    except Exception as e:
        await channel.send(f"تعذّر إرسال الخريطة هذه الجولة: {e}")

    if status_msg:
        try: await status_msg.delete()
        except Exception: pass

# =====================[ Commands ]=====================
@bot.tree.command(name="startpic", description="ابدأ جولة بصورة واقعية/خريطة. النتيجة: خريطة واحدة بخط/سهم + أفاتارات + نص التخمين")
@app_commands.describe(image_mode="photo | map")
@app_commands.choices(image_mode=[
    app_commands.Choice(name="photo (صورة واقعية)", value="photo"),
    app_commands.Choice(name="map (خريطة)", value="map"),
])
async def startpic(interaction: discord.Interaction, image_mode: str = "photo"):
    if interaction.channel_id in CHANNEL_ROUNDS:
        try: await interaction.response.send_message("⚠️ فيه جولة شغّالة بالفعل في هذه القناة.", ephemeral=True)
        except Exception: pass
        return
    acked=False
    try:
        await interaction.response.defer(ephemeral=True, thinking=True); acked=True
    except NotFound: acked=False
    except Exception: acked=False

    g = get_gset(interaction.guild_id)
    g.update({"mode_image":image_mode, "reveal_mode":"full", "max_hints":0, "round_time":30})
    GSET[str(interaction.guild_id)] = g; save_json(SETTINGS_FILE, GSET)

    await start_picture_round(interaction.channel, image_mode)

    try:
        if acked: await interaction.followup.send("تم بدء الجولة!", ephemeral=True)
        else: await interaction.channel.send(f"{interaction.user.mention} تم بدء الجولة!")
    except NotFound:
        try: await interaction.channel.send(f"{interaction.user.mention} تم بدء الجولة!")
        except Exception: pass

@bot.tree.command(name="guess", description="سجّل تخمينك لو الرسائل العادية ما تنقرأ")
@app_commands.describe(text="اكتب اسم الدولة أو مدينة")
async def guess_cmd(interaction: discord.Interaction, text: str):
    st = CHANNEL_ROUNDS.get(interaction.channel_id)
    if not st:
        await interaction.response.send_message("مافي جولة حالياً.", ephemeral=True)
        return
    score = guess_similarity(text, st.country)
    prev = st.guesses.get(interaction.user.id)
    if (not prev) or (score > prev[1]):
        st.guesses[interaction.user.id] = (text, score)
    await interaction.response.send_message(f"تم تسجيل تخمينك: **{ar_msg(text)}** — {score}%", ephemeral=True)

@bot.tree.command(name="leaderboard", description="لوحة الصدارة")
async def leaderboard_cmd(interaction:discord.Interaction):
    if not SCORES:
        await interaction.response.send_message("مافي نقاط بعد."); return
    top = sorted(SCORES.items(), key=lambda kv: kv[1], reverse=True)[:10]
    lines=[]
    for r,(uid,pts) in enumerate(top, start=1):
        m = interaction.guild.get_member(int(uid))
        name = m.display_name if m else f"User({uid})"
        lines.append(f"**#{r}** — {name}: **{pts}**")
    emb = discord.Embed(title="🏆 لوحة الصدارة", description="\n".join(lines), color=0x7C3AED)
    await interaction.response.send_message(embed=emb)

@bot.tree.command(name="rebuildmap", description="يبني خريطة الأساس ويرسل معاينة للتأكد")
async def rebuildmap(interaction: discord.Interaction):
    try:
        img = await get_base_world()
        buf = io.BytesIO()
        img.save(buf, "PNG"); buf.seek(0)
        await interaction.response.send_message(file=discord.File(buf, "basemap_preview.png"))
    except Exception as e:
        await interaction.response.send_message(f"تعذّر بناء الخريطة: {e}", ephemeral=True)

@bot.tree.command(name="flushmapcache", description="حذف كاش الخريطة وإعادة بنائها (يشمل قناع اليابسة)")
async def flushmapcache(interaction: discord.Interaction):
    global WORLD_BASE_MEMO, LAND_MASK_MEMO
    try:
        WORLD_BASE_MEMO = None
        LAND_MASK_MEMO = None
        try:
            if os.path.exists(BASEMAP_CACHE): os.remove(BASEMAP_CACHE)
            if os.path.exists(LAND_MASK_CACHE): os.remove(LAND_MASK_CACHE)
        except Exception:
            pass
        img = await get_base_world()
        buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
        await interaction.response.send_message("تم تحديث كاش الخريطة ✅", ephemeral=True)
        await interaction.followup.send(file=discord.File(buf, "basemap_rebuilt.png"))
    except Exception as e:
        await interaction.response.send_message(f"تعذّر التحديث: {e}", ephemeral=True)

# =====================[ Message guesses ]=====================
@bot.event
async def on_message(message:discord.Message):
    if message.author.bot or not message.guild: return
    await bot.process_commands(message)
    st = CHANNEL_ROUNDS.get(message.channel.id)
    if not st: return

    if time.time() > st.ends_at:
        CHANNEL_ROUNDS.pop(message.channel.id, None)
        await conclude_round(message.channel, st); return

    guess_text = message.content.strip()
    if not guess_text: return
    score = guess_similarity(guess_text, st.country)
    prev = st.guesses.get(message.author.id)
    if (not prev) or (score > prev[1]):
        st.guesses[message.author.id] = (guess_text, score)

# =====================[ Background tasks ]=====================
@tasks.loop(count=1)
async def warm_basemap():
    try:
        _ = await get_base_world()   # يبني WORLD_BASE_MEMO + LAND_MASK_MEMO
    except Exception:
        pass

@tasks.loop(seconds=2.0)
async def tick_timer():
    for ch_id, st in list(CHANNEL_ROUNDS.items()):
        try:
            channel = await bot.fetch_channel(ch_id)
            if time.time() > st.ends_at:
                CHANNEL_ROUNDS.pop(ch_id, None)
                await conclude_round(channel, st)
        except Exception:
            pass

# =====================[ Ready ]=====================
@bot.event
async def on_ready():
    try: await bot.tree.sync()
    except Exception as e: print("Slash sync error:", e)
    await bot.change_presence(status=discord.Status.online, activity=discord.Game("خمن الدولة بالصورة | 30s"))
    if not warm_basemap.is_running(): warm_basemap.start()
    if not tick_timer.is_running(): tick_timer.start()
    print(f"✅ Logged in as {bot.user} (id: {bot.user.id})")

# =====================[ Run ]=====================
if __name__ == "__main__":
    bot.run(TOKEN)
