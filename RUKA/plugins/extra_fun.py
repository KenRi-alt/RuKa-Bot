import os
import re
import html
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
    BufferedInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InputMediaPhoto,
    InputMediaAnimation,
)

router = Router()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "") or os.getenv("GROK_API_KEY", "")
SERPER_API_KEY = os.getenv("SERPER_API_KEY", "").strip()
SERPAPI_KEY = os.getenv("SERPAPI_KEY", "").strip()
SAUCENAO_KEY = os.getenv("SAUCENAO_API_KEY", "").strip()
VISION_MODELS = ["qwen/qwen3.8-27b", "meta-llama/llama-4-maverick-17b-128e-instruct"]

_HTTP: aiohttp.ClientSession | None = None

MORSE_ENCODE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "!": "-.-.--", "-": "-....-", " ": "/",
}
MORSE_DECODE = {v: k for k, v in MORSE_ENCODE.items()}

FALLBACK_FACTS = [
    "Octopuses have three hearts, nine brains, and blue copper-based blood.",
    "Honey never spoils—edible jars over 3,000 years old have been found in Egyptian tombs.",
    "A day on Venus is longer than a full year on Venus.",
]
INSULTS = [
    "You're like a software update—nobody wants you right now, and you only show up to ruin the vibe.",
    "I'd explain it to you, {name}, but I left my crayons at home~",
    "Even a filler episode has better character development than {name}, baka!",
    "Your brain has two tabs open and both of them are buffering.",
]


async def _session() -> aiohttp.ClientSession:
    global _HTTP
    if _HTTP is None or _HTTP.closed:
        _HTTP = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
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
    return random.Random(int(hashlib.sha256(f"{day}:{'|'.join(map(str, parts))}".encode()).hexdigest()[:12], 16))


# ==============================================================================
# 1. /cat (/catbox, /tgm) — CATBOX.MOE FILE-TO-LINK WITH RUKA WATERMARK
# ==============================================================================
def _pick_media_file(msg: Message) -> tuple[str | None, str, int]:
    if msg.photo:
        return msg.photo[-1].file_id, "ruka_image.jpg", msg.photo[-1].file_size or 0
    if msg.video:
        return msg.video.file_id, msg.video.file_name or "ruka_video.mp4", msg.video.file_size or 0
    if msg.animation:
        return msg.animation.file_id, msg.animation.file_name or "ruka_anim.mp4", msg.animation.file_size or 0
    if msg.document:
        return msg.document.file_id, msg.document.file_name or "ruka_file.bin", msg.document.file_size or 0
    if msg.audio:
        return msg.audio.file_id, msg.audio.file_name or "ruka_audio.mp3", msg.audio.file_size or 0
    if msg.voice:
        return msg.voice.file_id, "ruka_voice.ogg", msg.voice.file_size or 0
    if msg.video_note:
        return msg.video_note.file_id, "ruka_videonote.mp4", msg.video_note.file_size or 0
    if msg.sticker:
        ext = "tgs" if msg.sticker.is_animated else ("webm" if msg.sticker.is_video else "webp")
        return msg.sticker.file_id, f"ruka_sticker.{ext}", msg.sticker.file_size or 0
    return None, "", 0


