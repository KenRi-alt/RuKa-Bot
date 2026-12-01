import html
from aiogram.types import Message, CallbackQuery, ChatPermissions
from RUKA.utils.db import (
    get_connection, get_log_channel, get_chat_settings, resolve_username
)


async def resolve_chat(message: Message, allow_connect: bool = True) -> tuple[int | None, str, bool]:
    """Returns (chat_id, chat_title, is_connected_pm)."""
    if message.chat.type in ("group", "supergroup"):
        return message.chat.id, (message.chat.title or "Group"), False
    if allow_connect and message.from_user:
        conn = await get_connection(message.from_user.id)
        if cid := conn.get("chat_id"):
            try:
                ch = await message.bot.get_chat(cid)
                return cid, (ch.title or str(cid)), True
            except Exception:
                return cid, str(cid), True
    return None, "", False


async def is_user_admin(bot, chat_id: int, user_id: int) -> bool:
    try:
        m = await bot.get_chat_member(chat_id, user_id)
        return m.status in ("creator", "administrator")
    except Exception:
        return False


async def require_admin(
    event: Message | CallbackQuery,
    right: str = None,
    bot_right: str = None,
    allow_connect: bool = True,
    notify: bool = True,
) -> tuple[bool, int | None]:
    bot = event.bot
    uid = event.from_user.id if event.from_user else None

    if isinstance(event, CallbackQuery):
        cid = event.message.chat.id
        if event.message.chat.type == "private":
            conn = await get_connection(uid) if uid else {}
            cid = conn.get("chat_id")
            if not cid:
                if notify: await event.answer("❌ Not connected to a group!", show_alert=True)
                return False, None
    else:
        cid, _, _ = await resolve_chat(event, allow_connect=allow_connect)
        if not cid:
            if notify: await event.reply("🌸 Use this in a group, or connect one in PM with <code>/connect</code>!", parse_mode="HTML")
            return False, None
        if event.sender_chat and event.sender_chat.id == cid:
            return True, cid

    if not uid:
        return False, cid

    try:
        mem = await bot.get_chat_member(cid, uid)
    except Exception:
        return False, cid

    if mem.status != "creator":
        if mem.status != "administrator":
            msg = "❌ You must be a group admin to do that!"
            if notify:
                if isinstance(event, CallbackQuery): await event.answer(msg, show_alert=True)
                else: await event.reply(msg, parse_mode="HTML")
            return False, cid
        if right and not getattr(mem, right, False):
            nice = right.replace("can_", "").replace("_", " ").title()
            msg = f"❌ You're missing the <b>{nice}</b> permission!"
            if notify:
                if isinstance(event, CallbackQuery): await event.answer(msg.replace("<b>", "").replace("</b>", ""), show_alert=True)
                else: await event.reply(msg, parse_mode="HTML")
            return False, cid

    if bot_right:
        try:
            me = await bot.get_me()
            bmem = await bot.get_chat_member(cid, me.id)
            if bmem.status != "administrator" or not getattr(bmem, bot_right, False):
                nice = bot_right.replace("can_", "").replace("_", " ").title()
                msg = f"💢 I need the <b>{nice}</b> admin permission first!"
                if notify:
                    if isinstance(event, CallbackQuery): await event.answer(msg.replace("<b>", "").replace("</b>", ""), show_alert=True)
                    else: await event.reply(msg, parse_mode="HTML")
                return False, cid
        except Exception:
            pass

    return True, cid


async def resolve_target(message: Message) -> tuple[int | None, str, str]:
    """Resolves target via reply, text_mention, @username, or user_id. Returns (uid, label, trailing_args)."""
    text = message.text or ""
    parts = text.split(None, 2)
    args = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""

    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        return u.id, html.escape(u.full_name or str(u.id)), args

    if message.entities:
        for ent in message.entities:
            if ent.type == "text_mention" and ent.user:
                rest = (text[ent.offset + ent.length:]).strip()
                return ent.user.id, html.escape(ent.user.full_name or str(ent.user.id)), rest

    if len(parts) >= 2:
        tok = parts[1].strip()
        rest = parts[2].strip() if len(parts) >= 3 else ""
        if tok.lstrip("-").isdigit():
            uid = int(tok)
            try:
                ch = await message.bot.get_chat(uid)
                return uid, html.escape(ch.full_name or ch.title or tok), rest
            except Exception:
                return uid, tok, rest
        if tok.startswith("@"):
            cached = await resolve_username(tok)
            if cached:
                return cached[0], html.escape(cached[1]), rest
            try:
                ch = await message.bot.get_chat(tok)
                return ch.id, html.escape(ch.full_name or ch.title or tok), rest
            except Exception:
                pass

    return None, "", args


async def get_chat_default_perms(bot, chat_id: int) -> ChatPermissions:
    try:
        ch = await bot.get_chat(chat_id)
        if ch.permissions:
            return ch.permissions
    except Exception:
        pass
    return ChatPermissions(
        can_send_messages=True, can_send_audios=True, can_send_documents=True,
        can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
        can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
        can_add_web_page_previews=True,
    )


async def send_log(bot, chat_id: int, category: str, text_html: str):
    lid = await get_log_channel(chat_id)
    if not lid:
        return
    try:
        s = await get_chat_settings(chat_id)
        cats = (s.get("log_cats") or "all").split(",")
        if "all" not in cats and category not in cats:
            return
        await bot.send_message(lid, text_html, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        pass