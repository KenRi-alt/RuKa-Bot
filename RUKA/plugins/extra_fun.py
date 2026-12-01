import os
import re
import html
import time
import base64
import random
import hashlib
import asyncio
import urllib.parse
from io import BytesIO
from datetime import datetime, timezone

import aiohttp
from PIL import Image
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InputMediaPhoto,
    InputMediaAnimation,
)

router = Router()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "") or os.getenv("GROK_API_KEY", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
VISION_MODELS = [
    "qwen/qwen3.8-27b",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
]

_HTTP: aiohttp.ClientSession | None = None

MORSE_ENCODE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "!": "-.-.--", "-": "-....-",
    " ": "/",
}
MORSE_DECODE = {v: k for k, v in MORSE_ENCODE.items()}

FALLBACK_FACTS = [
    "Octopuses have three hearts, nine brains, and blue copper-based blood.",
    "Honey never spoils—edible jars over 3,000 years old have been found in Egyptian tombs.",
    "A day on Venus is longer than a full year on Venus.",
    "Bananas are botanically berries, while strawberries are not.",
]

INSULTS = [
    "You're like a software update—nobody wants you right now, and you only show up to ruin the vibe.",
    "I'd explain it to you, {name}, but I left my crayons at home~",
    "You bring everyone so much joy... whenever you finally go AFK.",
    "Even a filler episode has better character development than {name}, baka!",
    "Your brain has two tabs open and both of them are buffering.",
]


async def _session() -> aiohttp.ClientSession:
    global _HTTP
    if _HTTP is None or _HTTP.closed:
        _HTTP = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    return _HTTP


async def _fetch_json(url: str):
    try:
        s = await _session()
        async with s.get(url) as r:
            if r.status == 200:
                return await r.json()
    except Exception:
        pass
    return None


def _cmd_name(message: Message) -> str:
    raw = message.text or message.caption or ""
    return raw.split()[0].lstrip("/!").split("@")[0].lower() if raw else ""


def _get_text(message: Message) -> str | None:
    raw = message.text or message.caption or ""
    p = raw.split(None, 1)
    if len(p) > 1 and p[1].strip():
        return p[1].strip()
    if message.reply_to_message:
        return (message.reply_to_message.text or message.reply_to_message.caption or "").strip() or None
    return None


def _bar(pct: int, length: int = 10) -> str:
    filled = max(0, min(length, round((pct / 100) * length)))
    return "🟩" * filled + "⬜" * (length - filled)


def _daily_seed(*parts) -> random.Random:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    digest = hashlib.sha256(f"{day}:{'|'.join(map(str, parts))}".encode()).hexdigest()
    return random.Random(int(digest[:12], 16))


# ==============================================================================
# 1. /search — AI VISION + ANIME SCENE SCANNER
# ==============================================================================
async def _extract_jpeg_bytes(message: Message) -> tuple[bytes | None, str | None]:
    """Extracts image/frame bytes from photo, sticker, gif, video, or image document."""
    target = message.reply_to_message or message
    file_id = None

    if target.photo:
        file_id = target.photo[-1].file_id
    elif target.sticker:
        if not target.sticker.is_animated and not target.sticker.is_video:
            file_id = target.sticker.file_id
        elif target.sticker.thumbnail:
            file_id = target.sticker.thumbnail.file_id
    elif target.animation:
        file_id = target.animation.thumbnail.file_id if target.animation.thumbnail else None
    elif target.video:
        file_id = target.video.thumbnail.file_id if target.video.thumbnail else None
    elif target.video_note:
        file_id = target.video_note.thumbnail.file_id if target.video_note.thumbnail else None
    elif target.document and (target.document.mime_type or "").startswith("image/"):
        if (target.document.file_size or 0) > 10 * 1024 * 1024:
            return None, "💢 Image is over 10 MB—send a smaller one!"
        file_id = target.document.file_id

    if not file_id:
        return None, "🔍 Reply to a <b>photo, sticker, GIF, video, or image file</b> with <code>/search</code>!"

    try:
        f = await message.bot.get_file(file_id)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        buf.seek(0)
        img = Image.open(buf).convert("RGB")
        img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue(), None
    except Exception:
        return None, "💢 Couldn't read that media—try a clearer photo or sticker!"


