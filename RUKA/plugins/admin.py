import html
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery, ChatPermissions, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA.utils.perms import (
    require_admin,
    resolve_target,
    resolve_chat,
    is_user_admin,
    get_chat_default_perms,
    send_log,
)
from RUKA.utils.ui import parse_duration, fmt_dur, mention_html

router = Router()


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _err(e: Exception) -> str:
    t = str(e)
    if "CHAT_ADMIN_REQUIRED" in t or "RIGHT_FORBIDDEN" in t or "not enough rights" in t.lower():
        return "💢 I lack the admin permission for that (or they weren't promoted by me)!"
    if "USER_ADMIN_INVALID" in t or "owner" in t.lower() or "creator" in t.lower():
        return "💢 I can't punish another admin or the group owner!"
    return f"💢 Failed: <code>{html.escape(t.split(':')[-1].strip())}</code>"


def _split_dur_reason(rest: str) -> tuple[int | None, str]:
    toks = rest.strip().split(None, 1)
    if not toks:
        return None, ""
    secs = parse_duration(toks[0])
    if secs:
        return secs, (toks[1].strip() if len(toks) > 1 else "")
    return None, rest.strip()


def _strip_reply_reason(message: Message, rest: str) -> str:
    return rest.strip() if message.reply_to_message else rest


# ==============================================================================
# 1. /adminpanel & /lockdown
# ==============================================================================
@router.message(Command("adminpanel", prefix="/!"))
async def admin_panel(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    ch = await message.bot.get_chat(cid)
    can_talk = ch.permissions.can_send_messages if ch.permissions else True
    btns = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔒 Lockdown Chat" if can_talk else "🔓 Unlock Chat", callback_data=f"adm_lockdown_{cid}", style="danger" if can_talk else "success"),
            InlineKeyboardButton(text="🩺 Bot Health", callback_data=f"adm_health_{cid}", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🔗 Invite Link", callback_data=f"adm_invite_{cid}", style="primary"),
            InlineKeyboardButton(text="📌 Unpin All", callback_data=f"adm_unpinall_{cid}", style="danger"),
        ],
        [
            InlineKeyboardButton(text="📖 Cmd Guide", callback_data=f"adm_guide_{cid}", style="primary"),
            InlineKeyboardButton(text="❌ Close", callback_data=f"adm_close_{cid}", style="danger"),
        ],
    ])
    await message.reply(
        f"💓 <b>Ruka's Admin Control Panel</b>\n"
        f"💬 <b>Group:</b> <code>{html.escape(ch.title or str(cid))}</code>",
        reply_markup=btns,
        parse_mode="HTML",
    )


@router.message(Command("lockdown", prefix="/!"))
async def lockdown_cmd(message: Message):
    ok, cid = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members")
    if not ok:
        return
    p = message.text.split()
    ch = await message.bot.get_chat(cid)
    cur_open = ch.permissions.can_send_messages if ch.permissions else True
    turn_on = (p[1].lower() in ("on", "lock", "yes")) if len(p) > 1 else cur_open

    try:
        if turn_on:
            await message.bot.set_chat_permissions(cid, ChatPermissions(can_send_messages=False))
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔓 Unlock Chat", callback_data=f"adm_unlock_{cid}", style="success")]])
            await message.reply("🔒 <b>LOCKDOWN ACTIVE!</b> Non-admins cannot send messages.", reply_markup=kb, parse_mode="HTML")
            await send_log(message.bot, cid, "admin", f"🔒 <b>Lockdown ON</b> by {mention_html(message.from_user)}")
        else:
            await message.bot.set_chat_permissions(cid, ChatPermissions(
                can_send_messages=True, can_send_audios=True, can_send_documents=True,
                can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
                can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
                can_add_web_page_previews=True,
            ))
            await message.reply("🔓 <b>Lockdown Lifted!</b> Members can chat again.", parse_mode="HTML")
            await send_log(message.bot, cid, "admin", f"🔓 <b>Lockdown OFF</b> by {mention_html(message.from_user)}")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


