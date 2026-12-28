import os
import re
import time
import html
import base64
import builtins
import tempfile
import traceback
import asyncio
import urllib.parse
from io import BytesIO
from collections import OrderedDict

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import Message, CallbackQuery, BufferedInputFile, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA import LOGGER
from RUKA.utils.db import get_bot_config, set_bot_config
from RUKA.utils.perms import require_admin

router = Router()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "") or os.getenv("GROK_API_KEY", "")
POLLINATIONS_KEY = os.getenv("POLLINATIONS_API_KEY", "") or os.getenv("POLLINATIONSAI_API_KEY", "")
CF_ACCOUNT_ID = (os.getenv("CLOUDFLARE_ACCOUNT_ID", "") or os.getenv("CF_ACCOUNT_ID", "")).strip()
CF_API_TOKEN = (os.getenv("CLOUDFLARE_API_TOKEN", "") or os.getenv("CF_API_TOKEN", "")).strip()

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
CF_CHAT_MODELS = ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-8b-instruct-fast"]

SYSTEM_PROMPT = (
    "You are Ruka Sarashina—a charismatic, sharp-witted, playful anime girl with expressive energy (🌸💓✨). "
    "You are confident, caring, sometimes teasing or delightfully corny, and never robotic or preachy.\n"
    "Rules:\n"
    "1. NEVER use Markdown formatting symbols like **, __, ###, ---, or > blockquotes.\n"
    "2. Keep normal chat replies punchy and natural (2-4 sentences), unless the user asks for details, summaries, or code.\n"
    "3. Only when someone specifically asks who created or owns you, credit your Creator Keny "
    "(https://t.me/Nocis_creed) and Co-Creator Raven (https://t.me/dont_try_to_copy_mee) with genuine pride—never force these links into unrelated replies."
)


class _LRU(OrderedDict):
    def __init__(self, cap: int):
        super().__init__()
        self.cap = cap

    def __setitem__(self, k, v):
        if k in self:
            self.move_to_end(k)
        super().__setitem__(k, v)
        if len(self) > self.cap:
            self.popitem(last=False)


USER_MEMORY = _LRU(300)
CHAT_FEED = _LRU(200)
_BOT_ID: int | None = None
_HTTP: aiohttp.ClientSession | None = None
_VID_LOCK = asyncio.Lock()
_VID_CD: dict[int, float] = {}
_VID_QUAL: dict[int, str] = {}
_VID_DUR: dict[int, int] = {}
_VID_JOBS: dict[str, dict] = {}


async def _session() -> aiohttp.ClientSession:
    global _HTTP
    if _HTTP is None or _HTTP.closed:
        _HTTP = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
    return _HTTP


def _format_html(text: str) -> str:
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    clean = re.sub(r"\*\*(.+?)\*\*", r"\1", clean)
    safe = html.escape(clean)
    safe = safe.replace("https://t.me/Nocis_creed", '<a href="https://t.me/Nocis_creed">Keny</a>')
    safe = safe.replace("https://t.me/dont_try_to_copy_mee", '<a href="https://t.me/dont_try_to_copy_mee">Raven</a>')
    return safe


def _mention(user) -> str:
    return f'<a href="tg://user?id={user.id}">{html.escape(user.first_name or "User")}</a>'


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _get_recent_context(chat_id: int, target_user_id: int = None) -> str:
    feed = CHAT_FEED.get(chat_id, [])
    if target_user_id:
        msgs = [txt for uid, _, txt in feed if uid == target_user_id]
        return " | ".join(msgs[-6:])
    return "\n".join(f"{name}: {txt}" for _, name, txt in feed[-10:])


