import re
import html
import urllib.parse
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message

BTN_RE = re.compile(r"\[([^\[\]]+?)\]\(buttonurl://(https?://[^\s\)]+?)(:same)?\)", re.I)


# ==============================================================================
# FANCY AESTHETIC TEXT UI ENGINE
# ==============================================================================
def header(title: str, icon: str = "🌸") -> str:
    """Renders: ❰ TITLE ICON ❱"""
    return f"❰ <b>{html.escape(title.upper())}</b> {icon} ❱\n"


def field(label: str, value: object, icon: str = "◉") -> str:
    """Renders: ◉ Label: Value"""
    val_str = html.escape(str(value)) if not str(value).startswith(("<", "&lt;")) else str(value)
    return f"{icon} <b>{html.escape(label)}:</b> {val_str}"


def section(title: str, items: list[tuple[str, object]], icon: str = "⦿") -> str:
    """
    Renders structured block:
    ┏━⦿ TITLE:
    ┣ Key: Val
    ┗━━━━━━━━━━━━⦿
    """
    lines = [f"┏━{icon} <b>{html.escape(title.upper())}:</b>"]
    for i, (k, v) in enumerate(items):
        is_last = (i == len(items) - 1)
        prefix = "┗ " if is_last else "┣ "
        val_str = html.escape(str(v)) if not str(v).startswith(("<", "&lt;")) else str(v)
        lines.append(f"{prefix}<i>{html.escape(k)}:</i> {val_str}")
    if not items:
        lines.append(f"┗━━━━━━━━━━━━{icon}")
    else:
        lines.append(f"┗━━━━━━━━━━━━{icon}")
    return "\n".join(lines)


def progress_bar(val: int, mx: int, length: int = 10) -> str:
    """Renders aesthetic hollow/solid RPG bar: [▰▰▰▱▱▱▱▱▱▱]"""
    if mx <= 0:
        return "▱" * length
    ratio = max(0.0, min(1.0, val / mx))
    filled = round(ratio * length)
    return "[" + "▰" * filled + "▱" * (length - filled) + "]"


def badge(text: str) -> str:
    return f"⟦ <code>{html.escape(text)}</code> ⟧"


# ==============================================================================
# BUTTONS, TEMPLATES & MENTIONS
# ==============================================================================
def btn(text: str, cb: str = None, url: str = None, style: str = "primary") -> InlineKeyboardButton:
    if url:
        return InlineKeyboardButton(text=text, url=url, style=style)
    return InlineKeyboardButton(text=text, callback_data=cb, style=style)


def mention_html(user) -> str:
    name = getattr(user, "first_name", None) or getattr(user, "full_name", None) or "User"
    return f'<a href="tg://user?id={user.id}">{html.escape(name)}</a>'


def fmt_dur(seconds: int | float) -> str:
    s = max(0, int(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = []
    if d: parts.append(f"{d}d")
    if h: parts.append(f"{h}h")
    if m: parts.append(f"{m}m")
    if not parts: parts.append(f"{s}s")
    return " ".join(parts)


def parse_duration(tok: str) -> int | None:
    m = re.fullmatch(r"(\d+)([smhdw])", tok.strip().lower())
    if not m:
        return None
    val, unit = int(m.group(1)), m.group(2)
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    return val * mult if val > 0 else None


def parse_buttons_and_text(raw: str) -> tuple[str, InlineKeyboardMarkup | None]:
    rows: list[list[InlineKeyboardButton]] = []
    def _sub(match):
        label, url, same = match.group(1).strip(), match.group(2).strip(), bool(match.group(3))
        b = InlineKeyboardButton(text=label, url=url, style="primary")
        if same and rows:
            rows[-1].append(b)
        else:
            rows.append([b])
        return ""
    cleaned = BTN_RE.sub(_sub, raw or "").strip()
    return cleaned, (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


def format_template(raw: str, user=None, chat_title: str = "Group", count: int = None) -> tuple[str, InlineKeyboardMarkup | None]:
    txt, kb = parse_buttons_and_text(raw)
    safe = html.escape(txt)
    if user:
        rep = {
            "{first}": html.escape(getattr(user, "first_name", "User") or "User"),
            "{last}": html.escape(getattr(user, "last_name", "") or ""),
            "{fullname}": html.escape(getattr(user, "full_name", "User") or "User"),
            "{name}": html.escape(getattr(user, "first_name", "User") or "User"),
            "{username}": f"@{html.escape(user.username)}" if getattr(user, "username", None) else mention_html(user),
            "{mention}": mention_html(user),
            "{id}": f"<code>{user.id}</code>",
        }
        for k, v in rep.items():
            safe = safe.replace(k, v)
    safe = safe.replace("{chat}", html.escape(chat_title)).replace("{chatname}", html.escape(chat_title))
    if count is not None:
        safe = safe.replace("{count}", str(count))
    return safe, kb


def extract_media(msg: Message) -> tuple[str | None, str | None, str]:
    if msg.photo: return "photo", msg.photo[-1].file_id, (msg.caption or "")
    if msg.animation: return "animation", msg.animation.file_id, (msg.caption or "")
    if msg.video: return "video", msg.video.file_id, (msg.caption or "")
    if msg.sticker: return "sticker", msg.sticker.file_id, ""
    if msg.document: return "document", msg.document.file_id, (msg.caption or "")
    if msg.voice: return "voice", msg.voice.file_id, (msg.caption or "")
    if msg.audio: return "audio", msg.audio.file_id, (msg.caption or "")
    return None, None, (msg.text or msg.caption or "")


async def send_media_template(bot, chat_id: int, text: str, media_type: str = None, file_id: str = None, markup=None, reply_to: int = None):
    kw = {"reply_markup": markup, "reply_to_message_id": reply_to}
    if not media_type or not file_id:
        return await bot.send_message(chat_id, text or "🌸", parse_mode="HTML", disable_web_page_preview=True, **kw)
    cap = (text or "")[:1024] or None
    if media_type == "photo": return await bot.send_photo(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "animation": return await bot.send_animation(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "video": return await bot.send_video(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "document": return await bot.send_document(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "voice": return await bot.send_voice(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "audio": return await bot.send_audio(chat_id, file_id, caption=cap, parse_mode="HTML", **kw)
    if media_type == "sticker": return await bot.send_sticker(chat_id, file_id, **kw)
    return await bot.send_message(chat_id, text or "🌸", parse_mode="HTML", **kw)