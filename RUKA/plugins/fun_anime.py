import os
import re
import time
import html
import random
import urllib.parse
from collections import OrderedDict

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InputMediaPhoto,
)

from RUKA.utils.db import set_bot_config, get_bot_config

router = Router()

FALLBACK_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
ANILIST_URL = "https://graphql.anilist.co"
ANILIST_CLIENT_ID = os.getenv("ANILIST_CLIENT_ID", "").strip()
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "https://ruka-bot-sy8s.onrender.com").rstrip("/")


class _BoundedCache(OrderedDict):
    def __init__(self, maxsize: int = 200):
        super().__init__()
        self.maxsize = maxsize

    def __setitem__(self, key, value):
        if key in self:
            self.move_to_end(key)
        super().__setitem__(key, value)
        if len(self) > self.maxsize:
            self.popitem(last=False)


MEDIA_CACHE = _BoundedCache(200)
SEARCH_CACHE = _BoundedCache(120)
CHAR_CACHE = _BoundedCache(120)
AL_USER_CACHE = _BoundedCache(100)

_HTTP_SESSION: aiohttp.ClientSession | None = None

ALIASES = {
    "jjk": "Jujutsu Kaisen", "aot": "Attack on Titan", "snk": "Attack on Titan",
    "csm": "Chainsaw Man", "mha": "My Hero Academia", "bnha": "My Hero Academia",
    "ds": "Demon Slayer", "kny": "Demon Slayer", "dxd": "High School DxD",
    "op": "One Piece", "hxh": "Hunter x Hunter", "sao": "Sword Art Online",
    "fma": "Fullmetal Alchemist Brotherhood", "fmab": "Fullmetal Alchemist Brotherhood",
    "tg": "Tokyo Ghoul", "rezero": "Re:Zero", "opm": "One Punch Man",
    "bc": "Black Clover", "dbz": "Dragon Ball Z", "dbs": "Dragon Ball Super",
    "cote": "Classroom of the Elite", "sl": "Solo Leveling", "bleach": "Bleach",
    "rag": "Rent a Girlfriend", "kanokari": "Rent a Girlfriend",
}

STATUS_MAP = {
    "FINISHED": "Finished",
    "RELEASING": "Airing",
    "NOT_YET_RELEASED": "Not Yet Released",
    "CANCELLED": "Cancelled",
    "HIATUS": "Hiatus",
}

FORMAT_MAP = {
    "TV": "TV", "TV_SHORT": "TV Short", "MOVIE": "Movie", "SPECIAL": "Special",
    "OVA": "OVA", "ONA": "ONA", "MUSIC": "Music", "MANGA": "Manga",
    "NOVEL": "Light Novel", "ONE_SHOT": "One Shot",
}

QUOTES = [
    ("A real girlfriend would never let you down!", "Ruka Sarashina", "Rent-a-Girlfriend"),
    ("Throughout Heaven and Earth, I alone am the honored one.", "Satoru Gojo", "Jujutsu Kaisen"),
    ("Whatever you lose, you will find it again.", "Himura Kenshin", "Rurouni Kenshin"),
    ("Hard work is worthless for those that do not believe in themselves.", "Naruto Uzumaki", "Naruto"),
    ("If you don't take risks, you can't create a future.", "Monkey D. Luffy", "One Piece"),
    ("The world isn't perfect. But it's there for us, doing the best it can.", "Roy Mustang", "Fullmetal Alchemist"),
    ("Power comes in response to a need, not a desire.", "Son Goku", "Dragon Ball Z"),
    ("Stand up and walk. Keep moving forward. You've got two good legs.", "Edward Elric", "Fullmetal Alchemist: Brotherhood"),
    ("Fear is not evil. It tells you what your weakness is.", "Gildarts Clive", "Fairy Tail"),
    ("The only ones who should kill are those who are prepared to be killed.", "Lelouch Lamperouge", "Code Geass"),
    ("People's lives don't end when they die. It ends when they lose faith.", "Itachi Uchiha", "Naruto Shippuden"),
    ("If you win, you live. If you lose, you die. If you don't fight, you can't win!", "Eren Yeager", "Attack on Titan"),
    ("Knowing what it feels to be in pain is exactly why we try to be kind to others.", "Jiraiya", "Naruto"),
    ("A lesson without pain is meaningless.", "Edward Elric", "Fullmetal Alchemist: Brotherhood"),
    ("No matter how deep the night, it always turns to day eventually.", "Brook", "One Piece"),
    ("Arise.", "Sung Jin-Woo", "Solo Leveling"),
    ("Set your heart ablaze!", "Kyojuro Rengoku", "Demon Slayer"),
    ("Those who break the rules are scum, but those who abandon their friends are worse than scum.", "Kakashi Hatake", "Naruto"),
    ("Push past your limits! Right here, right now!", "Yami Sukehiro", "Black Clover"),
]


async def _session() -> aiohttp.ClientSession:
    global _HTTP_SESSION
    if _HTTP_SESSION is None or _HTTP_SESSION.closed:
        _HTTP_SESSION = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
    return _HTTP_SESSION


async def _anilist(gql: str, variables: dict | None = None) -> dict:
    try:
        s = await _session()
        async with s.post(ANILIST_URL, json={"query": gql, "variables": variables or {}}) as r:
            if r.status == 200:
                return await r.json()
    except Exception:
        pass
    return {}


