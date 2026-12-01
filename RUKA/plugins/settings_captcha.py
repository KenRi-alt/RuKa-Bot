import re
import html
import time
import random
import asyncio
from io import BytesIO

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    ChatJoinRequest,
    ChatPermissions,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

from RUKA.utils.db import (
    get_pool,
    get_chat_settings,
    toggle_setting,
    set_chat_field,
    set_bot_config,
    get_bot_config,
    add_filter,
    remove_filter,
    get_filters_full,
    disable_cmd,
    enable_cmd,
    get_disabled_cmds,
    get_chat_fed,
    is_fbanned,
    is_gbanned,
    set_lock,
    cache_user,
)
from RUKA.utils.perms import require_admin, resolve_chat, get_chat_default_perms, send_log
from RUKA.utils.ui import format_template, extract_media, send_media_template, mention_html
from RUKA.utils.image_gen import generate_4k_welcome

router = Router()

PENDING_CAPTCHA: set[tuple[int, int]] = set()
CAPTCHA_TRIES: dict[tuple[int, int], int] = {}
JOIN_TRACKER: dict[int, list[float]] = {}


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


# ==============================================================================
# 1. MULTI-TAB INTERACTIVE /settings DASHBOARD
# ==============================================================================
async def _settings_view(bot, cid: int, title: str, tab: str = "main") -> tuple[str, InlineKeyboardMarkup]:
    s = await get_chat_settings(cid)
    st = lambda v: "success" if v else "danger"
    ic = lambda v: "✅" if v else "❌"

    if tab == "sec":
        txt = (
            f"🛡️ <b>{html.escape(title)} — Security &amp; CAPTCHA</b>\n\n"
            f"• <b>CAPTCHA:</b> <code>{'ON' if s['captcha'] else 'OFF'}</code> ({s['captcha_mode'].title()}, {s.get('captcha_time', 120)}s)\n"
            f"• <b>Auto-Raid Shield:</b> <code>{s.get('auto_raid_thresh') or 'OFF'}</code> joins/10s\n"
            f"• <b>Anti-Channel:</b> <code>{'ON' if s.get('antichannel') else 'OFF'}</code> • <b>Anti-Scam:</b> <code>{'ON' if s.get('antiscam') else 'OFF'}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"{ic(s['captcha'])} CAPTCHA", callback_data=f"set_tog_{cid}_sec_captcha", style=st(s["captcha"])),
                InlineKeyboardButton(text=f"Mode: {s['captcha_mode'].title()}", callback_data=f"set_cyc_{cid}_sec_cmode", style="primary"),
            ],
            [
                InlineKeyboardButton(text=f"⏱️ Time: {s.get('captcha_time', 120)}s", callback_data=f"set_cyc_{cid}_sec_ctime", style="primary"),
                InlineKeyboardButton(text=f"{ic(s.get('captcha_kick', True))} Fail Kick", callback_data=f"set_tog_{cid}_sec_captcha_kick", style=st(s.get("captcha_kick", True))),
            ],
            [
                InlineKeyboardButton(text=f"{ic(s['antiraid'])} Anti-Raid", callback_data=f"set_tog_{cid}_sec_antiraid", style=st(s["antiraid"])),
                InlineKeyboardButton(text=f"⚡ Auto-Raid: {s.get('auto_raid_thresh') or 'OFF'}", callback_data=f"set_cyc_{cid}_sec_araid", style="primary"),
            ],
            [
                InlineKeyboardButton(text=f"{ic(s.get('antichannel'))} Anti-Channel", callback_data=f"set_tog_{cid}_sec_antichannel", style=st(s.get("antichannel"))),
                InlineKeyboardButton(text=f"{ic(s.get('antiscam'))} Anti-Scam", callback_data=f"set_tog_{cid}_sec_antiscam", style=st(s.get("antiscam"))),
            ],
            [
                InlineKeyboardButton(text=f"{ic(s['auto_approve'])} Auto-Approve", callback_data=f"set_tog_{cid}_sec_auto_approve", style=st(s["auto_approve"])),
                InlineKeyboardButton(text="🔙 Back", callback_data=f"set_tab_{cid}_main", style="primary"),
            ],
        ])
        return txt, kb

    if tab == "wel":
        txt = (
            f"👋 <b>{html.escape(title)} — Welcome, Goodbye &amp; Rules</b>\n\n"
            f"• <b>Welcome Card:</b> <code>{'ON' if s['welcome'] else 'OFF'}</code> (Clean Old: <code>{'ON' if s.get('clean_welcome', True) else 'OFF'}</code>)\n"
            f"• <b>Goodbye Msg:</b> <code>{'ON' if s.get('goodbye') else 'OFF'}</code>\n"
            f"• <b>Private Rules:</b> <code>{'ON' if s.get('private_rules') else 'OFF'}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"{ic(s['welcome'])} Welcome", callback_data=f"set_tog_{cid}_wel_welcome", style=st(s["welcome"])),
                InlineKeyboardButton(text=f"{ic(s.get('clean_welcome', True))} Clean Old", callback_data=f"set_tog_{cid}_wel_clean_welcome", style=st(s.get("clean_welcome", True))),
            ],
            [
                InlineKeyboardButton(text=f"{ic(s.get('goodbye'))} Goodbye", callback_data=f"set_tog_{cid}_wel_goodbye", style=st(s.get("goodbye"))),
                InlineKeyboardButton(text=f"{ic(s.get('private_rules'))} Private Rules", callback_data=f"set_tog_{cid}_wel_private_rules", style=st(s.get("private_rules"))),
            ],
            [
                InlineKeyboardButton(text="🔙 Back", callback_data=f"set_tab_{cid}_main", style="primary"),
                InlineKeyboardButton(text="❌ Close", callback_data=f"set_close_{cid}", style="danger"),
            ],
        ])
        return txt, kb

    if tab == "mod":
        txt = (
            f"⚠️ <b>{html.escape(title)} — Warns &amp; Anti-Flood</b>\n\n"
            f"• <b>Warn Limit:</b> <code>{s['warn_limit']}</code> → <code>{s['warn_mode'].upper()}</code>\n"
            f"• <b>Anti-Flood:</b> <code>{s['flood_limit'] or 'OFF'}</code> msgs / <code>{s.get('flood_timer', 5)}s</code> → <code>{s['flood_mode'].upper()}</code>\n"
            f"• <b>Clear Flood Msgs:</b> <code>{'ON' if s.get('clear_flood', True) else 'OFF'}</code> • <b>Lock Warns:</b> <code>{'ON' if s.get('lock_warns') else 'OFF'}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="➖ Warn", callback_data=f"set_cyc_{cid}_mod_wdec", style="danger"),
                InlineKeyboardButton(text=f"Limit: {s['warn_limit']}", callback_data=f"set_cyc_{cid}_mod_wmode", style="primary"),
                InlineKeyboardButton(text="➕ Warn", callback_data=f"set_cyc_{cid}_mod_winc", style="success"),
            ],
            [
                InlineKeyboardButton(text="➖ Flood", callback_data=f"set_cyc_{cid}_mod_fdec", style="danger"),
                InlineKeyboardButton(text=f"Flood: {s['flood_limit'] or 'OFF'}", callback_data=f"set_cyc_{cid}_mod_fmode", style="primary"),
                InlineKeyboardButton(text="➕ Flood", callback_data=f"set_cyc_{cid}_mod_finc", style="success"),
            ],
            [
                InlineKeyboardButton(text=f"{ic(s.get('clear_flood', True))} Clear Flood", callback_data=f"set_tog_{cid}_mod_clear_flood", style=st(s.get("clear_flood", True))),
                InlineKeyboardButton(text=f"{ic(s.get('lock_warns'))} Lock Warns", callback_data=f"set_tog_{cid}_mod_lock_warns", style=st(s.get("lock_warns"))),
            ],
            [
                InlineKeyboardButton(text="🔙 Back", callback_data=f"set_tab_{cid}_main", style="primary"),
                InlineKeyboardButton(text="❌ Close", callback_data=f"set_close_{cid}", style="danger"),
            ],
        ])
        return txt, kb

    # Main overview tab
    health = "⚠️ Check Admin"
    try:
        me = await bot.get_me()
        bm = await bot.get_chat_member(cid, me.id)
        if bm.status == "administrator":
            c = lambda k: "✅" if getattr(bm, k, False) else "❌"
            health = f"Del:{c('can_delete_messages')} Ban:{c('can_restrict_members')} Pin:{c('can_pin_messages')} Inv:{c('can_invite_users')}"
    except Exception:
        pass

    txt = (
        f"⚙️ <b>{html.escape(title)} — Control Center</b>\n"
        f"🩺 <b>Bot Perms:</b> <code>{health}</code>\n\n"
        f"Tap a toggle or open a category below:"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{ic(s['antilink'])} Anti-Link", callback_data=f"set_tog_{cid}_main_antilink", style=st(s["antilink"])),
            InlineKeyboardButton(text=f"{ic(s['nightmode'])} Night Mode", callback_data=f"set_tog_{cid}_main_nightmode", style=st(s["nightmode"])),
        ],
        [
            InlineKeyboardButton(text=f"{ic(s['cleanservice'])} Clean Service", callback_data=f"set_tog_{cid}_main_cleanservice", style=st(s["cleanservice"])),
            InlineKeyboardButton(text=f"{ic(s['cleancommand'])} Clean Cmds", callback_data=f"set_tog_{cid}_main_cleancommand", style=st(s["cleancommand"])),
        ],
        [
            InlineKeyboardButton(text="🛡️ Security & CAPTCHA", callback_data=f"set_tab_{cid}_sec", style="primary"),
            InlineKeyboardButton(text="👋 Welcome & Rules", callback_data=f"set_tab_{cid}_wel", style="primary"),
        ],
        [
            InlineKeyboardButton(text="⚠️ Warns & Flood", callback_data=f"set_tab_{cid}_mod", style="primary"),
            InlineKeyboardButton(text="❌ Close", callback_data=f"set_close_{cid}", style="danger"),
        ],
    ])
    return txt, kb