async def _scan_vision(jpg: bytes, user_prompt: str = "") -> str | None:
    if not GROQ_API_KEY:
        return None
    b64 = base64.b64encode(jpg).decode("ascii")
    prompt = (
        f"User question: {user_prompt}\nAnswer concisely based on the image."
        if user_prompt else
        "Analyze this image clearly and concisely. Identify:\n"
        "1. What is shown (object, scene, meme, art, or person).\n"
        "2. Who is in it or what anime/game/series/brand it's from (if recognizable; don't guess wildly if unsure).\n"
        "3. Any important visible text.\n"
        "Keep it under 120 words, plain text without markdown."
    )
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    s = await _session()
    for model in VISION_MODELS:
        try:
            payload = {
                "model": model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }],
                "temperature": 0.3,
                "max_completion_tokens": 300,
            }
            async with s.post(GROQ_URL, headers=headers, json=payload) as r:
                if r.status == 200:
                    data = await r.json()
                    txt = (data["choices"][0]["message"].get("content") or "").strip()
                    if txt:
                        return txt
        except Exception:
            continue
    return None


async def _scan_tracemoe(jpg: bytes) -> dict | None:
    try:
        form = aiohttp.FormData()
        form.add_field("image", jpg, filename="scan.jpg", content_type="image/jpeg")
        s = await _session()
        async with s.post("https://api.trace.moe/search?cutBorders&anilistInfo", data=form) as r:
            if r.status != 200:
                return None
            data = await r.json()
            res = (data.get("result") or [])
            if not res:
                return None
            top = res[0]
            if float(top.get("similarity") or 0) < 0.87:
                return None
            return top
    except Exception:
        return None