def _cmd_name(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _clean_plain(raw: str | None, limit: int = 800) -> str:
    if not raw:
        return "No description available."
    txt = re.sub(r"~!.*?!~", "[Spoiler]", raw, flags=re.S)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
    txt = re.sub(r"__(.+?)__|\*\*(.+?)\*\*", lambda m: m.group(1) or m.group(2), txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    if len(txt) > limit:
        txt = txt[:limit].rstrip() + "..."
    return html.escape(txt)


def _extract_char_traits(raw: str | None) -> tuple[str | None, str | None, str]:
    if not raw:
        return None, None, "No description available."
    height, bust = None, None
    kept = []

    for line in raw.splitlines():
        no_sp = re.sub(r"~!.*?!~", "", line)
        plain = re.sub(r"[*_`]|<[^>]+>", "", no_sp)
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain).strip()
        low = plain.lower()

        if not height and re.match(r"^(height|stature)\s*[:\-]\s*(.+)", low):
            val = re.split(r"[:\-]", plain, 1)[1].strip()
            if val and len(val) <= 42:
                height = val
                continue
        if not bust and re.match(r"^(bust|chest|cup\s*size|three\s*sizes?|b/?w/?h|measurements?|vital\s*statistics)\s*[:\-]\s*(.+)", low):
            val = re.split(r"[:\-]", plain, 1)[1].strip()
            if val and len(val) <= 48:
                bust = val
                continue
        if not bust and (m_bwh := re.search(r"\b(B\d{2,3}\s*[-/]\s*W\d{2,3}\s*[-/]\s*H\d{2,3}(?:\s*\([^)]+\))?)", plain, re.I)):
            bust = m_bwh.group(1)
        kept.append(line)

    return height, bust, _clean_plain("\n".join(kept), limit=260)


def _media_pic(m: dict) -> str:
    cov = m.get("coverImage") or {}
    return cov.get("extraLarge") or cov.get("large") or m.get("bannerImage") or FALLBACK_PIC


def _countdown(seconds: int) -> str:
    d, rem = divmod(max(0, int(seconds)), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d > 0:
        return f"{d}d {h}h"
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m"


async def _edit_photo_card(query: CallbackQuery, pic: str, cap: str, btns: InlineKeyboardMarkup):
    try:
        await query.message.edit_media(
            InputMediaPhoto(media=pic, caption=cap[:1024], parse_mode="HTML"),
            reply_markup=btns,
        )
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            return
        try:
            await query.message.edit_media(
                InputMediaPhoto(media=FALLBACK_PIC, caption=cap[:1024], parse_mode="HTML"),
                reply_markup=btns,
            )
        except Exception:
            pass


async def _edit_caption_card(query: CallbackQuery, cap: str, btns: InlineKeyboardMarkup):
    try:
        await query.message.edit_caption(caption=cap[:1024], reply_markup=btns, parse_mode="HTML")
    except TelegramBadRequest:
        pass


# ==============================================================================
# GRAPHQL QUERIES
# ==============================================================================
MEDIA_FIELDS = """
  id idMal type format seasonYear source status episodes chapters duration
  averageScore popularity siteUrl isAdult
  title { romaji english native }
  startDate { year }
  genres
  tags { name isMediaSpoiler }
  studios(isMain: true) { nodes { name } }
  trailer { id site }
  coverImage { extraLarge large }
  bannerImage
  description(asHtml: false)
  nextAiringEpisode { episode timeUntilAiring }
  characters(perPage: 6, sort: [ROLE, FAVOURITES_DESC]) {
    edges { role node { name { full } } }
  }
  recommendations(perPage: 5, sort: RATING_DESC) {
    nodes { mediaRecommendation { id title { english romaji } averageScore format } }
  }
  relations {
    edges { relationType node { id type title { english romaji } } }
  }
"""

MEDIA_SEARCH_GQL = f"""
query ($search: String, $type: MediaType) {{
  Page(page: 1, perPage: 6) {{
    media(search: $search, type: $type, sort: [SEARCH_MATCH, POPULARITY_DESC]) {{
      {MEDIA_FIELDS}
    }}
  }}
}}"""

MEDIA_BY_ID_GQL = f"""
query ($id: Int) {{
  Media(id: $id) {{
    {MEDIA_FIELDS}
  }}
}}"""

USER_PROFILE_GQL = """
query ($n: String) {
  User(name: $n) {
    name siteUrl
    avatar { large }
    statistics {
      anime { count episodesWatched minutesWatched meanScore }
      manga { count chaptersRead meanScore }
    }
    favourites {
      anime(perPage: 6) { nodes { title { english romaji } averageScore } }
      characters(perPage: 6) { nodes { name { full } } }
    }
  }
}"""


async def _get_media(mid: int) -> dict | None:
    if mid in MEDIA_CACHE:
        return MEDIA_CACHE[mid]
    m = ((await _anilist(MEDIA_BY_ID_GQL, {"id": mid})).get("data") or {}).get("Media")
    if m:
        MEDIA_CACHE[mid] = m
    return m


# ==============================================================================
# CARD BUILDERS
# ==============================================================================
def _media_card(m: dict, skey: str = "-", idx: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    mid = m["id"]
    MEDIA_CACHE[mid] = m

    t_obj = m.get("title") or {}
    main_title = (t_obj.get("english") or t_obj.get("romaji") or "Unknown").strip()
    native = (t_obj.get("native") or "").strip()
    native_line = f"<i>{html.escape(native)}</i>\n" if native and native.lower() != main_title.lower() else ""

    yr = m.get("seasonYear") or (m.get("startDate") or {}).get("year")
    fmt_raw = m.get("format") or "?"
    fmt_label = FORMAT_MAP.get(fmt_raw, fmt_raw)
    fmt = f"{fmt_label} ({yr})" if yr else fmt_label

    src = (m.get("source") or "Unknown").replace("_", " ").title()
    avg = m.get("averageScore")
    score = f"{avg}%" if avg is not None else "N/A"
    pop = m.get("popularity") or 0

    status_raw = m.get("status") or "Unknown"
    status = STATUS_MAP.get(status_raw, status_raw.replace("_", " ").title())
    eps = m.get("episodes") or m.get("chapters")
    unit = "eps" if m.get("type") == "ANIME" else "chs"
    dur = m.get("duration")

    meta_parts = []
    if eps:
        meta_parts.append(f"{eps} {unit}")
    if dur and m.get("type") == "ANIME":
        meta_parts.append(f"{dur} min")
    status_line = f"{status} ({' • '.join(meta_parts)})" if meta_parts else status

    nxt = m.get("nextAiringEpisode")
    nxt_line = f"⏳ <b>Next Ep:</b> <code>Ep {nxt['episode']} in {_countdown(nxt['timeUntilAiring'])}</code>\n" if nxt else ""

    studios = [s["name"] for s in ((m.get("studios") or {}).get("nodes") or [])[:2] if s and s.get("name")]
    studio_line = f"🏢 <b>Studio:</b> <code>{html.escape(', '.join(studios) if studios else 'TBA')}</code>\n" if m.get("type") == "ANIME" else ""

    genres = (m.get("genres") or [])[:4]
    genre_str = ", ".join(genres) if genres else "TBA"
    tags = [t["name"] for t in (m.get("tags") or [])[:4] if t and t.get("name") and not t.get("isMediaSpoiler")]
    tag_line = f"\n🏷️ <b>Tags:</b> <i>{html.escape(', '.join(tags))}</i>" if tags else ""

    cap = (
        f"🌸 <b>{html.escape(main_title)}</b>\n"
        f"{native_line}\n"
        f"🆔 <b>ID / MAL:</b> <code>{mid} | {m.get('idMal') or '—'}</code>\n"
        f"📌 <b>Format:</b> <code>{html.escape(fmt)}</code> • <b>Source:</b> <code>{html.escape(src)}</code>\n"
        f"{studio_line}"
        f"⭐ <b>Score:</b> <code>{score}</code> • 🔥 <b>Users:</b> <code>{pop:,}</code>\n"
        f"📺 <b>Status:</b> <code>{html.escape(status_line)}</code>\n"
        f"{nxt_line}"
        f"🎭 <b>Genres:</b> <i>{html.escape(genre_str)}</i>"
        f"{tag_line}"
    )

    rows = []
    r1 = [InlineKeyboardButton(text="🔗 AniList", url=m["siteUrl"], style="primary")]
    tr = m.get("trailer") or {}
    if tr.get("site") == "youtube" and tr.get("id"):
        r1.insert(0, InlineKeyboardButton(text="🎬 Watch Trailer", url=f"https://youtu.be/{tr['id']}", style="danger"))
    rows.append(r1)

    rows.append([
        InlineKeyboardButton(text="📖 Synopsis", callback_data=f"al_syn_{mid}_{skey}_{idx}", style="success"),
        InlineKeyboardButton(text="👥 Cast", callback_data=f"al_cast_{mid}_{skey}_{idx}", style="primary"),
        InlineKeyboardButton(text="🔁 Similar", callback_data=f"al_rec_{mid}_{skey}_{idx}", style="danger"),
    ])

    edges = (m.get("relations") or {}).get("edges") or []
    prequel = next((e["node"] for e in edges if e and e.get("relationType") == "PREQUEL" and e.get("node")), None)
    sequel = next((e["node"] for e in edges if e and e.get("relationType") == "SEQUEL" and e.get("node")), None)
    nav = []
    if prequel:
        nav.append(InlineKeyboardButton(text="⏮️ Prequel", callback_data=f"al_load_{prequel['id']}_{skey}_{idx}", style="primary"))
    if sequel:
        nav.append(InlineKeyboardButton(text="⏭️ Sequel", callback_data=f"al_load_{sequel['id']}_{skey}_{idx}", style="success"))
    if nav:
        rows.append(nav)

    if skey != "-" and len(SEARCH_CACHE.get(skey, [])) > 1:
        tot = len(SEARCH_CACHE[skey])
        prv, nxt_i = (idx - 1) % tot, (idx + 1) % tot
        rows.append([
            InlineKeyboardButton(text="⬅️ Prev", callback_data=f"al_next_{skey}_{prv}", style="primary"),
            InlineKeyboardButton(text=f"➡️ Next ({idx + 1}/{tot})", callback_data=f"al_next_{skey}_{nxt_i}", style="primary"),
        ])

    return cap, InlineKeyboardMarkup(inline_keyboard=rows)


def _char_card(c: dict, ckey: str, idx: int) -> tuple[str, InlineKeyboardMarkup]:
    name_obj = c.get("name") or {}
    full = (name_obj.get("full") or "Unknown").strip()
    native = (name_obj.get("native") or "").strip()
    nat_str = f" (<i>{html.escape(native)}</i>)" if native else ""

    media_obj = c.get("media") or {}
    nodes = media_obj.get("nodes") or []
    edges = media_obj.get("edges") or []

    seen_shows = []
    for n in nodes:
        if n:
            t = (n.get("title") or {}).get("english") or (n.get("title") or {}).get("romaji") or ""
            if t and t not in seen_shows:
                seen_shows.append(t)
    shows = ", ".join(seen_shows[:3]) or "Unknown"

    va_list = [
        va["name"]["full"]
        for e in edges
        for va in (e.get("voiceActors") or [])
        if va and (va.get("name") or {}).get("full")
    ]
    vas = ", ".join(dict.fromkeys(va_list[:2])) or "Unknown"

    dob = c.get("dateOfBirth") or {}
    bday = f"{dob['month']}/{dob['day']}" if dob.get("month") and dob.get("day") else "?"
    height, bust, intro = _extract_char_traits(c.get("description"))

    body_lines = []
    if height:
        body_lines.append(f"📏 <b>Height:</b> <code>{html.escape(height)}</code>")
    if bust:
        body_lines.append(f"🎀 <b>Bust / Sizes:</b> <code>{html.escape(bust)}</code>")
    traits_block = ("\n" + " • ".join(body_lines)) if body_lines else ""

    cap = (
        f"🌸 <b>{html.escape(full)}</b>{nat_str}\n\n"
        f"👤 <b>Gender:</b> <code>{html.escape(str(c.get('gender') or '?'))}</code> • "
        f"🎂 <b>Age:</b> <code>{html.escape(str(c.get('age') or '?'))}</code>\n"
        f"🩸 <b>Blood:</b> <code>{html.escape(str(c.get('bloodType') or '?'))}</code> • "
        f"🎉 <b>B-Day:</b> <code>{bday}</code>"
        f"{traits_block}\n"
        f"💖 <b>Favorites:</b> <code>{c.get('favourites') or 0:,}</code>\n"
        f"🎙️ <b>Seiyuu (JP):</b> <code>{html.escape(vas)}</code>\n"
        f"📺 <b>Series:</b> <i>{html.escape(shows)}</i>\n\n"
        f"<blockquote>{intro}</blockquote>"
    )

    rows = [[InlineKeyboardButton(text="🔗 AniList Profile", url=c["siteUrl"], style="primary")]]
    tot = len(CHAR_CACHE.get(ckey, []))
    if tot > 1:
        prv, nxt_i = (idx - 1) % tot, (idx + 1) % tot
        rows.append([
            InlineKeyboardButton(text="⬅️ Prev", callback_data=f"ch_next_{ckey}_{prv}", style="primary"),
            InlineKeyboardButton(text=f"➡️ Next ({idx + 1}/{tot})", callback_data=f"ch_next_{ckey}_{nxt_i}", style="success"),
        ])
    return cap[:1024], InlineKeyboardMarkup(inline_keyboard=rows)


# ==============================================================================
# 1. /anime & /manga
# ==============================================================================
@router.message(Command("anime", "manga", prefix="/!"))
async def media_search(message: Message):
    cmd = _cmd_name(message)
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply(
            f"🌸 Tell me what to look up!\nExample: <code>/{cmd} jjk</code> or <code>/{cmd} Rent a Girlfriend</code>",
            parse_mode="HTML",
        )
    q = ALIASES.get(p[1].strip().lower(), p[1].strip())
    mtype = "ANIME" if cmd == "anime" else "MANGA"
    items = ((await _anilist(MEDIA_SEARCH_GQL, {"search": q, "type": mtype})).get("data") or {}).get("Page", {}).get("media") or []
    if not items:
        return await message.reply(f"💢 I couldn't find any {cmd} matching <code>{html.escape(p[1])}</code>!", parse_mode="HTML")

    skey = str(message.message_id)
    SEARCH_CACHE[skey] = items
    cap, btns = _media_card(items[0], skey, 0)
    await message.reply_photo(_media_pic(items[0]), caption=cap, reply_markup=btns, parse_mode="HTML")


# ==============================================================================
# 2. /character & /staff
# ==============================================================================
@router.message(Command("character", "char", "animechar", prefix="/!"))
async def char_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("🌸 Example: <code>/character Ruka Sarashina</code>", parse_mode="HTML")
    gql = """
    query ($s: String) {
      Page(page: 1, perPage: 6) {
        characters(search: $s, sort: [SEARCH_MATCH, FAVOURITES_DESC]) {
          name { full native } gender age bloodType dateOfBirth { month day }
          favourites description(asHtml: false) image { large } siteUrl
          media(perPage: 5, sort: POPULARITY_DESC) {
            nodes { title { english romaji } }
            edges { voiceActors(language: JAPANESE, sort: FAVOURITES_DESC) { name { full } } }
          }
        }
      }
    }"""
    chars = ((await _anilist(gql, {"s": p[1].strip()})).get("data") or {}).get("Page", {}).get("characters") or []
    if not chars:
        return await message.reply("💢 No character found with that name!", parse_mode="HTML")

    ckey = str(message.message_id)
    CHAR_CACHE[ckey] = chars
    cap, btns = _char_card(chars[0], ckey, 0)
    pic = (chars[0].get("image") or {}).get("large") or FALLBACK_PIC
    await message.reply_photo(pic, caption=cap, reply_markup=btns, parse_mode="HTML")


@router.message(Command("staff", "seiyuu", prefix="/!"))
async def staff_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("🎙️ Example: <code>/staff Nao Touyama</code>", parse_mode="HTML")
    gql = """
    query ($s: String) {
      Staff(search: $s) {
        name { full native } languageV2 favourites image { large } siteUrl
        staffMedia(perPage: 5, sort: POPULARITY_DESC) { nodes { title { english romaji } } }
      }
    }"""
    st = ((await _anilist(gql, {"s": p[1].strip()})).get("data") or {}).get("Staff")
    if not st:
        return await message.reply("💢 Staff / Voice Actor not found!", parse_mode="HTML")

    nodes = (st.get("staffMedia") or {}).get("nodes") or []
    works = ", ".join(
        (n.get("title") or {}).get("english") or (n.get("title") or {}).get("romaji") or ""
        for n in nodes if n
    ) or "Unknown"
    name = st.get("name") or {}
    native = f" (<i>{html.escape(name['native'])}</i>)" if name.get("native") else ""

    cap = (
        f"🎙️ <b>{html.escape(name.get('full') or 'Unknown')}</b>{native}\n\n"
        f"🌐 <b>Language:</b> <code>{html.escape(st.get('languageV2') or 'Japanese')}</code> • "
        f"💖 <b>Favs:</b> <code>{st.get('favourites') or 0:,}</code>\n"
        f"🎬 <b>Known For:</b> <i>{html.escape(works)}</i>"
    )
    pic = (st.get("image") or {}).get("large") or FALLBACK_PIC
    btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 AniList Profile", url=st["siteUrl"], style="primary")]])
    await message.reply_photo(pic, caption=cap, reply_markup=btn, parse_mode="HTML")


# ==============================================================================
# 3. ANILIST SYNC (RENDER OAUTH, PROFILE, COMPARE, WATCHING/NEXTEP)
# ==============================================================================
@router.message(Command("setanilist", prefix="/!"))
async def set_anilist_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        if ANILIST_CLIENT_ID:
            redir = urllib.parse.quote(f"{RENDER_EXTERNAL_URL}/anilist/callback", safe="")
            auth_url = f"https://anilist.co/api/v2/oauth/authorize?client_id={ANILIST_CLIENT_ID}&redirect_uri={redir}&response_type=token"
            txt = (
                "🔗 <b>Link Your AniList Account</b>\n\n"
                "Tap below to authorize on AniList—you'll be redirected straight back to me! 💓\n\n"
                "<i>Or link manually anytime with:</i>\n<code>/setanilist &lt;username&gt;</code>"
            )
            btn_txt = "⚡ Connect AniList Automatically"
        else:
            auth_url = "https://anilist.co/login"
            txt = "🔗 <b>Link Your AniList Account</b>\n\nCheck your AniList username, then run:\n<code>/setanilist &lt;your_username&gt;</code>"
            btn_txt = "🔗 Open AniList"
        btns = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=btn_txt, url=auth_url, style="primary")]])
        return await message.reply(txt, reply_markup=btns, parse_mode="HTML")

    uname_in = p[1].strip()
    u = ((await _anilist("query ($n: String) { User(name: $n) { name } }", {"n": uname_in})).get("data") or {}).get("User")
    if not u:
        return await message.reply(f"💢 AniList user <code>{html.escape(uname_in)}</code> wasn't found!", parse_mode="HTML")

    await set_bot_config(f"anilist_{message.from_user.id}", u["name"])
    await message.reply(
        f"💓 Linked to AniList <b><code>{html.escape(u['name'])}</code></b>!\n"
        f"Try <code>/myanilist</code>, <code>/watching</code>, <code>/nextep</code>, or <code>/compare</code>~ 🌸",
        parse_mode="HTML",
    )


