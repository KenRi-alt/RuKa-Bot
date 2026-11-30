import os, re, time, html, random, asyncio, aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from RUKA.utils.db import set_bot_config, get_bot_config

router = Router()
MEDIA_CACHE: dict[int, dict] = {}
SEARCH_CACHE: dict[str, tuple[list[dict], int]] = {}
CHAR_CACHE: dict[str, tuple[list[dict], int]] = {}
AL_USER_CACHE: dict[str, dict] = {}
ANILIST_CLIENT_ID = os.getenv("ANILIST_CLIENT_ID", "")

QUOTES = [
    '"A real girlfriend would never let you down!" — Ruka Sarashina',
    '"Throughout Heaven and Earth, I alone am the honored one." — Satoru Gojo',
    '"Whatever you lose, you will find it again." — Himura Kenshin',
    '"Hard work is worthless for those that do not believe in themselves." — Naruto',
]


async def _anilist(gql: str, variables: dict = None):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post("https://graphql.anilist.co", json={"query": gql, "variables": variables or {}}, timeout=12) as r:
                if r.status == 200: return await r.json()
    except Exception: pass
    return {}


def _clean_al_desc(raw: str | None) -> str:
    if not raw: return "No description available."
    txt = re.sub(r"~!.*?!~", "[Spoiler]", raw, flags=re.S)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = re.sub(r"__(.+?)__", r"<b>\1</b>", html.escape(txt))
    txt = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", txt)
    return txt.strip()


def _media_markup(m: dict, skey: str = None, idx: int = 0, sub_view: bool = False) -> InlineKeyboardMarkup:
    mid = m["id"]
    if sub_view:
        back_cb = f"al_back_{mid}_{skey or 0}_{idx}"
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back to Card", callback_data=back_cb, style="primary")]])

    rows = []
    r1 = [InlineKeyboardButton(text="🔗 AniList", url=m["siteUrl"], style="primary")]
    if (tr := m.get("trailer")) and tr.get("site") == "youtube" and tr.get("id"):
        r1.insert(0, InlineKeyboardButton(text="🎬 Trailer (DM)", callback_data=f"al_trl_{mid}", style="danger"))
    rows.append(r1)
    rows.append([
        InlineKeyboardButton(text="📖 Synopsis", callback_data=f"al_syn_{mid}_{skey or 0}_{idx}", style="success"),
        InlineKeyboardButton(text="👥 Cast", callback_data=f"al_cast_{mid}_{skey or 0}_{idx}", style="primary"),
        InlineKeyboardButton(text="🔁 Similar", callback_data=f"al_rec_{mid}_{skey or 0}_{idx}", style="danger"),
    ])
    rels = m.get("relations", {}).get("edges", [])
    prequel = next((e["node"] for e in rels if e.get("relationType") == "PREQUEL"), None)
    sequel = next((e["node"] for e in rels if e.get("relationType") == "SEQUEL"), None)
    nav = []
    if prequel: nav.append(InlineKeyboardButton(text="⏮️ Prequel", callback_data=f"al_load_{prequel['id']}", style="primary"))
    if sequel: nav.append(InlineKeyboardButton(text="⏭️ Sequel", callback_data=f"al_load_{sequel['id']}", style="success"))
    if skey and skey in SEARCH_CACHE and len(SEARCH_CACHE[skey][0]) > 1:
        nxt = (idx + 1) % len(SEARCH_CACHE[skey][0])
        nav.append(InlineKeyboardButton(text=f"➡️ Next ({idx+1}/{len(SEARCH_CACHE[skey][0])})", callback_data=f"al_next_{skey}_{nxt}", style="primary"))
    if nav: rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _media_caption(m: dict) -> str:
    title = html.escape(m["title"].get("english") or m["title"].get("romaji") or "Unknown")
    native = html.escape(m["title"].get("native") or "")
    fmt = m.get("format") or "?"
    src = (m.get("source") or "?").replace("_", " ").title()
    score = f"{m.get('averageScore') or 'N/A'}%"
    dur = f"{m.get('duration') or '?'} min"
    eps = m.get("episodes") or m.get("chapters") or "?"
    unit = "eps" if m.get("type") == "ANIME" else "chs"
    yr = (m.get("startDate") or {}).get("year") or "?"
    genres = ", ".join(m.get("genres", [])[:4]) or "Anime"
    tags = ", ".join(t["name"] for t in m.get("tags", [])[:4]) or "None"
    studios = ", ".join(s["name"] for s in (m.get("studios") or {}).get("nodes", [])[:2]) or "Unknown"
    return (
        f"🌸 <b>{title}</b>\n<i>{native}</i>\n\n"
        f"🆔 <b>ID / MAL:</b> <code>{m['id']}</code> | <code>{m.get('idMal') or '?'}</code>\n"
        f"📌 <b>Format:</b> <code>{fmt} ({yr})</code> • <b>Source:</b> <code>{src}</code>\n"
        f"🏢 <b>Studio:</b> <code>{html.escape(studios)}</code>\n"
        f"⭐ <b>Score:</b> <code>{score}</code> • 🔥 <b>Pop:</b> <code>#{m.get('popularity') or '?'}</code>\n"
        f"📺 <b>Status:</b> <code>{m.get('status', '?')}</code> ({eps} {unit} • {dur})\n"
        f"🎭 <b>Genres:</b> <i>{html.escape(genres)}</i>\n"
        f"🏷️ <b>Tags:</b> <i>{html.escape(tags)}</i>"
    )[:1000]