@router.message(Command("cat", "catbox", "tgm", prefix="/!"))
async def catbox_upload_cmd(message: Message):
    target = message.reply_to_message or message
    fid, fname, fsize = _pick_media_file(target)

    if not fid:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🐱 Random Cat Pic", callback_data="ef_cat", style="primary")
        ]])
        return await message.reply(
            "📦 <b>Catbox File-to-Link</b>\n\n"
            "Reply to any <b>photo, video, GIF, sticker, audio, or document</b> (≤20 MB) with <code>/cat</code> to get a permanent link!",
            reply_markup=kb,
            parse_mode="HTML",
        )

    if fsize > 20 * 1024 * 1024:
        return await message.reply("💢 Telegram bots can only download files up to <b>20 MB</b>!", parse_mode="HTML")

    wait = await message.reply("☁️ <i>Uploading to Catbox.moe...</i>", parse_mode="HTML")
    try:
        tg_file = await message.bot.get_file(fid)
        buf = BytesIO()
        await message.bot.download_file(tg_file.file_path, buf)
        raw = buf.getvalue()

        s = await _session()
        url_out = None
        host_note = "Catbox.moe (Permanent)"

        # Primary: Catbox.moe permanent upload
        try:
            form = aiohttp.FormData()
            form.add_field("reqtype", "fileupload")
            form.add_field("fileToUpload", raw, filename=fname)
            async with s.post("https://catbox.moe/user/api.php", data=form, timeout=aiohttp.ClientTimeout(total=30)) as r:
                txt = (await r.text()).strip()
                if r.status == 200 and txt.startswith("http"):
                    url_out = txt
        except Exception:
            pass

        # Backup: Uguu.se (3h temp) if Catbox unreachable
        if not url_out:
            try:
                form = aiohttp.FormData()
                form.add_field("files[]", raw, filename=fname)
                async with s.post("https://uguu.se/upload", data=form, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        files = (await r.json()).get("files") or []
                        if files and files[0].get("url"):
                            url_out = files[0]["url"]
                            host_note = "Uguu.se (3h Fallback)"
            except Exception:
                pass

        if not url_out:
            return await wait.edit_text("💢 Upload failed—Catbox didn't respond. Try again!", parse_mode="HTML")

        marked_url = f"{url_out}#RukaSarashina"
        sz_str = f"{len(raw) / (1024 ** 2):.2f} MB" if len(raw) >= 1024 ** 2 else f"{len(raw) / 1024:.1f} KB"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔗 Open File", url=marked_url, style="success"),
            InlineKeyboardButton(text="🗑️ Close", callback_data="ef_close", style="danger"),
        ]])
        await wait.edit_text(
            f"☁️ <b>Catbox Link Ready!</b>\n\n"
            f"• <b>Host:</b> <code>{host_note}</code> • <b>Size:</b> <code>{sz_str}</code>\n"
            f"• <b>Link:</b> <code>{html.escape(marked_url)}</code>",
            reply_markup=kb,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception as e:
        await wait.edit_text(f"💢 Upload failed: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 2. /search — GOOGLE LENS FIRST + AI VISION + TRACE.MOE + SAUCENAO + WEB
# ==============================================================================
async def _extract_jpeg(message: Message) -> bytes | None:
    t = message.reply_to_message or message
    fid = None
    if t.photo:
        fid = t.photo[-1].file_id
    elif t.sticker:
        fid = t.sticker.file_id if (not t.sticker.is_animated and not t.sticker.is_video) else (t.sticker.thumbnail.file_id if t.sticker.thumbnail else None)
    elif t.animation and t.animation.thumbnail:
        fid = t.animation.thumbnail.file_id
    elif t.video and t.video.thumbnail:
        fid = t.video.thumbnail.file_id
    elif t.video_note and t.video_note.thumbnail:
        fid = t.video_note.thumbnail.file_id
    elif t.document and (t.document.mime_type or "").startswith("image/") and (t.document.file_size or 0) <= 10 * 1024 * 1024:
        fid = t.document.file_id
    if not fid:
        return None
    try:
        f = await message.bot.get_file(fid)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        buf.seek(0)
        img = Image.open(buf).convert("RGB")
        img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return None


async def _upload_temp(jpg: bytes) -> str | None:
    s = await _session()
    try:
        form = aiohttp.FormData()
        form.add_field("files[]", jpg, filename="scan.jpg", content_type="image/jpeg")
        async with s.post("https://uguu.se/upload", data=form, timeout=aiohttp.ClientTimeout(total=8)) as r:
            if r.status == 200:
                files = (await r.json()).get("files") or []
                if files and files[0].get("url"):
                    return files[0]["url"]
    except Exception:
        pass
    try:
        form = aiohttp.FormData()
        form.add_field("reqtype", "fileupload")
        form.add_field("time", "1h")
        form.add_field("fileToUpload", jpg, filename="scan.jpg", content_type="image/jpeg")
        async with s.post("https://litterbox.catbox.moe/resources/internals/api.php", data=form, timeout=aiohttp.ClientTimeout(total=8)) as r:
            if r.status == 200:
                u = (await r.text()).strip()
                if u.startswith("http"):
                    return u
    except Exception:
        pass
    try:
        form = aiohttp.FormData()
        form.add_field("file", jpg, filename="scan.jpg", content_type="image/jpeg")
        async with s.post("https://tmpfiles.org/api/v1/upload", data=form, timeout=aiohttp.ClientTimeout(total=8)) as r:
            if r.status == 200:
                u = ((await r.json()).get("data") or {}).get("url") or ""
                if u.startswith("http"):
                    return u.replace("tmpfiles.org/", "tmpfiles.org/dl/", 1)
    except Exception:
        pass
    return None


async def _scan_google_lens(img_url: str | None) -> list[tuple[str, str, str]]:
    """Returns list of (title, source, link) from Google Lens via Serper.dev or SerpAPI."""
    if not img_url:
        return []
    s = await _session()

    if SERPER_API_KEY:
        try:
            async with s.post(
                "https://google.serper.dev/lens",
                headers={"X-API-KEY": SERPER_API_KEY, "Content-Type": "application/json"},
                json={"url": img_url},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                if r.status == 200:
                    org = (await r.json()).get("organic") or []
                    return [
                        (it.get("title") or "Result", it.get("source") or "", it.get("link") or "")
                        for it in org[:5] if it.get("link")
                    ]
        except Exception:
            pass

    if SERPAPI_KEY:
        try:
            async with s.get(
                "https://serpapi.com/search.json",
                params={"engine": "google_lens", "url": img_url, "api_key": SERPAPI_KEY},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                if r.status == 200:
                    vm = (await r.json()).get("visual_matches") or []
                    return [
                        (it.get("title") or "Result", it.get("source") or "", it.get("link") or "")
                        for it in vm[:5] if it.get("link")
                    ]
        except Exception:
            pass

    return []


async def _scan_vision(jpg: bytes, user_q: str = "") -> str | None:
    if not GROQ_API_KEY:
        return None
    b64 = base64.b64encode(jpg).decode("ascii")
    prompt = (
        f"User question: {user_q}\nAnswer concisely based on the image."
        if user_q else
        "Identify what is in this image concisely (under 90 words, plain text without markdown):\n"
        "1. Subject/character/person and the anime, game, or series if recognizable.\n"
        "2. Brief description and any visible text."
    )
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    s = await _session()
    for model in VISION_MODELS:
        try:
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}],
                "temperature": 0.3, "max_completion_tokens": 240,
            }
            async with s.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status == 200:
                    txt = re.sub(r"<think>.*?</think>", "", ((await r.json())["choices"][0]["message"].get("content") or ""), flags=re.S).strip()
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
        async with s.post("https://api.trace.moe/search?cutBorders&anilistInfo", data=form, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status == 200:
                res = (await r.json()).get("result") or []
                if res and float(res[0].get("similarity") or 0) >= 0.87:
                    return res[0]
    except Exception:
        pass
    return None


async def _scan_saucenao(jpg: bytes) -> dict | None:
    try:
        form = aiohttp.FormData()
        form.add_field("output_type", "2")
        form.add_field("numres", "3")
        form.add_field("db", "999")
        if SAUCENAO_KEY:
            form.add_field("api_key", SAUCENAO_KEY)
        form.add_field("file", jpg, filename="scan.jpg", content_type="image/jpeg")
        s = await _session()
        async with s.post("https://saucenao.com/search.php", data=form, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status == 200:
                res = (await r.json()).get("results") or []
                if res and float((res[0].get("header") or {}).get("similarity") or 0) >= 62.0:
                    return res[0]
    except Exception:
        pass
    return None


async def _web_search(query_str: str) -> tuple[str | None, list[tuple[str, str]]]:
    s = await _session()
    if SERPER_API_KEY:
        try:
            async with s.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": SERPER_API_KEY, "Content-Type": "application/json"},
                json={"q": query_str, "num": 5},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status == 200:
                    j = await r.json()
                    ans = (j.get("answerBox") or {}).get("answer") or (j.get("answerBox") or {}).get("snippet") or (j.get("knowledgeGraph") or {}).get("description")
                    links = [(x.get("title") or "Result", x.get("link")) for x in (j.get("organic") or [])[:5] if x.get("link")]
                    return ans, links
        except Exception:
            pass

    wiki_txt = None
    try:
        async with s.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(query_str.replace(' ', '_'))}") as r:
            if r.status == 200:
                wj = await r.json()
                if wj.get("type") == "standard" and wj.get("extract"):
                    wiki_txt = wj["extract"][:420]
    except Exception:
        pass

    results = []
    try:
        hdr = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
        async with s.post("https://html.duckduckgo.com/html/", data={"q": query_str}, headers=hdr) as r:
            if r.status == 200:
                body = await r.text()
                for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.S):
                    href, title = m.group(1), re.sub(r"<[^>]+>", "", html.unescape(m.group(2))).strip()
                    if "uddg=" in href:
                        qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                        href = qs.get("uddg", [href])[0]
                    if title and href.startswith("http"):
                        results.append((title, href))
                    if len(results) >= 5:
                        break
    except Exception:
        pass
    return wiki_txt, results


@router.message(Command("search", "scan", "sauce", prefix="/!"))
async def search_media_cmd(message: Message):
    jpg = await _extract_jpeg(message)
    raw = message.text or message.caption or ""
    q = raw.split(None, 1)[1].strip() if len(raw.split(None, 1)) > 1 else ""

    if jpg is None:
        if not q:
            return await message.reply("🔍 Reply to a <b>photo, sticker, GIF, or video</b> with <code>/search</code>, or type <code>/search &lt;query&gt;</code>!", parse_mode="HTML")
        st = await message.reply("🌐 <i>Searching live web...</i>", parse_mode="HTML")
        summary, links = await _web_search(q)
        parts = [f"🌐 <b>Search Results: {html.escape(q)}</b>\n"]
        if summary:
            parts.append(f"<blockquote>{html.escape(summary)}</blockquote>\n")
        if links:
            parts.append("\n".join(f"• <a href='{html.escape(u)}'>{html.escape(t[:62])}</a>" for t, u in links))
        elif not summary:
            parts.append("<i>Tap below to view live Google results directly!</i>")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔍 Google Search", url=f"https://www.google.com/search?q={urllib.parse.quote(q)}", style="primary"),
            InlineKeyboardButton(text="🗑️ Close", callback_data="ef_close", style="danger"),
        ]])
        return await st.edit_text("\n".join(parts), reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

    st = await message.reply("🔍 <i>Scanning via Google Lens &amp; Reverse Engines...</i>", parse_mode="HTML")
    temp_url, vision_res, anime_res, sauce_res = await asyncio.gather(
        _upload_temp(jpg),
        _scan_vision(jpg, q),
        _scan_tracemoe(jpg) if not q else asyncio.sleep(0, result=None),
        _scan_saucenao(jpg) if not q else asyncio.sleep(0, result=None),
    )
    lens_hits = await _scan_google_lens(temp_url)

    lines = ["🔍 <b>Google Lens &amp; Visual Scan</b>\n"]
    buttons = []

    # 1. Google Lens Results Displayed First (Priority!)
    if lens_hits:
        lines.append("🌐 <b>Google Lens Matches:</b>")
        for title, src, link in lens_hits:
            src_tag = f" (<i>{html.escape(src)}</i>)" if src else ""
            lines.append(f"• <a href='{html.escape(link)}'>{html.escape(title[:56])}</a>{src_tag}")
        lines.append("")

    # 2. Anime Scene Match (trace.moe)
    if anime_res:
        al = anime_res.get("anilist") or {}
        t_obj = (al.get("title") or {}) if isinstance(al, dict) else {}
        title = html.escape(t_obj.get("english") or t_obj.get("romaji") or anime_res.get("filename") or "Unknown")
        al_id = al.get("id") if isinstance(al, dict) else (al if isinstance(al, int) else None)
        mm, ss = divmod(int(anime_res.get("from") or 0), 60)
        sim = round(float(anime_res.get("similarity") or 0) * 100, 1)
        lines.append(f"🎬 <b>Anime Scene ({sim}%):</b> {title} — Ep <code>{anime_res.get('episode') or '?'}</code> (<code>{mm:02d}:{ss:02d}</code>)\n")
        row = []
        if al_id:
            row.append(InlineKeyboardButton(text="🔗 AniList", url=f"https://anilist.co/anime/{al_id}", style="primary"))
        if anime_res.get("video"):
            row.append(InlineKeyboardButton(text="🎞️ Scene Clip", url=anime_res["video"], style="success"))
        if row:
            buttons.append(row)

    # 3. SauceNAO Art Match
    if sauce_res:
        hd, dt = sauce_res.get("header") or {}, sauce_res.get("data") or {}
        src_title = dt.get("source") or dt.get("title") or dt.get("material") or hd.get("index_name") or "Matched Source"
        ext = (dt.get("ext_urls") or [None])[0]
        lines.append(f"🎨 <b>Artwork Match ({hd.get('similarity', '?')}%):</b> {html.escape(str(src_title))}" + (f" — <a href='{html.escape(ext)}'>Source</a>" if ext else "") + "\n")

    # 4. Vision AI Breakdown
    if vision_res:
        lines.append(f"🧠 <b>Visual ID:</b>\n<blockquote>{html.escape(re.sub(r'[*_`]+', '', vision_res)[:1200])}</blockquote>")

    if temp_url:
        enc = urllib.parse.quote(temp_url, safe="")
        buttons.append([
            InlineKeyboardButton(text="🔍 Google Lens (Full Results)", url=f"https://lens.google.com/uploadbyurl?url={enc}", style="primary"),
        ])
        buttons.append([
            InlineKeyboardButton(text="🔎 Yandex", url=f"https://yandex.com/images/search?rpt=imageview&url={enc}", style="success"),
            InlineKeyboardButton(text="🖼️ TinEye", url=f"https://tineye.com/search?url={enc}", style="primary"),
        ])
        if not lens_hits and not SERPER_API_KEY and not SERPAPI_KEY:
            lines.append("\n<i>Tip: Add a free <code>SERPER_API_KEY</code> (serper.dev) to display Google Lens links right inside this message!</i>")
    elif not lens_hits and not anime_res and not sauce_res and not vision_res:
        lines.append("💢 Couldn't scan this image right now—try a clearer frame.")

    buttons.append([InlineKeyboardButton(text="🗑️ Close", callback_data="ef_close", style="danger")])
    await st.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML", disable_web_page_preview=True)


# ==============================================================================
# 3. NEW UTILITIES (/qr, /short, /paste)
# ==============================================================================
@router.message(Command("qr", prefix="/!"))
async def qr_cmd(message: Message):
    txt = _get_text(message)
    if not txt:
        return await message.reply("📱 Usage: <code>/qr https://t.me/RukaSarashinaUpdates</code>", parse_mode="HTML")
    url = f"https://api.qrserver.com/v1/create-qr-code/?size=512x512&data={urllib.parse.quote(txt[:900])}"
    await message.reply_photo(url, caption=f"📱 <b>QR Code:</b>\n<code>{html.escape(txt[:200])}</code>", parse_mode="HTML")


@router.message(Command("short", prefix="/!"))
async def short_cmd(message: Message):
    txt = _get_text(message)
    if not txt or not txt.startswith(("http://", "https://")):
        return await message.reply("🔗 Usage: <code>/short https://example.com/very/long/url</code>", parse_mode="HTML")
    try:
        s = await _session()
        async with s.get("https://is.gd/create.php", params={"format": "simple", "url": txt.split()[0]}) as r:
            res = (await r.text()).strip()
            if r.status == 200 and res.startswith("http"):
                return await message.reply(f"🔗 <b>Short URL:</b> <code>{html.escape(res)}</code>", parse_mode="HTML")
    except Exception:
        pass
    await message.reply("💢 Couldn't shorten that URL right now!", parse_mode="HTML")


@router.message(Command("paste", prefix="/!"))
async def paste_cmd(message: Message):
    txt = _get_text(message)
    if not txt:
        return await message.reply("📋 Reply to long text/code or use <code>/paste &lt;text&gt;</code>!", parse_mode="HTML")
    try:
        s = await _session()
        async with s.post("https://paste.rs/", data=txt.encode("utf-8")) as r:
            res = (await r.text()).strip()
            if r.status in (200, 201, 206) and res.startswith("http"):
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📄 Open Paste", url=res, style="primary")]])
                return await message.reply(f"📋 <b>Uploaded Paste:</b>\n<code>{html.escape(res)}</code>", reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass
    await message.reply("💢 Paste upload failed!", parse_mode="HTML")


# ==============================================================================
# 4. METERS, STYLERS, POLLS, DICTIONARY & FUN APIS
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
            n1, n2 = html.escape(message.from_user.first_name), html.escape(message.reply_to_message.from_user.first_name)
        elif len(p) == 2:
            n1, n2 = html.escape(message.from_user.first_name), html.escape(p[1])
        else:
            return await message.reply("💘 Usage: <code>/love Name1 Name2</code> or reply!", parse_mode="HTML")
        pair = sorted([n1.lower(), n2.lower()])
        pct = _daily_seed("love", pair[0], pair[1]).randint(1, 100)
        verdict = "Soulmates! 💍" if pct >= 85 else ("Sparks flying! 💓" if pct >= 60 else ("Cute potential~ 🌸" if pct >= 35 else "Just friends 😅"))
        return await message.reply(f"💘 <b>Love Compatibility</b>\n\n<b>{n1}</b> ❤️ <b>{n2}</b>\n{_bar(pct)} <b>{pct}%</b>\n<i>{verdict}</i>", parse_mode="HTML")

    rng = _daily_seed(cmd, t.id)
    if cmd == "simprate": val = rng.randint(0, 100); return await message.reply(f"🥺 <b>{name}</b> Simp Level:\n{_bar(val)} <code>{val}%</code>", parse_mode="HTML")
    if cmd == "waifurate": val = rng.randint(1, 100); return await message.reply(f"🌸 <b>{name}</b> Waifu Rating:\n{_bar(val)} <code>{val}/100</code>", parse_mode="HTML")
    if cmd == "luck": val = rng.randint(1, 100); return await message.reply(f"🍀 <b>{name}</b> Today's Luck:\n{_bar(val)} <code>{val}%</code>", parse_mode="HTML")
    if cmd == "iq": val = rng.randint(55, 195); return await message.reply(f"🧠 <b>{name}</b>'s IQ today is <code>{val}</code>!", parse_mode="HTML")
    await message.reply(f"⚡ <b>{name}</b>'s Power Level: <code>{rng.randint(1500, 99999):,}</code>!", parse_mode="HTML")


@router.message(Command("spoiler", "mock", "reverse", "vapor", "morse", "tiny", "clap", "count", prefix="/!"))
async def text_stylers(message: Message):
    cmd = _cmd_name(message)
    if cmd == "spoiler" and message.reply_to_message and not _get_text(message):
        r = message.reply_to_message
        if r.photo: return await message.reply_photo(r.photo[-1].file_id, caption=r.caption, has_spoiler=True)
        if r.video: return await message.reply_video(r.video.file_id, caption=r.caption, has_spoiler=True)
        if r.animation: return await message.reply_animation(r.animation.file_id, caption=r.caption, has_spoiler=True)
    text = _get_text(message)
    if not text:
        return await message.reply(f"🌸 Give text or reply for <code>/{cmd}</code>!", parse_mode="HTML")
    if cmd == "spoiler": return await message.reply(f"<tg-spoiler>{html.escape(text[:3900])}</tg-spoiler>", parse_mode="HTML")
    if cmd == "mock": return await message.reply(html.escape("".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text))[:4000]), parse_mode="HTML")
    if cmd == "reverse": return await message.reply(html.escape(text[::-1][:4000]), parse_mode="HTML")
    if cmd == "vapor": return await message.reply(html.escape(" ".join(text)[:4000]), parse_mode="HTML")
    if cmd == "clap": w = text.split(); return await message.reply(html.escape((f"👏 {w[0]} 👏" if len(w) == 1 else " 👏 ".join(w))[:4000]), parse_mode="HTML")
    if cmd == "tiny": return await message.reply(html.escape(text.lower().translate(str.maketrans("abcdefghijklmnopqrstuvwxyz0123456789", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ⁰¹²³⁴⁵⁶⁷⁸⁹"))[:4000]), parse_mode="HTML")
    if cmd == "count":
        words, chars, lines = len(text.split()), len(text), text.count("\n") + 1
        return await message.reply(f"📊 <b>Words:</b> <code>{words}</code> • <b>Chars:</b> <code>{chars}</code> • <b>Lines:</b> <code>{lines}</code>", parse_mode="HTML")
    if re.fullmatch(r"[.\-\s/]+", text.strip()):
        return await message.reply(f"📡 <b>Decoded:</b> <code>{html.escape(' '.join(''.join(MORSE_DECODE.get(ch, '?') for ch in w.split()) for w in text.strip().split('/')))}</code>", parse_mode="HTML")
    await message.reply(f"📡 <b>Morse:</b> <code>{html.escape(' '.join(MORSE_ENCODE.get(c.upper(), c) for c in text)[:3900])}</code>", parse_mode="HTML")


@router.message(Command("poll", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def create_poll(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2 or "|" not in p[1]:
        return await message.reply("📊 Usage: <code>/poll Question | Opt1 | Opt2</code>", parse_mode="HTML")
    opts = [x.strip() for x in p[1].split("|") if x.strip()]
    if len(opts) < 3:
        return await message.reply("💢 Need question + at least 2 options!", parse_mode="HTML")
    await message.bot.send_poll(message.chat.id, question=opts[0][:300], options=[o[:100] for o in opts[1:11]])


@router.message(Command("choose", "decide", "toss", "hugall", "insult", prefix="/!"))
async def quick_fun(message: Message):
    cmd = _cmd_name(message)
    if cmd == "choose":
        p = message.text.split(None, 1)
        if len(p) < 2 or "|" not in p[1]:
            return await message.reply("🌸 Usage: <code>/choose Pizza | Ramen</code>", parse_mode="HTML")
        opts = list(dict.fromkeys(x.strip() for x in p[1].split("|") if x.strip()))
        return await message.reply(f"💓 <b>Ruka chooses:</b> <code>{html.escape(random.choice(opts))}</code>!", parse_mode="HTML")
    if cmd == "decide":
        return await message.reply(f"🎱 <b>Ruka's Decision:</b> {random.choice(['Yes! 💓', 'No! 💢', 'Maybe~ 🌸', 'Go for it! 🔥'])}", parse_mode="HTML")
    if cmd == "toss":
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🪙 Flip Again", callback_data="ef_toss", style="primary")]])
        return await message.reply(f"🪙 Landed on: <b>{random.choice(['Heads 🟡', 'Tails 🔵'])}</b>!", reply_markup=kb, parse_mode="HTML")
    if cmd == "hugall":
        return await message.reply("🤗 <i>Ruka gives everyone a giant warm hug!</i> 💓", parse_mode="HTML")
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    await message.reply(f"🔥 {random.choice(INSULTS).format(name=html.escape(t.first_name or 'you'))}", parse_mode="HTML")


@router.message(Command("define", prefix="/!"))
async def define_word(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("📖 Usage: <code>/define serendipity</code>", parse_mode="HTML")
    d = await _fetch_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(p[1].strip())}")
    if not isinstance(d, list) or not d:
        return await message.reply("💢 Word not found!", parse_mode="HTML")
    e = d[0]
    lines = [f"📖 <b>{html.escape(e.get('word', p[1]).title())}</b>\n"]
    for m in (e.get("meanings") or [])[:3]:
        if defs := m.get("definitions"):
            lines.append(f"• <i>({html.escape(m.get('partOfSpeech', 'word'))})</i> {html.escape(defs[0]['definition'])}")
    await message.reply("\n".join(lines)[:4000], parse_mode="HTML")


async def _get_joke_msg():
    d = await _fetch_json("https://official-joke-api.appspot.com/random_joke")
    txt = f"😂 {html.escape(d['setup'])}\n\n<tg-spoiler>{html.escape(d['punchline'])}</tg-spoiler>" if d and "setup" in d else "😂 Why do programmers prefer dark mode?\n\n<tg-spoiler>Because light attracts bugs!</tg-spoiler>"
    return txt, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="😂 Another Joke", callback_data="ef_joke", style="primary")]])


async def _get_fact_msg():
    d = await _fetch_json("https://uselessfacts.jsph.pl/api/v2/facts/random")
    fact = d["text"] if d and "text" in d else random.choice(FALLBACK_FACTS)
    return f"💡 <b>Did You Know?</b>\n\n<blockquote>{html.escape(fact)}</blockquote>", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💡 Another Fact", callback_data="ef_fact", style="success")]])


async def _get_pet_url(kind: str):
    if kind == "cat":
        d = await _fetch_json("https://api.thecatapi.com/v1/images/search")
        return d[0]["url"] if isinstance(d, list) and d else None
    d = await _fetch_json("https://dog.ceo/api/breeds/image/random")
    return d.get("message") if isinstance(d, dict) else None


@router.message(Command("fact", "joke", "catpic", "meow", "dog", prefix="/!"))
async def api_fun_cmds(message: Message):
    cmd = _cmd_name(message)
    if cmd == "fact": txt, kb = await _get_fact_msg(); return await message.reply(txt, reply_markup=kb, parse_mode="HTML")
    if cmd == "joke": txt, kb = await _get_joke_msg(); return await message.reply(txt, reply_markup=kb, parse_mode="HTML")
    kind = "dog" if cmd == "dog" else "cat"
    url = await _get_pet_url(kind)
    if not url:
        return await message.reply(f"💢 Couldn't fetch {kind}!", parse_mode="HTML")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{'🐱 Another Cat' if kind == 'cat' else '🐶 Another Dog'}", callback_data=f"ef_{kind}", style="primary")]])
    cap = "🐱 <i>Meow~</i>" if kind == "cat" else "🐶 <i>Woof~</i>"
    await (message.reply_animation(url, caption=cap, reply_markup=kb, parse_mode="HTML") if url.lower().endswith(".gif") else message.reply_photo(url, caption=cap, reply_markup=kb, parse_mode="HTML"))


@router.callback_query(F.data.startswith("ef_"))
async def extra_fun_cb(query: CallbackQuery):
    act = query.data.split("_", 1)[1]
    if act == "close":
        try: await query.message.delete()
        except Exception: pass
        return await query.answer()
    if act == "toss":
        try: await query.message.edit_text(f"🪙 Landed on: <b>{random.choice(['Heads 🟡', 'Tails 🔵'])}</b>!", reply_markup=query.message.reply_markup, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer()
    if act in ("joke", "fact"):
        txt, kb = await (_get_joke_msg() if act == "joke" else _get_fact_msg())
        try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer()
    if act in ("cat", "dog"):
        url = await _get_pet_url(act)
        if not url: return await query.answer("💢 Try again!", show_alert=True)
        cap = "🐱 <i>Meow~</i>" if act == "cat" else "🐶 <i>Woof~</i>"
        media = InputMediaAnimation(media=url, caption=cap, parse_mode="HTML") if url.lower().endswith(".gif") else InputMediaPhoto(media=url, caption=cap, parse_mode="HTML")
        try:
            if query.message.photo or query.message.animation:
                await query.message.edit_media(media=media, reply_markup=query.message.reply_markup)
            else:
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🐱 Another Cat" if act == "cat" else "🐶 Another Dog", callback_data=f"ef_{act}", style="primary")]])
                await (query.message.reply_animation(url, caption=cap, reply_markup=kb, parse_mode="HTML") if url.lower().endswith(".gif") else query.message.reply_photo(url, caption=cap, reply_markup=kb, parse_mode="HTML"))
        except Exception:
            pass
        return await query.answer()