@router.message(Command("settings", prefix="/!"))
async def settings_panel(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    _, title, _ = await resolve_chat(message)
    txt, kb = await _settings_view(message.bot, cid, title, "main")
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("set_"))
async def settings_callbacks(query: CallbackQuery):
    parts = query.data.split("_")
    act = parts[1]
    cid = int(parts[2])

    ok, _ = await require_admin(query, allow_connect=True)
    if not ok:
        return

    if act == "close":
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.answer()

    ch = await query.bot.get_chat(cid)
    title = ch.title or str(cid)

    if act == "tab":
        tab = parts[3]
        txt, kb = await _settings_view(query.bot, cid, title, tab)
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    if act == "tog":
        tab, key = parts[3], "_".join(parts[4:])
        new_val = await toggle_setting(cid, key)
        if key == "nightmode":
            for lt in ("media", "stickers", "gif", "links"):
                await set_lock(cid, lt, new_val)
        elif key == "antilink":
            await set_lock(cid, "links", new_val)
        txt, kb = await _settings_view(query.bot, cid, title, tab)
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        await send_log(query.bot, cid, "settings", f"⚙️ <b>{key}</b> → <code>{'ON' if new_val else 'OFF'}</code> by {mention_html(query.from_user)}")
        return await query.answer(f"{key} → {'ON ✅' if new_val else 'OFF ❌'}")

    if act == "cyc":
        tab, what = parts[3], parts[4]
        s = await get_chat_settings(cid)
        if what == "cmode":
            nxt = "math" if s["captcha_mode"] == "button" else "button"
            await set_chat_field(cid, "captcha_mode", nxt)
        elif what == "ctime":
            opts = [60, 120, 180, 300]
            cur = s.get("captcha_time", 120)
            await set_chat_field(cid, "captcha_time", opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else 120)
        elif what == "araid":
            opts = [0, 5, 8, 12]
            cur = s.get("auto_raid_thresh", 0)
            await set_chat_field(cid, "auto_raid_thresh", opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else 5)
        elif what == "winc":
            await set_chat_field(cid, "warn_limit", min(10, s["warn_limit"] + 1))
        elif what == "wdec":
            await set_chat_field(cid, "warn_limit", max(1, s["warn_limit"] - 1))
        elif what == "wmode":
            ms = ["ban", "mute", "kick"]
            await set_chat_field(cid, "warn_mode", ms[(ms.index(s["warn_mode"]) + 1) % len(ms)] if s["warn_mode"] in ms else "ban")
        elif what == "finc":
            await set_chat_field(cid, "flood_limit", min(20, (s["flood_limit"] or 2) + 1))
        elif what == "fdec":
            nv = s["flood_limit"] - 1
            await set_chat_field(cid, "flood_limit", 0 if nv < 2 else nv)
        elif what == "fmode":
            ms = ["mute", "ban", "kick"]
            await set_chat_field(cid, "flood_mode", ms[(ms.index(s["flood_mode"]) + 1) % len(ms)] if s["flood_mode"] in ms else "mute")

        txt, kb = await _settings_view(query.bot, cid, title, tab)
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()