def _al_profile_card(u: dict) -> tuple[str, InlineKeyboardMarkup]:
    an = (u.get("statistics") or {}).get("anime") or {}
    mg = (u.get("statistics") or {}).get("manga") or {}
    days = round((an.get("minutesWatched") or 0) / 1440, 1)
    cap = (
        f"📊 <b>AniList Profile: {html.escape(u['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{an.get('count', 0)}</code> • <b>Episodes:</b> <code>{an.get('episodesWatched', 0):,}</code>\n"
        f"⏱️ <b>Time Watched:</b> <code>{days} days</code> • ⭐ <b>Mean Score:</b> <code>{an.get('meanScore', 0)}%</code>\n"
        f"📖 <b>Manga:</b> <code>{mg.get('count', 0)}</code> • <b>Chapters:</b> <code>{mg.get('chaptersRead', 0):,}</code>"
    )
    btns = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🎬 Fav Anime", callback_data=f"alu_ani_{u['name']}", style="primary"),
            InlineKeyboardButton(text="🌸 Fav Chars", callback_data=f"alu_chr_{u['name']}", style="success"),
        ],
        [InlineKeyboardButton(text="🔗 Open AniList", url=u["siteUrl"], style="primary")],
    ])
    return cap, btns


@router.message(Command("myanilist", "anilist", "alprofile", prefix="/!"))
async def my_anilist_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) > 1:
        uname = p[1].strip()
    else:
        t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
        uname = await get_bot_config(f"anilist_{t.id}")
        if not uname:
            return await message.reply("🌸 No AniList linked yet! Run <code>/setanilist</code> or <code>/anilist &lt;username&gt;</code>.", parse_mode="HTML")

    u = ((await _anilist(USER_PROFILE_GQL, {"n": uname})).get("data") or {}).get("User")
    if not u:
        return await message.reply("💢 Couldn't find that AniList profile!", parse_mode="HTML")

    AL_USER_CACHE[u["name"]] = u
    cap, btns = _al_profile_card(u)
    pic = (u.get("avatar") or {}).get("large") or FALLBACK_PIC
    await message.reply_photo(pic, caption=cap, reply_markup=btns, parse_mode="HTML")


