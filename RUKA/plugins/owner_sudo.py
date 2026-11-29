import os, sys, time, shutil, resource, asyncio, traceback, importlib.metadata
from io import StringIO
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, BotCommand, InlineKeyboardMarkup, InlineKeyboardButton
from RUKA import CONFIG
from RUKA.utils.db import (
    get_pool, get_user_stats, update_user_stats, set_bot_config, get_bot_config,
    set_staff, get_all_staff, set_gban, get_all_gbans, set_botban
)

router = Router()
START_TIME = time.time()


async def is_owner(uid: int) -> bool: return uid in (CONFIG.OWNER_LIST or [])
async def is_dev(uid: int) -> bool: return await is_owner(uid) or uid in (CONFIG.DEV_LIST or []) or (await get_all_staff()).get(uid) == "dev"
async def is_sudo(uid: int) -> bool: return await is_dev(uid) or uid in (CONFIG.SUDO_LIST or []) or (await get_all_staff()).get(uid) in ("dev", "sudo")


def get_uptime() -> str:
    s = int(time.time() - START_TIME)
    d, s = divmod(s, 86400); h, s = divmod(s, 3600); m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m {s}s"


def _render_ram() -> str:
    # Reads exact container cgroup RAM (v2 or v1), fallback to process RSS
    for cur_p, max_p in [("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
                         ("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes")]:
        try:
            used = int(open(cur_p).read().strip()) // (1024 * 1024)
            raw_max = open(max_p).read().strip()
            lim = 512 if raw_max == "max" or int(raw_max) > 4 * 1024**3 else int(raw_max) // (1024 * 1024)
            return f"{used} MB / {lim} MB ({round(used / lim * 100, 1)}%)"
        except Exception: pass
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    return f"{rss} MB / 512 MB"


async def _db_size_info() -> tuple[str, float]:
    pool = await get_pool()
    async with pool.acquire() as c:
        pretty = await c.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
        bytes_used = await c.fetchval("SELECT pg_database_size(current_database())")
    pct = round((bytes_used / (5 * 1024**3)) * 100, 4)
    return pretty, pct


def _uid_amt(message: Message) -> tuple[int | None, int | None]:
    p = message.text.split()
    if message.reply_to_message and message.reply_to_message.from_user:
        uid = message.reply_to_message.from_user.id
        return uid, (int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else None)
    if len(p) >= 3 and p[1].lstrip("-").isdigit() and p[2].lstrip("-").isdigit(): return int(p[1]), int(p[2])
    if len(p) == 2 and p[1].lstrip("-").isdigit(): return int(p[1]), None
    return None, None


async def _panel_markup() -> InlineKeyboardMarkup:
    m_on = (await get_bot_config("maintenance", "off")) == "on"
    fs = await get_bot_config("forcesub")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔌 API Health", callback_data="own_api", style="primary"),
         InlineKeyboardButton(text="🗄️ DB Usage", callback_data="own_db", style="primary")],
        [InlineKeyboardButton(text="🖥️ Render Specs", callback_data="own_sys", style="primary"),
         InlineKeyboardButton(text=f"🛠️ Maint: {'ON' if m_on else 'OFF'}", callback_data="own_maint", style="danger" if m_on else "success")],
        [InlineKeyboardButton(text=f"📢 ForceSub: {'ON' if fs else 'OFF'}", callback_data="own_fs", style="primary"),
         InlineKeyboardButton(text="🧹 Clear Cache", callback_data="own_cache", style="success")],
        [InlineKeyboardButton(text="📋 Set / Menu", callback_data="own_cmds", style="primary"),
         InlineKeyboardButton(text="🔄 Restart", callback_data="own_restart", style="danger")],
        [InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger")],
    ])


@router.message(Command("ownerpanel", "devpanel", prefix="/!"))
async def owner_panel_cmd(message: Message):
    if not await is_dev(message.from_user.id): return await message.reply("❌ Owner/Dev only!")
    await message.reply(f"👑 **Ruka Control Center**\n⏱️ Uptime: `{get_uptime()}` | RAM: `{_render_ram()}`", reply_markup=await _panel_markup())