# ==============================================================================
# 2. WELCOME, GOODBYE, CAPTCHA & SECURITY COMMANDS
# ==============================================================================
@router.message(Command("welcome", "cleanwelcome", "goodbye", prefix="/!"))
async def wel_toggle_cmds(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    cmd = _cmd(message)
    col = {"welcome": "welcome", "cleanwelcome": "clean_welcome", "goodbye": "goodbye"}[cmd]
    p = message.text.split()
    if len(p) > 1 and p[1].lower() in ("on", "yes", "off", "no"):
        val = p[1].lower() in ("on", "yes")
        await set_chat_field(cid, col, val)
    else:
        val = await toggle_setting(cid, col)
    await message.reply(f"🌸 <b>{cmd.title()}</b> is now <b>{'ON ✅' if val else 'OFF ❌'}</b>!", parse_mode="HTML")


@router.message(Command("setwelcome", "resetwelcome", "setgoodbye", "resetgoodbye", "testwelcome", prefix="/!"))
async def wel_config_cmds(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    cmd = _cmd(message)

    if cmd == "resetwelcome":
        await set_bot_config(f"welcome_{cid}", None)
        await set_chat_field(cid, "welcome_media", None)
        return await message.reply("🌸 Welcome message reset to Ruka's 4K Welcome Card!", parse_mode="HTML")

    if cmd == "resetgoodbye":
        await set_chat_field(cid, "goodbye_text", None)
        await set_chat_field(cid, "goodbye_media", None)
        return await message.reply("👋 Goodbye message reset to default!", parse_mode="HTML")

    if cmd == "testwelcome":
        ch = await message.bot.get_chat(cid)
        return await _send_welcome_card(message.bot, message.chat.id, cid, ch.title or "Group", message.from_user)

    mtype, fid, txt = (None, None, "")
    if message.reply_to_message:
        mtype, fid, rtxt = extract_media(message.reply_to_message)
        txt = message.text.split(None, 1)[1] if len(message.text.split(None, 1)) > 1 else rtxt
    else:
        p = message.text.split(None, 1)
        txt = p[1] if len(p) > 1 else ""

    if not txt and not fid:
        return await message.reply(
            f"🌸 Usage: <code>/{cmd} Hey {{mention}}, welcome to {{chat}}!</code>\n"
            f"Placeholders: <code>{{mention}} {{first}} {{username}} {{id}} {{chat}} {{count}}</code>\n"
            f"Supports media replies &amp; <code>[Button](buttonurl://https://...)</code>!",
            parse_mode="HTML",
        )

    media_val = f"{mtype}:{fid}" if mtype and fid else None
    if cmd == "setwelcome":
        await set_bot_config(f"welcome_{cid}", txt or "Welcome {mention} to {chat}!")
        await set_chat_field(cid, "welcome_media", media_val)
        return await message.reply("🌸 Custom Welcome saved!", parse_mode="HTML")

    await set_chat_field(cid, "goodbye_text", txt or "👋 Goodbye {first}...")
    await set_chat_field(cid, "goodbye_media", media_val)
    await message.reply("👋 Custom Goodbye saved!", parse_mode="HTML")


@router.message(Command("captcha", "antiraid", "cleanservice", "cleancommand", "antichannel", "antiscam", prefix="/!"))
async def quick_toggle_cmd(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    cmd = _cmd(message)
    p = message.text.split()
    if len(p) > 1 and p[1].lower() in ("on", "yes", "off", "no"):
        new_val = p[1].lower() in ("on", "yes")
        await set_chat_field(cid, cmd, new_val)
    else:
        new_val = await toggle_setting(cid, cmd)
    if cmd == "antiraid" and not new_val:
        await set_chat_field(cid, "raid_until", 0.0)
    await send_log(message.bot, cid, "settings", f"🛡️ <b>{cmd}</b> → <code>{'ON' if new_val else 'OFF'}</code> by {mention_html(message.from_user)}")
    await message.reply(f"🛡️ <b>{cmd.capitalize()}</b> is now <b>{'ON ✅' if new_val else 'OFF ❌'}</b>!", parse_mode="HTML")


@router.message(Command("captchamode", "captchatime", "captchakick", "autoraid", "autoapprove", prefix="/!"))
async def captcha_cfg_cmds(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    cmd = _cmd(message)
    p = message.text.split()

    if cmd == "captchamode":
        if len(p) > 1 and p[1].lower() in ("button", "math"):
            await set_chat_field(cid, "captcha_mode", p[1].lower())
            return await message.reply(f"🛡️ CAPTCHA mode: <b>{p[1].lower()}</b>!", parse_mode="HTML")
        return await message.reply("Usage: <code>/captchamode button</code> or <code>/captchamode math</code>", parse_mode="HTML")

    if cmd == "captchatime":
        if len(p) > 1 and p[1].isdigit() and 30 <= int(p[1]) <= 600:
            await set_chat_field(cid, "captcha_time", int(p[1]))
            return await message.reply(f"⏱️ CAPTCHA timeout set to <code>{p[1]}s</code>!", parse_mode="HTML")
        return await message.reply("Usage: <code>/captchatime &lt;30-600&gt;</code>", parse_mode="HTML")

    if cmd == "captchakick":
        off = len(p) > 1 and p[1].lower() in ("off", "no")
        await set_chat_field(cid, "captcha_kick", not off)
        return await message.reply(f"👢 CAPTCHA Fail-Kick: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")

    if cmd == "autoraid":
        val = 0 if len(p) > 1 and p[1].lower() in ("off", "0") else (int(p[1]) if len(p) > 1 and p[1].isdigit() else None)
        if val is None or val > 50:
            return await message.reply("⚡ Usage: <code>/autoraid 6</code> (triggers if 6 join in 10s) or <code>/autoraid off</code>", parse_mode="HTML")
        await set_chat_field(cid, "auto_raid_thresh", val)
        return await message.reply(f"⚡ Auto-Raid threshold: <b>{f'{val} joins/10s' if val else 'OFF'}</b>!", parse_mode="HTML")

    off = len(p) > 1 and p[1].lower() in ("off", "no")
    await set_chat_field(cid, "auto_approve", not off)
    await message.reply("🚪 Join Request Auto-Approve: <b>OFF ❌</b>" if off else "🚪 Join Request Auto-Approve: <b>ON ✅</b>", parse_mode="HTML")


@router.chat_join_request()
async def handle_join_req(req: ChatJoinRequest):
    cid = req.chat.id
    if await is_gbanned(req.from_user.id):
        return await req.decline()
    if fed_id := await get_chat_fed(cid):
        if await is_fbanned(fed_id, req.from_user.id):
            return await req.decline()
    if (await get_chat_settings(cid)).get("auto_approve"):
        await req.approve()


# ==============================================================================
# 3. FORUM TOPICS
# ==============================================================================
@router.message(Command("newtopic", "closetopic", "reopentopic", "deletetopic", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def topic_cmds(message: Message):
    ok, cid = await require_admin(message, right="can_manage_topics", bot_right="can_manage_topics", allow_connect=False)
    if not ok:
        return
    cmd = _cmd(message)
    try:
        if cmd == "newtopic":
            p = message.text.split(None, 1)
            if len(p) < 2:
                return await message.reply("🧵 Usage: <code>/newtopic &lt;Topic Name&gt;</code>", parse_mode="HTML")
            t = await message.bot.create_forum_topic(cid, name=p[1][:128])
            return await message.reply(f"🧵 Created topic <b>{html.escape(t.name)}</b>!", parse_mode="HTML")
        if not message.message_thread_id:
            return await message.reply("💢 Run this inside a Forum Topic!", parse_mode="HTML")
        if cmd == "closetopic":
            await message.bot.close_forum_topic(cid, message.message_thread_id)
            return await message.reply("🔒 Topic closed!", parse_mode="HTML")
        if cmd == "reopentopic":
            await message.bot.reopen_forum_topic(cid, message.message_thread_id)
            return await message.reply("🔓 Topic reopened!", parse_mode="HTML")
        await message.bot.delete_forum_topic(cid, message.message_thread_id)
    except Exception as e:
        await message.reply(f"💢 Topic failed: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 4. UNIFIED WELCOME / CAPTCHA / AUTO-RAID / CLEAN-SERVICE PIPELINE
# ==============================================================================
async def _send_welcome_card(bot, reply_chat_id: int, cfg_chat_id: int, chat_title: str, user):
    s = await get_chat_settings(cfg_chat_id)
    custom_txt = await get_bot_config(f"welcome_{cfg_chat_id}")
    w_media = s.get("welcome_media")

    if s.get("clean_welcome", True) and s.get("last_welcome_id"):
        try:
            await bot.delete_message(reply_chat_id, s["last_welcome_id"])
        except Exception:
            pass

    try:
        cnt = await bot.get_chat_member_count(cfg_chat_id)
    except Exception:
        cnt = None

    sent = None
    if custom_txt or w_media:
        txt, kb = format_template(custom_txt or "🌸 Welcome {mention} to {chat}!", user, chat_title, cnt)
        mtype, fid = w_media.split(":", 1) if w_media and ":" in w_media else (None, None)
        sent = await send_media_template(bot, reply_chat_id, txt, mtype, fid, markup=kb)
    else:
        pfp_bytes = None
        try:
            photos = await bot.get_user_profile_photos(user.id, limit=1)
            if photos.total_count > 0:
                f = await bot.get_file(photos.photos[0][-1].file_id)
                pfp_bytes = BytesIO()
                await bot.download_file(f.file_path, pfp_bytes)
                pfp_bytes.seek(0)
        except Exception:
            pass

        img = generate_4k_welcome(user.first_name or "Friend", chat_title, pfp_bytes)
        me = await bot.get_me()
        if s.get("private_rules"):
            rules_btn = InlineKeyboardButton(text="📜 Group Rules", url=f"https://t.me/{me.username}?start=rules_{cfg_chat_id}", style="primary")
        else:
            rules_btn = InlineKeyboardButton(text="📜 Group Rules", callback_data="rules_btn", style="primary")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            rules_btn,
            InlineKeyboardButton(text="💬 Support", url="https://t.me/sup_ruka_bot", style="success"),
        ]])
        cap = (
            f"🌸 <b>Welcome to {html.escape(chat_title)}, {mention_html(user)}!</b>\n\n"
            f"We're so happy you're here—check the rules and enjoy your stay~ 💓"
        )
        sent = await bot.send_photo(
            reply_chat_id,
            BufferedInputFile(img.getvalue(), filename="welcome.jpg"),
            caption=cap,
            reply_markup=kb,
            parse_mode="HTML",
        )

    if sent:
        await set_chat_field(cfg_chat_id, "last_welcome_id", sent.message_id)


@router.message(F.new_chat_members)
async def on_user_join(message: Message):
    cid = message.chat.id
    s = await get_chat_settings(cid)
    if s.get("cleanservice"):
        try:
            await message.delete()
        except Exception:
            pass

    now = time.time()
    fed_id = await get_chat_fed(cid)
    mode = s.get("captcha_mode", "button")
    ctime = max(30, int(s.get("captcha_time", 120)))

    # Auto-Raid burst detection
    thresh = int(s.get("auto_raid_thresh") or 0)
    if thresh > 0:
        ts = [t for t in JOIN_TRACKER.get(cid, []) if now - t < 10] + [now]
        JOIN_TRACKER[cid] = ts
        if len(ts) >= thresh and s.get("raid_until", 0) < now:
            JOIN_TRACKER[cid] = []
            await set_chat_field(cid, "raid_until", now + 900)
            s["raid_until"] = now + 900
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔓 Disable Raid Shield", callback_data=f"set_tog_{cid}_sec_antiraid", style="success")]])
            try:
                await message.answer("🚨 <b>AUTO-RAID SHIELD ACTIVATED (15m)!</b> Join spike detected—new joins will be kicked.", reply_markup=kb, parse_mode="HTML")
            except Exception:
                pass

    raid_active = bool(s.get("antiraid") or (s.get("raid_until", 0) > now))

    for user in message.new_chat_members:
        if user.is_bot:
            continue
        if user.username:
            asyncio.create_task(cache_user(user))

        if gr := await is_gbanned(user.id):
            try:
                await message.bot.ban_chat_member(cid, user.id)
                await message.answer(f"🌐 <b>GBanned Blocked:</b> {mention_html(user)} (<code>{html.escape(gr)}</code>)", parse_mode="HTML")
            except Exception:
                pass
            continue

        if fed_id and (reason := await is_fbanned(fed_id, user.id)):
            try:
                await message.bot.ban_chat_member(cid, user.id)
                await message.answer(f"🌐 <b>Fed-Banned Blocked:</b> {mention_html(user)} (<i>{html.escape(reason)}</i>)", parse_mode="HTML")
            except Exception:
                pass
            continue

        if raid_active:
            try:
                await message.bot.ban_chat_member(cid, user.id)
                await message.bot.unban_chat_member(cid, user.id)
            except Exception:
                pass
            continue

        if s.get("captcha"):
            try:
                await message.bot.restrict_chat_member(cid, user.id, ChatPermissions(can_send_messages=False))
                PENDING_CAPTCHA.add((cid, user.id))
                CAPTCHA_TRIES[(cid, user.id)] = 0
                if mode == "math":
                    a, b = random.randint(1, 9), random.randint(1, 9)
                    ans = a + b
                    opts = [ans, ans + random.randint(1, 3), max(1, ans - random.randint(1, 3))]
                    random.shuffle(opts)
                    btns = [[InlineKeyboardButton(text=str(o), callback_data=f"cap_{user.id}_{1 if o == ans else 0}", style="primary") for o in opts]]
                    txt = f"🛡️ <b>Math Verification</b>\n{mention_html(user)}, solve <code>{a} + {b} = ?</code> within <code>{ctime}s</code>:"
                else:
                    btns = [[InlineKeyboardButton(text="✅ Verify I'm Human", callback_data=f"cap_{user.id}_1", style="success")]]
                    txt = f"🛡️ <b>Human Verification</b>\n{mention_html(user)}, tap below within <code>{ctime}s</code> to unlock chat:"
                cap_msg = await message.answer(txt, reply_markup=InlineKeyboardMarkup(inline_keyboard=btns), parse_mode="HTML")
                asyncio.create_task(_captcha_timeout(message.bot, cid, user.id, cap_msg.message_id, ctime, bool(s.get("captcha_kick", True))))
                continue
            except Exception:
                pass

        if s.get("welcome", True):
            await _send_welcome_card(message.bot, cid, cid, message.chat.title or "Group", user)


async def _captcha_timeout(bot, cid: int, uid: int, msg_id: int, delay: int, do_kick: bool):
    await asyncio.sleep(delay)
    if (cid, uid) in PENDING_CAPTCHA:
        PENDING_CAPTCHA.discard((cid, uid))
        CAPTCHA_TRIES.pop((cid, uid), None)
        try:
            await bot.delete_message(cid, msg_id)
        except Exception:
            pass
        if do_kick:
            try:
                await bot.ban_chat_member(cid, uid)
                await bot.unban_chat_member(cid, uid)
            except Exception:
                pass


@router.callback_query(F.data.startswith("cap_"))
async def captcha_verify(query: CallbackQuery):
    _, tid_s, ok_s = query.data.split("_")
    tid, ok = int(tid_s), int(ok_s)
    cid = query.message.chat.id
    if query.from_user.id != tid:
        return await query.answer("❌ This verification isn't for you!", show_alert=True)

    if not ok:
        tries = CAPTCHA_TRIES.get((cid, tid), 0) + 1
        CAPTCHA_TRIES[(cid, tid)] = tries
        if tries >= 2:
            PENDING_CAPTCHA.discard((cid, tid))
            CAPTCHA_TRIES.pop((cid, tid), None)
            try:
                await query.message.delete()
                await query.bot.ban_chat_member(cid, tid)
                await query.bot.unban_chat_member(cid, tid)
            except Exception:
                pass
            return await query.answer("❌ Too many wrong answers!", show_alert=True)
        return await query.answer("❌ Wrong answer! 1 try remaining!", show_alert=True)

    PENDING_CAPTCHA.discard((cid, tid))
    CAPTCHA_TRIES.pop((cid, tid), None)
    try:
        perms = await get_chat_default_perms(query.bot, cid)
        await query.bot.restrict_chat_member(cid, tid, perms)
    except Exception:
        pass
    try:
        await query.message.delete()
    except Exception:
        pass
    await query.answer("✅ Verified! Welcome~ 🌸")

    s = await get_chat_settings(cid)
    if s.get("welcome", True):
        await _send_welcome_card(query.bot, cid, cid, query.message.chat.title or "Group", query.from_user)


# ==============================================================================
# 5. GOODBYE & 2026 SERVICE MESSAGE CLEANER
# ==============================================================================
@router.message(F.left_chat_member)
async def on_user_left(message: Message):
    cid = message.chat.id
    s = await get_chat_settings(cid)
    if s.get("cleanservice"):
        try:
            await message.delete()
        except Exception:
            pass
    u = message.left_chat_member
    if not u or u.is_bot or not s.get("goodbye"):
        return
    if (cid, u.id) in PENDING_CAPTCHA:
        PENDING_CAPTCHA.discard((cid, u.id))
        return
    g_txt = s.get("goodbye_text") or "👋 <b>{first}</b> left the group... See you around~ 🌸"
    g_media = s.get("goodbye_media")
    txt, kb = format_template(g_txt, u, message.chat.title or "Group")
    mtype, fid = g_media.split(":", 1) if g_media and ":" in g_media else (None, None)
    await send_media_template(message.bot, cid, txt, mtype, fid, markup=kb)


@router.message(
    F.pinned_message | F.new_chat_title | F.new_chat_photo | F.delete_chat_photo
    | F.forum_topic_created | F.forum_topic_closed | F.forum_topic_reopened
    | F.chat_owner_left | F.chat_owner_changed
)
async def clean_service_msgs(message: Message):
    if (await get_chat_settings(message.chat.id)).get("cleanservice"):
        try:
            await message.delete()
        except Exception:
            pass


# ==============================================================================
# 6. DISABLED COMMANDS & SMART WORD-BOUNDARY FILTERS
# ==============================================================================
@router.message(Command("disable", "enable", "disabled", "disabledel", prefix="/!"))
async def disable_cmds(message: Message):
    cmd = _cmd(message)
    if cmd == "disabled":
        cid, _, _ = await resolve_chat(message)
        if not cid:
            return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
        cmds = await get_disabled_cmds(cid)
        return await message.reply(
            "🚫 <b>Disabled Commands:</b>\n• " + "\n• ".join(f"<code>/{c}</code>" for c in cmds) if cmds else "✅ No commands disabled.",
            parse_mode="HTML",
        )

    ok, cid = await require_admin(message)
    if not ok:
        return
    p = message.text.split()
    if cmd == "disabledel":
        off = len(p) > 1 and p[1].lower() in ("off", "no")
        await set_chat_field(cid, "disable_del", not off)
        return await message.reply(f"🧹 Delete disabled command attempts: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")
    if len(p) < 2:
        return await message.reply(f"Usage: <code>/{cmd} duel</code>", parse_mode="HTML")
    tgt = p[1].lstrip("/!").lower()
    if cmd == "disable":
        await disable_cmd(cid, tgt)
        await message.reply(f"🚫 Disabled <code>/{html.escape(tgt)}</code> for non-admins.", parse_mode="HTML")
    else:
        await enable_cmd(cid, tgt)
        await message.reply(f"✅ Re-enabled <code>/{html.escape(tgt)}</code>.", parse_mode="HTML")


@router.message(Command("filter", "stop", "stopall", "filters", prefix="/!"))
async def filter_cmds(message: Message):
    cmd = _cmd(message)
    if cmd == "filters":
        cid, _, _ = await resolve_chat(message)
        if not cid:
            return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
        flts = await get_filters_full(cid)
        if not flts:
            return await message.reply("📝 No active filters.", parse_mode="HTML")
        lines = ["📝 <b>Active Group Filters:</b>\n"] + [f"• <code>{html.escape(k)}</code>" for k in sorted(flts)]
        return await message.reply("\n".join(lines), parse_mode="HTML")

    ok, cid = await require_admin(message)
    if not ok:
        return

    if cmd == "stopall":
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM chat_filters WHERE chat_id=$1", cid)
        return await message.reply("🗑️ Removed ALL filters!", parse_mode="HTML")

    if cmd == "stop":
        p = message.text.split(None, 1)
        if len(p) < 2:
            return await message.reply("Usage: <code>/stop &lt;trigger&gt;</code>", parse_mode="HTML")
        await remove_filter(cid, p[1].strip().strip('"').lower())
        return await message.reply(f"🗑️ Removed filter <code>{html.escape(p[1].strip())}</code>!", parse_mode="HTML")

    # /filter supports quoted multi-word triggers & media replies!
    raw = message.text.split(None, 1)[1] if len(message.text.split(None, 1)) > 1 else ""
    m = re.match(r'^"([^"]+)"(?:\s+(.*))?$', raw, re.S)
    if m:
        kw, rep = m.group(1).strip().lower(), (m.group(2) or "").strip()
    else:
        parts = raw.split(None, 1)
        kw = parts[0].lower() if parts else ""
        rep = parts[1].strip() if len(parts) > 1 else ""

    mtype, fid, rtxt = extract_media(message.reply_to_message) if message.reply_to_message else (None, None, "")
    if not rep and rtxt:
        rep = rtxt
    if not kw or (not rep and not fid):
        return await message.reply('✨ Usage: <code>/filter "good morning" Morning! 🌸</code> (or reply to media)', parse_mode="HTML")

    await add_filter(cid, kw, rep, mtype, fid)
    await message.reply(f"✨ Filter saved for <code>{html.escape(kw)}</code>!", parse_mode="HTML")