@router.message(Command("search", "scan", "sauce", prefix="/!"))
async def search_media_cmd(message: Message):
    jpg, err = await _extract_jpeg_bytes(message)
    if err:
        return await message.reply(err, parse_mode="HTML")

    raw = message.text or message.caption or ""
    p = raw.split(None, 1)
    user_q = p[1].strip() if len(p) > 1 else ""

    status = await message.reply("🔍 <i>Scanning media...</i>", parse_mode="HTML")
    vision_res, anime_res = await asyncio.gather(
        _scan_vision(jpg, user_q),
        _scan_tracemoe(jpg) if not user_q else asyncio.sleep(0, result=None),
    )

    sections = ["🔍 <b>Ruka Media Scan</b>\n"]
    buttons = []

    if anime_res:
        al = anime_res.get("anilist") or {}
        if isinstance(al, dict):
            t_obj = al.get("title") or {}
            title = html.escape(t_obj.get("english") or t_obj.get("romaji") or anime_res.get("filename") or "Unknown")
            al_id = al.get("id")
        else:
            title = html.escape(str(anime_res.get("filename") or "Unknown"))
            al_id = al if isinstance(al, int) else None

        ep = anime_res.get("episode") or "?"
        ts = int(anime_res.get("from") or 0)
        mm, ss = divmod(ts, 60)
        sim = round(float(anime_res.get("similarity") or 0) * 100, 1)
        sections.append(
            f"🎬 <b>Anime Match ({sim}%):</b>\n"
            f"• <b>Title:</b> {title}\n"
            f"• <b>Episode:</b> <code>{ep}</code> at <code>{mm:02d}:{ss:02d}</code>\n"
        )
        row = []
        if al_id:
            row.append(InlineKeyboardButton(text="🔗 AniList", url=f"https://anilist.co/anime/{al_id}", style="primary"))
        if anime_res.get("video"):
            row.append(InlineKeyboardButton(text="🎞️ Scene Clip", url=anime_res["video"], style="success"))
        if row:
            buttons.append(row)

    if vision_res:
        clean_v = re.sub(r"\*\*(.+?)\*\*", r"\1", vision_res)
        sections.append(f"🧠 <b>Visual Analysis:</b>\n<blockquote>{html.escape(clean_v[:1800])}</blockquote>")
    elif not anime_res:
        sections.append("💢 Couldn't identify this media right now. Make sure <code>GROQ_API_KEY</code> is active or try a clearer frame!")

    buttons.append([InlineKeyboardButton(text="🗑️ Close", callback_data="ef_close", style="danger")])
    await status.edit_text(
        "\n".join(sections),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


# ==============================================================================
# 2. FUN METERS & SHIP (Daily-Seeded + Progress Bars)
# ==============================================================================
@router.message(Command("simprate", "iq", "waifurate", "luck", "power", "love", "ship", prefix="/!"))
async def meter_cmds(message: Message):
    cmd = _cmd_name(message)
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    name = html.escape(t.full_name or "User")

    if cmd in ("love", "ship"):
        p = message.text.split(None, 2)
        if len(p) >= 3:
            n1, n2 = html.escape(p[1]), html.escape(p[2])
        elif message.reply_to_message and message.reply_to_message.from_user:
            n1 = html.escape(message.from_user.first_name)
            n2 = html.escape(message.reply_to_message.from_user.first_name)
        elif len(p) == 2:
            n1, n2 = html.escape(message.from_user.first_name), html.escape(p[1])
        else:
            return await message.reply("💘 Usage: <code>/love Name1 Name2</code> or reply to someone!", parse_mode="HTML")

        pair = sorted([n1.lower(), n2.lower()])
        pct = _daily_seed("love", pair[0], pair[1]).randint(1, 100)
        verdict = (
            "Soulmates! 💍" if pct >= 85 else
            "Sparks are flying! 💓" if pct >= 60 else
            "Cute potential~ 🌸" if pct >= 35 else
            "Just friends... for now! 😅"
        )
        return await message.reply(
            f"💘 <b>Love Compatibility</b>\n\n"
            f"<b>{n1}</b> ❤️ <b>{n2}</b>\n"
            f"{_bar(pct)} <b>{pct}%</b>\n"
            f"<i>{verdict}</i>",
            parse_mode="HTML",
        )

    rng = _daily_seed(cmd, t.id)
    if cmd == "simprate":
        val = rng.randint(0, 100)
        return await message.reply(f"🥺 <b>{name}</b> Simp Level:\n{_bar(val)} <code>{val}%</code>", parse_mode="HTML")
    if cmd == "waifurate":
        val = rng.randint(1, 100)
        return await message.reply(f"🌸 <b>{name}</b> Waifu Rating:\n{_bar(val)} <code>{val}/100</code>", parse_mode="HTML")
    if cmd == "luck":
        val = rng.randint(1, 100)
        return await message.reply(f"🍀 <b>{name}</b> Today's Luck:\n{_bar(val)} <code>{val}%</code>", parse_mode="HTML")
    if cmd == "iq":
        val = rng.randint(55, 195)
        tag = "Genius! 🧠" if val >= 140 else ("Sharp~ ✨" if val >= 105 else "Head empty, vibes only 💫")
        return await message.reply(f"🧠 <b>{name}</b>'s IQ today is <code>{val}</code> — <i>{tag}</i>", parse_mode="HTML")

    val = rng.randint(1500, 99999)
    await message.reply(f"⚡ <b>{name}</b>'s Power Level: <code>{val:,}</code>!", parse_mode="HTML")


# ==============================================================================
# 3. TEXT STYLERS + MEDIA SPOILER + MORSE AUTO-DECODE
# ==============================================================================
@router.message(Command("spoiler", "mock", "reverse", "vapor", "morse", "tiny", "clap", "count", prefix="/!"))
async def text_stylers(message: Message):
    cmd = _cmd_name(message)

    # Native blurred spoiler when replying /spoiler to media!
    if cmd == "spoiler" and message.reply_to_message and not _get_text(message):
        r = message.reply_to_message
        if r.photo:
            return await message.reply_photo(r.photo[-1].file_id, caption=r.caption, has_spoiler=True)
        if r.video:
            return await message.reply_video(r.video.file_id, caption=r.caption, has_spoiler=True)
        if r.animation:
            return await message.reply_animation(r.animation.file_id, caption=r.caption, has_spoiler=True)

    text = _get_text(message)
    if not text:
        return await message.reply(f"🌸 Give me text or reply to a message for <code>/{cmd}</code>!", parse_mode="HTML")

    if cmd == "spoiler":
        return await message.reply(f"<tg-spoiler>{html.escape(text[:3900])}</tg-spoiler>", parse_mode="HTML")
    if cmd == "mock":
        out = "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text))
        return await message.reply(html.escape(out[:4000]), parse_mode="HTML")
    if cmd == "reverse":
        return await message.reply(html.escape(text[::-1][:4000]), parse_mode="HTML")
    if cmd == "vapor":
        return await message.reply(html.escape(" ".join(text)[:4000]), parse_mode="HTML")
    if cmd == "clap":
        words = text.split()
        out = f"👏 {words[0]} 👏" if len(words) == 1 else " 👏 ".join(words)
        return await message.reply(html.escape(out[:4000]), parse_mode="HTML")
    if cmd == "tiny":
        trans = str.maketrans(
            "abcdefghijklmnopqrstuvwxyz0123456789",
            "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ⁰¹²³⁴⁵⁶⁷⁸⁹",
        )
        return await message.reply(html.escape(text.lower().translate(trans)[:4000]), parse_mode="HTML")
    if cmd == "count":
        words = len(text.split())
        chars = len(text)
        no_sp = len(text.replace(" ", "").replace("\n", ""))
        lines = text.count("\n") + 1
        sents = len([x for x in re.split(r"[.!?]+", text) if x.strip()])
        read_s = max(1, round((words / 200) * 60))
        return await message.reply(
            f"📊 <b>Text Analysis</b>\n\n"
            f"• <b>Words:</b> <code>{words}</code>\n"
            f"• <b>Characters:</b> <code>{chars}</code> (<i>{no_sp} no spaces</i>)\n"
            f"• <b>Lines:</b> <code>{lines}</code> • <b>Sentences:</b> <code>{sents}</code>\n"
            f"• <b>Est. Read Time:</b> <code>{read_s}s</code>",
            parse_mode="HTML",
        )

    # /morse — auto-decode if input looks like Morse, otherwise encode!
    if re.fullmatch(r"[.\-\s/]+", text.strip()):
        decoded_words = []
        for w in text.strip().split("/"):
            decoded_words.append("".join(MORSE_DECODE.get(ch, "?") for ch in w.split()))
        return await message.reply(f"📡 <b>Decoded Morse:</b>\n<code>{html.escape(' '.join(decoded_words))}</code>", parse_mode="HTML")

    encoded = " ".join(MORSE_ENCODE.get(c.upper(), c) for c in text)
    await message.reply(f"📡 <b>Morse Code:</b>\n<code>{html.escape(encoded[:3900])}</code>", parse_mode="HTML")


# ==============================================================================
# 4. POLLS, DECISIONS, DICTIONARY & LIVE FUN APIS
# ==============================================================================
@router.message(Command("poll", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def create_poll(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2 or "|" not in p[1]:
        return await message.reply("📊 Usage: <code>/poll Best girl? | Ruka | Chizuru | Sumi</code>", parse_mode="HTML")
    opts = [x.strip() for x in p[1].split("|") if x.strip()]
    if len(opts) < 3:
        return await message.reply("💢 Give a question + at least 2 options separated by <code>|</code>!", parse_mode="HTML")
    q = opts[0][:300]
    choices = [o[:100] for o in opts[1:11]]
    await message.bot.send_poll(message.chat.id, question=q, options=choices)


@router.message(Command("choose", "decide", "toss", "hugall", "insult", prefix="/!"))
async def quick_fun(message: Message):
    cmd = _cmd_name(message)
    if cmd == "choose":
        p = message.text.split(None, 1)
        if len(p) < 2 or "|" not in p[1]:
            return await message.reply("🌸 Usage: <code>/choose Pizza | Ramen | Sushi</code>", parse_mode="HTML")
        opts = list(dict.fromkeys(x.strip() for x in p[1].split("|") if x.strip()))
        if len(opts) < 2:
            return await message.reply("💢 Give at least 2 valid choices!", parse_mode="HTML")
        return await message.reply(f"💓 <b>Ruka chooses:</b> <code>{html.escape(random.choice(opts))}</code>!", parse_mode="HTML")

    if cmd == "decide":
        ans = random.choice([
            "Yes, 100%! 💓", "Definitely not! 💢", "Maybe~ ask again later 🌸",
            "My heart says YES! ✨", "Don't count on it, baka 😅", "Go for it!! 🔥",
        ])
        return await message.reply(f"🎱 <b>Ruka's Decision:</b> {ans}", parse_mode="HTML")

    if cmd == "toss":
        res = random.choice(["Heads 🟡", "Tails 🔵"])
        btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🪙 Flip Again", callback_data="ef_toss", style="primary")]])
        return await message.reply(f"🪙 Coin landed on: <b>{res}</b>!", reply_markup=btn, parse_mode="HTML")

    if cmd == "hugall":
        return await message.reply("🤗 <i>Ruka gives everyone in the chat a giant warm hug!</i> 💓", parse_mode="HTML")

    target = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    line = random.choice(INSULTS).format(name=html.escape(target.first_name or "you"))
    await message.reply(f"🔥 {line}", parse_mode="HTML")


@router.message(Command("define", prefix="/!"))
async def define_word(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("📖 Usage: <code>/define serendipity</code>", parse_mode="HTML")
    word = p[1].strip()
    d = await _fetch_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word)}")
    if not isinstance(d, list) or not d:
        return await message.reply(f"💢 No dictionary entry found for <code>{html.escape(word)}</code>!", parse_mode="HTML")

    entry = d[0]
    phon = entry.get("phonetic") or next((x.get("text") for x in (entry.get("phonetics") or []) if x.get("text")), "")
    phon_str = f" <code>{html.escape(phon)}</code>" if phon else ""
    lines = [f"📖 <b>{html.escape(entry.get('word', word).title())}</b>{phon_str}\n"]

    syns = []
    for m in (entry.get("meanings") or [])[:3]:
        pos = html.escape(m.get("partOfSpeech") or "word")
        defs = m.get("definitions") or []
        if defs:
            lines.append(f"• <i>({pos})</i> {html.escape(defs[0]['definition'])}")
            if ex := defs[0].get("example"):
                lines.append(f"  <i>“{html.escape(ex)}”</i>")
        syns.extend(m.get("synonyms") or [])

    if syns:
        uniq = list(dict.fromkeys(syns))[:5]
        lines.append(f"\n🔗 <b>Synonyms:</b> <i>{html.escape(', '.join(uniq))}</i>")

    await message.reply("\n".join(lines)[:4000], parse_mode="HTML")


async def _get_joke_msg() -> tuple[str, InlineKeyboardMarkup]:
    d = await _fetch_json("https://official-joke-api.appspot.com/random_joke")
    if d and "setup" in d:
        txt = f"😂 {html.escape(d['setup'])}\n\n<tg-spoiler>{html.escape(d['punchline'])}</tg-spoiler>"
    else:
        txt = "😂 Why do programmers prefer dark mode?\n\n<tg-spoiler>Because light attracts bugs!</tg-spoiler>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="😂 Another Joke", callback_data="ef_joke", style="primary")]])
    return txt, kb


async def _get_fact_msg() -> tuple[str, InlineKeyboardMarkup]:
    d = await _fetch_json("https://uselessfacts.jsph.pl/api/v2/facts/random")
    fact = d["text"] if d and "text" in d else random.choice(FALLBACK_FACTS)
    txt = f"💡 <b>Did You Know?</b>\n\n<blockquote>{html.escape(fact)}</blockquote>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💡 Another Fact", callback_data="ef_fact", style="success")]])
    return txt, kb