# ==============================================================================
# 2. BANS & KICKS (/ban, /unban, /tban, /dban, /sban, /kick, /dkick, /skick)
# ==============================================================================
@router.message(Command("ban", "unban", "tban", "dban", "sban", prefix="/!"))
async def ban_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members")
    if not ok:
        return
    cmd = _cmd(message)
    tid, label, rest = await resolve_target(message)

    if cmd == "sban":
        try:
            await message.delete()
        except Exception:
            pass
        if tid and not await is_user_admin(message.bot, cid, tid):
            try:
                await message.bot.ban_chat_member(cid, tid)
                await send_log(message.bot, cid, "admin", f"🔨 <b>Silent Ban:</b> <code>{tid}</code> by {mention_html(message.from_user)}")
            except Exception:
                pass
        return

    if cmd == "dban":
        if not message.reply_to_message or not message.reply_to_message.from_user:
            return await message.reply("💢 Reply to a message to delete &amp; ban!", parse_mode="HTML")
        tid = message.reply_to_message.from_user.id
        label = html.escape(message.reply_to_message.from_user.full_name)
        try:
            await message.reply_to_message.delete()
        except Exception:
            pass

    if not tid:
        return await message.reply(f"🌸 Reply or pass <code>@username</code> / ID for <code>/{cmd}</code>!", parse_mode="HTML")
    if cmd != "unban" and await is_user_admin(message.bot, cid, tid):
        return await message.reply("💢 I can't ban an admin!", parse_mode="HTML")

    try:
        if cmd == "unban":
            await message.bot.unban_chat_member(cid, tid, only_if_banned=True)
            await message.reply(f"🌸 Unbanned <b>{label}</b> (<code>{tid}</code>)!", parse_mode="HTML")
            return await send_log(message.bot, cid, "admin", f"🔓 <b>Unbanned:</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}")

        if cmd == "tban":
            secs, reason = _split_dur_reason(rest)
            if not secs:
                return await message.reply("⏳ Usage: <code>/tban [@user] 2h [reason]</code>", parse_mode="HTML")
            until = datetime.now(timezone.utc) + timedelta(seconds=secs)
            await message.bot.ban_chat_member(cid, tid, until_date=until)
            rsn_txt = f"\n📝 <b>Reason:</b> <i>{html.escape(reason)}</i>" if reason else ""
            await message.reply(f"⏳ <b>Temp-Banned {label}</b> for <code>{fmt_dur(secs)}</code>!{rsn_txt}", parse_mode="HTML")
            return await send_log(message.bot, cid, "admin", f"⏳ <b>Temp-Ban ({fmt_dur(secs)}):</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}{rsn_txt}")

        reason = _strip_reply_reason(message, rest)
        await message.bot.ban_chat_member(cid, tid)
        rsn_txt = f"\n📝 <b>Reason:</b> <i>{html.escape(reason)}</i>" if reason else ""
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔓 Unban", callback_data=f"adm_unban_{cid}_{tid}", style="success")]])
        await message.reply(f"🔨 <b>Banned {label}</b> (<code>{tid}</code>)!{rsn_txt}", reply_markup=kb, parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"🔨 <b>Banned:</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}{rsn_txt}")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


@router.message(Command("kick", "dkick", "skick", prefix="/!"))
async def kick_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members")
    if not ok:
        return
    cmd = _cmd(message)
    tid, label, rest = await resolve_target(message)
    if not tid:
        return await message.reply(f"🌸 Reply or pass <code>@username</code> / ID to <code>/{cmd}</code>!", parse_mode="HTML")
    if await is_user_admin(message.bot, cid, tid):
        return await message.reply("💢 I can't kick an admin!", parse_mode="HTML")

    try:
        if cmd == "dkick" and message.reply_to_message:
            try:
                await message.reply_to_message.delete()
            except Exception:
                pass
        elif cmd == "skick":
            try:
                await message.delete()
            except Exception:
                pass
        await message.bot.ban_chat_member(cid, tid)
        await message.bot.unban_chat_member(cid, tid)
        rsn = _strip_reply_reason(message, rest)
        rsn_txt = f"\n📝 <b>Reason:</b> <i>{html.escape(rsn)}</i>" if rsn else ""
        if cmd != "skick":
            await message.reply(f"👢 <b>Kicked {label}</b> (<code>{tid}</code>)!{rsn_txt}", parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"👢 <b>Kicked:</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}{rsn_txt}")
    except Exception as e:
        if cmd != "skick":
            await message.reply(_err(e), parse_mode="HTML")