def _save_mem(user_id: int, prompt: str, reply: str, use_memory: bool):
    if use_memory:
        history = USER_MEMORY.get(user_id, [])
        USER_MEMORY[user_id] = (history + [{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])[-10:]


async def ask_ruka_ai(user_id: int, prompt: str, chat_id: int = None, use_memory: bool = True) -> str:
    history = USER_MEMORY.get(user_id, []) if use_memory else []
    ctx = _get_recent_context(chat_id) if chat_id else ""
    sys_content = SYSTEM_PROMPT + (f"\n\nRecent group chat context:\n{ctx}" if ctx else "")
    messages = [{"role": "system", "content": sys_content}] + history + [{"role": "user", "content": prompt}]
    s = await _session()

    if GROQ_API_KEY:
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        for model in GROQ_MODELS:
            try:
                async with s.post(
                    GROQ_URL, headers=headers,
                    json={"model": model, "messages": messages, "temperature": 0.8, "max_completion_tokens": 350},
                ) as resp:
                    if resp.status == 200:
                        reply = ((await resp.json())["choices"][0]["message"].get("content") or "").strip()
                        if reply:
                            _save_mem(user_id, prompt, reply, use_memory)
                            return reply
                    else:
                        LOGGER.warning(f"[AI] Groq {model} HTTP {resp.status}")
            except Exception as e:
                LOGGER.warning(f"[AI] Groq {model}: {e}")

    if CF_ACCOUNT_ID and CF_API_TOKEN:
        cf_hdr = {"Authorization": f"Bearer {CF_API_TOKEN}", "Content-Type": "application/json"}
        for cf_m in CF_CHAT_MODELS:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{cf_m}"
                async with s.post(url, headers=cf_hdr, json={"messages": messages, "max_tokens": 350}, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    if resp.status == 200:
                        j = await resp.json()
                        reply = ((j.get("result") or {}).get("response") or "").strip()
                        if reply:
                            _save_mem(user_id, prompt, reply, use_memory)
                            return reply
                    else:
                        LOGGER.warning(f"[AI] Cloudflare {cf_m} HTTP {resp.status}")
            except Exception as e:
                LOGGER.warning(f"[AI] Cloudflare {cf_m}: {e}")

    try:
        headers = {"Content-Type": "application/json"}
        if POLLINATIONS_KEY:
            headers["Authorization"] = f"Bearer {POLLINATIONS_KEY}"
        async with s.post(
            "https://gen.pollinations.ai/v1/chat/completions",
            headers=headers,
            json={"model": "openai", "messages": messages, "max_tokens": 350},
        ) as resp:
            if resp.status == 200:
                reply = ((await resp.json())["choices"][0]["message"].get("content") or "").strip()
                if reply:
                    _save_mem(user_id, prompt, reply, use_memory)
                    return reply
    except Exception:
        pass
    return "Eh?! My neural link glitched for a second—try talking to me again~ 💫"


# ==============================================================================
# 1. /ai, /ruka, /ask
# ==============================================================================
@router.message(Command("ai", "ask", "ruka", prefix="/!"))
async def ruka_ai_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.answer(
            "💓 <b>Talk to Ruka AI</b>\n\n"
            "• <code>/ruka What do you think about love?</code>\n"
            "• <code>/ai off</code> / <code>/ai on</code> — Toggle auto-replies here\n"
            "• <code>/transcribe</code> — Reply to a voice note\n"
            "• <code>/clearai</code> — Reset your conversation memory",
            parse_mode="HTML",
        )

    arg = p[1].strip()
    low = arg.lower()
    if low in ("off", "on", "disable", "enable", "status"):
        if message.chat.type in ("group", "supergroup"):
            ok, _ = await require_admin(message, allow_connect=False)
            if not ok:
                return
        key = f"ai_off_{message.chat.id}"
        if low == "status":
            is_off = bool(await get_bot_config(key))
            return await message.reply(f"🤖 Auto-AI replies here are currently <b>{'OFF 🔕' if is_off else 'ON 💓'}</b>.", parse_mode="HTML")
        turning_off = low in ("off", "disable")
        await set_bot_config(key, "1" if turning_off else None)
        return await message.reply(
            "🔕 <b>Ruka Auto-AI turned OFF</b> for this chat! (Use <code>/ai on</code> anytime to wake me back up~)"
            if turning_off else
            "💓 <b>Ruka Auto-AI turned ON!</b> Missed me already? 🌸",
            parse_mode="HTML",
        )

    await message.bot.send_chat_action(message.chat.id, "typing")
    reply = await ask_ruka_ai(message.from_user.id, arg, chat_id=message.chat.id, use_memory=True)
    tag = f"{_mention(message.from_user)}, " if message.chat.type in ("group", "supergroup") else ""
    await message.reply(f"💓 {tag}{_format_html(reply)}", parse_mode="HTML", disable_web_page_preview=True)


# ==============================================================================
# 2. /roast, /compliment, /emojify, /summarize, /translate, /animeidea, /transcribe
# ==============================================================================
@router.message(Command("roast", prefix="/!"))
async def roast_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    recent = _get_recent_context(message.chat.id, target_user_id=t.id)
    prompt = (
        f"Roast {t.first_name} in 2-3 savage, funny sentences with emojis. "
        f"Do NOT quote or list their messages back."
        + (f" Subtly mock something from what they recently said: ({recent})" if recent else "")
    )
    await message.bot.send_chat_action(message.chat.id, "typing")
    reply = await ask_ruka_ai(message.from_user.id, prompt, use_memory=False)
    await message.reply(f"🔥 {_mention(t)} — {_format_html(reply)}", parse_mode="HTML", disable_web_page_preview=True)


@router.message(Command("compliment", prefix="/!"))
async def compliment_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    await message.bot.send_chat_action(message.chat.id, "typing")
    reply = await ask_ruka_ai(message.from_user.id, f"Give a sweet, charming 2-sentence anime compliment to {t.first_name}.", use_memory=False)
    await message.reply(f"🌸 {_mention(t)} — {_format_html(reply)}", parse_mode="HTML", disable_web_page_preview=True)


@router.message(Command("emojify", "summarize", "translate", "animeidea", prefix="/!"))
async def ai_tools(message: Message):
    cmd = _cmd(message)
    await message.bot.send_chat_action(message.chat.id, "typing")

    if cmd == "animeidea":
        reply = await ask_ruka_ai(message.from_user.id, f"Create an exciting 3-sentence original anime plot starring {message.from_user.first_name} and Ruka.", use_memory=False)
        return await message.reply(f"🎬 {_format_html(reply)}", parse_mode="HTML")

    replied = (message.reply_to_message.text or message.reply_to_message.caption) if message.reply_to_message else None
    parts = message.text.split(None, 2)

    if cmd == "translate":
        if replied:
            lang, txt = (parts[1] if len(parts) >= 2 else "English"), replied
        elif len(parts) >= 3:
            lang, txt = parts[1], parts[2]
        else:
            return await message.answer("🌐 Usage: <code>/translate Spanish Hello!</code> or reply to text with <code>/translate Japanese</code>", parse_mode="HTML")
        p = f"Translate accurately to {lang} (output ONLY the translation):\n{txt}"
    else:
        txt = replied or (message.text.split(None, 1)[1] if len(message.text.split(None, 1)) > 1 else None)
        if not txt:
            return await message.answer(f"🌸 Reply to text or provide text for <code>/{cmd}</code>!", parse_mode="HTML")
        p = f"Rewrite with matching expressive emojis (keep meaning intact):\n{txt}" if cmd == "emojify" else f"Summarize clearly in 3 concise bullet points:\n{txt}"

    reply = await ask_ruka_ai(message.from_user.id, p, use_memory=False)
    await message.reply(_format_html(reply), parse_mode="HTML", disable_web_page_preview=True)


@router.message(Command("transcribe", "stt", prefix="/!"))
async def transcribe_cmd(message: Message):
    r = message.reply_to_message
    media = (r.voice or r.audio or r.video_note) if r else None
    if not media:
        return await message.reply("🎙️ Reply to a <b>voice note, audio, or video note</b> with <code>/transcribe</code>!", parse_mode="HTML")
    if (getattr(media, "file_size", 0) or 0) > 15 * 1024 * 1024:
        return await message.reply("💢 Audio is over 15 MB!", parse_mode="HTML")

    wait = await message.reply("🎙️ <i>Listening &amp; transcribing...</i>", parse_mode="HTML")
    try:
        f = await message.bot.get_file(media.file_id)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        audio_bytes = buf.getvalue()
        s = await _session()
        text_out = None

        if GROQ_API_KEY:
            try:
                form = aiohttp.FormData()
                form.add_field("file", audio_bytes, filename="audio.ogg", content_type="audio/ogg")
                form.add_field("model", "whisper-large-v3-turbo")
                async with s.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                    data=form,
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    if resp.status == 200:
                        text_out = ((await resp.json()).get("text") or "").strip()
            except Exception as e:
                LOGGER.warning(f"[STT] Groq: {e}")

        if not text_out and CF_ACCOUNT_ID and CF_API_TOKEN:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/openai/whisper"
                async with s.post(
                    url,
                    headers={"Authorization": f"Bearer {CF_API_TOKEN}", "Content-Type": "application/octet-stream"},
                    data=audio_bytes,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    if resp.status == 200:
                        j = await resp.json()
                        text_out = ((j.get("result") or {}).get("text") or "").strip()
            except Exception as e:
                LOGGER.warning(f"[STT] Cloudflare Whisper: {e}")

        if text_out:
            return await wait.edit_text(f"🎙️ <b>Transcript:</b>\n<blockquote>{html.escape(text_out[:3600])}</blockquote>", parse_mode="HTML")
        await wait.edit_text("💢 Couldn't transcribe audio right now!", parse_mode="HTML")
    except Exception as e:
        await wait.edit_text(f"💢 Transcription error: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 3. /imagine, /edit (Photo Edit), & LOCAL /vid (Wan 2.2 TI2V 5B + 5s/10s/15s)
# ==============================================================================
async def _generate_image_bytes(prompt: str) -> tuple[bytes | None, str]:
    s = await _session()

    if CF_ACCOUNT_ID and CF_API_TOKEN:
        hdr = {"Authorization": f"Bearer {CF_API_TOKEN}", "Content-Type": "application/json"}
        for model, payload, label in (
            ("@cf/black-forest-labs/flux-1-schnell", {"prompt": prompt[:2000], "steps": 6}, "FLUX.1 Schnell"),
            ("@cf/stabilityai/stable-diffusion-xl-base-1.0", {"prompt": prompt[:1000]}, "SDXL 1.0"),
        ):
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{model}"
                async with s.post(url, headers=hdr, json=payload, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    ct = r.headers.get("Content-Type", "")
                    if r.status == 200 and ct.startswith("image/"):
                        raw = await r.read()
                        if len(raw) > 5000:
                            return raw, label
                    elif r.status == 200:
                        j = await r.json()
                        b64 = (j.get("result") or j).get("image")
                        if b64:
                            return base64.b64decode(b64), label
            except Exception as e:
                LOGGER.warning(f"[IMAGINE] Cloudflare {model}: {e}")

    if POLLINATIONS_KEY:
        enc = urllib.parse.quote(prompt)
        seed = abs(hash(f"{prompt}{os.urandom(4)}")) % 1000000
        try:
            url = f"https://gen.pollinations.ai/image/{enc}?model=flux&width=1024&height=1024&nologo=true&seed={seed}"
            async with s.get(url, headers={"Authorization": f"Bearer {POLLINATIONS_KEY}"}, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200 and r.headers.get("Content-Type", "").startswith("image/"):
                    raw = await r.read()
                    if len(raw) > 5000:
                        return raw, "Pollinations FLUX"
        except Exception as e:
            LOGGER.warning(f"[IMAGINE] Pollinations: {e}")

    return None, ""


@router.message(Command("imagine", "art", prefix="/!"))
async def imagine_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.answer("🎨 Example: <code>/imagine anime girl blue ribbon neon sakura</code>", parse_mode="HTML")

    prompt = p[1].strip()[:400]
    wait = await message.reply("🎨 <i>Painting your vision...</i>", parse_mode="HTML")
    await message.bot.send_chat_action(message.chat.id, "upload_photo")

    img_bytes, engine = await _generate_image_bytes(prompt)
    if img_bytes:
        try:
            await wait.delete()
        except Exception:
            pass
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🗑️ Delete", callback_data=f"ai_del_{message.from_user.id}", style="danger")
        ]])
        return await message.reply_photo(
            BufferedInputFile(img_bytes, filename="ruka_art.jpg"),
            caption=f"🎨 <b>Ruka Canvas</b> (<i>{html.escape(engine)}</i>)\n<code>{html.escape(prompt)}</code>",
            reply_markup=kb,
            parse_mode="HTML",
        )
    await wait.edit_text("💢 Image generation failed or timed out!", parse_mode="HTML")


@router.message(Command("edit", "imgedit", prefix="/!"))
async def edit_photo_cmd(message: Message):
    r = message.reply_to_message
    fid = r.photo[-1].file_id if (r and r.photo) else (r.document.file_id if (r and r.document and (r.document.mime_type or "").startswith("image/")) else None)
    p = message.text.split(None, 1)
    if not fid or len(p) < 2:
        return await message.reply("🖼️ Reply to a <b>photo</b> with <code>/edit &lt;what to change&gt;</code>!", parse_mode="HTML")

    prompt = p[1].strip()[:350]
    wait = await message.reply("✨ <i>Editing photo...</i>", parse_mode="HTML")
    try:
        f = await message.bot.get_file(fid)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        s = await _session()
        form = aiohttp.FormData()
        form.add_field("files[]", buf.getvalue(), filename="edit.jpg", content_type="image/jpeg")
        temp_url = None
        async with s.post("https://uguu.se/upload", data=form, timeout=aiohttp.ClientTimeout(total=10)) as ur:
            if ur.status == 200:
                files = (await ur.json()).get("files") or []
                if files:
                    temp_url = files[0].get("url")
        if not temp_url:
            return await wait.edit_text("💢 Couldn't upload photo for editing!", parse_mode="HTML")

        enc_p = urllib.parse.quote(prompt)
        enc_u = urllib.parse.quote(temp_url, safe="")
        hdr = {"Authorization": f"Bearer {POLLINATIONS_KEY}"} if POLLINATIONS_KEY else {}
        url = f"https://gen.pollinations.ai/image/{enc_p}?model=kontext&image={enc_u}&nologo=true"
        async with s.get(url, headers=hdr, timeout=aiohttp.ClientTimeout(total=45)) as ir:
            if ir.status == 200 and ir.headers.get("Content-Type", "").startswith("image/"):
                raw = await ir.read()
                try:
                    await wait.delete()
                except Exception:
                    pass
                kb = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🗑️ Delete", callback_data=f"ai_del_{message.from_user.id}", style="danger")
                ]])
                return await message.reply_photo(
                    BufferedInputFile(raw, filename="ruka_edit.jpg"),
                    caption=f"✨ <b>Edited Photo</b>\n<code>{html.escape(prompt)}</code>",
                    reply_markup=kb,
                    parse_mode="HTML",
                )
        await wait.edit_text("💢 Photo editor didn't respond—try again!", parse_mode="HTML")
    except Exception as e:
        await wait.edit_text(f"💢 Edit failed: <code>{html.escape(str(e)[:180])}</code>", parse_mode="HTML")