MEDIA_GQL = """
query ($search: String, $type: MediaType, $id: Int, $fmt: [MediaFormat]) {
  Page(page: 1, perPage: 6) {
    media(search: $search, id: $id, type: $type, format_not_in: $fmt, sort: [SEARCH_MATCH, POPULARITY_DESC]) {
      id idMal type format source status episodes chapters duration averageScore popularity siteUrl
      startDate { year } title { romaji english native } genres
      tags { name } studios(isMain: true) { nodes { name } }
      trailer { id site } coverImage { extraLarge }
      description(asHtml: false)
      characters(perPage: 8, sort: ROLE) { edges { role node { name { full } } } }
      recommendations(perPage: 6, sort: RATING_DESC) { nodes { mediaRecommendation { title { english romaji } averageScore } } }
      relations { edges { relationType node { id title { english romaji } } } }
    }
  }
}"""


@router.message(Command("anime", "manga", prefix="/!"))
async def media_search(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply(f"🔍 Example: `/{cmd} Jujutsu Kaisen`")
    mtype = "ANIME" if cmd == "anime" else "MANGA"
    fmt_ex = ["MUSIC"] if mtype == "ANIME" else None
    items = (await _anilist(MEDIA_GQL, {"search": p[1], "type": mtype, "fmt": fmt_ex})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply(f"❌ No {cmd} found for `{p[1]}`!")

    skey = str(message.message_id)
    SEARCH_CACHE[skey] = (items, 0)
    m = items[0]; MEDIA_CACHE[m["id"]] = m
    await message.reply_photo(m["coverImage"]["extraLarge"], caption=_media_caption(m), reply_markup=_media_markup(m, skey, 0), parse_mode="HTML")


# --- 2. /character (Fixed NoneType VA bug + Self-Editing Bio/Series/Next!) ---
def _char_caption(c: dict) -> str:
    shows = ", ".join((n["title"].get("english") or n["title"].get("romaji") or "") for n in (c.get("media") or {}).get("nodes", []))
    vas = ", ".join(va["name"]["full"] for e in (c.get("media") or {}).get("edges", []) for va in (e.get("voiceActors") or [])[:1]) or "Unknown"
    dob = c.get("dateOfBirth") or {}
    bday = f"{dob.get('month') or '?'}/{dob.get('day') or '?'}" if dob.get("month") else "?"
    desc = _clean_al_desc(c.get("description"))
    return (
        f"🌸 <b>{html.escape(c['name']['full'])}</b> (<i>{html.escape(c['name'].get('native') or '')}</i>)\n"
        f"👤 <b>Gender:</b> <code>{c.get('gender') or '?'}</code> | 🎂 <b>Age:</b> <code>{c.get('age') or '?'}</code>\n"
        f"🩸 <b>Blood:</b> <code>{c.get('bloodType') or '?'}</code> | 🎉 <b>B-Day:</b> <code>{bday}</code>\n"
        f"💖 <b>Favorites:</b> <code>{c.get('favourites', 0)}</code>\n"
        f"🎙️ <b>Seiyuu (JP):</b> <code>{html.escape(vas)}</code>\n"
        f"📺 <b>Top Shows:</b> <i>{html.escape(shows or 'Anime')}</i>\n\n"
        f"{desc[:320]}{'...' if len(desc) > 320 else ''}"
    )[:1000]


def _char_markup(c: dict, ckey: str, idx: int, sub: bool = False) -> InlineKeyboardMarkup:
    if sub:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back to Character", callback_data=f"ch_back_{ckey}_{idx}", style="primary")]])
    rows = [[
        InlineKeyboardButton(text="🔗 AniList", url=c["siteUrl"], style="primary"),
        InlineKeyboardButton(text="📖 Full Bio", callback_data=f"ch_bio_{ckey}_{idx}", style="success"),
        InlineKeyboardButton(text="📺 Appearances", callback_data=f"ch_med_{ckey}_{idx}", style="primary"),
    ]]
    chars = CHAR_CACHE.get(ckey, ([], 0))[0]
    if len(chars) > 1:
        nxt = (idx + 1) % len(chars)
        rows.append([InlineKeyboardButton(text=f"➡️ Next Character ({idx+1}/{len(chars)})", callback_data=f"ch_next_{ckey}_{nxt}", style="success")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("character", "char", "animechar", prefix="/!"))
async def char_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("🔍 Example: `/character Gojo`")
    gql = """
    query ($s: String) {
      Page(page: 1, perPage: 6) {
        characters(search: $s, sort: SEARCH_MATCH) {
          name { full native } gender age bloodType favourites
          dateOfBirth { month day } description(asHtml: false)
          image { large } siteUrl
          media(perPage: 5, sort: POPULARITY_DESC) {
            nodes { title { english romaji } format }
            edges { voiceActors(language: JAPANESE) { name { full } } }
          }
        }
      }
    }"""
    chars = (await _anilist(gql, {"s": p[1]})).get("data", {}).get("Page", {}).get("characters", [])
    if not chars: return await message.reply("❌ Character not found!")
    ckey = str(message.message_id); CHAR_CACHE[ckey] = (chars, 0)
    await message.reply_photo(chars[0]["image"]["large"], caption=_char_caption(chars[0]), reply_markup=_char_markup(chars[0], ckey, 0), parse_mode="HTML")


@router.message(Command("staff", "seiyuu", prefix="/!"))
async def staff_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("🎙️ Example: `/staff Yuuichi Nakamura`")
    gql = """
    query ($s: String) {
      Staff(search: $s) {
        name { full native } languageV2 favourites image { large } siteUrl
        staffMedia(perPage: 6, sort: POPULARITY_DESC) { nodes { title { english romaji } } }
      }
    }"""
    st = (await _anilist(gql, {"s": p[1]})).get("data", {}).get("Staff")
    if not st: return await message.reply("❌ Staff/Voice Actor not found!")
    works = ", ".join((n["title"].get("english") or n["title"].get("romaji") or "") for n in st["staffMedia"]["nodes"])
    cap = (
        f"🎙️ <b>{html.escape(st['name']['full'])}</b> ({html.escape(st['name'].get('native') or '')})\n"
        f"🌐 <b>Language:</b> <code>{st.get('languageV2') or 'Japanese'}</code> | 💖 <b>Favs:</b> <code>{st.get('favourites', 0)}</code>\n"
        f"🎬 <b>Known For:</b> <i>{html.escape(works or 'Anime')}</i>"
    )
    btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 AniList Profile", url=st["siteUrl"], style="primary")]])
    await message.reply_photo(st["image"]["large"], caption=cap, reply_markup=btn, parse_mode="HTML")


# --- 3. ANILIST ACCOUNT SYNC, /compare, /watching & /nextep ---
@router.message(Command("setanilist", prefix="/!"))
async def set_anilist_cmd(message: Message):
    p = message.text.split()
    if len(p) < 2:
        auth_url = f"https://anilist.co/api/v2/oauth/authorize?client_id={ANILIST_CLIENT_ID}&response_type=token" if ANILIST_CLIENT_ID else "https://anilist.co/login"
        btns = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Open AniList Website", url=auth_url, style="primary")]])
        return await message.reply("🔗 **Link Your AniList**\nTap below to log in on AniList, then run:\n`/setanilist <your_username>`", reply_markup=btns)
    u = (await _anilist("query ($n: String) { User(name: $n) { name } }", {"n": p[1]})).get("data", {}).get("User")
    if not u: return await message.reply(f"❌ AniList user `{p[1]}` not found!")
    await set_bot_config(f"anilist_{message.from_user.id}", u["name"])
    await message.reply(f"✅ Linked to AniList **`{u['name']}`**! Try `/myanilist`, `/watching`, `/nextep`, or `/compare`.")


def _al_user_cap(u: dict) -> str:
    an, mg = u["statistics"]["anime"], u["statistics"]["manga"]
    return (
        f"📊 <b>AniList Profile: {html.escape(u['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{an['count']}</code> | <b>Eps:</b> <code>{an['episodesWatched']}</code>\n"
        f"⏱️ <b>Days Watched:</b> <code>{round(an['minutesWatched']/1440, 1)}d</code> | ⭐ <b>Mean:</b> <code>{an['meanScore']}%</code>\n"
        f"📖 <b>Manga:</b> <code>{mg['count']}</code> | <b>Chapters:</b> <code>{mg['chaptersRead']}</code>"
    )


def _al_user_markup(u: dict, sub: bool = False) -> InlineKeyboardMarkup:
    n = u["name"]
    if sub: return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back to Profile", callback_data=f"alu_back_{n}", style="primary")]])
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Fav Anime", callback_data=f"alu_ani_{n}", style="primary"),
         InlineKeyboardButton(text="🌸 Fav Chars", callback_data=f"alu_chr_{n}", style="success")],
        [InlineKeyboardButton(text="🔗 Open AniList", url=u["siteUrl"], style="primary")],
    ])


