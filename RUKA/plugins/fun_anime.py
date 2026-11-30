import os, re, time, html, random, aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from RUKA.utils.db import set_bot_config, get_bot_config

router = Router()
MEDIA_CACHE: dict[int, dict] = {}
SEARCH_CACHE: dict[str, list[dict]] = {}
CHAR_CACHE: dict[str, list[dict]] = {}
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


def _media_card(m: dict, skey: str = None, idx: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    mid = m["id"]
    MEDIA_CACHE[mid] = m
    title = html.escape(m["title"].get("english") or m["title"].get("romaji") or "Unknown")
    native = html.escape(m["title"].get("native") or "")
    fmt = m.get("format") or "?"
    src = (m.get("source") or "?").replace("_", " ").title()
    score = f"{m.get('averageScore') or 'N/A'}%"
    dur = f"{m.get('duration') or '?'} min"
    eps = m.get("episodes") or m.get("chapters") or "?"
    unit = "eps" if m.get("type") == "ANIME" else "chs"
    genres = ", ".join(m.get("genres", [])[:4]) or "Anime"
    tags = ", ".join(t["name"] for t in m.get("tags", [])[:4]) or "None"
    studios = ", ".join(s["name"] for s in m.get("studios", {}).get("nodes", [])[:2]) or "Unknown"
    sequel = next((e["node"] for e in m.get("relations", {}).get("edges", []) if e.get("relationType") == "SEQUEL"), None)

    cap = (
        f"🌸 <b>{title}</b>\n<i>{native}</i>\n\n"
        f"📌 <b>Format:</b> <code>{fmt}</code> • <b>Source:</b> <code>{src}</code>\n"
        f"🏢 <b>Studio:</b> <code>{html.escape(studios)}</code>\n"
        f"⭐ <b>Score:</b> <code>{score}</code> • ⏱️ <code>{dur}</code>\n"
        f"📺 <b>Status:</b> <code>{m.get('status', '?')}</code> ({eps} {unit})\n"
        f"🎭 <b>Genres:</b> <i>{html.escape(genres)}</i>\n"
        f"🏷️ <b>Tags:</b> <i>{html.escape(tags)}</i>"
    )
    rows = []
    r1 = [InlineKeyboardButton(text="🔗 AniList", url=m["siteUrl"], style="primary")]
    if (tr := m.get("trailer")) and tr.get("site") == "youtube" and tr.get("id"):
        r1.insert(0, InlineKeyboardButton(text="🎬 Trailer", url=f"https://youtu.be/{tr['id']}", style="danger"))
    rows.append(r1)
    rows.append([
        InlineKeyboardButton(text="📖 Synopsis", callback_data=f"al_syn_{mid}", style="success"),
        InlineKeyboardButton(text="👥 Cast", callback_data=f"al_cast_{mid}", style="primary"),
        InlineKeyboardButton(text="🔁 Similar", callback_data=f"al_rec_{mid}", style="danger"),
    ])
    extra = []
    if sequel:
        extra.append(InlineKeyboardButton(text="⏭️ Sequel", callback_data=f"al_load_{sequel['id']}", style="success"))
    if skey and len(SEARCH_CACHE.get(skey, [])) > 1:
        nxt = (idx + 1) % len(SEARCH_CACHE[skey])
        extra.append(InlineKeyboardButton(text="➡️ Next Match", callback_data=f"al_next_{skey}_{nxt}", style="primary"))
    if extra: rows.append(extra)
    return cap, InlineKeyboardMarkup(inline_keyboard=rows)


MEDIA_GQL = """
query ($search: String, $type: MediaType, $id: Int) {
  Page(page: 1, perPage: 5) {
    media(search: $search, id: $id, type: $type, sort: SEARCH_MATCH) {
      id type format source status episodes chapters duration averageScore siteUrl
      title { romaji english native } genres
      tags { name } studios(isMain: true) { nodes { name } }
      trailer { id site } coverImage { extraLarge } bannerImage
      description(asHtml: false)
      characters(perPage: 6, sort: ROLE) { edges { role node { name { full } } } }
      recommendations(perPage: 5, sort: RATING_DESC) { nodes { mediaRecommendation { title { english romaji } averageScore } } }
      relations { edges { relationType node { id title { english romaji } } } }
    }
  }
}"""


# --- 1. /anime & /manga ---
@router.message(Command("anime", "manga", prefix="/!"))
async def media_search(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply(f"🔍 Example: `/{cmd} Blade Dance`")
    mtype = "ANIME" if cmd == "anime" else "MANGA"
    items = (await _anilist(MEDIA_GQL, {"search": p[1], "type": mtype})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply(f"❌ No {cmd} found for `{p[1]}`!")
    skey = str(message.message_id); SEARCH_CACHE[skey] = items
    cap, btns = _media_card(items[0], skey, 0)
    pic = items[0].get("bannerImage") or items[0]["coverImage"]["extraLarge"]
    await message.reply_photo(pic, caption=cap, reply_markup=btns, parse_mode="HTML")


# --- 2. /character & /staff ---
def _char_card(c: dict, ckey: str, idx: int) -> tuple[str, InlineKeyboardMarkup]:
    shows = ", ".join((n["title"].get("english") or n["title"].get("romaji") or "") for n in c.get("media", {}).get("nodes", []))
    vas = ", ".join(va["name"]["full"] for e in c.get("media", {}).get("edges", []) for va in e.get("voiceActors", [])[:1]) or "Unknown"
    clean_desc = _clean_al_desc(c.get("description"))
    short_desc = clean_desc[:360] + ("..." if len(clean_desc) > 360 else "")
    cap = (
        f"🌸 <b>{html.escape(c['name']['full'])}</b> (<i>{html.escape(c['name'].get('native') or '')}</i>)\n"
        f"👤 <b>Gender:</b> <code>{c.get('gender') or '?'}</code> | 🎂 <b>Age:</b> <code>{c.get('age') or '?'}</code>\n"
        f"💖 <b>Favorites:</b> <code>{c.get('favourites', 0)}</code>\n"
        f"🎙️ <b>Voice Actor:</b> <code>{html.escape(vas)}</code>\n"
        f"📺 <b>Series:</b> <i>{html.escape(shows or 'Anime')}</i>\n\n{short_desc}"
    )
    rows = [[
        InlineKeyboardButton(text="🔗 AniList", url=c["siteUrl"], style="primary"),
        InlineKeyboardButton(text="📖 Full Bio", callback_data=f"ch_bio_{ckey}_{idx}", style="success"),
    ]]
    if len(CHAR_CACHE.get(ckey, [])) > 1:
        nxt = (idx + 1) % len(CHAR_CACHE[ckey])
        rows.append([InlineKeyboardButton(text="➡️ Next Character", callback_data=f"ch_next_{ckey}_{nxt}", style="primary")])
    return cap, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("character", "char", "animechar", prefix="/!"))
async def char_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("🔍 Example: `/character Gojo`")
    gql = """
    query ($s: String) {
      Page(page: 1, perPage: 5) {
        characters(search: $s, sort: SEARCH_MATCH) {
          name { full native } gender age favourites description(asHtml: false)
          image { large } siteUrl
          media(perPage: 2, sort: POPULARITY_DESC) {
            nodes { title { english romaji } }
            edges { voiceActors(language: JAPANESE) { name { full } } }
          }
        }
      }
    }"""
    chars = (await _anilist(gql, {"s": p[1]})).get("data", {}).get("Page", {}).get("characters", [])
    if not chars: return await message.reply("❌ Character not found!")
    ckey = str(message.message_id); CHAR_CACHE[ckey] = chars
    cap, btns = _char_card(chars[0], ckey, 0)
    await message.reply_photo(chars[0]["image"]["large"], caption=cap, reply_markup=btns, parse_mode="HTML")


@router.message(Command("staff", "seiyuu", prefix="/!"))
async def staff_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("🎙️ Example: `/staff Yuuichi Nakamura`")
    gql = """
    query ($s: String) {
      Staff(search: $s) {
        name { full native } languageV2 favourites image { large } siteUrl
        staffMedia(perPage: 5, sort: POPULARITY_DESC) { nodes { title { english romaji } } }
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


# --- 3. ANILIST ACCOUNT SYNC, /compare & /nextep ---
@router.message(Command("setanilist", prefix="/!"))
async def set_anilist_cmd(message: Message):
    p = message.text.split()
    if len(p) < 2:
        auth_url = f"https://anilist.co/api/v2/oauth/authorize?client_id={ANILIST_CLIENT_ID}&response_type=token" if ANILIST_CLIENT_ID else "https://anilist.co/login"
        btns = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Open AniList Website", url=auth_url, style="primary")],
        ])
        return await message.reply(
            "🔗 **Link Your AniList Account**\n\n"
            "Tap the button below to check your AniList username, then link it instantly with:\n"
            "`/setanilist <your_username>`",
            reply_markup=btns
        )
    u = (await _anilist("query ($n: String) { User(name: $n) { name } }", {"n": p[1]})).get("data", {}).get("User")
    if not u: return await message.reply(f"❌ AniList user `{p[1]}` not found!")
    await set_bot_config(f"anilist_{message.from_user.id}", u["name"])
    await message.reply(f"✅ Linked to AniList **`{u['name']}`**! Try `/myanilist`, `/watching`, `/nextep`, or `/compare`.")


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
        favourites { anime(perPage: 5) { nodes { title { english romaji } } } characters(perPage: 5) { nodes { name { full } } } }
      }
    }"""
    u = (await _anilist(gql, {"n": uname})).get("data", {}).get("User")
    if not u: return await message.reply("❌ AniList profile not found!")
    AL_USER_CACHE[u["name"]] = u
    an, mg = u["statistics"]["anime"], u["statistics"]["manga"]
    days = round(an["minutesWatched"] / 1440, 1)
    cap = (
        f"📊 <b>AniList Profile: {html.escape(u['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{an['count']}</code> | <b>Eps:</b> <code>{an['episodesWatched']}</code>\n"
        f"⏱️ <b>Days Watched:</b> <code>{days}d</code> | ⭐ <b>Mean:</b> <code>{an['meanScore']}%</code>\n"
        f"📖 <b>Manga:</b> <code>{mg['count']}</code> | <b>Chapters:</b> <code>{mg['chaptersRead']}</code>"
    )
    btns = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Fav Anime", callback_data=f"alu_ani_{u['name']}", style="primary"),
         InlineKeyboardButton(text="🌸 Fav Chars", callback_data=f"alu_chr_{u['name']}", style="success")],
        [InlineKeyboardButton(text="🔗 Open AniList", url=u["siteUrl"], style="primary")],
    ])
    await message.reply_photo(u["avatar"]["large"], caption=cap, reply_markup=btns, parse_mode="HTML")


