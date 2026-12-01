import os
import sys
import html
import time
import shutil
import asyncio
import resource
import traceback
import importlib.metadata
from io import StringIO
from contextlib import redirect_stdout

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest
from aiogram.types import Message, CallbackQuery, BotCommand, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA import CONFIG
from RUKA.utils.db import (
    get_pool,
    get_user_stats,
    update_user_stats,
    set_bot_config,
    get_bot_config,
    set_staff,
    get_all_staff,
    set_gban,
    get_all_gbans,
    set_botban,
    resolve_username,
)

router = Router()
START_TIME = time.time()


async def is_owner(uid: int) -> bool:
    return uid in (CONFIG.OWNER_LIST or [])


async def is_dev(uid: int) -> bool:
    return await is_owner(uid) or uid in (CONFIG.DEV_LIST or []) or (await get_all_staff()).get(uid) == "dev"


async def is_sudo(uid: int) -> bool:
    return await is_dev(uid) or uid in (CONFIG.SUDO_LIST or []) or (await get_all_staff()).get(uid) in ("dev", "sudo")


def get_uptime() -> str:
    s = int(time.time() - START_TIME)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m {s}s"


def _render_ram() -> str:
    for cur_p, max_p in [
        ("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
        ("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ]:
        try:
            used = int(open(cur_p).read().strip()) // (1024 * 1024)
            raw_max = open(max_p).read().strip()
            lim = 512 if raw_max == "max" or int(raw_max) > 4 * 1024**3 else max(1, int(raw_max) // (1024 * 1024))
            return f"{used} MB / {lim} MB ({round(used / lim * 100, 1)}%)"
        except Exception:
            pass
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    return f"{rss} MB / 512 MB"


async def _db_size_info() -> tuple[str, float]:
    pool = await get_pool()
    async with pool.acquire() as c:
        pretty = await c.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
        bytes_used = await c.fetchval("SELECT pg_database_size(current_database())")
    return pretty, round((bytes_used / (5 * 1024**3)) * 100, 4)


async def _resolve_uid_arg(message: Message) -> tuple[int | None, str]:
    p = message.text.split(None, 2)
    if message.reply_to_message and message.reply_to_message.from_user:
        rest = message.text.split(None, 1)[1] if len(message.text.split(None, 1)) > 1 else ""
        return message.reply_to_message.from_user.id, rest.strip()
    if len(p) >= 2:
        tok = p[1].strip()
        rest = p[2].strip() if len(p) >= 3 else ""
        if tok.lstrip("-").isdigit():
            return int(tok), rest
        if tok.startswith("@"):
            res = await resolve_username(tok)
            if res:
                return res[0], rest
    return None, ""


def _clear_all_caches():
    for mod_path, attrs in [
        ("RUKA.plugins.start", ("PHOTO_CACHE",)),
        ("RUKA.plugins.fun_anime", ("MEDIA_CACHE", "SEARCH_CACHE", "CHAR_CACHE", "AL_USER_CACHE")),
        ("RUKA.plugins.ai_ruka", ("USER_MEMORY", "CHAT_FEED")),
        ("RUKA.plugins.levels_games", ("NAME_CACHE",)),
        ("RUKA.plugins.social", ("NAME_CACHE",)),
    ]:
        try:
            mod = __import__(mod_path, fromlist=list(attrs))
            for a in attrs:
                obj = getattr(mod, a, None)
                if hasattr(obj, "clear"):
                    obj.clear()
        except Exception:
            pass


async def _panel_markup() -> InlineKeyboardMarkup:
    m_on = (await get_bot_config("maintenance", "off")) == "on"
    fs = await get_bot_config("forcesub")
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔌 API Health", callback_data="own_api", style="primary"),
            InlineKeyboardButton(text="🗄️ DB & Economy", callback_data="own_db", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🖥️ System Specs", callback_data="own_sys", style="primary"),
            InlineKeyboardButton(text=f"🛠️ Maint: {'ON' if m_on else 'OFF'}", callback_data="own_maint", style="danger" if m_on else "success"),
        ],
        [
            InlineKeyboardButton(text=f"📢 ForceSub: {'ON' if fs else 'OFF'}", callback_data="own_fs", style="primary"),
            InlineKeyboardButton(text="🧹 Clear All Caches", callback_data="own_cache", style="success"),
        ],
        [
            InlineKeyboardButton(text="📋 Sync / Menu", callback_data="own_cmds", style="primary"),
            InlineKeyboardButton(text="🔄 Restart Bot", callback_data="own_restart", style="danger"),
        ],
        [InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger")],
    ])


# ==============================================================================
# 1. INTERACTIVE OWNER PANEL
# ==============================================================================
@router.message(Command("ownerpanel", "devpanel", prefix="/!"))
async def owner_panel_cmd(message: Message):
    if not await is_dev(message.from_user.id):
        return await message.reply("💢 Owner / Dev only!", parse_mode="HTML")
    await message.reply(
        f"👑 <b>Ruka Control Center</b>\n"
        f"⏱️ <b>Uptime:</b> <code>{get_uptime()}</code> • 💾 <b>RAM:</b> <code>{_render_ram()}</code>",
        reply_markup=await _panel_markup(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("own_"))
async def owner_panel_cb(query: CallbackQuery):
    if not await is_dev(query.from_user.id):
        return await query.answer("❌ Owner / Dev only!", show_alert=True)
    act = query.data.split("_")[1]
    back = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back", callback_data="own_back", style="primary")]])

    if act == "close":
        return await query.message.delete()
    if act == "back":
        return await query.message.edit_text(
            f"👑 <b>Ruka Control Center</b>\n⏱️ <b>Uptime:</b> <code>{get_uptime()}</code> • 💾 <b>RAM:</b> <code>{_render_ram()}</code>",
            reply_markup=await _panel_markup(),
            parse_mode="HTML",
        )
    if act == "maint":
        cur = await get_bot_config("maintenance", "off")
        nxt = "off" if cur == "on" else "on"
        await set_bot_config("maintenance", nxt)
        await query.message.edit_reply_markup(reply_markup=await _panel_markup())
        return await query.answer(f"Maintenance -> {nxt.upper()}!")
    if act == "fs":
        fs = await get_bot_config("forcesub")
        if fs and await is_owner(query.from_user.id):
            await set_bot_config("forcesub", None)
            await query.message.edit_reply_markup(reply_markup=await _panel_markup())
            return await query.answer("📢 ForceSub turned OFF!", show_alert=True)
        return await query.answer(f"ForceSub: {fs or 'OFF'} (Use /forcesub @channel)", show_alert=True)
    if act == "cache":
        _clear_all_caches()
        return await query.answer("🧹 All plugin RAM caches cleared!", show_alert=True)
    if act == "api":
        t0 = time.time()
        me = await query.bot.get_me()
        ms = round((time.time() - t0) * 1000, 2)
        return await query.message.edit_text(
            f"🔌 <b>API & Keys Health</b>\n\n"
            f"• <b>Bot:</b> <code>@{me.username}</code> (<code>{ms}ms</code>)\n"
            f"• <b>Groq AI:</b> {'✅ Configured' if os.getenv('GROQ_API_KEY') else '❌ Missing'}\n"
            f"• <b>AniList OAuth:</b> {'✅ Configured' if os.getenv('ANILIST_CLIENT_ID') else '⚠️ Username mode'}\n"
            f"• <b>Pollinations Key:</b> {'✅ Configured' if os.getenv('POLLINATIONS_API_KEY') else '⚠️ Anonymous/Horde'}",
            reply_markup=back,
            parse_mode="HTML",
        )
    if act == "db":
        t0 = time.time()
        pool = await get_pool()
        pretty, pct = await _db_size_info()
        async with pool.acquire() as c:
            u = await c.fetchval("SELECT COUNT(*) FROM user_stats")
            ch = await c.fetchval("SELECT COUNT(*) FROM chat_settings")
            gb = await c.fetchval("SELECT COUNT(*) FROM global_bans")
            gems = await c.fetchval("SELECT COALESCE(SUM(gems), 0) FROM user_stats")
            mar = await c.fetchval("SELECT COUNT(*) FROM marriage_data")
        return await query.message.edit_text(
            f"🗄️ <b>PostgreSQL (<code>{round((time.time()-t0)*1000, 2)}ms</code>)</b>\n\n"
            f"• <b>Size:</b> <code>{pretty} / 5 GB</code> (<code>{pct}%</code>)\n"
            f"• <b>Users:</b> <code>{u:,}</code> • <b>Groups:</b> <code>{ch:,}</code>\n"
            f"• <b>Marriages:</b> <code>{mar // 2:,}</code> • <b>GBans:</b> <code>{gb}</code>\n"
            f"• <b>Total Economy:</b> <code>{gems:,} 💎</code>",
            reply_markup=back,
            parse_mode="HTML",
        )
    if act == "sys":
        tot, used, _ = shutil.disk_usage("/")
        cpus = os.cpu_count() or 1
        return await query.message.edit_text(
            f"🖥️ <b>System Telemetry</b>\n\n"
            f"• <b>RAM:</b> <code>{_render_ram()}</code>\n"
            f"• <b>CPUs Visible:</b> <code>{cpus}</code>\n"
            f"• <b>Disk:</b> <code>{used // (1024**3)} / {tot // (1024**3)} GB</code>\n"
            f"• <b>Python:</b> <code>{sys.version.split()[0]}</code>\n"
            f"• <b>Uptime:</b> <code>{get_uptime()}</code>",
            reply_markup=back,
            parse_mode="HTML",
        )
    if act == "cmds":
        await query.bot.set_my_commands([
            BotCommand(command="start", description="Start Ruka"),
            BotCommand(command="help", description="Command Guide"),
            BotCommand(command="ruka", description="Chat with Ruka AI"),
            BotCommand(command="imagine", description="Generate AI Art"),
            BotCommand(command="anime", description="Search Anime"),
            BotCommand(command="search", description="Scan Media / Anime"),
            BotCommand(command="shop", description="15h Gear Shop"),
            BotCommand(command="duel", description="PvP Duel"),
            BotCommand(command="boss", description="Spawn Raid Boss"),
            BotCommand(command="info", description="Trainer Card"),
            BotCommand(command="settings", description="Group Settings"),
        ])
        return await query.answer("✅ Synced / Command Menu!", show_alert=True)
    if act == "restart":
        await query.answer("🔄 Restarting process...", show_alert=True)
        os.execv(sys.executable, [sys.executable] + sys.argv)


# ==============================================================================
# 2. GLOBAL OPS (/broadcast, /announce, /forcesub, /maintenance)
# ==============================================================================
@router.message(Command("broadcast", "announce", "forcesub", "maintenance", prefix="/!"))
async def global_ops(message: Message):
    if not await is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "forcesub":
        p = message.text.split()
        if len(p) < 2:
            return await message.reply(f"📢 ForceSub: <code>{html.escape(await get_bot_config('forcesub') or 'OFF')}</code>", parse_mode="HTML")
        val = None if p[1].lower() in ("off", "no", "none") else p[1]
        await set_bot_config("forcesub", val)
        return await message.reply(f"📢 ForceSub set to: <code>{html.escape(val or 'OFF')}</code>", parse_mode="HTML")

    if cmd == "maintenance":
        p = message.text.split(None, 2)
        if len(p) < 2 or p[1].lower() not in ("on", "off"):
            return await message.reply("🛠️ Usage: <code>/maintenance on [reason]</code> or <code>off</code>", parse_mode="HTML")
        await set_bot_config("maintenance", p[1].lower())
        if len(p) > 2:
            await set_bot_config("maintenance_reason", p[2])
        return await message.reply(f"🛠️ Maintenance: <b>{p[1].upper()}</b>", parse_mode="HTML")

    pool = await get_pool()
    if cmd == "announce":
        p = message.text.split(None, 1)
        if len(p) < 2:
            return await message.reply("📣 Usage: <code>/announce &lt;text&gt;</code>", parse_mode="HTML")
        async with pool.acquire() as c:
            cids = [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
        ok = 0
        for cid in cids:
            try:
                await message.bot.send_message(cid, f"📣 <b>Official Ruka Announcement</b>\n\n{html.escape(p[1])}", parse_mode="HTML")
                ok += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 0.5)
            except Exception:
                pass
            await asyncio.sleep(0.05)
        return await message.reply(f"📣 Sent to <code>{ok}/{len(cids)}</code> groups!", parse_mode="HTML")

    if not message.reply_to_message:
        return await message.reply("📢 Reply to a message with <code>/broadcast users | groups | all</code>", parse_mode="HTML")
    mode = message.text.split()[1].lower() if len(message.text.split()) > 1 else "all"
    targets = []
    async with pool.acquire() as c:
        if mode in ("users", "all"):
            targets += [r["user_id"] for r in await c.fetch("SELECT user_id FROM user_stats")]
        if mode in ("groups", "all"):
            targets += [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
    targets = list(set(targets))
    st = await message.reply(f"📢 Broadcasting to <code>{len(targets)}</code> targets...", parse_mode="HTML")
    ok = fail = 0
    for i, tid in enumerate(targets, 1):
        try:
            await message.reply_to_message.copy_to(tid)
            ok += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 0.5)
            try:
                await message.reply_to_message.copy_to(tid)
                ok += 1
            except Exception:
                fail += 1
        except Exception:
            fail += 1
        if i % 30 == 0:
            try:
                await st.edit_text(f"📢 Progress: <code>{i}/{len(targets)}</code> (✅ {ok} | ❌ {fail})", parse_mode="HTML")
            except Exception:
                pass
        await asyncio.sleep(0.05)
    await st.edit_text(f"📢 <b>Broadcast Done!</b>\n✅ Sent: <code>{ok}</code> • ❌ Failed: <code>{fail}</code>", parse_mode="HTML")


# ==============================================================================
# 3. DIAGNOSTICS & REMOTE MANAGEMENT
# ==============================================================================
@router.message(Command("stats", "botinfo", "sysinfo", "apihealth", "testdb", "pipcheck", "env", "clearcache", prefix="/!"))
async def diag_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return await message.reply("💢 Staff only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "stats":
        return await message.reply(f"📊 <b>Uptime:</b> <code>{get_uptime()}</code> • <b>RAM:</b> <code>{_render_ram()}</code> • <b>Py:</b> <code>{sys.version.split()[0]}</code>", parse_mode="HTML")
    if not await is_dev(message.from_user.id):
        return await message.reply("💢 Dev / Owner only!", parse_mode="HTML")

    if cmd == "botinfo":
        me = await message.bot.get_me()
        return await message.reply(f"🤖 <b>{html.escape(me.full_name)}</b> (<code>@{me.username}</code> | <code>{me.id}</code>)", parse_mode="HTML")
    if cmd == "sysinfo":
        tot, used, _ = shutil.disk_usage("/")
        return await message.reply(f"🖥️ <b>RAM:</b> <code>{_render_ram()}</code>\n💾 <b>Disk:</b> <code>{used//(1024**3)}/{tot//(1024**3)} GB</code>\n⏱️ <b>Uptime:</b> <code>{get_uptime()}</code>", parse_mode="HTML")
    if cmd == "apihealth":
        t0 = time.time()
        await message.bot.get_me()
        return await message.reply(f"🔌 <b>API Latency:</b> <code>{round((time.time()-t0)*1000, 2)}ms</code> • <b>Groq:</b> {'✅' if os.getenv('GROQ_API_KEY') else '❌'}", parse_mode="HTML")
    if cmd == "testdb":
        t0 = time.time()
        pool = await get_pool()
        async with pool.acquire() as c:
            await c.fetchval("SELECT 1")
        return await message.reply(f"🗄️ <b>DB Ping:</b> <code>{round((time.time()-t0)*1000, 2)}ms</code> ✅", parse_mode="HTML")
    if cmd == "pipcheck":
        pkgs = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())
        return await message.reply(f"<pre><code>{html.escape(chr(10).join(pkgs[:35]))}</code></pre>", parse_mode="HTML")
    if cmd == "clearcache":
        _clear_all_caches()
        return await message.reply("🧹 All plugin RAM caches cleared!", parse_mode="HTML")
    if cmd == "env" and await is_owner(message.from_user.id):
        keys = ["BOT_TOKEN", "API_ID", "API_HASH", "DB_URL", "GROQ_API_KEY", "ANILIST_CLIENT_ID", "POLLINATIONS_API_KEY", "LOGS_CHANNEL", "SUPPORT_CHAT_ID"]
        return await message.reply("🔐 <b>Environment Keys:</b>\n" + "\n".join(f"• <code>{k}</code>: {'✅' if os.getenv(k) else '❌'}" for k in keys), parse_mode="HTML")


@router.message(Command("send", "chatinfo", "leavechat", "sudolist", "addsudo", "rmsudo", "adddev", "rmdev", prefix="/!"))
async def remote_staff_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return await message.reply("💢 Staff only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "sudolist":
        return await message.reply(
            f"👑 <b>Owners:</b> <code>{CONFIG.OWNER_LIST}</code>\n"
            f"🛠️ <b>Devs:</b> <code>{CONFIG.DEV_LIST}</code>\n"
            f"⚡ <b>Sudos:</b> <code>{CONFIG.SUDO_LIST}</code>\n"
            f"🗄️ <b>DB Staff:</b> <code>{html.escape(str(await get_all_staff()))}</code>",
            parse_mode="HTML",
        )
    if cmd == "chatinfo" and await is_dev(message.from_user.id):
        p = message.text.split()
        cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        ch = await message.bot.get_chat(cid)
        cnt = await message.bot.get_chat_member_count(cid)
        return await message.reply(f"💬 <b>{html.escape(ch.title or ch.full_name or str(cid))}</b> (<code>{cid}</code>)\n• Type: <code>{ch.type}</code> • Members: <code>{cnt:,}</code>", parse_mode="HTML")

    if not await is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    if cmd == "leavechat":
        p = message.text.split()
        cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        return await message.bot.leave_chat(cid)
    if cmd == "send":
        p = message.text.split(None, 2)
        if len(p) < 2 or not p[1].lstrip("-").isdigit():
            return await message.reply("Usage: <code>/send &lt;chat_id&gt; &lt;text&gt;</code>", parse_mode="HTML")
        cid = int(p[1])
        if message.reply_to_message:
            await message.reply_to_message.copy_to(cid)
        elif len(p) >= 3:
            await message.bot.send_message(cid, html.escape(p[2]), parse_mode="HTML")
        else:
            return await message.reply("Provide text or reply to media!", parse_mode="HTML")
        return await message.reply(f"✅ Delivered to <code>{cid}</code>!", parse_mode="HTML")

    uid, _ = await _resolve_uid_arg(message)
    if not uid:
        return await message.reply("Reply or pass User ID / @username!", parse_mode="HTML")
    if cmd.startswith("rm"):
        await set_staff(uid, None)
        await message.reply(f"🗑️ Removed <code>{uid}</code> from DB staff!", parse_mode="HTML")
    else:
        role = "dev" if "dev" in cmd else "sudo"
        await set_staff(uid, role)
        await message.reply(f"✅ Promoted <code>{uid}</code> to <b>{role.upper()}</b>!", parse_mode="HTML")


@router.message(Command("setbotcmds", "clearbotcmds", "setbotname", "setbotdesc", "setbotshort", "webhookinfo", "flushupdates", prefix="/!"))
async def bot_profile_cmds(message: Message):
    if not await is_dev(message.from_user.id):
        return await message.reply("💢 Dev / Owner only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    if cmd == "setbotcmds":
        await message.bot.set_my_commands([
            BotCommand(command="start", description="Start Ruka"),
            BotCommand(command="help", description="Command Guide"),
            BotCommand(command="ruka", description="Chat with Ruka AI"),
            BotCommand(command="imagine", description="Generate AI Art"),
            BotCommand(command="anime", description="Search Anime"),
            BotCommand(command="search", description="Scan Media / Anime"),
            BotCommand(command="shop", description="15h Gear Shop"),
            BotCommand(command="duel", description="PvP Duel"),
            BotCommand(command="boss", description="Spawn Raid Boss"),
            BotCommand(command="info", description="Trainer Card"),
            BotCommand(command="settings", description="Group Settings"),
        ])
        return await message.reply("✅ Synced <code>/</code> menu!", parse_mode="HTML")
    if cmd == "clearbotcmds":
        await message.bot.delete_my_commands()
        return await message.reply("🗑️ Cleared <code>/</code> menu!", parse_mode="HTML")
    if cmd == "flushupdates":
        await message.bot.delete_webhook(drop_pending_updates=True)
        return await message.reply("🧹 Pending updates flushed!", parse_mode="HTML")
    if cmd == "webhookinfo":
        i = await message.bot.get_webhook_info()
        return await message.reply(f"🌐 <b>Webhook:</b> <code>{html.escape(i.url or 'Polling')}</code> • <b>Pending:</b> <code>{i.pending_update_count}</code>", parse_mode="HTML")
    if not await is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    p = message.text.split(None, 1)
    if len(p) < 2:
        return
    if cmd == "setbotname": await message.bot.set_my_name(p[1][:64])
    elif cmd == "setbotdesc": await message.bot.set_my_description(p[1][:512])
    else: await message.bot.set_my_short_description(p[1][:120])
    await message.reply(f"✅ Updated <code>{cmd}</code>!", parse_mode="HTML")


# ==============================================================================
# 4. GOD-MODE: GBAN, ECONOMY, SQL, REAL /eval, /sh, /bash, /restart
# ==============================================================================
@router.message(Command(
    "gban", "ungban", "gbanlist", "botban", "botunban",
    "addgems", "addcoins", "rmgems", "rmcoins", "addxp",
    "giveallgems", "giveallcoins", "giveallxp", "toprich",
    "resetuser", "dbstats", "wipechat", "sql", "eval", "sh", "bash", "restart",
    prefix="/!",
))
async def god_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return await message.reply("💢 Staff only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    pool = await get_pool()

    if cmd == "gbanlist":
        rows = await get_all_gbans()
        return await message.reply(
            "🌐 <b>Global Bans:</b>\n" + "\n".join(f"• <code>{r['user_id']}</code>: {html.escape(r['reason'])}" for r in rows)
            if rows else "🌸 No active Global Bans.",
            parse_mode="HTML",
        )
    if cmd == "toprich":
        async with pool.acquire() as c:
            rows = await c.fetch("SELECT user_id, gems FROM user_stats ORDER BY gems DESC LIMIT 10")
        return await message.reply("💎 <b>Top 10 Richest:</b>\n" + "\n".join(f"• <code>{r['user_id']}</code>: <code>{r['gems']:,} 💎</code>" for r in rows), parse_mode="HTML")
    if cmd == "dbstats":
        pretty, pct = await _db_size_info()
        async with pool.acquire() as c:
            u = await c.fetchval("SELECT COUNT(*) FROM user_stats")
            ch = await c.fetchval("SELECT COUNT(*) FROM chat_settings")
            m = await c.fetchval("SELECT COUNT(*) FROM marriage_data")
            gb = await c.fetchval("SELECT COUNT(*) FROM global_bans")
        return await message.reply(
            f"🗄️ <b>PostgreSQL Stats</b>\n• Size: <code>{pretty} / 5 GB</code> (<code>{pct}%</code>)\n• Users: <code>{u:,}</code> | Groups: <code>{ch:,}</code>\n• Marriages: <code>{m // 2:,}</code> | GBans: <code>{gb}</code>",
            parse_mode="HTML",
        )

    if cmd in ("gban", "ungban", "botban", "botunban"):
        uid, rsn = await _resolve_uid_arg(message)
        if not uid:
            return await message.reply("Reply or pass User ID / @username!", parse_mode="HTML")
        if await is_sudo(uid) and cmd in ("gban", "botban"):
            return await message.reply("💢 Cannot ban bot staff!", parse_mode="HTML")
        if cmd == "gban":
            await set_gban(uid, rsn or "Global Ban")
            return await message.reply(f"🌐 <b>GBanned</b> <code>{uid}</code> (<i>{html.escape(rsn or 'Global Ban')}</i>)", parse_mode="HTML")
        if cmd == "ungban":
            await set_gban(uid, None)
            return await message.reply(f"🌸 <b>UnGBanned</b> <code>{uid}</code>!", parse_mode="HTML")
        if cmd == "botban":
            await set_botban(uid, rsn or "Banned from bot")
            return await message.reply(f"🚫 <b>Bot-Banned</b> <code>{uid}</code>!", parse_mode="HTML")
        await set_botban(uid, None)
        return await message.reply(f"✅ <b>Bot-Unbanned</b> <code>{uid}</code>!", parse_mode="HTML")

    if not await is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")

    if cmd == "restart":
        await message.reply("🔄 <b>Restarting Ruka...</b> 💓", parse_mode="HTML")
        os.execv(sys.executable, [sys.executable] + sys.argv)

    if cmd in ("addgems", "addcoins", "rmgems", "rmcoins", "addxp"):
        uid, rest = await _resolve_uid_arg(message)
        amt = int(rest.split()[0]) if rest and rest.split()[0].lstrip("-").isdigit() else None
        if not uid or amt is None:
            return await message.reply(f"Usage: <code>/{cmd} &lt;amount&gt;</code> (reply) or <code>/{cmd} &lt;id/@user&gt; &lt;amount&gt;</code>", parse_mode="HTML")
        g_val = amt if ("add" in cmd and "xp" not in cmd) else (-abs(amt) if "rm" in cmd else None)
        await update_user_stats(uid, gems=g_val, xp=(amt if cmd == "addxp" else None))
        s = await get_user_stats(uid)
        return await message.reply(f"💎 <code>{uid}</code> → <code>{s['gems']:,} 💎</code> | <code>{s['xp']:,} XP</code>", parse_mode="HTML")

    if cmd in ("giveallgems", "giveallcoins", "giveallxp"):
        p = message.text.split()
        if len(p) > 1 and p[1].isdigit():
            col = "xp" if "xp" in cmd else "gems"
            async with pool.acquire() as c:
                await c.execute(f"UPDATE user_stats SET {col} = {col} + $1", int(p[1]))
            return await message.reply(f"🎉 Airdropped <code>+{int(p[1]):,} {col}</code> to ALL users!", parse_mode="HTML")

    if cmd == "resetuser":
        uid, _ = await _resolve_uid_arg(message)
        if uid:
            async with pool.acquire() as c:
                await c.execute("UPDATE user_stats SET gems=100, xp=0, wins=0, losses=0 WHERE user_id=$1", uid)
            return await message.reply(f"🔄 Reset <code>{uid}</code>!", parse_mode="HTML")

    if cmd == "wipechat":
        p = message.text.split()
        cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        async with pool.acquire() as c:
            for tbl in ("chat_settings", "chat_filters", "approved_users", "chat_locks", "chat_blacklists", "chat_allowlist", "warn_logs", "chat_warns"):
                await c.execute(f"DELETE FROM {tbl} WHERE chat_id=$1", cid)
        return await message.reply(f"🧹 Wiped all data for <code>{cid}</code>!", parse_mode="HTML")

    p = message.text.split(None, 1)
    if len(p) < 2:
        return
    code = p[1]

    if cmd == "sql":
        try:
            async with pool.acquire() as c:
                out = "\n".join(str(dict(r)) for r in (await c.fetch(code))[:20]) if code.strip().lower().startswith("select") else f"✅ {await c.execute(code)}"
        except Exception as e:
            out = f"❌ {e}"
        return await message.reply(f"<pre><code>{html.escape(out[:3800])}</code></pre>", parse_mode="HTML")

    if cmd == "eval":
        env = {"bot": message.bot, "message": message, "msg": message, "reply": message.reply_to_message, "pool": pool, "CONFIG": CONFIG, "os": os, "asyncio": asyncio}
        stdout = StringIO()
        body = "\n".join(f"    {line}" for line in code.splitlines())
        fn_code = f"async def _ex():\n{body}"
        try:
            exec(fn_code, env)
            with redirect_stdout(stdout):
                ret = await env["_ex"]()
            res = stdout.getvalue() + (repr(ret) if ret is not None else "")
            res = res.strip() or "✅ Executed (no output)."
        except Exception:
            res = traceback.format_exc()
        return await message.reply(f"<pre><code>{html.escape(res[:3800])}</code></pre>", parse_mode="HTML")

    if cmd in ("sh", "bash"):
        try:
            proc = await asyncio.create_subprocess_shell(
                code,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
            out = out_b.decode("utf-8", errors="replace").strip() or f"✅ Exit code {proc.returncode}"
        except asyncio.TimeoutError:
            out = "⏳ Timed out after 20s!"
        except Exception as e:
            out = f"❌ {e}"
        return await message.reply(f"<pre><code>{html.escape(out[:3800])}</code></pre>", parse_mode="HTML")