@router.message(Command("myanilist", "anilist", "alprofile", prefix="/!"))
async def my_anilist_cmd(message: Message):
    p = message.text.split()
    if len(p) > 1: uname = p[1]
    else:
        t = message.reply_to_message.from_user if message.reply_to_message else message.from_user
        uname = await get_bot_config(f"anilist_{t.id}")
        if not uname: return await message.reply("❌ No AniList linked! Use `/setanilist` or `/anilist <username>`.")
    gql = """
    query ($n: String) {
      User(name: $n) {
        name siteUrl avatar { large }
        statistics { anime { count episodesWatched minutesWatched meanScore } manga { count chaptersRead meanScore } }
        favourites { anime(perPage: 6) { nodes { title { english romaji } } } characters(perPage: 6) { nodes { name { full } } } }
      }
    }"""
    u = (await _anilist(gql, {"n": uname})).get("data", {}).get("User")
    if not u: return await message.reply("❌ AniList profile not found!")
    AL_USER_CACHE[u["name"]] = u
    await message.reply_photo(u["avatar"]["large"], caption=_al_user_cap(u), reply_markup=_al_user_markup(u), parse_mode="HTML")


@router.message(Command("compare", prefix="/!"))
async def compare_anilist(message: Message):
    p = message.text.split()
    u1 = await get_bot_config(f"anilist_{message.from_user.id}")
    if len(p) >= 3: u1, u2 = p[1], p[2]
    elif len(p) == 2 and u1: u2 = p[1]
    elif message.reply_to_message and u1:
        u2 = await get_bot_config(f"anilist_{message.reply_to_message.from_user.id}")
        if not u2: return await message.reply("❌ That user hasn't linked AniList yet!")
    else: return await message.reply("Usage: `/compare <user1> <user2>` or `/compare <friend>`")
    gql = "query ($n:String){User(name:$n){name statistics{anime{count episodesWatched minutesWatched meanScore}}}}"
    d1, d2 = (await _anilist(gql, {"n": u1})).get("data", {}).get("User"), (await _anilist(gql, {"n": u2})).get("data", {}).get("User")
    if not d1 or not d2: return await message.reply("❌ AniList user not found!")
    a1, a2 = d1["statistics"]["anime"], d2["statistics"]["anime"]
    await message.reply(
        f"⚔️ <b>AniList Battle: {html.escape(d1['name'])} vs {html.escape(d2['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{a1['count']}</code> vs <code>{a2['count']}</code>\n"
        f"📺 <b>Episodes:</b> <code>{a1['episodesWatched']}</code> vs <code>{a2['episodesWatched']}</code>\n"
        f"⏱️ <b>Days:</b> <code>{round(a1['minutesWatched']/1440,1)}d</code> vs <code>{round(a2['minutesWatched']/1440,1)}d</code>\n"
        f"⭐ <b>Mean Score:</b> <code>{a1['meanScore']}%</code> vs <code>{a2['meanScore']}%</code>", parse_mode="HTML"
    )