async def _extend_video_prompt(raw_prompt: str, is_i2v: bool = False) -> str:
    if not GROQ_API_KEY:
        return raw_prompt
    try:
        s = await _session()
        sys_p = (
            "Rewrite the user's video prompt into ONE clear, natural English sentence (under 55 words) for Wan 2.2 AI video generation. "
            "CRITICAL: Stay 100% faithful to the user's exact words—do NOT invent extra objects or misinterpret adjectives "
            "(e.g. 'orange cat' means orange-furred cat, NOT an orange fruit). "
            + (
                "Focus strictly on smooth natural motion, facial expression, blinking/eyes, and subtle camera movement for the provided image."
                if is_i2v else
                "Include crisp anatomy, natural expressive eyes, smooth fluid motion, cinematic lighting, and style cues "
                "(if anime: '2D anime style, clean lineart, vibrant cel shading'; if realistic human: 'photorealistic, natural skin texture, 35mm cinematic lighting')."
            )
        )
        async with s.post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": GROQ_MODELS[0],
                "messages": [{"role": "system", "content": sys_p}, {"role": "user", "content": raw_prompt}],
                "temperature": 0.35,
                "max_completion_tokens": 100,
            },
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status == 200:
                out = re.sub(r"<think>.*?</think>", "", ((await resp.json())["choices"][0]["message"].get("content") or ""), flags=re.S).strip()
                if len(out) > 12:
                    return out[:420]
    except Exception:
        pass
    return raw_prompt