@router.callback_query(F.data.startswith("own_"))
async def owner_panel_cb(query: CallbackQuery):
    if not await is_dev(query.from_user.id): return await query.answer("❌ Owner/Dev only!", show_alert=True)
    act = query.data.split("_")[1]
    back = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back", callback_data="own_back", style="primary")]])
    if act == "close": return await query.message.delete()
    if act == "back": return await query.message.edit_text(f"👑 **Ruka Control Center**\n⏱️ `{get_uptime()}` | RAM: `{_render_ram()}`", reply_markup=await _panel_markup())
    if act == "maint":
        cur = await get_bot_config("maintenance", "off")
        await set_bot_config("maintenance", "off" if cur == "on" else "on")
        await query.message.edit_reply_markup(reply_markup=await _panel_markup())
        return await query.answer(f"Maintenance -> {'OFF' if cur == 'on' else 'ON'}!")
    if act == "fs": return await query.answer(f"ForceSub: {await get_bot_config('forcesub') or 'OFF'}", show_alert=True)
    if act == "cache":
        from RUKA.plugins.start import PHOTO_CACHE
        PHOTO_CACHE.clear(); return await query.answer("🧹 RAM Caches cleared!", show_alert=True)
    if act == "api":
        t0 = time.time(); me = await query.bot.get_me(); ms = round((time.time() - t0) * 1000, 2)
        return await query.message.edit_text(f"🔌 **API Health**\n• Bot: `@{me.username}` (`{ms}ms`)\n• `API_ID`: `{CONFIG.API_ID}`\n• Groq: {'✅' if os.getenv('GROQ_API_KEY') else '❌'}", reply_markup=back)
    if act == "db":
        t0 = time.time(); pool = await get_pool(); pretty, pct = await _db_size_info()
        async with pool.acquire() as c:
            u, ch, gb = await c.fetchval("SELECT COUNT(*) FROM user_stats"), await c.fetchval("SELECT COUNT(*) FROM chat_settings"), await c.fetchval("SELECT COUNT(*) FROM global_bans")
        return await query.message.edit_text(f"🗄️ **PostgreSQL (`{round((time.time()-t0)*1000, 2)}ms`)**\n• Size Used: `{pretty} / 5 GB` (`{pct}%`)\n• Users: `{u}` | Groups: `{ch}` | GBans: `{gb}`", reply_markup=back)
    if act == "sys":
        tot, used, free = shutil.disk_usage("/")
        return await query.message.edit_text(f"🖥️ **Render Free Tier**\n• RAM: `{_render_ram()}`\n• CPU: `0.1 vCPU (Shared)`\n• Disk: `{used//(1024**3)}/{tot//(1024**3)} GB`\n• Uptime: `{get_uptime()}`", reply_markup=back)
    if act == "cmds":
        await query.bot.set_my_commands([BotCommand(command="start", description="Start Ruka"), BotCommand(command="help", description="Command Guide"), BotCommand(command="ruka", description="Chat with Ruka"), BotCommand(command="shop", description="15h Gear Shop"), BotCommand(command="daily", description="Claim daily gems"), BotCommand(command="duel", description="PvP Duel"), BotCommand(command="info", description="Trainer Card"), BotCommand(command="settings", description="Group settings")])
        return await query.answer("✅ Updated `/` Menu!", show_alert=True)
    if act == "restart": await query.answer("🔄 Restarting...", show_alert=True); os.execv(sys.executable, [sys.executable] + sys.argv)