# ==============================================================================
# 3. MUTES (/mute, /unmute, /tmute, /dmute, /smute)
# ==============================================================================
@router.message(Command("mute", "unmute", "tmute", "dmute", "smute", prefix="/!"))
async def mute_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members")
    if not ok:
        return
    cmd = _cmd(message)
    tid, label, rest = await resolve_target(message)

    if cmd == "smute":
        try:
            await message.delete()
        except Exception:
            pass
        if tid and not await is_user_admin(message.bot, cid, tid):
            try:
                await message.bot.restrict_chat_member(cid, tid, ChatPermissions(can_send_messages=False))
                await send_log(message.bot, cid, "admin", f"🔇 <b>Silent Mute:</b> <code>{tid}</code> by {mention_html(message.from_user)}")
            except Exception:
                pass
        return

    if cmd == "dmute" and message.reply_to_message:
        tid = message.reply_to_message.from_user.id
        label = html.escape(message.reply_to_message.from_user.full_name)
        try:
            await message.reply_to_message.delete()
        except Exception:
            pass

    if not tid:
        return await message.reply(f"🌸 Reply or pass <code>@username</code> / ID for <code>/{cmd}</code>!", parse_mode="HTML")
    if cmd != "unmute" and await is_user_admin(message.bot, cid, tid):
        return await message.reply("💢 I can't mute an admin!", parse_mode="HTML")

    try:
        if cmd == "unmute":
            perms = await get_chat_default_perms(message.bot, cid)
            await message.bot.restrict_chat_member(cid, tid, perms)
            await message.reply(f"🔊 <b>Unmuted {label}</b> — full permissions restored!", parse_mode="HTML")
            return await send_log(message.bot, cid, "admin", f"🔊 <b>Unmuted:</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}")

        if cmd == "tmute":
            secs, reason = _split_dur_reason(rest)
            if not secs:
                return await message.reply("⏳ Usage: <code>/tmute [@user] 30m [reason]</code>", parse_mode="HTML")
            until = datetime.now(timezone.utc) + timedelta(seconds=secs)
            await message.bot.restrict_chat_member(cid, tid, ChatPermissions(can_send_messages=False), until_date=until)
            rsn_txt = f"\n📝 <b>Reason:</b> <i>{html.escape(reason)}</i>" if reason else ""
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔊 Unmute", callback_data=f"adm_unmute_{cid}_{tid}", style="success")]])
            await message.reply(f"🤐 <b>Temp-Muted {label}</b> for <code>{fmt_dur(secs)}</code>!{rsn_txt}", reply_markup=kb, parse_mode="HTML")
            return await send_log(message.bot, cid, "admin", f"🤐 <b>Temp-Mute ({fmt_dur(secs)}):</b> {label} by {mention_html(message.from_user)}{rsn_txt}")

        reason = _strip_reply_reason(message, rest)
        await message.bot.restrict_chat_member(cid, tid, ChatPermissions(can_send_messages=False))
        rsn_txt = f"\n📝 <b>Reason:</b> <i>{html.escape(reason)}</i>" if reason else ""
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔊 Unmute", callback_data=f"adm_unmute_{cid}_{tid}", style="success")]])
        await message.reply(f"🔇 <b>Muted {label}</b>!{rsn_txt}", reply_markup=kb, parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"🔇 <b>Muted:</b> {label} (<code>{tid}</code>) by {mention_html(message.from_user)}{rsn_txt}")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


