import os
import html
import time
import asyncio
import traceback

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.types import Message, CallbackQuery, ErrorEvent, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA import LOGGER, CONFIG
from RUKA.utils.db import (
    get_pool,
    get_bot_config,
    is_botbanned,
    is_gbanned,
    get_all_staff,
    get_disabled_cmds,
    get_chat_settings,
    cache_user,
)
from RUKA.utils.perms import is_user_admin

_SEEN_USERS: dict[tuple[int, str], float] = {}
_BOT_USERNAME = "RuukaChan_bot"


def _anilist_callback_html(bot_username: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ruka AniList Sync</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:radial-gradient(circle at top,#2a1640,#0c0e1d);color:#fff;font-family:system-ui,sans-serif;text-align:center;padding:24px}}
  .card{{max-width:420px;background:rgba(20,24,48,.9);border:2px solid #ff4fa3;border-radius:20px;padding:28px;box-shadow:0 0 35px rgba(255,79,163,.35)}}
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


async def start_web_server():
    app = web.Application()

    async def health(_request):
        return web.Response(text="Ruka Sarashina is Online 🌸")

    async def al_cb(_request):
        return web.Response(text=_anilist_callback_html(_BOT_USERNAME), content_type="text/html")

    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    app.router.add_get("/anilist/callback", al_cb)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    LOGGER.info(f"[WEB] Listening on 0.0.0.0:{port}")


async def keep_alive():
    url = os.getenv("RENDER_EXTERNAL_URL", "https://ruka-bot-sy8s.onrender.com")
    async with aiohttp.ClientSession() as session:
        while True:
            await asyncio.sleep(600)
            try:
                async with session.get(url, timeout=10) as resp:
                    LOGGER.info(f"[KEEP-ALIVE] {url} -> {resp.status}")
            except Exception:
                pass


async def _is_staff(uid: int) -> bool:
    if uid in (CONFIG.OWNER_LIST or []) or uid in (CONFIG.DEV_LIST or []) or uid in (CONFIG.SUDO_LIST or []):
        return True
    try:
        return uid in (await get_all_staff())
    except Exception:
        return False


async def guard_middleware(handler, event: Message | CallbackQuery, data: dict):
    user = getattr(event, "from_user", None)
    if not user or user.is_bot:
        return await handler(event, data)
    uid = user.id

    # Cache @username every 30m for @username resolution
    if user.username:
        ck = (uid, user.username.lower())
        now = time.time()
        if now - _SEEN_USERS.get(ck, 0) > 1800:
            _SEEN_USERS[ck] = now
            if len(_SEEN_USERS) > 2000:
                _SEEN_USERS.clear()
            asyncio.create_task(cache_user(user))

    is_msg = isinstance(event, Message)
    chat = event.chat if is_msg else event.message.chat

    try:
        # 1. Auto-kick GBanned users in groups
        if chat.type in ("group", "supergroup"):
            gr = await is_gbanned(uid)
            if gr:
                try:
                    await event.bot.ban_chat_member(chat.id, uid)
                    if is_msg:
                        await event.answer(f"🌐 <b>GBanned User Removed:</b> {html.escape(user.full_name)} (<code>{html.escape(gr)}</code>)", parse_mode="HTML")
                except Exception:
                    pass
                return

        if not await _is_staff(uid):
            # 2. BotBan check
            if await is_botbanned(uid):
                if not is_msg:
                    await event.answer("🚫 You are banned from using Ruka.", show_alert=True)
                return

            txt = (event.text or event.caption or "") if is_msg else ""
            is_cmd = txt.startswith(("/", "!"))

            # 3. Maintenance check
            if is_cmd or not is_msg:
                if (await get_bot_config("maintenance", "off")) == "on":
                    rsn = html.escape(await get_bot_config("maintenance_reason", "Upgrading systems!"))
                    if is_msg:
                        return await event.answer(f"🛠️ <b>Ruka is under maintenance:</b>\n{rsn}", parse_mode="HTML")
                    return await event.answer("🛠️ Ruka is under maintenance.", show_alert=True)

                # 4. ForceSub check
                fs = await get_bot_config("forcesub")
                if fs:
                    try:
                        mem = await event.bot.get_chat_member(fs, uid)
                        if mem.status in ("left", "kicked"):
                            raise ValueError("Not joined")
                    except Exception:
                        url = f"https://t.me/{fs.lstrip('@')}" if str(fs).startswith("@") else "https://t.me/RukaSarashinaUpdates"
                        btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📢 Join Channel", url=url, style="primary")]])
                        if is_msg:
                            return await event.answer("🔒 <b>Join our channel first to use Ruka!</b>", reply_markup=btn, parse_mode="HTML")
                        return await event.answer("🔒 Join our updates channel first!", show_alert=True)

        # 5. Disabled commands check in groups (non-admins)
        if is_msg and chat.type in ("group", "supergroup"):
            txt = event.text or ""
            if txt.startswith(("/", "!")):
                cmd = txt.split()[0].lstrip("/!").split("@")[0].lower()
                if cmd not in ("enable", "disable", "disabled", "help", "start"):
                    disabled = await get_disabled_cmds(chat.id)
                    if cmd in disabled and not await is_user_admin(event.bot, chat.id, uid):
                        s = await get_chat_settings(chat.id)
                        if s.get("disable_del"):
                            try:
                                await event.delete()
                            except Exception:
                                pass
                        return
    except Exception:
        pass

    res = await handler(event, data)

    # 6. Clean commands in groups
    if is_msg and chat.type in ("group", "supergroup"):
        txt = event.text or ""
        if txt.startswith(("/", "!")):
            try:
                s = await get_chat_settings(chat.id)
                if s.get("cleancommand"):
                    await event.delete()
            except Exception:
                pass

    return res


async def main():
    global _BOT_USERNAME
    db_status = "✅ Connected"
    try:
        await get_pool()
        LOGGER.info("[DB] PostgreSQL pool pre-warmed!")
    except Exception as e:
        db_status = f"⚠️ {e}"
        LOGGER.warning(f"[DB] Pre-warm skipped: {e}")

    bot = Bot(token=CONFIG.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    me = await bot.get_me()
    _BOT_USERNAME = me.username or _BOT_USERNAME

    dp = Dispatcher()
    dp.message.outer_middleware(guard_middleware)
    dp.callback_query.outer_middleware(guard_middleware)

    @dp.errors()
    async def error_telemetry(event: ErrorEvent):
        err = "".join(traceback.format_exception(type(event.exception), event.exception, event.exception.__traceback__))[-1500:]
        LOGGER.error(f"[ERROR] {err}")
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

    for r in (start_router, admin_router, owner_router, db_router, settings_router, locks_router, games_router, social_router, fun_router, extra_router, ai_router):
        dp.include_router(r)

    await start_web_server()
    asyncio.create_task(keep_alive())
    LOGGER.info(f"@{_BOT_USERNAME} Online (aiogram 3 - Global HTML + Guard + Web Active!)")

    for cid in {CONFIG.LOGS_CHANNEL, CONFIG.SUPPORT_CHAT_ID}:
        if cid:
            try:
                await bot.send_message(
                    cid,
                    f"💓 <b>Ruka Sarashina is Online!</b>\n"
                    f"• <b>Database:</b> <code>{html.escape(str(db_status))}</code>\n"
                    f"• <b>Web &amp; OAuth:</b> <code>Active ⚡</code>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

    await bot.delete_webhook(drop_pending_updates=True)
    while True:
        try:
            await dp.start_polling(bot, polling_timeout=30)
        except Exception as e:
            LOGGER.warning(f"[POLLING] Reconnecting: {e}")
            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())