def _vid_kb(uid: int, jid: str, active_q: str, active_d: int) -> InlineKeyboardMarkup:
    q_row = [
        InlineKeyboardButton(
            text=f"{'✅ ' if q == active_q else ''}{q}",
            callback_data=f"vidq_{jid}_{q}",
            style="success" if q == active_q else "primary",
        )
        for q in ("360p", "480p", "720p", "1080p")
    ]
    d_row = [
        InlineKeyboardButton(
            text=f"{'✅ ' if d == active_d else ''}{d}s",
            callback_data=f"vidd_{jid}_{d}",
            style="success" if d == active_d else "primary",
        )
        for d in (5, 10, 15)
    ]
    return InlineKeyboardMarkup(inline_keyboard=[
        q_row,
        d_row,
        [InlineKeyboardButton(text="🗑️ Delete", callback_data=f"ai_del_{uid}", style="danger")],
    ])


async def _render_and_send_vid(target_msg: Message, uid: int, jid: str, quality: str, duration: int):
    vid_fn = getattr(builtins, "RUKA_GENERATE_VIDEO", None)
    job = _VID_JOBS.get(jid)
    if not vid_fn or not job:
        return
    async with _VID_LOCK:
        out_path = None
        try:
            await target_msg.bot.send_chat_action(target_msg.chat.id, "upload_video")
            out_path = await asyncio.to_thread(vid_fn, job["expanded"], quality, job.get("img_path"), duration)
            if not out_path:
                _VID_CD.pop(uid, None)
                return await target_msg.edit_text("💢 Video render returned empty output.", parse_mode="HTML")
            if isinstance(out_path, str) and out_path.startswith("ERR:"):
                _VID_CD.pop(uid, None)
                err_msg = out_path[4:]
                out_path = None
                return await target_msg.edit_text(
                    f"💢 Video render failed: <code>{html.escape(err_msg[:300])}</code>",
                    parse_mode="HTML",
                )
            if not os.path.exists(out_path):
                _VID_CD.pop(uid, None)
                return await target_msg.edit_text(
                    f"💢 Video output file missing: <code>{html.escape(str(out_path)[:200])}</code>",
                    parse_mode="HTML",
                )
            try:
                await target_msg.delete()
            except Exception:
                pass
            mode_lbl = "I2V" if job.get("img_path") else "T2V"
            await target_msg.answer_video(
                FSInputFile(out_path, filename=f"ruka_{quality}_{duration}s.mp4"),
                duration=duration,
                supports_streaming=True,
                caption=f"🎬 <b>Wan 2.2 ({mode_lbl} • {quality} • {duration}s)</b>\n<code>{html.escape(job['raw'])}</code>",
                reply_markup=_vid_kb(uid, jid, quality, duration),
                parse_mode="HTML",
            )
        except Exception as e:
            _VID_CD.pop(uid, None)
            LOGGER.error(f"[VID] {traceback.format_exc()}")
            err_txt = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            try:
                await target_msg.edit_text(f"💢 Video render failed: <code>{html.escape(err_txt[:300])}</code>", parse_mode="HTML")
            except Exception:
                pass
        finally:
            if out_path and os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except Exception:
                    pass