@router.message(Command("compare", prefix="/!"))
async def compare_anilist(message: Message):
    p = message.text.split()
    u1_name = await get_bot_config(f"anilist_{message.from_user.id}")
    if len(p) >= 3:
        u1_name, u2_name = p[1], p[2]
    elif len(p) == 2 and u1_name:
        u2_name = p[1]
    elif message.reply_to_message and message.reply_to_message.from_user and u1_name:
        u2_name = await get_bot_config(f"anilist_{message.reply_to_message.from_user.id}")
        if not u2_name:
            return await message.reply("🌸 That user hasn't linked their AniList yet!", parse_mode="HTML")
    else:
        return await message.reply("Usage: <code>/compare &lt;user1&gt; &lt;user2&gt;</code> (or link yours with <code>/setanilist</code>!)", parse_mode="HTML")

    gql = "query ($n:String){User(name:$n){name statistics{anime{count episodesWatched minutesWatched meanScore}}}}"
    d1 = ((await _anilist(gql, {"n": u1_name})).get("data") or {}).get("User")
    d2 = ((await _anilist(gql, {"n": u2_name})).get("data") or {}).get("User")
    if not d1 or not d2:
        return await message.reply("💢 One or both AniList profiles couldn't be found!", parse_mode="HTML")

    a1, a2 = d1["statistics"]["anime"], d2["statistics"]["anime"]
    await message.reply(
        f"⚔️ <b>{html.escape(d1['name'])} vs {html.escape(d2['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{a1['count']}</code> vs <code>{a2['count']}</code>\n"
        f"📺 <b>Episodes:</b> <code>{a1['episodesWatched']:,}</code> vs <code>{a2['episodesWatched']:,}</code>\n"
        f"⏱️ <b>Days:</b> <code>{round(a1['minutesWatched']/1440, 1)}d</code> vs <code>{round(a2['minutesWatched']/1440, 1)}d</code>\n"
        f"⭐ <b>Mean Score:</b> <code>{a1['meanScore']}%</code> vs <code>{a2['meanScore']}%</code>",
        parse_mode="HTML",
    )