async def _get_pet_url(kind: str) -> str | None:
    if kind == "cat":
        d = await _fetch_json("https://api.thecatapi.com/v1/images/search")
        return d[0]["url"] if isinstance(d, list) and d else None
    d = await _fetch_json("https://dog.ceo/api/breeds/image/random")
    return d.get("message") if isinstance(d, dict) else None


@router.message(Command("fact", "joke", "cat", "dog", prefix="/!"))
async def api_fun_cmds(message: Message):
    cmd = _cmd_name(message)
    if cmd == "fact":
        txt, kb = await _get_fact_msg()
        return await message.reply(txt, reply_markup=kb, parse_mode="HTML")
    if cmd == "joke":
        txt, kb = await _get_joke_msg()
        return await message.reply(txt, reply_markup=kb, parse_mode="HTML")

    url = await _get_pet_url(cmd)
    if not url:
        return await message.reply(f"💢 Couldn't fetch a {cmd} right now!", parse_mode="HTML")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{'🐱 Another Cat' if cmd == 'cat' else '🐶 Another Dog'}", callback_data=f"ef_{cmd}", style="primary")
    ]])
    cap = "🐱 <i>Meow~</i>" if cmd == "cat" else "🐶 <i>Woof~</i>"
    if url.lower().endswith(".gif"):
        return await message.reply_animation(url, caption=cap, reply_markup=kb, parse_mode="HTML")
    await message.reply_photo(url, caption=cap, reply_markup=kb, parse_mode="HTML")