@router.message(Command("vid", "video", prefix="/!"))
async def vid_cmd(message: Message):
    vid_fn = getattr(builtins, "RUKA_GENERATE_VIDEO", None)
    if not vid_fn:
        return await message.reply("🎬 Local video engine is only active when launched via <code>app.py</code> (ZeroGPU)!", parse_mode="HTML")

    p = message.text.split(None, 1)
    r = message.reply_to_message
    fid = r.photo[-1].file_id if (r and r.photo) else None
    if len(p) < 2 and not fid:
        return await message.answer(
            "🎬 <b>Wan 2.2 Video Generator</b>\n\n"
            "• <code>/vid a samurai dancing on ice</code>\n"
            "• <code>/vid 15s a girl walking in neon rain</code>\n"
            "• Reply to any <b>photo</b> with <code>/vid smooth camera zoom</code>",
            parse_mode="HTML",
        )

    uid, now = message.from_user.id, time.time()
    if now - _VID_CD.get(uid, 0) < 45:
        return await message.reply(f"⏳ Video cooldown: wait <code>{int(45 - (now - _VID_CD[uid]))}s</code>!", parse_mode="HTML")
    if _VID_LOCK.locked():
        return await message.reply("⏳ Another video is currently rendering on GPU—try again in a moment!", parse_mode="HTML")

    raw_prompt = p[1].strip() if len(p) > 1 else "smooth cinematic natural motion"
    duration = _VID_DUR.get(uid, 5)
    if m_dur := re.match(r"^(5|10|15)s\s+(.+)$", raw_prompt, re.I):
        duration = int(m_dur.group(1))
        raw_prompt = m_dur.group(2).strip()
        _VID_DUR[uid] = duration

    raw_prompt = raw_prompt[:300]
    quality = _VID_QUAL.get(uid, "480p")
    _VID_CD[uid] = now
    wait = await message.reply(f"🎬 <i>Rendering {duration}s clip on Wan 2.2 (5B • {quality})...</i>", parse_mode="HTML")

    img_path = None
    if fid:
        try:
            f = await message.bot.get_file(fid)
            fd, img_path = tempfile.mkstemp(suffix=".jpg", prefix="ruka_i2v_")
            os.close(fd)
            await message.bot.download_file(f.file_path, img_path)
        except Exception:
            img_path = None

    expanded = await _extend_video_prompt(raw_prompt, is_i2v=bool(img_path))
    jid = str(message.message_id)
    _VID_JOBS[jid] = {"uid": uid, "raw": raw_prompt, "expanded": expanded, "img_path": img_path}
    if len(_VID_JOBS) > 40:
        old_k = next(iter(_VID_JOBS))
        old_j = _VID_JOBS.pop(old_k, {})
        if old_j.get("img_path") and os.path.exists(old_j["img_path"]):
            try:
                os.remove(old_j["img_path"])
            except Exception:
                pass

    await _render_and_send_vid(wait, uid, jid, quality, duration)