@router.message(Command("watching", "watchlist", "nextep", prefix="/!"))
async def watching_cmd(message: Message):
    cmd = _cmd_name(message)
    p = message.text.split(None, 1)
    uname = p[1].strip() if len(p) > 1 else await get_bot_config(f"anilist_{message.from_user.id}")
    if not uname:
        return await message.reply("🌸 Link your account first with <code>/setanilist</code>!", parse_mode="HTML")

    gql = """
    query ($n: String) {
      MediaListCollection(userName: $n, type: ANIME, status: CURRENT) {
        lists {
          entries {
            progress
            media {
              title { english romaji }
              episodes
              nextAiringEpisode { episode timeUntilAiring }
            }
          }
        }
      }
    }"""
    lists = ((await _anilist(gql, {"n": uname})).get("data") or {}).get("MediaListCollection", {}).get("lists") or []
    entries = [e for l in lists for e in (l.get("entries") or [])]
    if not entries:
        return await message.reply(f"📺 <code>{html.escape(uname)}</code> isn't watching any anime right now.", parse_mode="HTML")

    if cmd == "nextep":
        upcoming = [e for e in entries if (e.get("media") or {}).get("nextAiringEpisode")]
        upcoming.sort(key=lambda e: e["media"]["nextAiringEpisode"]["timeUntilAiring"])
        if not upcoming:
            return await message.reply("📅 None of your currently watching shows have upcoming episodes!", parse_mode="HTML")
        lines = [f"⏳ <b>Upcoming Episodes for {html.escape(uname)}:</b>\n"]
        for e in upcoming[:15]:
            nxt = e["media"]["nextAiringEpisode"]
            t = html.escape(e["media"]["title"].get("english") or e["media"]["title"].get("romaji") or "Unknown")
            lines.append(f"• <b>{t}</b> Ep {nxt['episode']} — <code>{_countdown(nxt['timeUntilAiring'])}</code>")
        return await message.reply("\n".join(lines), parse_mode="HTML")

    lines = [f"📺 <b>{html.escape(uname)} is Watching:</b>\n"]
    for e in entries[:15]:
        t = html.escape(e["media"]["title"].get("english") or e["media"]["title"].get("romaji") or "Unknown")
        lines.append(f"• <b>{t}</b> — Ep <code>{e['progress']}/{e['media'].get('episodes') or '?'}</code>")
    await message.reply("\n".join(lines), parse_mode="HTML")