@router.message(Command("watching", "watchlist", "nextep", prefix="/!"))
async def watching_cmd(message: Message):
    cmd, p = message.text.split()[0].lstrip("/!").lower(), message.text.split()
    uname = p[1] if len(p) > 1 else await get_bot_config(f"anilist_{message.from_user.id}")
    if not uname: return await message.reply("❌ Link your account first with `/setanilist <username>`!")
    gql = "query($n:String){MediaListCollection(userName:$n,type:ANIME,status:CURRENT){lists{entries{progress media{title{english romaji}episodes nextAiringEpisode{episode timeUntilAiring}}}}}}"
    lists = (await _anilist(gql, {"n": uname})).get("data", {}).get("MediaListCollection", {}).get("lists", [])
    entries = [e for l in lists for e in l.get("entries", [])][:12]
    if not entries: return await message.reply(f"📺 `{uname}` is not watching any anime right now.")
    if cmd == "nextep":
        lines = [f"⏳ <b>Upcoming Episodes for {html.escape(uname)}:</b>\n"]
        for e in entries:
            if nxt := e["media"].get("nextAiringEpisode"):
                t = html.escape(e["media"]["title"].get("english") or e["media"]["title"].get("romaji"))
                d, r = divmod(nxt["timeUntilAiring"], 86400)
                lines.append(f"• <b>{t}</b> Ep {nxt['episode']} — <code>{d}d {r//3600}h</code>")
        return await message.reply("\n".join(lines) if len(lines) > 1 else "📅 No upcoming episodes.", parse_mode="HTML")
    rows = [f"• <b>{html.escape(e['media']['title'].get('english') or e['media']['title'].get('romaji'))}</b> — Ep <code>{e['progress']}/{e['media'].get('episodes') or '?'}</code>" for e in entries]
    await message.reply(f"📺 <b>{html.escape(uname)} is Watching:</b>\n\n" + "\n".join(rows), parse_mode="HTML")


