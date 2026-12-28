import os
import html
import time
import asyncio
import threading
import traceback
from collections import OrderedDict

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.types import (
    Message,
    CallbackQuery,
    ErrorEvent,
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeAllGroupChats,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from RUKA import LOGGER, CONFIG
from RUKA.utils.db import (
    get_pool,
    is_real_user,
    is_real_user_id,
    get_bot_config,
    set_bot_config,
    is_botbanned,
    is_gbanned,
    get_all_staff,
    get_disabled_cmds,
    get_chat_settings,
    cache_user,
    cache_chat,
)
from RUKA.utils.perms import is_user_admin


class _TinyWindow(OrderedDict):
    def __init__(self, cap: int):
        super().__init__()
        self.cap = cap

    def __setitem__(self, k, v):
        if k in self:
            self.move_to_end(k)
        super().__setitem__(k, v)
        if len(self) > self.cap:
            self.popitem(last=False)


_SEEN_USERS = _TinyWindow(1500)
_SEEN_CHATS = _TinyWindow(600)
_CMD_RATE = _TinyWindow(500)
_FS_OK = _TinyWindow(1500)
_ERR_DEDUP = _TinyWindow(80)
_BOT_USERNAME = "RuukaChan_bot"
_CMD_COUNTER = 0


def _as_iter(val) -> list:
    return list(val) if isinstance(val, (list, tuple, set)) else []


def _anilist_callback_html(bot_username: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ruka AniList Sync</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:radial-gradient(circle at top,#2a1640,#0c0e1d);color:#fff;font-family:system-ui,sans-serif;text-align:center;padding:24px}}
  .card{{max-width:420px;background:rgba(20,24,48,.92);border:2px solid #ff4fa3;border-radius:20px;padding:28px;box-shadow:0 0 35px rgba(255,79,163,.35)}}
  h2{{margin:0 0 10px;color:#ff9fd0}} p{{color:#cbd6f5;font-size:15px}}
  .btn{{display:inline-block;margin-top:16px;padding:12px 24px;border-radius:12px;background:#ff4fa3;color:#fff;text-decoration:none;font-weight:700}}
</style>
</head>
<body>
<div class="card">
  <h2>🌸 Ruka AniList Sync</h2>
  <p id="st">Verifying your AniList account...</p>
  <a id="go" class="btn" style="display:none" href="https://t.me/{bot_username}">Return to Ruka</a>
</div>
<script>
(async () => {{
  const st = document.getElementById("st"), go = document.getElementById("go");
  const hash = new URLSearchParams(window.location.hash.slice(1));
  const token = hash.get("access_token");
  if (!token) {{ st.textContent = "Missing AniList token. Please try /setanilist again."; go.style.display = "inline-block"; return; }}
  try {{
    const r = await fetch("https://graphql.anilist.co", {{
      method: "POST",
      headers: {{"Content-Type": "application/json", "Authorization": "Bearer " + token}},
      body: JSON.stringify({{query: "query{{Viewer{{name}}}}"}})
    }});
    const j = await r.json();
    const name = j?.data?.Viewer?.name;
    if (!name) throw new Error("No viewer");
    const tg = "https://t.me/{bot_username}?start=al_" + encodeURIComponent(name);
    st.innerHTML = "Linked <b>" + name + "</b>! Redirecting to Telegram...";
    go.href = tg; go.style.display = "inline-block";
    window.location.replace(tg);
  }} catch (e) {{
    st.textContent = "Could not verify AniList account. Run /setanilist <username> in Telegram.";
    go.style.display = "inline-block";
  }}
}})();
</script>
</body>
</html>"""


async def start_web_server() -> web.AppRunner | None:
    app = web.Application()
    app.router.add_get("/", lambda _r: web.Response(text="Ruka Sarashina is Online 🌸"))
    app.router.add_get("/health", lambda _r: web.Response(text="Ruka Sarashina is Online 🌸"))
    app.router.add_get("/anilist/callback", lambda _r: web.Response(text=_anilist_callback_html(_BOT_USERNAME), content_type="text/html"))

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "7860"))
    try:
        await web.TCPSite(runner, "0.0.0.0", port).start()
        LOGGER.info(f"[WEB] Listening on 0.0.0.0:{port}")
        return runner
    except OSError as e:
        await runner.cleanup()
        LOGGER.warning(f"[WEB] Port {port} already bound ({e}); skipping.")
        return None


async def keep_alive():
    url = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("PUBLIC_URL") or "https://keny20-ruka.hf.space"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        while True:
            await asyncio.sleep(600)
            try:
                async with session.get(url) as resp:
                    LOGGER.info(f"[KEEP-ALIVE] {url} -> {resp.status}")
            except asyncio.CancelledError:
                break
            except Exception:
                pass


async def _is_staff(uid: int) -> bool:
    for grp in (CONFIG.OWNER_LIST, CONFIG.DEV_LIST, CONFIG.SUDO_LIST):
        if uid in _as_iter(grp):
            return True
    try:
        return uid in (await get_all_staff())
    except Exception:
        return False


async def guard_middleware(handler, event: Message | CallbackQuery, data: dict):
    global _CMD_COUNTER
    is_msg = isinstance(event, Message)
    chat = event.chat if is_msg else event.message.chat

    if chat.type == "channel":
        return

    user = getattr(event, "from_user", None)
    if not user or user.is_bot:
        return await handler(event, data)

    uid = user.id
    now = time.time()

    if is_real_user(user) and now - _SEEN_USERS.get(uid, 0) > 21600:
        _SEEN_USERS[uid] = now
        asyncio.create_task(cache_user(user))

    if chat.type in ("group", "supergroup") and now - _SEEN_CHATS.get(chat.id, 0) > 21600:
        _SEEN_CHATS[chat.id] = now
        asyncio.create_task(cache_chat(chat))

    if not is_real_user_id(uid):
        return await handler(event, data)

    try:
        if chat.type in ("group", "supergroup"):
            if gr := await is_gbanned(uid):
                try:
                    await event.bot.ban_chat_member(chat.id, uid)
                    if is_msg:
                        await event.answer(f"🌐 <b>GBanned User Removed:</b> {html.escape(user.full_name)} (<code>{html.escape(gr)}</code>)", parse_mode="HTML")
                except Exception:
                    pass
                return

        if not await _is_staff(uid):
            if await is_botbanned(uid):
                if not is_msg:
                    await event.answer("🚫 You are banned from using Ruka.", show_alert=True)
                return

            txt = (event.text or event.caption or "") if is_msg else ""
            is_cmd = txt.startswith(("/", "!"))

            if is_cmd:
                ts = [t for t in _CMD_RATE.get(uid, []) if now - t < 6] + [now]
                _CMD_RATE[uid] = ts
                if len(ts) > 5:
                    return

            if is_cmd or not is_msg:
                if (await get_bot_config("maintenance", "off")) == "on":
                    rsn = html.escape(await get_bot_config("maintenance_reason", "Upgrading systems!"))
                    if is_msg:
                        return await event.answer(f"🛠️ <b>Ruka is under maintenance:</b>\n{rsn}", parse_mode="HTML")
                    return await event.answer("🛠️ Ruka is under maintenance.", show_alert=True)

                if fs := await get_bot_config("forcesub"):
                    fs_key = (str(fs), uid)
                    if now - _FS_OK.get(fs_key, 0) > 600:
                        try:
                            mem = await event.bot.get_chat_member(fs, uid)
                            if mem.status in ("left", "kicked"):
                                raise ValueError("Not joined")
                            _FS_OK[fs_key] = now
                        except Exception:
                            url = f"https://t.me/{fs.lstrip('@')}" if str(fs).startswith("@") else "https://t.me/RukaSarashinaUpdates"
                            btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📢 Join Updates Channel", url=url, style="primary")]])
                            if is_msg:
                                return await event.answer("🔒 <b>Join our updates channel first to use Ruka!</b>", reply_markup=btn, parse_mode="HTML")
                            return await event.answer("🔒 Join our updates channel first!", show_alert=True)

        if is_msg and chat.type in ("group", "supergroup"):
            txt = event.text or ""
            if txt.startswith(("/", "!")):
                cmd = txt.split()[0].lstrip("/!").split("@")[0].lower()
                if cmd not in ("enable", "disable", "disabled", "help", "start"):
                    if cmd in await get_disabled_cmds(chat.id) and not await is_user_admin(event.bot, chat.id, uid):
                        if (await get_chat_settings(chat.id)).get("disable_del"):
                            try:
                                await event.delete()
                            except Exception:
                                pass
                        return
    except Exception:
        pass

    if is_msg and (event.text or "").startswith(("/", "!")):
        _CMD_COUNTER += 1

    res = await handler(event, data)

    if is_msg and chat.type in ("group", "supergroup") and (event.text or "").startswith(("/", "!")):
        try:
            if (await get_chat_settings(chat.id)).get("cleancommand"):
                await event.delete()
        except Exception:
            pass

    return res


async def main():
    global _BOT_USERNAME
    web_runner = await start_web_server()

    db_status = "✅ Connected"
    try:
        await asyncio.wait_for(get_pool(), timeout=8.0)
        try:
            await set_bot_config("last_boot_ts", str(int(time.time())))
        except Exception:
            pass
        LOGGER.info("[DB] PostgreSQL pool pre-warmed!")
    except asyncio.TimeoutError:
        db_status = "⚠️ Connection Timeout (DB Sleeping/Paused)"
        LOGGER.warning("[DB] Pool pre-warm timed out after 8s! Starting bot anyway...")
    except Exception as e:
        db_status = f"⚠️ {e}"
        LOGGER.warning(f"[DB] Pre-warm skipped: {e}")

    bot = Bot(token=CONFIG.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    ka_task = None

    try:
        me = await bot.get_me()
        _BOT_USERNAME = me.username or _BOT_USERNAME
        try:
            await set_bot_config("bot_username", _BOT_USERNAME)
        except Exception:
            pass

        dp = Dispatcher()
        dp.message.outer_middleware(guard_middleware)
        dp.callback_query.outer_middleware(guard_middleware)

        @dp.errors()
        async def error_telemetry(event: ErrorEvent):
            err = "".join(traceback.format_exception(type(event.exception), event.exception, event.exception.__traceback__))[-1400:]
            LOGGER.error(f"[ERROR] {err}")
            ehash = hash(err[-300:])
            now = time.time()
            if now - _ERR_DEDUP.get(ehash, 0) < 60:
                return
            _ERR_DEDUP[ehash] = now
            if CONFIG.LOGS_CHANNEL:
                try:
                    await bot.send_message(CONFIG.LOGS_CHANNEL, f"🚨 <b>Error Telemetry:</b>\n<pre><code>{html.escape(err)}</code></pre>", parse_mode="HTML")
                except Exception:
                    pass

        from RUKA.plugins.start import router as start_router
        from RUKA.plugins.admin import router as admin_router
        from RUKA.plugins.owner_sudo import router as owner_router
        from RUKA.plugins.database import router as db_router
        from RUKA.plugins.settings_captcha import router as settings_router
        from RUKA.plugins.locks_misc import router as locks_router
        from RUKA.plugins.levels_games import router as games_router
        from RUKA.plugins.social import router as social_router
        from RUKA.plugins.fun_anime import router as fun_router
        from RUKA.plugins.extra_fun import router as extra_router
        from RUKA.plugins.ai_ruka import router as ai_router

        routers = [
            start_router, admin_router, owner_router, db_router,
            settings_router, locks_router, games_router, social_router,
            fun_router, extra_router,
        ]

        if os.getenv("ALLOW_FARMERS", "1").strip() == "1":
            for mod_name, label in (
                ("RUKA.plugins.hexa_farmer", "hexa_farmer"),
                ("RUKA.plugins.legends_auto", "legends_auto"),
            ):
                try:
                    mod = __import__(mod_name, fromlist=["router"])
                    routers.append(mod.router)
                    LOGGER.info(f"[PLUGIN] Loaded {label}")
                except Exception as e:
                    LOGGER.warning(f"[PLUGIN] {label} skipped: {e}")

        routers.append(ai_router)

        for r in routers:
            dp.include_router(r)

        ka_task = asyncio.create_task(keep_alive())

        try:
            await bot.set_my_commands([
                BotCommand(command="start", description="Start Ruka"),
                BotCommand(command="help", description="Complete Command Guide"),
                BotCommand(command="ruka", description="Chat with Ruka AI"),
                BotCommand(command="imagine", description="Generate AI Art"),
                BotCommand(command="vid", description="Generate AI Video"),
                BotCommand(command="edit", description="Edit Replied Photo"),
                BotCommand(command="transcribe", description="Voice Note to Text"),
                BotCommand(command="anime", description="Search Anime"),
                BotCommand(command="search", description="Google Lens / Web Search"),
                BotCommand(command="cat", description="Upload Media to Catbox"),
                BotCommand(command="shop", description="15h Gear Shop"),
                BotCommand(command="info", description="Your ELITE Trainer Card"),
                BotCommand(command="connect", description="Connect a Group"),
            ], scope=BotCommandScopeAllPrivateChats())
            await bot.set_my_commands([
                BotCommand(command="help", description="Command Guide"),
                BotCommand(command="settings", description="Group Security Dashboard"),
                BotCommand(command="adminpanel", description="Admin Control Panel"),
                BotCommand(command="duel", description="Challenge to PvP Duel"),
                BotCommand(command="boss", description="Summon Raid Boss"),
                BotCommand(command="shop", description="15h Gear Shop"),
                BotCommand(command="anime", description="Search Anime"),
                BotCommand(command="search", description="Google Lens / Web Scan"),
                BotCommand(command="cat", description="Upload Media to Catbox"),
                BotCommand(command="ruka", description="Talk to Ruka AI"),
                BotCommand(command="vid", description="Generate AI Video"),
                BotCommand(command="info", description="Trainer & Social Card"),
            ], scope=BotCommandScopeAllGroupChats())
        except Exception:
            pass

        LOGGER.info(f"@{_BOT_USERNAME} Online (Hugging Face Spaces + DB-Cached Guard Active!)")

        for cid in {CONFIG.LOGS_CHANNEL, CONFIG.SUPPORT_CHAT_ID}:
            if cid:
                try:
                    await bot.send_message(
                        cid,
                        f"💓 <b>Ruka Sarashina is Online!</b>\n"
                        f"• <b>Bot:</b> <code>@{html.escape(_BOT_USERNAME)}</code>\n"
                        f"• <b>Database:</b> <code>{html.escape(str(db_status))}</code>\n"
                        f"• <b>Host:</b> <code>HF Spaces ⚡</code>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

        await bot.delete_webhook(drop_pending_updates=True)
        allowed = dp.resolve_used_update_types()
        is_main = threading.current_thread() is threading.main_thread()

        while True:
            try:
                await dp.start_polling(
                    bot,
                    polling_timeout=30,
                    allowed_updates=allowed,
                    handle_signals=is_main,
                )
            except asyncio.CancelledError:
                break
            except Exception as e:
                LOGGER.warning(f"[POLLING] Reconnecting: {e}")
                await asyncio.sleep(3)
    except Exception:
        traceback.print_exc()
        raise
    finally:
        for attr in ("hexa_farmer", "legends_farmer"):
            obj = getattr(bot, attr, None)
            if obj:
                try:
                    await obj.stop()
                except Exception:
                    pass
        if _CMD_COUNTER > 0:
            try:
                prev = int(await get_bot_config("total_cmds", "0") or 0)
                await set_bot_config("total_cmds", str(prev + _CMD_COUNTER))
            except Exception:
                pass
        if ka_task:
            ka_task.cancel()
        if web_runner:
            await web_runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())