# ==============================================================================
# 4. TOP, SEASON, AIRING, SCHEDULE, STUDIO, RANDOM & LIVE /quote
# ==============================================================================
async def _build_top(mtype: str, sort_by: str) -> tuple[str, InlineKeyboardMarkup] | tuple[None, None]:
    gql = """
    query ($t: MediaType, $s: [MediaSort]) {
      Page(page: 1, perPage: 10) {
        media(sort: $s, type: $t, isAdult: false) {
          title { romaji english } averageScore format
        }
      }
    }"""
    items = ((await _anilist(gql, {"t": mtype, "s": [sort_by]})).get("data") or {}).get("Page", {}).get("media") or []
    if not items:
        return None, None
    label = "Trending" if sort_by == "TRENDING_DESC" else "Top Rated"
    lines = [f"🔥 <b>Top 10 {label} {mtype.title()}:</b>\n"]
    for i, m in enumerate(items, 1):
        t = html.escape(m["title"].get("english") or m["title"].get("romaji") or "Unknown")
        sc = f"{m['averageScore']}%" if m.get("averageScore") is not None else "N/A"
        lines.append(f"<b>{i}.</b> {t} — ⭐ <code>{sc}</code>")
    btns = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔥 Trending", callback_data=f"altop_{mtype}_TRENDING_DESC", style="danger" if sort_by == "TRENDING_DESC" else "primary"),
        InlineKeyboardButton(text="🏆 Top Rated", callback_data=f"altop_{mtype}_SCORE_DESC", style="success" if sort_by == "SCORE_DESC" else "primary"),
    ]])
    return "\n".join(lines), btns


@router.message(Command("topanime", "topmanga", prefix="/!"))
async def top_media(message: Message):
    mtype = "ANIME" if "anime" in _cmd_name(message) else "MANGA"
    txt, btns = await _build_top(mtype, "TRENDING_DESC")
    if not txt:
        return await message.reply("💢 Couldn't fetch AniList rankings right now!", parse_mode="HTML")
    await message.reply(txt, reply_markup=btns, parse_mode="HTML")


async def _build_season(season: str, year: int) -> tuple[str, InlineKeyboardMarkup] | tuple[None, None]:
    gql = """
    query ($s: MediaSeason, $y: Int) {
      Page(page: 1, perPage: 10) {
        media(season: $s, seasonYear: $y, type: ANIME, sort: POPULARITY_DESC, isAdult: false) {
          title { english romaji } averageScore format
        }
      }
    }"""
    items = ((await _anilist(gql, {"s": season, "y": year})).get("data") or {}).get("Page", {}).get("media") or []
    if not items:
        return None, None
    lines = [f"🗓️ <b>{season.title()} {year} Top Anime:</b>\n"]
    for i, m in enumerate(items, 1):
        t = html.escape(m["title"].get("english") or m["title"].get("romaji") or "Unknown")
        sc = f"{m['averageScore']}%" if m.get("averageScore") is not None else "N/A"
        lines.append(f"<b>{i}.</b> {t} — ⭐ <code>{sc}</code>")
    seasons = ("WINTER", "SPRING", "SUMMER", "FALL")
    idx = seasons.index(season)
    prv_s, prv_y = seasons[(idx - 1) % 4], year - 1 if idx == 0 else year
    nxt_s, nxt_y = seasons[(idx + 1) % 4], year + 1 if idx == 3 else year
    btns = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"⬅️ {prv_s.title()} {prv_y}", callback_data=f"alsea_{prv_s}_{prv_y}", style="primary"),
        InlineKeyboardButton(text=f"{nxt_s.title()} {nxt_y} ➡️", callback_data=f"alsea_{nxt_s}_{nxt_y}", style="success"),
    ]])
    return "\n".join(lines), btns


@router.message(Command("season", prefix="/!"))
async def season_cmd(message: Message):
    p = message.text.split()
    seasons = ("WINTER", "SPRING", "SUMMER", "FALL")
    mon = time.gmtime().tm_mon
    cur_s = seasons[0 if mon <= 3 else (1 if mon <= 6 else (2 if mon <= 9 else 3))]
    season = p[1].upper() if len(p) > 1 and p[1].upper() in seasons else cur_s
    year = int(p[2]) if len(p) > 2 and p[2].isdigit() else time.gmtime().tm_year
    txt, btns = await _build_season(season, year)
    if not txt:
        return await message.reply(f"💢 No anime found for <b>{season.title()} {year}</b>.", parse_mode="HTML")
    await message.reply(txt, reply_markup=btns, parse_mode="HTML")