# ==============================================================================
# 4. PURGE, PIN, PROMOTE & GROUP SETTINGS
# ==============================================================================
@router.message(Command("purge", "spurge", "del", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def purge_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_delete_messages", bot_right="can_delete_messages", allow_connect=False)
    if not ok:
        return
    cmd = _cmd(message)
    if cmd == "del":
        try:
            if message.reply_to_message:
                await message.reply_to_message.delete()
            await message.delete()
        except Exception as e:
            await message.reply(_err(e), parse_mode="HTML")
        return

    if not message.reply_to_message:
        return await message.reply("🧹 Reply to the first message to start purging from!", parse_mode="HTML")

    ids = list(range(message.reply_to_message.message_id, message.message_id + 1))
    deleted = 0
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        try:
            await message.bot.delete_messages(cid, chunk)
            deleted += len(chunk)
        except Exception:
            for mid in chunk:
                try:
                    await message.bot.delete_message(cid, mid)
                    deleted += 1
                except Exception:
                    pass

    if cmd == "purge":
        done = await message.answer(f"✨ Purged <code>{deleted}</code> messages!", parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"🧹 <b>Purged {deleted} messages</b> by {mention_html(message.from_user)}")
        await asyncio.sleep(2.5)
        try:
            await done.delete()
        except Exception:
            pass


@router.message(Command("pin", "unpin", "unpinall", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def pin_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_pin_messages", bot_right="can_pin_messages", allow_connect=False)
    if not ok:
        return
    cmd = _cmd(message)
    try:
        if cmd == "unpinall":
            await message.bot.unpin_all_chat_messages(cid)
            await send_log(message.bot, cid, "admin", f"📌 <b>Unpinned All</b> by {mention_html(message.from_user)}")
            return await message.reply("📌 All pinned messages cleared!", parse_mode="HTML")
        if cmd == "unpin":
            if message.reply_to_message:
                await message.bot.unpin_chat_message(cid, message.reply_to_message.message_id)
            else:
                await message.bot.unpin_chat_message(cid)
            return await message.reply("📌 Unpinned!", parse_mode="HTML")
        if not message.reply_to_message:
            return await message.reply("📌 Reply to a message to pin it!", parse_mode="HTML")
        loud = len(message.text.split()) > 1 and message.text.split()[1].lower() in ("loud", "notify")
        await message.bot.pin_chat_message(cid, message.reply_to_message.message_id, disable_notification=not loud)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📌 Unpin", callback_data=f"adm_unpin_{cid}_{message.reply_to_message.message_id}", style="danger")]])
        await message.reply("📌 <b>Pinned!</b>", reply_markup=kb, parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"📌 <b>Pinned message</b> by {mention_html(message.from_user)}")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


@router.message(Command("promote", "fullpromote", "demote", "settitle", prefix="/!"))
async def promote_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_promote_members", bot_right="can_promote_members")
    if not ok:
        return
    cmd = _cmd(message)
    tid, label, rest = await resolve_target(message)
    if not tid:
        return await message.reply(f"🌸 Reply or pass <code>@username</code> / ID for <code>/{cmd}</code>!", parse_mode="HTML")

    try:
        if cmd == "demote":
            await message.bot.promote_chat_member(cid, tid)
            await send_log(message.bot, cid, "admin", f"⬇️ <b>Demoted:</b> {label} by {mention_html(message.from_user)}")
            return await message.reply(f"⬇️ Demoted <b>{label}</b>.", parse_mode="HTML")

        if cmd == "settitle":
            title = _strip_reply_reason(message, rest)[:16]
            if not title:
                return await message.reply("🏷️ Usage: <code>/settitle [@user] &lt;title&gt;</code>", parse_mode="HTML")
            await message.bot.set_chat_administrator_custom_title(cid, tid, title)
            return await message.reply(f"🏷️ Set title for <b>{label}</b> to <code>{html.escape(title)}</code>!", parse_mode="HTML")

        me = await message.bot.get_me()
        bmem = await message.bot.get_chat_member(cid, me.id)
        full = cmd == "fullpromote"
        await message.bot.promote_chat_member(
            cid, tid,
            can_manage_chat=bool(full and getattr(bmem, "can_manage_chat", False)),
            can_promote_members=bool(full and getattr(bmem, "can_promote_members", False)),
            can_change_info=bool(full and getattr(bmem, "can_change_info", False)),
            can_delete_messages=bool(getattr(bmem, "can_delete_messages", False)),
            can_restrict_members=bool(getattr(bmem, "can_restrict_members", False)),
            can_invite_users=bool(getattr(bmem, "can_invite_users", False)),
            can_pin_messages=bool(getattr(bmem, "can_pin_messages", False)),
            can_manage_video_chats=bool(getattr(bmem, "can_manage_video_chats", False)),
        )
        title = _strip_reply_reason(message, rest)[:16]
        if title:
            try:
                await message.bot.set_chat_administrator_custom_title(cid, tid, title)
            except Exception:
                pass
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬇️ Demote", callback_data=f"adm_demote_{cid}_{tid}", style="danger")]])
        await message.reply(f"💓 <b>Promoted {label}</b>!", reply_markup=kb, parse_mode="HTML")
        await send_log(message.bot, cid, "admin", f"💓 <b>Promoted:</b> {label} by {mention_html(message.from_user)}")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


@router.message(Command("invitelink", "revokeinvite", "setgtitle", "setgdesc", "delgpic", "slowmode", "admins", "bots", prefix="/!"))
async def group_misc_cmds(message: Message):
    cmd = _cmd(message)
    cid, title, _ = await resolve_chat(message)
    if not cid:
        return await message.reply("🌸 Use this in a group or <code>/connect</code> to one in PM!", parse_mode="HTML")

    if cmd == "admins":
        adms = await message.bot.get_chat_administrators(cid)
        lines = [f"🛡️ <b>{html.escape(title)} — Admins</b>\n"]
        for m in adms:
            if not m.user.is_bot:
                ic = "👑" if m.status == "creator" else "⭐"
                role = f" (<i>{html.escape(m.custom_title)}</i>)" if getattr(m, "custom_title", None) else ""
                lines.append(f"{ic} {mention_html(m.user)}{role}")
        return await message.reply("\n".join(lines), parse_mode="HTML")

    if cmd == "bots":
        adms = await message.bot.get_chat_administrators(cid)
        bots = [f"🤖 {mention_html(m.user)} (<code>@{m.user.username or 'bot'}</code>)" for m in adms if m.user.is_bot]
        return await message.reply(f"🤖 <b>Admin Bots in {html.escape(title)}:</b>\n\n" + ("\n".join(bots) or "None"), parse_mode="HTML")

    try:
        if cmd in ("invitelink", "revokeinvite"):
            ok, _ = await require_admin(message, right="can_invite_users", bot_right="can_invite_users")
            if not ok:
                return
            if cmd == "revokeinvite":
                cur = await message.bot.export_chat_invite_link(cid)
                new = (await message.bot.revoke_chat_invite_link(cid, cur)).invite_link
                await send_log(message.bot, cid, "admin", f"🔄 <b>Invite Revoked</b> by {mention_html(message.from_user)}")
                return await message.reply(f"🔄 <b>New Invite Link:</b>\n<code>{new}</code>", parse_mode="HTML")
            link = await message.bot.export_chat_invite_link(cid)
            return await message.reply(f"🔗 <b>Invite Link:</b>\n<code>{link}</code>", parse_mode="HTML")

        if cmd in ("setgtitle", "setgdesc", "delgpic"):
            ok, _ = await require_admin(message, right="can_change_info", bot_right="can_change_info")
            if not ok:
                return
            if cmd == "delgpic":
                await message.bot.delete_chat_photo(cid)
                return await message.reply("🗑️ Group photo deleted!", parse_mode="HTML")
            p = message.text.split(None, 1)
            if len(p) < 2:
                return await message.reply("🌸 Provide the new text!", parse_mode="HTML")
            if cmd == "setgtitle":
                await message.bot.set_chat_title(cid, p[1][:128])
                return await message.reply(f"✨ Group title updated to <b>{html.escape(p[1][:128])}</b>!", parse_mode="HTML")
            await message.bot.set_chat_description(cid, p[1][:255])
            return await message.reply("📝 Group description updated!", parse_mode="HTML")

        if cmd == "slowmode":
            ok, _ = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members")
            if not ok:
                return
            p = message.text.split()
            if len(p) < 2:
                return await message.reply("🐢 Usage: <code>/slowmode 10</code>, <code>1m</code>, or <code>0</code>", parse_mode="HTML")
            sec = 0 if p[1] == "0" else (int(p[1]) if p[1].isdigit() else parse_duration(p[1]))
            if sec is None or sec not in (0, 5, 10, 15, 30, 60, 300, 900, 3600):
                return await message.reply("💢 Telegram slowmode supports: <code>0, 5s, 10s, 15s, 30s, 1m, 5m, 15m, 1h</code>", parse_mode="HTML")
            await message.bot.set_chat_slow_mode_delay(cid, sec)
            await message.reply(f"🐢 Slowmode: <b>{fmt_dur(sec)}</b>" if sec > 0 else "🐇 Slowmode <b>OFF</b>!", parse_mode="HTML")
    except Exception as e:
        await message.reply(_err(e), parse_mode="HTML")


# ==============================================================================
# 5. ADMIN CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith("adm_"))
async def admin_callbacks(query: CallbackQuery):
    parts = query.data.split("_")
    act = parts[1]
    cid = int(parts[2])

    if not await is_user_admin(query.bot, cid, query.from_user.id):
        return await query.answer("❌ Admins only!", show_alert=True)

    if act == "close":
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.answer()

    if act == "guide":
        return await query.answer("Use /ban, /tban, /mute, /tmute, /purge, /pin, /promote, /lockdown, /slowmode!", show_alert=True)

    if act == "health":
        me = await query.bot.get_me()
        bm = await query.bot.get_chat_member(cid, me.id)
        if bm.status != "administrator":
            return await query.answer("❌ Ruka is NOT an admin here!", show_alert=True)
        chk = lambda k: "✅" if getattr(bm, k, False) else "❌"
        txt = (
            f"🩺 <b>Ruka Group Health</b>\n"
            f"Del:{chk('can_delete_messages')} Ban:{chk('can_restrict_members')} "
            f"Pin:{chk('can_pin_messages')} Inv:{chk('can_invite_users')} Prom:{chk('can_promote_members')}"
        )
        return await query.answer(txt.replace("<b>", "").replace("</b>", ""), show_alert=True)

    if act == "invite":
        try:
            link = await query.bot.export_chat_invite_link(cid)
            await query.message.reply(f"🔗 <b>Invite Link:</b>\n<code>{link}</code>", parse_mode="HTML")
        except Exception as e:
            return await query.answer(_err(e).replace("<code>", "").replace("</code>", ""), show_alert=True)
        return await query.answer()

    if act == "unpinall":
        try:
            await query.bot.unpin_all_chat_messages(cid)
            return await query.answer("📌 All messages unpinned!", show_alert=True)
        except Exception as e:
            return await query.answer(_err(e), show_alert=True)

    if act in ("lockdown", "unlock"):
        try:
            ch = await query.bot.get_chat(cid)
            cur_open = ch.permissions.can_send_messages if ch.permissions else True
            turn_on = (act == "lockdown") and cur_open
            if turn_on:
                await query.bot.set_chat_permissions(cid, ChatPermissions(can_send_messages=False))
                await query.message.edit_text("🔒 <b>LOCKDOWN ACTIVE!</b> Non-admins muted.", parse_mode="HTML")
            else:
                await query.bot.set_chat_permissions(cid, ChatPermissions(
                    can_send_messages=True, can_send_audios=True, can_send_documents=True,
                    can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
                    can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
                    can_add_web_page_previews=True,
                ))
                await query.message.edit_text("🔓 <b>Lockdown Lifted!</b> Chat is open.", parse_mode="HTML")
        except Exception as e:
            return await query.answer(_err(e), show_alert=True)
        return await query.answer()

    tid = int(parts[3])
    try:
        if act == "unban":
            await query.bot.unban_chat_member(cid, tid, only_if_banned=True)
            await query.message.edit_text(f"🌸 Unbanned <code>{tid}</code>!", parse_mode="HTML")
        elif act == "unmute":
            await query.bot.restrict_chat_member(cid, tid, await get_chat_default_perms(query.bot, cid))
            await query.message.edit_text(f"🔊 Unmuted <code>{tid}</code>!", parse_mode="HTML")
        elif act == "demote":
            await query.bot.promote_chat_member(cid, tid)
            await query.message.edit_text(f"⬇️ Demoted <code>{tid}</code>!", parse_mode="HTML")
        elif act == "unpin":
            await query.bot.unpin_chat_message(cid, tid)
            await query.message.edit_text("📌 Unpinned!", parse_mode="HTML")
    except Exception as e:
        return await query.answer(_err(e), show_alert=True)
    await query.answer()