# ==============================================================================
# 5. IN-PLACE CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith("ef_"))
async def extra_fun_cb(query: CallbackQuery):
    act = query.data.split("_", 1)[1]
    if act == "close":
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.answer()

    if act == "toss":
        res = random.choice(["Heads 🟡", "Tails 🔵"])
        try:
            await query.message.edit_text(
                f"🪙 Coin landed on: <b>{res}</b>!",
                reply_markup=query.message.reply_markup,
                parse_mode="HTML",
            )
        except TelegramBadRequest:
            pass
        return await query.answer(res)

    if act == "joke":
        txt, kb = await _get_joke_msg()
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    if act == "fact":
        txt, kb = await _get_fact_msg()
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    if act in ("cat", "dog"):
        url = await _get_pet_url(act)
        if not url:
            return await query.answer("💢 Fetch failed, try again!", show_alert=True)
        cap = "🐱 <i>Meow~</i>" if act == "cat" else "🐶 <i>Woof~</i>"
        media = (
            InputMediaAnimation(media=url, caption=cap, parse_mode="HTML")
            if url.lower().endswith(".gif")
            else InputMediaPhoto(media=url, caption=cap, parse_mode="HTML")
        )
        try:
            await query.message.edit_media(media=media, reply_markup=query.message.reply_markup)
        except Exception:
            pass
        return await query.answer()