@router.message(Command("airing", prefix="/!"))
async def airing_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("📡 Example: <code>/airing Solo Leveling</code>", parse_mode="HTML")
    q = ALIASES.get(p[1].strip().lower(), p[1].strip())
    gql = """
    query ($s: String) {
      Media(search: $s, type: ANIME) {
        id siteUrl status episodes
        title { english romaji native }
        coverImage { extraLarge large }
        nextAiringEpisode { episode timeUntilAiring }
      }
    }"""
    m = ((await _anilist(gql, {"s": q})).get("data") or {}).get("Media")
    if not m:
        return await message.reply("💢 Anime not found!", parse_mode="HTML")
    t = html.escape((m.get("title") or {}).get("english") or (m.get("title") or {}).get("romaji") or "Unknown")
    nxt = m.get("nextAiringEpisode")
    body = f"📺 <b>Episode {nxt['episode']}</b> airs in <code>{_countdown(nxt['timeUntilAiring'])}</code>!" if nxt else f"📺 <b>Status:</b> <code>{STATUS_MAP.get(m.get('status') or '', m.get('status') or 'Unknown')}</code>"
    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📄 Open Card", callback_data=f"al_load_{m['id']}_-_0", style="success"),
        InlineKeyboardButton(text="🔗 AniList", url=m["siteUrl"], style="primary"),
    ]])
    await message.reply_photo(_media_pic(m), caption=f"📡 <b>{t}</b>\n\n{body}", reply_markup=btn, parse_mode="HTML")


@router.message(Command("schedule", prefix="/!"))
async def schedule_cmd(message: Message):
    now = int(time.time())
    gql = """
    query ($a: Int, $b: Int) {
      Page(page: 1, perPage: 15) {
        airingSchedules(airingAt_greater: $a, airingAt_lesser: $b, sort: TIME) {
          episode timeUntilAiring
          media { title { english romaji } isAdult }
        }
      }
    }"""
    sched = ((await _anilist(gql, {"a": now, "b": now + 86400})).get("data") or {}).get("Page", {}).get("airingSchedules") or []
    lines = ["📅 <b>Airing in the Next 24 Hours:</b>\n"]
    for s in sched:
        med = s.get("media") or {}
        if med.get("isAdult"):
            continue
        t = html.escape((med.get("title") or {}).get("english") or (med.get("title") or {}).get("romaji") or "Unknown")
        lines.append(f"• <b>{t}</b> (Ep {s['episode']}) — <code>{_countdown(s['timeUntilAiring'])}</code>")
        if len(lines) >= 13:
            break
    await message.reply("\n".join(lines) if len(lines) > 1 else "📅 No SFW releases scheduled in the next 24h.", parse_mode="HTML")


@router.message(Command("studio", prefix="/!"))
async def studio_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("🏢 Example: <code>/studio MAPPA</code>", parse_mode="HTML")
    gql = """
    query ($s: String) {
      Studio(search: $s) {
        name favourites siteUrl
        media(sort: POPULARITY_DESC, perPage: 8, isMain: true) {
          nodes { title { english romaji } averageScore seasonYear isAdult }
        }
      }
    }"""
    st = ((await _anilist(gql, {"s": p[1].strip()})).get("data") or {}).get("Studio")
    if not st:
        return await message.reply("💢 Studio not found!", parse_mode="HTML")
    works = []
    for n in (st.get("media") or {}).get("nodes") or []:
        if n and not n.get("isAdult"):
            t = html.escape((n.get("title") or {}).get("english") or (n.get("title") or {}).get("romaji") or "Unknown")
            yr = f" ({n['seasonYear']})" if n.get("seasonYear") else ""
            sc = f" — ⭐ <code>{n['averageScore']}%</code>" if n.get("averageScore") else ""
            works.append(f"• {t}{yr}{sc}")
    txt = (
        f"🏢 <b>Studio: {html.escape(st['name'])}</b>\n"
        f"💖 <b>Favorites:</b> <code>{st.get('favourites') or 0:,}</code>\n\n"
        f"<b>Top Productions:</b>\n" + ("\n".join(works[:7]) if works else "No entries found.")
    )
    btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 AniList Studio", url=st["siteUrl"], style="primary")]])
    await message.reply(txt, reply_markup=btn, parse_mode="HTML")


@router.message(Command("randomanime", prefix="/!"))
async def random_anime_cmd(message: Message):
    gql = f"""
    query ($p: Int) {{
      Page(page: $p, perPage: 1) {{
        media(type: ANIME, sort: SCORE_DESC, popularity_greater: 15000, isAdult: false) {{
          {MEDIA_FIELDS}
        }}
      }}
    }}"""
    items = ((await _anilist(gql, {"p": random.randint(1, 250)})).get("data") or {}).get("Page", {}).get("media") or []
    if not items:
        return await message.reply("💢 AniList didn't respond—try rolling again~ 🌸", parse_mode="HTML")
    cap, btns = _media_card(items[0], "-", 0)
    await message.reply_photo(_media_pic(items[0]), caption=cap, reply_markup=btns, parse_mode="HTML")


async def _fetch_quote() -> tuple[str, str, str]:
    try:
        s = await _session()
        async with s.get("https://api.animechan.io/v1/quotes/random", timeout=aiohttp.ClientTimeout(total=6)) as r:
            if r.status == 200:
                j = await r.json()
                d = j.get("data") or {}
                if d.get("content"):
                    return (
                        d["content"],
                        (d.get("character") or {}).get("name") or "Unknown",
                        (d.get("anime") or {}).get("name") or "Anime",
                    )
    except Exception:
        pass
    return random.choice(QUOTES)


@router.message(Command("quote", prefix="/!"))
async def quote_cmd(message: Message):
    q, who, series = await _fetch_quote()
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💬 Next Quote", callback_data="al_quote", style="primary")]])
    await message.reply(
        f"💬 <blockquote>“{html.escape(q)}”</blockquote>\n— <b>{html.escape(who)}</b> (<i>{html.escape(series)}</i>) 🌸",
        reply_markup=kb,
        parse_mode="HTML",
    )