@router.message(Command("compare", prefix="/!"))
async def compare_anilist(message: Message):
    p = message.text.split()
    u1_name = await get_bot_config(f"anilist_{message.from_user.id}")
    if len(p) >= 3: u1_name, u2_name = p[1], p[2]
    elif len(p) == 2 and u1_name: u2_name = p[1]
    elif message.reply_to_message and u1_name:
        u2_name = await get_bot_config(f"anilist_{message.reply_to_message.from_user.id}")
        if not u2_name: return await message.reply("❌ That user hasn't linked their AniList yet!")
    else:
        return await message.reply("Usage: `/compare <user1> <user2>` or link yours with `/setanilist` and run `/compare <friend>`!")

    gql = "query ($n:String){User(name:$n){name statistics{anime{count episodesWatched minutesWatched meanScore}}}}"
    d1 = (await _anilist(gql, {"n": u1_name})).get("data", {}).get("User")
    d2 = (await _anilist(gql, {"n": u2_name})).get("data", {}).get("User")
    if not d1 or not d2: return await message.reply("❌ One or both AniList users not found!")
    a1, a2 = d1["statistics"]["anime"], d2["statistics"]["anime"]
    await message.reply(
        f"⚔️ <b>AniList Battle: {html.escape(d1['name'])} vs {html.escape(d2['name'])}</b>\n\n"
        f"🎬 <b>Anime:</b> <code>{a1['count']}</code> vs <code>{a2['count']}</code>\n"
        f"📺 <b>Episodes:</b> <code>{a1['episodesWatched']}</code> vs <code>{a2['episodesWatched']}</code>\n"
        f"⏱️ <b>Days:</b> <code>{round(a1['minutesWatched']/1440,1)}d</code> vs <code>{round(a2['minutesWatched']/1440,1)}d</code>\n"
        f"⭐ <b>Mean Score:</b> <code>{a1['meanScore']}%</code> vs <code>{a2['meanScore']}%</code>",
        parse_mode="HTML"
    )