@router.callback_query(F.data.startswith(("vidq_", "vidd_")))
async def vid_option_cb(query: CallbackQuery):
    prefix, jid, val = query.data.split("_", 2)
    job = _VID_JOBS.get(jid)
    if not job:
        return await query.answer("⌛ Video job expired—run /vid again!", show_alert=True)
    if query.from_user.id != job["uid"]:
        return await query.answer("❌ Not your video!", show_alert=True)
    if _VID_LOCK.locked():
        return await query.answer("⏳ GPU busy—wait a moment!", show_alert=True)

    uid = query.from_user.id
    if prefix == "vidq":
        _VID_QUAL[uid] = val
    else:
        _VID_DUR[uid] = int(val)

    quality = _VID_QUAL.get(uid, "480p")
    duration = _VID_DUR.get(uid, 5)
    await query.answer(f"🎬 Rendering {quality} • {duration}s...")
    wait = await query.message.reply(f"🎬 <i>Re-rendering <b>{duration}s</b> clip in <b>{quality}</b> on Wan 2.2 (5B)...</i>", parse_mode="HTML")
    await _render_and_send_vid(wait, uid, jid, quality, duration)


@router.callback_query(F.data.startswith("ai_del_"))
async def ai_del_cb(query: CallbackQuery):
    if query.from_user.id != int(query.data.split("_")[2]):
        return await query.answer("❌ Not your artwork!", show_alert=True)
    try:
        await query.message.delete()
    except Exception:
        pass
    await query.answer()