# ==============================================================================
# 5. IN-PLACE ANILIST CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith(("al_", "ch_next_", "alu_", "altop_", "alsea_")))
async def anilist_callbacks(query: CallbackQuery):
    d = query.data

    if d == "al_quote":
        q, who, series = await _fetch_quote()
        try:
            await query.message.edit_text(
                f"💬 <blockquote>“{html.escape(q)}”</blockquote>\n— <b>{html.escape(who)}</b> (<i>{html.escape(series)}</i>) 🌸",
                reply_markup=query.message.reply_markup,
                parse_mode="HTML",
            )
        except TelegramBadRequest:
            pass
        return await query.answer()

    if d.startswith("altop_"):
        _, mtype, sort_by = d.split("_", 2)
        txt, btns = await _build_top(mtype, sort_by)
        if txt:
            try: await query.message.edit_text(txt, reply_markup=btns, parse_mode="HTML")
            except TelegramBadRequest: pass
        return await query.answer()

    if d.startswith("alsea_"):
        _, season, yr_s = d.split("_")
        txt, btns = await _build_season(season, int(yr_s))
        if txt:
            try: await query.message.edit_text(txt, reply_markup=btns, parse_mode="HTML")
            except TelegramBadRequest: pass
        return await query.answer()

    if d.startswith("ch_next_"):
        _, _, ckey, idx_s = d.split("_")
        chars = CHAR_CACHE.get(ckey)
        if not chars:
            return await query.answer("⌛ Search expired—run /character again~", show_alert=True)
        idx = int(idx_s) % len(chars)
        cap, btns = _char_card(chars[idx], ckey, idx)
        pic = (chars[idx].get("image") or {}).get("large") or FALLBACK_PIC
        await _edit_photo_card(query, pic, cap, btns)
        return await query.answer()

    if d.startswith("alu_"):
        _, kind, uname = d.split("_", 2)
        u = AL_USER_CACHE.get(uname)
        if not u:
            u = ((await _anilist(USER_PROFILE_GQL, {"n": uname})).get("data") or {}).get("User")
            if u:
                AL_USER_CACHE[uname] = u
        if not u:
            return await query.answer("❌ Profile expired!", show_alert=True)

        if kind == "back":
            cap, btns = _al_profile_card(u)
            await _edit_caption_card(query, cap, btns)
            return await query.answer()

        back_btn = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔙 Back", callback_data=f"alu_back_{u['name']}", style="primary"),
            InlineKeyboardButton(text="🔗 AniList", url=u["siteUrl"], style="success"),
        ]])
        favs = u.get("favourites") or {}
        if kind == "ani":
            nodes = (favs.get("anime") or {}).get("nodes") or []
            items = [
                f"• <b>{html.escape((n.get('title') or {}).get('english') or (n.get('title') or {}).get('romaji') or 'Unknown')}</b>"
                + (f" (⭐ {n['averageScore']}%)" if n.get("averageScore") else "")
                for n in nodes if n
            ]
            cap = f"🎬 <b>{html.escape(u['name'])}'s Favorite Anime:</b>\n\n" + ("\n".join(items) if items else "None listed yet.")
        else:
            nodes = (favs.get("characters") or {}).get("nodes") or []
            items = [f"• <b>{html.escape((n.get('name') or {}).get('full') or 'Unknown')}</b>" for n in nodes if n]
            cap = f"🌸 <b>{html.escape(u['name'])}'s Favorite Characters:</b>\n\n" + ("\n".join(items) if items else "None listed yet.")
        await _edit_caption_card(query, cap, back_btn)
        return await query.answer()

    if d.startswith("al_next_"):
        _, _, skey, idx_s = d.split("_")
        items = SEARCH_CACHE.get(skey)
        if not items:
            return await query.answer("⌛ Search expired—search again~", show_alert=True)
        idx = int(idx_s) % len(items)
        cap, btns = _media_card(items[idx], skey, idx)
        await _edit_photo_card(query, _media_pic(items[idx]), cap, btns)
        return await query.answer()

    if d.startswith(("al_load_", "al_back_")):
        _, _, mid_s, skey, idx_s = d.split("_")
        m = await _get_media(int(mid_s))
        if not m:
            return await query.answer("💢 Couldn't load from AniList!", show_alert=True)
        cap, btns = _media_card(m, skey, int(idx_s))
        if d.startswith("al_back_"):
            await _edit_caption_card(query, cap, btns)
        else:
            await _edit_photo_card(query, _media_pic(m), cap, btns)
        return await query.answer()

    if d.startswith(("al_syn_", "al_cast_", "al_rec_")):
        _, act, mid_s, skey, idx_s = d.split("_")
        mid = int(mid_s)
        m = await _get_media(mid)
        if not m:
            return await query.answer("💢 Couldn't load details!", show_alert=True)

        t_obj = m.get("title") or {}
        title = html.escape(t_obj.get("english") or t_obj.get("romaji") or "Unknown")
        back_row = [[
            InlineKeyboardButton(text="🔙 Back to Card", callback_data=f"al_back_{mid}_{skey}_{idx_s}", style="primary"),
            InlineKeyboardButton(text="🔗 AniList", url=m["siteUrl"], style="success"),
        ]]

        if act == "syn":
            syn = _clean_plain(m.get("description"), limit=820)
            cap = f"📖 <b>{title} — Synopsis</b>\n\n<blockquote>{syn}</blockquote>"
        elif act == "cast":
            edges = (m.get("characters") or {}).get("edges") or []
            lines = [
                f"• <b>{html.escape((e.get('node') or {}).get('name', {}).get('full') or 'Unknown')}</b> — <i>{(e.get('role') or '?').title()}</i>"
                for e in edges if e and e.get("node")
            ]
            cap = f"👥 <b>{title} — Main Cast</b>\n\n" + ("\n".join(lines) if lines else "No cast data available.")
        else:
            nodes = (m.get("recommendations") or {}).get("nodes") or []
            lines = []
            for n in nodes:
                rec = (n or {}).get("mediaRecommendation")
                if rec:
                    rt = html.escape((rec.get("title") or {}).get("english") or (rec.get("title") or {}).get("romaji") or "Unknown")
                    sc = f"⭐ <code>{rec['averageScore']}%</code>" if rec.get("averageScore") else "⭐ <code>N/A</code>"
                    lines.append(f"• <b>{rt}</b> — {sc}")
            cap = f"🔁 <b>Similar to {title}</b>\n\n" + ("\n".join(lines) if lines else "No recommendations found.")

        await _edit_caption_card(query, cap, InlineKeyboardMarkup(inline_keyboard=back_row))
        return await query.answer()