# --- 4. TOP, SEASON, AIRING, SCHEDULE, STUDIO, RANDOM & QUOTE ---
@router.message(Command("topanime", "topmanga", prefix="/!"))
async def top_media(message: Message):
    mt = "ANIME" if "anime" in message.text.split()[0].lower() else "MANGA"
    items = (await _anilist("query ($t: MediaType) { Page(page:1, perPage:10) { media(sort: TRENDING_DESC, type: $t) { title { romaji english } averageScore } } }", {"t": mt})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ Failed to fetch list.")
    lines = [f"🔥 <b>Top 10 Trending {mt.title()}:</b>\n"] + [f"<b>{i}.</b> {html.escape(m['title'].get('english') or m['title'].get('romaji'))} — ⭐ <code>{m.get('averageScore', '?')}%</code>" for i, m in enumerate(items, 1)]
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("season", prefix="/!"))
async def season_cmd(message: Message):
    p, seasons = message.text.split(), ("WINTER", "SPRING", "SUMMER", "FALL")
    mon = time.gmtime().tm_mon
    cur_s = seasons[0 if mon <= 3 else (1 if mon <= 6 else (2 if mon <= 9 else 3))]
    season = p[1].upper() if len(p) > 1 and p[1].upper() in seasons else cur_s
    year = int(p[2]) if len(p) > 2 and p[2].isdigit() else time.gmtime().tm_year
    items = (await _anilist("query ($s:MediaSeason,$y:Int){Page(page:1,perPage:10){media(season:$s,seasonYear:$y,type:ANIME,sort:POPULARITY_DESC){title{english romaji}averageScore}}}", {"s": season, "y": year})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ No seasonal anime found.")
    lines = [f"🗓️ <b>{season.title()} {year} Top Anime:</b>\n"] + [f"<b>{i}.</b> {html.escape(m['title'].get('english') or m['title'].get('romaji'))} — ⭐ <code>{m.get('averageScore', '?')}%</code>" for i, m in enumerate(items, 1)]
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("airing", "schedule", "studio", "randomanime", "quote", prefix="/!"))
async def extra_al_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "quote": return await message.reply(f"💬 {random.choice(QUOTES)}", parse_mode=None)
    if cmd == "randomanime":
        items = (await _anilist("query { Page(page:1, perPage:40) { media(sort: POPULARITY_DESC, type: ANIME) { title { english romaji } averageScore } } }")).get("data", {}).get("Page", {}).get("media", [])
        if not items: return await message.reply("❌ Error.")
        ch = random.choice(items); tc = html.escape(ch["title"].get("english") or ch["title"].get("romaji"))
        return await message.reply(f"🎲 <b>Ruka's Pick:</b> <code>{tc}</code> (⭐ {ch.get('averageScore', '?')}%)", parse_mode="HTML")
    if cmd == "schedule":
        now = int(time.time())
        items = (await _anilist("query ($s:Int,$e:Int){Page(page:1,perPage:10){airingSchedules(airingAt_greater:$s,airingAt_lesser:$e,sort:TIME){episode timeUntilAiring media{title{english romaji}}}}}", {"s": now, "e": now + 86400})).get("data", {}).get("Page", {}).get("airingSchedules", [])
        if not items: return await message.reply("📅 No airing schedule found.")
        rows = [f"• <b>{html.escape(i['media']['title'].get('english') or i['media']['title'].get('romaji'))}</b> (Ep {i['episode']}) — <code>{i['timeUntilAiring']//3600}h</code>" for i in items]
        return await message.reply("📅 <b>Airing Next 24h:</b>\n" + "\n".join(rows), parse_mode="HTML")
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply(f"Provide a name for `/{cmd}`!")
    if cmd == "airing":
        m = (await _anilist("query ($s:String){Media(search:$s,type:ANIME){title{romaji english}nextAiringEpisode{episode timeUntilAiring}}}", {"s": p[1]})).get("data", {}).get("Media")
        if not m or not m.get("nextAiringEpisode"): return await message.reply("❌ No upcoming episode found.")
        s = m["nextAiringEpisode"]["timeUntilAiring"]; d, r = divmod(s, 86400); h, r = divmod(r, 3600)
        tc = html.escape(m["title"].get("english") or m["title"].get("romaji"))
        return await message.reply(f"⏳ <b>{tc}</b>\nEp <b>{m['nextAiringEpisode']['episode']}</b> in <code>{d}d {h}h {r//60}m</code>", parse_mode="HTML")
    st = (await _anilist("query ($s:String){Studio(search:$s){name favourites siteUrl media(perPage:6,sort:POPULARITY_DESC){nodes{title{english romaji}averageScore}}}}", {"s": p[1]})).get("data", {}).get("Studio")
    if not st: return await message.reply("❌ Studio not found!")
    works = "\n".join(f"• {html.escape(n['title'].get('english') or n['title'].get('romaji'))} (⭐ {n.get('averageScore', '?')}%)" for n in st["media"]["nodes"])
    await message.reply(f"🏢 <b>{html.escape(st['name'])}</b> (💖 {st['favourites']})\n\n{works}\n🔗 <a href='{st['siteUrl']}'>AniList</a>", parse_mode="HTML", disable_web_page_preview=True)


