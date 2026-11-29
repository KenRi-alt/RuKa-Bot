import time, html, random, aiohttp
from io import BytesIO
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message, BufferedInputFile
from RUKA.utils.image_gen import generate_4k_anime_card

router = Router()


async def _anilist(gql: str, variables: dict = None):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post("https://graphql.anilist.co", json={"query": gql, "variables": variables or {}}, timeout=12) as r:
                if r.status == 200: return await r.json()
    except Exception: pass
    return {}


async def _fetch_bytes(url: str) -> BytesIO | None:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=15) as r:
                if r.status == 200: d = BytesIO(await r.read()); d.seek(0); return d
    except Exception: pass
    return None


# 1 & 2: /anime & /manga (4K AniList Cards)
@router.message(Command("anime", "manga", prefix="/!"))
async def media_search(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply(f"🔍 Example: `/{cmd} Jujutsu Kaisen`")
    mtype = "ANIME" if cmd == "anime" else "MANGA"
    gql = """
    query ($search: String, $type: MediaType) {
      Media(search: $search, type: $type) {
        title { romaji english } averageScore genres status episodes chapters
        coverImage { extraLarge } siteUrl
      }
    }"""
    res = await _anilist(gql, {"search": p[1], "type": mtype})
    m = res.get("data", {}).get("Media")
    if not m: return await message.reply(f"❌ No {cmd} found for `{p[1]}`!")

    title = m["title"].get("english") or m["title"].get("romaji")
    score = f"{m.get('averageScore', 'N/A')}%"
    genres = ", ".join(m.get("genres", [])[:3]) or mtype.title()
    status = m.get("status", "UNKNOWN")
    count_txt = f"Eps: {m.get('episodes') or '?'}" if mtype == "ANIME" else f"Chs: {m.get('chapters') or '?'}"
    cover = await _fetch_bytes(m["coverImage"]["extraLarge"])

    if cover:
        img = generate_4k_anime_card(title, score, genres, status, cover)
        await message.reply_photo(
            BufferedInputFile(img.getvalue(), filename="media.jpg"),
            caption=f"🎬 <b>{html.escape(title)}</b>\n⭐ Score: <code>{score}</code> | 📺 <code>{status}</code> | {count_txt}\n🔗 <a href='{m['siteUrl']}'>View on AniList</a>",
            parse_mode="HTML"
        )
    else:
        await message.reply(f"🎬 <b>{html.escape(title)}</b> | ⭐ {score} | {status}", parse_mode="HTML")


# 3: /character <name> (alias /animechar)
@router.message(Command("character", "char", "animechar", prefix="/!"))
async def char_search(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("🔍 Example: `/character Satoru Gojo`")
    gql = """
    query ($search: String) {
      Character(search: $search) {
        name { full native } gender age favourites
        description(asHtml: false) image { large } siteUrl
        media(perPage: 2, sort: POPULARITY_DESC) { nodes { title { english romaji } } }
      }
    }"""
    res = await _anilist(gql, {"search": p[1]})
    c = res.get("data", {}).get("Character")
    if not c: return await message.reply("❌ Character not found on AniList!")

    shows = ", ".join((n["title"].get("english") or n["title"].get("romaji") or "") for n in c.get("media", {}).get("nodes", []))
    desc = (c.get("description") or "No bio available.").replace("~!", "").replace("!~", "")[:260]
    cap = (
        f"🌸 <b>{html.escape(c['name']['full'])}</b> ({html.escape(c['name'].get('native') or '')})\n"
        f"👤 Gender: <code>{c.get('gender') or '?'}</code> | 💖 Favorites: <code>{c.get('favourites', 0)}</code>\n"
        f"📺 Appears in: <i>{html.escape(shows or 'Anime')}</i>\n\n"
        f"{html.escape(desc)}...\n🔗 <a href='{c['siteUrl']}'>AniList Profile</a>"
    )
    await message.reply_photo(c["image"]["large"], caption=cap, parse_mode="HTML")


# 4 & 5: /topanime & /topmanga
@router.message(Command("topanime", "topmanga", prefix="/!"))
async def top_media(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    mtype = "ANIME" if cmd == "topanime" else "MANGA"
    gql = "query ($type: MediaType) { Page(page: 1, perPage: 10) { media(sort: TRENDING_DESC, type: $type) { title { romaji english } averageScore } } }"
    items = (await _anilist(gql, {"type": mtype})).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ Could not fetch trending list.")
    lines = [f"🔥 <b>Top 10 Trending {mtype.title()}:</b>\n"]
    for i, m in enumerate(items, 1):
        t = html.escape(m["title"].get("english") or m["title"].get("romaji"))
        lines.append(f"<b>{i}.</b> {t} — ⭐ <code>{m.get('averageScore', 'N/A')}%</code>")
    await message.reply("\n".join(lines), parse_mode="HTML")


# 6: /airing <name>
@router.message(Command("airing", prefix="/!"))
async def airing_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("Usage: `/airing One Piece`")
    gql = "query ($s: String) { Media(search: $s, type: ANIME) { title { romaji english } nextAiringEpisode { episode timeUntilAiring } } }"
    m = (await _anilist(gql, {"s": p[1]})).get("data", {}).get("Media")
    if not m: return await message.reply("❌ Anime not found!")
    nxt = m.get("nextAiringEpisode")
    title = m["title"].get("english") or m["title"].get("romaji")
    if not nxt: return await message.reply(f"📺 **{title}** has no upcoming episode scheduled.")
    secs = nxt["timeUntilAiring"]; d, r = divmod(secs, 86400); h, r = divmod(r, 3600); mn, _ = divmod(r, 60)
    await message.reply(f"⏳ **{title}**\nEpisode **{nxt['episode']}** airs in: `{d}d {h}h {mn}m`!")


# 7: /schedule (Today's Airing Anime!)
@router.message(Command("schedule", prefix="/!"))
async def schedule_cmd(message: Message):
    now = int(time.time())
    gql = """
    query ($s: Int, $e: Int) {
      Page(page: 1, perPage: 10) {
        airingSchedules(airingAt_greater: $s, airingAt_lesser: $e, sort: TIME) {
          episode timeUntilAiring media { title { english romaji } }
        }
      }
    }"""
    items = (await _anilist(gql, {"s": now, "e": now + 86400})).get("data", {}).get("Page", {}).get("airingSchedules", [])
    if not items: return await message.reply("📅 No airing schedule found for the next 24h.")
    lines = ["📅 <b>Airing in the Next 24 Hours:</b>\n"]
    for it in items:
        t = html.escape(it["media"]["title"].get("english") or it["media"]["title"].get("romaji"))
        hrs = it["timeUntilAiring"] // 3600
        lines.append(f"• <b>{t}</b> (Ep {it['episode']}) — in <code>{hrs}h</code>")
    await message.reply("\n".join(lines), parse_mode="HTML")


# 8: /studio <name>
@router.message(Command("studio", prefix="/!"))
async def studio_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2: return await message.reply("Usage: `/studio MAPPA` or `/studio Ufotable`")
    gql = """
    query ($s: String) {
      Studio(search: $s) {
        name favourites siteUrl
        media(perPage: 6, sort: POPULARITY_DESC) { nodes { title { english romaji } averageScore } }
      }
    }"""
    st = (await _anilist(gql, {"s": p[1]})).get("data", {}).get("Studio")
    if not st: return await message.reply("❌ Studio not found!")
    works = "\n".join(f"• {html.escape(n['title'].get('english') or n['title'].get('romaji'))} (⭐ {n.get('averageScore', '?')}%)" for n in st["media"]["nodes"])
    await message.reply(f"🏢 <b>{html.escape(st['name'])}</b> (💖 {st['favourites']} favs)\n\n<b>Top Works:</b>\n{works}\n🔗 <a href='{st['siteUrl']}'>AniList</a>", parse_mode="HTML", disable_web_page_preview=True)


# 9 & 10: /randomanime & /quote
@router.message(Command("randomanime", prefix="/!"))
async def random_anime_cmd(message: Message):
    items = (await _anilist("query { Page(page: 1, perPage: 40) { media(sort: POPULARITY_DESC, type: ANIME) { title { english romaji } averageScore } } }")).get("data", {}).get("Page", {}).get("media", [])
    if not items: return await message.reply("❌ Error fetching recommendations.")
    ch = random.choice(items)
    await message.reply(f"🎲 **Ruka's Pick:** `{ch['title'].get('english') or ch['title'].get('romaji')}` (⭐ {ch.get('averageScore', '?')}%) 🌸")


@router.message(Command("quote", prefix="/!"))
async def anime_quote_cmd(message: Message):
    quotes = [
        "\"A real girlfriend would never let you down!\" — Ruka Sarashina",
        "\"Hard work is worthless for those that don't believe in themselves.\" — Naruto",
        "\"Whatever you lose, you'll find it again.\" — Kenshin",
        "\"Throughout Heaven and Earth, I alone am the honored one.\" — Satoru Gojo",
    ]
    await message.reply(f"💬 {random.choice(quotes)}")