@router.message(Command("clearai", prefix="/!"))
async def clear_ai_memory(message: Message):
    USER_MEMORY.pop(message.from_user.id, None)
    await message.answer("🧹 Neural memory cleared~ 💓", parse_mode="HTML")


# ==============================================================================
# 4. PASSIVE AUTO-CHAT WATCHER
# ==============================================================================
@router.message(F.text | F.caption)
async def neuro_chat_watcher(message: Message):
    global _BOT_ID
    if not message.from_user or message.from_user.is_bot:
        raise SkipHandler()
    text = (message.text or message.caption or "").strip()
    if not text or text.startswith(("/", "!")):
        raise SkipHandler()

    feed = CHAT_FEED.get(message.chat.id, [])
    feed.append((message.from_user.id, message.from_user.first_name or "User", text))
    CHAT_FEED[message.chat.id] = feed[-25:]

    if await get_bot_config(f"ai_off_{message.chat.id}"):
        raise SkipHandler()

    if _BOT_ID is None:
        _BOT_ID = (await message.bot.get_me()).id

    replied = bool(
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == _BOT_ID
    )
    if "ruka" in text.lower() or replied or message.chat.type == "private":
        ctx = (
            f"(Replying to your message: '{(message.reply_to_message.caption or message.reply_to_message.text or '[media]')[:150]}')\n"
            if replied else ""
        )
        await message.bot.send_chat_action(message.chat.id, "typing")
        reply = await ask_ruka_ai(
            message.from_user.id,
            f"{ctx}{message.from_user.first_name}: {text}",
            chat_id=message.chat.id,
            use_memory=True,
        )
        if reply:
            tag = f"{_mention(message.from_user)} " if message.chat.type in ("group", "supergroup") else ""
            await message.reply(f"{tag}{_format_html(reply)}", parse_mode="HTML", disable_web_page_preview=True)
        return
    raise SkipHandler()