@router.message(Command("broadcast", "announce", "forcesub", "maintenance", prefix="/!"))
async def global_ops(message: Message):
    if not await is_owner(message.from_user.id): return await message.reply("❌ Owner only!")
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "forcesub":
        p = message.text.split()
        if len(p) < 2: return await message.reply(f"📢 ForceSub: `{await get_bot_config('forcesub') or 'OFF'}`")
        val = None if p[1].lower() in ("off", "no", "none") else p[1]
        await set_bot_config("forcesub", val); return await message.reply(f"📢 ForceSub: `{val or 'OFF'}`")
    if cmd == "maintenance":
        p = message.text.split(None, 2)
        if len(p) < 2 or p[1].lower() not in ("on", "off"): return await message.reply("Usage: `/maintenance on [reason]` or `off`")
        await set_bot_config("maintenance", p[1].lower())
        if len(p) > 2: await set_bot_config("maintenance_reason", p[2])
        return await message.reply(f"🛠️ Maintenance: **{p[1].upper()}**")
    pool = await get_pool()
    if cmd == "announce":
        p = message.text.split(None, 1)
        if len(p) < 2: return await message.reply("Usage: `/announce <text>`")
        async with pool.acquire() as c: cids = [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
        ok = 0
        for cid in cids:
            try: await message.bot.send_message(cid, f"📣 **Official Ruka Announcement**\n\n{p[1]}"); ok += 1
            except Exception: pass
            await asyncio.sleep(0.05)
        return await message.reply(f"📣 Sent to `{ok}/{len(cids)}` groups!")
    if not message.reply_to_message: return await message.reply("Reply to a message with `/broadcast users | groups | all`")
    mode = message.text.split()[1].lower() if len(message.text.split()) > 1 else "all"
    targets = []
    async with pool.acquire() as c:
        if mode in ("users", "all"): targets += [r["user_id"] for r in await c.fetch("SELECT user_id FROM user_stats")]
        if mode in ("groups", "all"): targets += [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
    targets = list(set(targets)); st = await message.reply(f"📢 Broadcasting to `{len(targets)}`...")
    ok = fail = 0
    for tid in targets:
        try: await message.reply_to_message.copy_to(tid); ok += 1
        except Exception: fail += 1
        await asyncio.sleep(0.05)
    await st.edit_text(f"📢 **Broadcast Done!**\n✅ Sent: `{ok}` | ❌ Failed: `{fail}`")


@router.message(Command("stats", "botinfo", "sysinfo", "apihealth", "testdb", "pipcheck", "env", "clearcache", prefix="/!"))
async def diag_cmds(message: Message):
    if not await is_sudo(message.from_user.id): return await message.reply("❌ Staff only!")
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "stats": return await message.reply(f"📊 Uptime: `{get_uptime()}` | RAM: `{_render_ram()}` | Py: `{sys.version.split()[0]}`")
    if not await is_dev(message.from_user.id): return await message.reply("❌ Dev/Owner only!")
    if cmd == "botinfo": me = await message.bot.get_me(); return await message.reply(f"🤖 `{me.full_name}` (`@{me.username}` | `{me.id}`)")
    if cmd == "sysinfo":
        tot, used, _ = shutil.disk_usage("/")
        return await message.reply(f"🖥️ **Render Free Tier**\n• RAM: `{_render_ram()}`\n• CPU: `0.1 vCPU`\n• Disk: `{used//(1024**3)}/{tot//(1024**3)} GB`\n• Uptime: `{get_uptime()}`")
    if cmd == "apihealth":
        t0 = time.time(); await message.bot.get_me()
        return await message.reply(f"🔌 API: `{round((time.time()-t0)*1000, 2)}ms` | `API_ID`: `{CONFIG.API_ID}` | Groq: {'✅' if os.getenv('GROQ_API_KEY') else '❌'}")
    if cmd == "testdb":
        t0 = time.time(); pool = await get_pool()
        async with pool.acquire() as c: await c.fetchval("SELECT 1")
        return await message.reply(f"🗄️ DB Ping: `{round((time.time()-t0)*1000, 2)}ms` ✅")
    if cmd == "pipcheck":
        pkgs = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())
        return await message.reply("```\n" + "\n".join(pkgs[:30]) + "\n```")
    if cmd == "clearcache":
        from RUKA.plugins.start import PHOTO_CACHE
        PHOTO_CACHE.clear(); return await message.reply("🧹 RAM Caches cleared!")
    if cmd == "env" and await is_owner(message.from_user.id):
        keys = ["BOT_TOKEN", "API_ID", "API_HASH", "DB_URL", "GROQ_API_KEY", "LOGS_CHANNEL", "SUPPORT_CHAT_ID"]
        await message.reply("🔐 **Env:**\n" + "\n".join(f"• `{k}`: {'✅' if os.getenv(k) else '❌'}" for k in keys))


@router.message(Command("send", "chatinfo", "leavechat", "sudolist", "addsudo", "rmsudo", "adddev", "rmdev", prefix="/!"))
async def remote_staff_cmds(message: Message):
    if not await is_sudo(message.from_user.id): return await message.reply("❌ Staff only!")
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "sudolist":
        return await message.reply(f"👑 **Owners:** `{CONFIG.OWNER_LIST}`\n🛠️ **Devs:** `{CONFIG.DEV_LIST}`\n⚡ **Sudos:** `{CONFIG.SUDO_LIST}`\n🗄️ **DB Staff:** `{await get_all_staff()}`")
    if cmd == "chatinfo" and await is_dev(message.from_user.id):
        p = message.text.split(); cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        ch = await message.bot.get_chat(cid); cnt = await message.bot.get_chat_member_count(cid)
        return await message.reply(f"💬 {ch.title} ({cid})\n• Type: {ch.type} | Members: {cnt}", parse_mode=None)
    if not await is_owner(message.from_user.id): return await message.reply("❌ Owner only!")
    if cmd == "leavechat":
        p = message.text.split(); cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        return await message.bot.leave_chat(cid)
    if cmd == "send":
        p = message.text.split(None, 2)
        if len(p) < 2 or not p[1].lstrip("-").isdigit(): return await message.reply("Usage: `/send <chat_id> <text>`")
        cid = int(p[1])
        if message.reply_to_message: await message.reply_to_message.copy_to(cid)
        elif len(p) >= 3: await message.bot.send_message(cid, p[2])
        else: return await message.reply("Provide text or reply to media!")
        return await message.reply(f"✅ Delivered to `{cid}`!")
    uid, _ = _uid_amt(message)
    if not uid: return await message.reply("Reply or pass User ID!")
    if cmd.startswith("rm"): await set_staff(uid, None); await message.reply(f"🗑️ Removed `{uid}` from DB staff!")
    else: role = "dev" if "dev" in cmd else "sudo"; await set_staff(uid, role); await message.reply(f"✅ Promoted `{uid}` to **{role.upper()}**!")


@router.message(Command("setbotcmds", "clearbotcmds", "setbotname", "setbotdesc", "setbotshort", "webhookinfo", "flushupdates", prefix="/!"))
async def bot_profile_cmds(message: Message):
    if not await is_dev(message.from_user.id): return await message.reply("❌ Dev/Owner only!")
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "setbotcmds":
        await message.bot.set_my_commands([BotCommand(command="start", description="Start Ruka"), BotCommand(command="help", description="Command Guide"), BotCommand(command="ruka", description="Chat with Ruka"), BotCommand(command="shop", description="15h Gear Shop"), BotCommand(command="duel", description="PvP Duel"), BotCommand(command="info", description="Trainer Card")])
        return await message.reply("✅ Updated `/` menu!")
    if cmd == "clearbotcmds": await message.bot.delete_my_commands(); return await message.reply("🗑️ Cleared `/` menu!")
    if cmd == "flushupdates": await message.bot.delete_webhook(drop_pending_updates=True); return await message.reply("🧹 Flushed!")
    if cmd == "webhookinfo": i = await message.bot.get_webhook_info(); return await message.reply(f"🌐 `{i.url or 'Polling'}` | Pending: `{i.pending_update_count}`")
    if not await is_owner(message.from_user.id): return await message.reply("❌ Owner only!")
    p = message.text.split(None, 1)
    if len(p) < 2: return
    if cmd == "setbotname": await message.bot.set_my_name(p[1][:64])
    elif cmd == "setbotdesc": await message.bot.set_my_description(p[1][:512])
    else: await message.bot.set_my_short_description(p[1][:120])
    await message.reply(f"✅ Updated `{cmd}`!")


@router.message(Command("gban", "ungban", "gbanlist", "botban", "botunban", "addgems", "addcoins", "rmgems", "rmcoins", "addxp", "giveallgems", "giveallcoins", "giveallxp", "toprich", "resetuser", "dbstats", "wipechat", "sql", "eval", "sh", "bash", "restart", prefix="/!"))
async def god_cmds(message: Message):
    if not await is_sudo(message.from_user.id): return await message.reply("❌ Staff only!")
    cmd = message.text.split()[0].lstrip("/!").lower()
    pool = await get_pool()
    if cmd == "gbanlist":
        rows = await get_all_gbans()
        return await message.reply("🌐 **GBans:**\n" + "\n".join(f"• `{r['user_id']}`: {r['reason']}" for r in rows) if rows else "None.")
    if cmd == "toprich":
        async with pool.acquire() as c: rows = await c.fetch("SELECT user_id, gems FROM user_stats ORDER BY gems DESC LIMIT 10")
        return await message.reply("💎 **Top 10 Richest:**\n" + "\n".join(f"• `{r['user_id']}`: `{r['gems']} 💎`" for r in rows))
    if cmd == "dbstats":
        pretty, pct = await _db_size_info()
        async with pool.acquire() as c:
            u, ch, m, gb = await c.fetchval("SELECT COUNT(*) FROM user_stats"), await c.fetchval("SELECT COUNT(*) FROM chat_settings"), await c.fetchval("SELECT COUNT(*) FROM marriage_data"), await c.fetchval("SELECT COUNT(*) FROM global_bans")
        return await message.reply(f"🗄️ **PostgreSQL Stats**\n• Size: `{pretty} / 5 GB` (`{pct}%`)\n• Users: `{u}` | Groups: `{ch}`\n• Marriages: `{m}` | GBans: `{gb}`")
    if cmd in ("gban", "ungban", "botban", "botunban"):
        uid, _ = _uid_amt(message)
        if not uid: return await message.reply("Reply or pass User ID!")
        if cmd == "gban": await set_gban(uid, "Global Ban"); return await message.reply(f"🌐 **GBanned** `{uid}`!")
        if cmd == "ungban": await set_gban(uid, None); return await message.reply(f"🌸 **UnGBanned** `{uid}`!")
        if cmd == "botban": await set_botban(uid, "Banned"); return await message.reply(f"🚫 **Bot-Banned** `{uid}`!")
        await set_botban(uid, None); return await message.reply(f"✅ **Bot-Unbanned** `{uid}`!")
    if not await is_owner(message.from_user.id): return await message.reply("❌ Owner only!")
    if cmd == "restart": await message.reply("🔄 **Restarting...** 💓"); os.execv(sys.executable, [sys.executable] + sys.argv)
    if cmd in ("addgems", "addcoins", "rmgems", "rmcoins", "addxp"):
        uid, amt = _uid_amt(message)
        if not uid or amt is None: return await message.reply(f"Usage: `/{cmd} <amount>` (reply) or `/{cmd} <id> <amount>`")
        g_val = amt if "add" in cmd and "xp" not in cmd else (-abs(amt) if "rm" in cmd else None)
        await update_user_stats(uid, gems=g_val, xp=(amt if cmd == "addxp" else None))
        s = await get_user_stats(uid); return await message.reply(f"💎 `{uid}` → `{s['gems']} 💎` | `{s['xp']} XP`")
    if cmd in ("giveallgems", "giveallcoins", "giveallxp"):
        p = message.text.split()
        if len(p) > 1 and p[1].isdigit():
            col = "xp" if "xp" in cmd else "gems"
            async with pool.acquire() as c: await c.execute(f"UPDATE user_stats SET {col} = {col} + $1", int(p[1]))
            return await message.reply(f"🎉 Airdropped `+{p[1]} {col}` to ALL users!")
    if cmd == "resetuser":
        uid, _ = _uid_amt(message)
        if uid:
            async with pool.acquire() as c: await c.execute("UPDATE user_stats SET gems=100, xp=0, wins=0, losses=0 WHERE user_id=$1", uid)
            return await message.reply(f"🔄 Reset `{uid}`!")
    if cmd == "wipechat":
        p = message.text.split(); cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
        async with pool.acquire() as c:
            for tbl in ("chat_settings", "chat_filters", "approved_users", "chat_locks", "chat_blacklists"):
                await c.execute(f"DELETE FROM {tbl} WHERE chat_id=$1", cid)
        return await message.reply(f"🧹 Wiped `{cid}`!")
    p = message.text.split(None, 1)
    if len(p) < 2: return
    if cmd == "sql":
        try:
            async with pool.acquire() as c:
                out = "\n".join(str(dict(r)) for r in (await c.fetch(p[1]))[:20]) if p[1].strip().lower().startswith("select") else f"✅ {await c.execute(p[1])}"
        except Exception as e: out = f"❌ {e}"
        return await message.reply(f"```\n{out[:3800]}\n```")
    if cmd == "eval":
        old = sys.stdout; sys.stdout = out_io = StringIO()
        try: exec("async def __a(message):\n" + "\n".join(f"    {l}" for l in p[1].splitlines()), globals(), locals()); await locals()["__a"](message); out = out_io.getvalue() or "✅ Done."
        except Exception: out = traceback.format_exc()
        finally: sys.stdout = old
        return await message.reply(f"```python\n{out[:3800]}\n```")
    proc = await asyncio.create_subprocess_shell(p[1], stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    so, se = await proc.communicate()
    await message.reply(f"```bash\n{(so.decode() + se.decode()).strip()[:3800] or '✅ Done.'}\n```")