@router.message(Command("watching", "watchlist", "nextep", prefix="/!"))
async def watching_cmd(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    p = message.text.split()
    uname = p[1] if len(p) > 1 else await get_bot_config(f"anilist_{message.from_user.id}")
    if not uname: return await message.reply("❌ Link your account first with `/setanilist <username>`!")
    gql = """
    query ($n: String) {
      MediaListCollection(userName: $n, type: ANIME, status: CURRENT) {
        lists { entries { progress media { title { english romaji } episodes nextAiringEpisode { episode timeUntilAiring } } } }
      }
    }"""
    lists = (await _anilist(gql, {"n": uname})).get("data", {}).get("MediaListCollection", {}).get("lists", [])
    entries = [e for l in lists for e in l.get("entries", [])][:12]
    if not entries: return await message.reply(f"📺 `{uname}` is not watching any anime right now.")
    if cmd == "nextep":
        lines = [f"⏳ <b>Upcoming Episodes for {html.escape(uname)}:</b>\n"]
        for e in entries:
            nxt = e["media"].get("nextAiringEpisode")
            if nxt:
                t = html.escape(e["media"]["title"].get("english") or e["media"]["title"].get("romaji"))
                d, r = divmod(nxt["timeUntilAiring"], 86400); h = r // 3600
                lines.append(f"• <b>{t}</b> Ep {nxt['episode']} — <code>{d}d {h}h</code>")
        return await message.reply("\n".join(lines) if len(lines) > 1 else "📅 None of your current shows have upcoming episodes.", parse_mode="HTML")

    lines = [f"📺 <b>{html.escape(uname)} is Currently Watching:</b>\n"]
    for e in entries:
        t = html.escape(e["media"]["title"].get("english") or e["media"]["title"].get("romaji"))
        lines.append(f"• <b>{t}</b> — Ep <code>{e['progress']}/{e['media'].get('episodes') or '?'}</code>")
    await message.reply("\n".join(lines), parse_mode="HTML")


# --- 4. TOP, SEASON, AIRING, SCHEDULE, STUDIO, RANDOM & QUOTE ---
@router.message(Command("topanime", "topmanga", prefix="/!"))
async def top_media(message: Message):
    mtype = "ANIME" if "anime" in message.text.split()[0].lower() else "MANGA"
    items = (await _anilist("query ($t: MediaType) { Page(page:1, perPage:10) { media(sort: TRENDING_DESC, type: $t) { title { romaji english } averageScore } } }", {"t": mtype})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ Failed to fetch list.")
    lines = [f"🔥 <b>Top 10 Trending {mtype.title()}:</b>\n"] + [f"<b>{i}.</b> {html.escape(m['title'].get('english') or m['title'].get('romaji'))} — ⭐ <code>{m.get('averageScore', '?')}%</code>" for i, m in enumerate(items, 1)]
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("season", prefix="/!"))
async def season_cmd(message: Message):
    p = message.text.split()
    seasons = ("WINTER", "SPRING", "SUMMER", "FALL")
    month = time.gmtime().tm_mon
    cur_s = seasons[0 if month <= 3 else (1 if month <= 6 else (2 if month <= 9 else 3))]
    season = p[1].upper() if len(p) > 1 and p[1].upper() in seasons else cur_s
    year = int(p[2]) if len(p) > 2 and p[2].isdigit() else time.gmtime().tm_year
    items = (await _anilist("query ($s:MediaSeason,$y:Int){Page(page:1,perPage:10){media(season:$s,seasonYear:$y,type:ANIME,sort:POPULARITY_DESC){title{english romaji}averageScore}}}", {"s": season, "y": year})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ No seasonal anime found.")
    lines = [f"🗓️ <b>{season.title()} {year} Top Anime:</b>\n"] + [f"<b>{i}.</b> {html.escape(m['title'].get('english') or m['title'].get('romaji'))} — ⭐ <code>{m.get('averageScore', '?')}%</code>" for i, m in enumerate(items, 1)]
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("airing", "schedule", "studio", "randomanime", "quote", prefix="/!"))
async def extra_al_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "quote":
        return await message.reply(f"💬 {random.choice(QUOTES)}", parse_mode=None)
    if cmd == "randomanime":
        items = (await _anilist("query { Page(page:1, perPage:40) { media(sort: POPULARITY_DESC, type: ANIME) { title { english romaji } averageScore } } }")).get("data", {}).get("Page", {}).get("media", [])
        if not items: return await message.reply("❌ Error.")
        ch = random.choice(items)
        t_clean = html.escape(ch["title"].get("english") or ch["title"].get("romaji"))
        return await message.reply(f"🎲 <b>Ruka's Pick:</b> <code>{t_clean}</code> (⭐ {ch.get('averageScore', '?')}%)", parse_mode="HTML")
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
        t_clean = html.escape(m["title"].get("english") or m["title"].get("romaji"))
        return await message.reply(f"⏳ <b>{t_clean}</b>\nEp <b>{m['nextAiringEpisode']['episode']}</b> in <code>{d}d {h}h {r//60}m</code>", parse_mode="HTML")
    st = (await _anilist("query ($s:String){Studio(search:$s){name favourites siteUrl media(perPage:6,sort:POPULARITY_DESC){nodes{title{english romaji}averageScore}}}}", {"s": p[1]})).get("data", {}).get("Studio")
    if not st: return await message.reply("❌ Studio not found!")
    works = "\n".join(f"• {html.escape(n['title'].get('english') or n['title'].get('romaji'))} (⭐ {n.get('averageScore', '?')}%)" for n in st["media"]["nodes"])
    await message.reply(f"🏢 <b>{html.escape(st['name'])}</b> (💖 {st['favourites']})\n\n{works}\n🔗 <a href='{st['siteUrl']}'>AniList</a>", parse_mode="HTML", disable_web_page_preview=True)


# --- 5. INTERACTIVE CALLBACKS ---
@router.callback_query(F.data.startswith(("al_", "ch_", "alu_")))
async def anilist_callbacks(query: CallbackQuery):
    d = query.data
    if d.startswith("al_"):
        parts = d.split("_"); act = parts[1]
        if act == "next":
            skey, idx = parts[2], int(parts[3]); items = SEARCH_CACHE.get(skey, [])
            if not items: return await query.answer("Search expired!", show_alert=True)
            cap, btns = _media_card(items[idx], skey, idx)
            await query.message.edit_caption(caption=cap, reply_markup=btns, parse_mode="HTML")
        elif act == "load":
            m = (await _anilist(MEDIA_GQL, {"id": int(parts[2])})).get("data", {}).get("Page", {}).get("media", [])
            if not m: return await query.answer("Not found!", show_alert=True)
            cap, btns = _media_card(m[0])
            await query.message.reply_photo(m[0].get("bannerImage") or m[0]["coverImage"]["extraLarge"], caption=cap, reply_markup=btns, parse_mode="HTML")
        else:
            m = MEDIA_CACHE.get(int(parts[2]))
            if not m: return await query.answer("Expired!", show_alert=True)
            if act == "syn":
                await query.message.reply(f"📖 <b>Synopsis:</b>\n\n{_clean_al_desc(m.get('description'))[:1500]}", parse_mode="HTML")
            elif act == "cast":
                cast = "\n".join(f"• <b>{html.escape(e['node']['name']['full'])}</b> ({e['role']})" for e in m.get("characters", {}).get("edges", [])) or "No cast listed."
                await query.message.reply(f"👥 <b>Main Cast:</b>\n{cast}", parse_mode="HTML")
            elif act == "rec":
                recs = "\n".join(f"• {html.escape(n['mediaRecommendation']['title'].get('english') or n['mediaRecommendation']['title'].get('romaji'))} (⭐ {n['mediaRecommendation'].get('averageScore', '?')}%)" for n in m.get("recommendations", {}).get("nodes", []) if n.get("mediaRecommendation")) or "No recommendations."
                await query.message.reply(f"🔁 <b>Recommended Similar Anime:</b>\n{recs}", parse_mode="HTML")
    elif d.startswith("ch_"):
        _, act, ckey, idx_s = d.split("_"); idx = int(idx_s); chars = CHAR_CACHE.get(ckey, [])
        if not chars: return await query.answer("Expired!", show_alert=True)
        if act == "next":
            cap, btns = _char_card(chars[idx], ckey, idx)
            await query.message.edit_caption(caption=cap, reply_markup=btns, parse_mode="HTML")
        else:
            await query.message.reply(f"📖 <b>{html.escape(chars[idx]['name']['full'])} — Bio:</b>\n\n{_clean_al_desc(chars[idx].get('description'))[:1800]}", parse_mode="HTML")
    elif d.startswith("alu_"):
        _, act, uname = d.split("_", 2); u = AL_USER_CACHE.get(uname)
        if not u: return await query.answer("Expired!", show_alert=True)
        if act == "ani":
            items = "\n".join(f"• {html.escape(n['title'].get('english') or n['title'].get('romaji'))}" for n in u["favourites"]["anime"]["nodes"]) or "None"
            await query.message.reply(f"🎬 <b>{html.escape(uname)}'s Favorite Anime:</b>\n{items}", parse_mode="HTML")
        else:
            items = "\n".join(f"• {html.escape(n['name']['full'])}" for n in u["favourites"]["characters"]["nodes"]) or "None"
            await query.message.reply(f"🌸 <b>{html.escape(uname)}'s Favorite Characters:</b>\n{items}", parse_mode="HTML")
    await query.answer()