# --- 5. SELF-EDITING CALLBACKS + 360p/480p TRAILER TO DM ---
async def _dl_trailer(yt_id: str, out_path: str) -> bool:
    cmd = ["yt-dlp", "-f", "best[height<=480][ext=mp4]/worst[ext=mp4]", "--max-filesize", "45M", "-o", out_path, f"https://youtu.be/{yt_id}"]
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    await proc.communicate()
    return os.path.exists(out_path)


@router.callback_query(F.data.startswith(("al_", "ch_", "alu_")))
async def anilist_callbacks(query: CallbackQuery):
    d = query.data
    if d.startswith("al_"):
        parts = d.split("_"); act = parts[1]
        if act == "trl":
            m = MEDIA_CACHE.get(int(parts[2]))
            if not m or not m.get("trailer"): return await query.answer("Trailer unavailable!", show_alert=True)
            yt_id = m["trailer"]["id"]; yt_url = f"https://youtu.be/{yt_id}"
            await query.answer("🎬 Fetching 480p trailer to your DM...")
            out_path = f"/tmp/trl_{yt_id}.mp4"
            ok = await _dl_trailer(yt_id, out_path)
            me = await query.bot.get_me()
            if ok:
                try:
                    t_name = html.escape(m["title"].get("english") or m["title"].get("romaji") or "Trailer")
                    await query.bot.send_video(query.from_user.id, FSInputFile(out_path), caption=f"🎬 <b>{t_name}</b> — Official Trailer", parse_mode="HTML")
                    if query.message.chat.type != "private":
                        await query.message.reply(f"🎬 Trailer sent! <a href='https://t.me/{me.username}'>Open Ruka DM to watch</a> 💓", parse_mode="HTML", disable_web_page_preview=True)
                except Exception:
                    await query.message.reply(f"🔒 Start me in <a href='https://t.me/{me.username}'>DM</a> first, or watch here: {yt_url}", parse_mode="HTML")
                finally:
                    if os.path.exists(out_path): os.remove(out_path)
            else:
                await query.message.reply(f"🎬 Couldn't stream MP4 directly—watch here: <a href='{yt_url}'>YouTube Trailer</a>", parse_mode="HTML")
            return

        if act == "next":
            skey, idx = parts[2], int(parts[3]); items = SEARCH_CACHE.get(skey, ([], 0))[0]
            if not items: return await query.answer("Expired!", show_alert=True)
            m = items[idx]; MEDIA_CACHE[m["id"]] = m
            await query.message.edit_caption(caption=_media_caption(m), reply_markup=_media_markup(m, skey, idx), parse_mode="HTML")
            return await query.answer()

        if act == "load":
            items = (await _anilist(MEDIA_GQL, {"id": int(parts[2])})).get("data", {}).get("Page", {}).get("media", [])
            if not items: return await query.answer("Not found!", show_alert=True)
            m = items[0]; MEDIA_CACHE[m["id"]] = m
            await query.message.edit_caption(caption=_media_caption(m), reply_markup=_media_markup(m), parse_mode="HTML")
            return await query.answer()

        mid, skey, idx = int(parts[2]), (parts[3] if parts[3] != "0" else None), int(parts[4])
        m = MEDIA_CACHE.get(mid)
        if not m: return await query.answer("Expired!", show_alert=True)
        if act == "back":
            await query.message.edit_caption(caption=_media_caption(m), reply_markup=_media_markup(m, skey, idx), parse_mode="HTML")
        elif act == "syn":
            syn = _clean_al_desc(m.get("description"))[:900]
            await query.message.edit_caption(caption=f"📖 <b>Synopsis:</b>\n\n{syn}", reply_markup=_media_markup(m, skey, idx, sub_view=True), parse_mode="HTML")
        elif act == "cast":
            cast = "\n".join(f"• <b>{html.escape(e['node']['name']['full'])}</b> ({e['role']})" for e in (m.get("characters") or {}).get("edges", [])) or "No cast listed."
            await query.message.edit_caption(caption=f"👥 <b>Main Cast:</b>\n\n{cast[:900]}", reply_markup=_media_markup(m, skey, idx, sub_view=True), parse_mode="HTML")
        elif act == "rec":
            recs = "\n".join(f"• {html.escape(n['mediaRecommendation']['title'].get('english') or n['mediaRecommendation']['title'].get('romaji'))} (⭐ {n['mediaRecommendation'].get('averageScore', '?')}%)" for n in (m.get("recommendations") or {}).get("nodes", []) if n.get("mediaRecommendation")) or "No recommendations."
            await query.message.edit_caption(caption=f"🔁 <b>Recommended Similar:</b>\n\n{recs[:900]}", reply_markup=_media_markup(m, skey, idx, sub_view=True), parse_mode="HTML")

    elif d.startswith("ch_"):
        _, act, ckey, idx_s = d.split("_"); idx = int(idx_s); chars = CHAR_CACHE.get(ckey, ([], 0))[0]
        if not chars: return await query.answer("Expired!", show_alert=True)
        c = chars[idx]
        if act in ("next", "back"):
            await query.message.edit_caption(caption=_char_caption(c), reply_markup=_char_markup(c, ckey, idx), parse_mode="HTML")
        elif act == "bio":
            bio = _clean_al_desc(c.get("description"))[:920]
            await query.message.edit_caption(caption=f"📖 <b>{html.escape(c['name']['full'])}:</b>\n\n{bio}", reply_markup=_char_markup(c, ckey, idx, sub=True), parse_mode="HTML")
        elif act == "med":
            shows = "\n".join(f"• <b>{html.escape(n['title'].get('english') or n['title'].get('romaji') or '')}</b> ({n.get('format') or '?'})" for n in (c.get("media") or {}).get("nodes", [])) or "None."
            await query.message.edit_caption(caption=f"📺 <b>{html.escape(c['name']['full'])} Appearances:</b>\n\n{shows[:900]}", reply_markup=_char_markup(c, ckey, idx, sub=True), parse_mode="HTML")

    elif d.startswith("alu_"):
        _, act, uname = d.split("_", 2); u = AL_USER_CACHE.get(uname)
        if not u: return await query.answer("Expired!", show_alert=True)
        if act == "back":
            await query.message.edit_caption(caption=_al_user_cap(u), reply_markup=_al_user_markup(u), parse_mode="HTML")
        elif act == "ani":
            items = "\n".join(f"• {html.escape(n['title'].get('english') or n['title'].get('romaji'))}" for n in u["favourites"]["anime"]["nodes"]) or "None"
            await query.message.edit_caption(caption=f"🎬 <b>{html.escape(uname)}'s Favorite Anime:</b>\n\n{items[:900]}", reply_markup=_al_user_markup(u, sub=True), parse_mode="HTML")
        else:
            items = "\n".join(f"• {html.escape(n['name']['full'])}" for n in u["favourites"]["characters"]["nodes"]) or "None"
            await query.message.edit_caption(caption=f"🌸 <b>{html.escape(uname)}'s Favorite Characters:</b>\n\n{items[:900]}", reply_markup=_al_user_markup(u, sub=True), parse_mode="HTML")

    await query.answer()