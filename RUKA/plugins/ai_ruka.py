import os
import re
import html
import base64
import asyncio
import urllib.parse
from collections import OrderedDict

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, BufferedInputFile, InlineKeyboardMarkup, InlineKeyboardButton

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
                    GROQ_URL,
                    headers=headers,
                    json={"model": model, "messages": messages, "temperature": 0.8, "max_completion_tokens": 350},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        reply = (data["choices"][0]["message"].get("content") or "").strip()
                        if reply:
                            if use_memory:
                                USER_MEMORY[user_id] = (history + [{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])[-10:]
                            return reply
                    else:
                        LOGGER.warning(f"[AI] Groq {model} HTTP {resp.status}")
            except Exception as e:
                LOGGER.warning(f"[AI] Groq {model}: {e}")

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
                data = await resp.json()
                reply = (data["choices"][0]["message"].get("content") or "").strip()
                if reply:
                    if use_memory:
                        USER_MEMORY[user_id] = (history + [{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])[-10:]
                    return reply
    except Exception:
        pass
    return "Eh?! My neural link glitched for a second—try talking to me again~ 💫"


# ==============================================================================
# 1. /ai, /ruka, /ask (Includes /ai off | /ai on | /ai status)
# ==============================================================================
@router.message(Command("ai", "ask", "ruka", prefix="/!"))
async def ruka_ai_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.answer(
            "💓 <b>Talk to Ruka AI</b>\n\n"
            "• <code>/ruka What do you think about love?</code>\n"
            "• <code>/ai off</code> / <code>/ai on</code> — Toggle auto-replies here\n"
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
# 2. /roast, /compliment, /emojify, /summarize, /translate, /animeidea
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


# ==============================================================================
# 3. /imagine (Cloudflare Workers AI FLUX -> Pollinations -> AI Horde SD)
# ==============================================================================
async def _generate_image_bytes(prompt: str) -> tuple[bytes | None, str]:
    s = await _session()

    # 1. Cloudflare Workers AI FLUX.1 Schnell (10,000 free Neurons/day, fast ~3s)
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

    # 2. Pollinations (with optional key, plus legacy fallback)
    enc = urllib.parse.quote(prompt)
    seed = abs(hash(f"{prompt}{os.urandom(4)}")) % 1000000
    p_urls = []
    if POLLINATIONS_KEY:
        p_urls.append((f"https://gen.pollinations.ai/image/{enc}?model=flux&width=1024&height=1024&nologo=true&seed={seed}", {"Authorization": f"Bearer {POLLINATIONS_KEY}"}, "Pollinations FLUX"))
    p_urls.append((f"https://image.pollinations.ai/prompt/{enc}?width=768&height=768&nologo=true&seed={seed}", {}, "Pollinations"))

    for url, hdr, label in p_urls:
        try:
            async with s.get(url, headers=hdr, timeout=aiohttp.ClientTimeout(total=25)) as r:
                if r.status == 200 and r.headers.get("Content-Type", "").startswith("image/"):
                    raw = await r.read()
                    if len(raw) > 5000:
                        return raw, label
        except Exception:
            continue

    # 3. Zero-key AI Horde (aihorde.net, 512x512 Stable Diffusion / Anime models)
    try:
        h_hdr = {"apikey": "0000000000", "Content-Type": "application/json", "Client-Agent": "RukaBot:2.0:tg"}
        payload = {
            "prompt": prompt,
            "params": {"width": 512, "height": 512, "steps": 20, "n": 1},
            "models": ["Anything v5", "MeinaMix", "Deliberate", "stable_diffusion"],
            "nsfw": False,
        }
        async with s.post("https://aihorde.net/api/v2/generate/async", headers=h_hdr, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status not in (200, 202):
                return None, ""
            job_id = (await r.json()).get("id")
        if not job_id:
            return None, ""

        for _ in range(28):
            await asyncio.sleep(2.5)
            async with s.get(f"https://aihorde.net/api/v2/generate/check/{job_id}", timeout=aiohttp.ClientTimeout(total=10)) as ck:
                if ck.status == 200 and (await ck.json()).get("done"):
                    break
        async with s.get(f"https://aihorde.net/api/v2/generate/status/{job_id}", timeout=aiohttp.ClientTimeout(total=12)) as st:
            if st.status == 200:
                gens = (await st.json()).get("generations") or []
                if gens and gens[0].get("img"):
                    img_url = gens[0]["img"]
                    if img_url.startswith("http"):
                        async with s.get(img_url, timeout=aiohttp.ClientTimeout(total=20)) as ir:
                            if ir.status == 200:
                                return await ir.read(), gens[0].get("model") or "AI Horde SD"
                    else:
                        return base64.b64decode(img_url), gens[0].get("model") or "AI Horde SD"
    except Exception as e:
        LOGGER.warning(f"[IMAGINE] AI Horde: {e}")
    return None, ""


@router.message(Command("imagine", "art", prefix="/!"))
async def imagine_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.answer("🎨 Example: <code>/imagine anime girl blue ribbon neon sakura</code>", parse_mode="HTML")

    prompt = p[1].strip()[:400]
    wait = await message.reply("🎨 <i>Painting your vision (may take a few seconds)...</i>", parse_mode="HTML")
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

    await wait.edit_text(
        "💢 Image queue timed out or rate-limited!\n"
        "<i>Tip: Add free <code>CLOUDFLARE_ACCOUNT_ID</code> + <code>CLOUDFLARE_API_TOKEN</code> (no card needed) in Render env for instant FLUX.1 Schnell images!</i>",
        parse_mode="HTML",
    )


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
        return
    text = (message.text or message.caption or "").strip()
    if not text or text.startswith(("/", "!")):
        return

    feed = CHAT_FEED.get(message.chat.id, [])
    feed.append((message.from_user.id, message.from_user.first_name or "User", text))
    CHAT_FEED[message.chat.id] = feed[-25:]

    if await get_bot_config(f"ai_off_{message.chat.id}"):
        return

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