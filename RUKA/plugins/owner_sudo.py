import os
import re
import gc
import ast
import sys
import html
import json
import time
import shutil
import ctypes
import logging
import asyncio
import builtins
import resource
import traceback
import importlib.metadata
from io import BytesIO, StringIO
from collections import deque
from contextlib import redirect_stdout

import aiohttp
from PIL import ImageDraw
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    BotCommand,
    BufferedInputFile,
    InputMediaPhoto,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from RUKA import LOGGER, CONFIG
import RUKA.utils.db as db
from RUKA.utils.image_gen import _exotic_canvas, _glass, _pill, _font, _text, _fit_font, _export

router = Router()
START_TIME = time.time()

_LOG_RING: deque[tuple[str, str]] = deque(maxlen=120)
_RAM_HIST: deque[tuple[float, int]] = deque(maxlen=48)
_LAST_RAM_SAMPLE = 0.0
_ABORT_BC: set[str] = set()

VALID_ITEMS = {
    "katana", "demon_blade", "armor", "cloak", "gold_ring",
    "smoke_bomb", "revive", "energy", "lucky_charm", "xp_boost",
}


def _host_ram_mb() -> int:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return max(1, int(line.split()[1]) // 1024)
    except Exception:
        pass
    return 16384


def _ram_tuple() -> tuple[int, int]:
    host_mb = _host_ram_mb()
    for cur_p, max_p in [
        ("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
        ("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ]:
        try:
            used = int(open(cur_p).read().strip()) // (1024 * 1024)
            raw_max = open(max_p).read().strip()
            if raw_max == "max":
                lim = host_mb
            else:
                lim_mb = int(raw_max) // (1024 * 1024)
                lim = host_mb if lim_mb > host_mb else max(1, lim_mb)
            return used, lim
        except Exception:
            pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, host_mb


class _RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord):
        global _LAST_RAM_SAMPLE
        try:
            msg = self.format(record)
            _LOG_RING.append((record.levelname, msg[-300:]))
            now = time.time()
            if now - _LAST_RAM_SAMPLE >= 60:
                _LAST_RAM_SAMPLE = now
                used, _ = _ram_tuple()
                _RAM_HIST.append((now, used))
        except Exception:
            pass


if not any(isinstance(h, _RingHandler) for h in LOGGER.handlers):
    _rh = _RingHandler()
    _rh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
    LOGGER.addHandler(_rh)
    _RAM_HIST.append((time.time(), _ram_tuple()[0]))


async def is_owner(uid: int) -> bool:
    return uid in (CONFIG.OWNER_LIST or [])


async def is_dev(uid: int) -> bool:
    return await is_owner(uid) or uid in (CONFIG.DEV_LIST or []) or (await db.get_all_staff()).get(uid) == "dev"


async def is_sudo(uid: int) -> bool:
    return await is_dev(uid) or uid in (CONFIG.SUDO_LIST or []) or (await db.get_all_staff()).get(uid) in ("dev", "sudo")


def get_uptime() -> str:
    s = int(time.time() - START_TIME)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m {s}s"


def _bar(pct: float, width: int = 8) -> str:
    f = max(0, min(width, round((pct / 100) * width)))
    return "🟩" * f + "⬜" * (width - f)


def _runtime_counts() -> dict[str, int]:
    out = {"duels": 0, "bosses": 0, "ai_users": 0, "anilist": 0, "captchas": 0}
    try:
        from RUKA.plugins.levels_games import ACTIVE_DUELS, ACTIVE_BOSS
        out["duels"], out["bosses"] = len(ACTIVE_DUELS), len(ACTIVE_BOSS)
    except Exception:
        pass
    try:
        from RUKA.plugins.ai_ruka import USER_MEMORY
        out["ai_users"] = len(USER_MEMORY)
    except Exception:
        pass
    try:
        from RUKA.plugins.fun_anime import MEDIA_CACHE
        out["anilist"] = len(MEDIA_CACHE)
    except Exception:
        pass
    try:
        from RUKA.plugins.settings_captcha import PENDING_CAPTCHA
        out["captchas"] = len(PENDING_CAPTCHA)
    except Exception:
        pass
    return out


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


def _vid_is_on() -> bool:
    fn = getattr(builtins, "RUKA_VIDEO_STATUS", None)
    if fn:
        try:
            return bool(fn().get("enabled", True))
        except Exception:
            pass
    return bool(getattr(builtins, "RUKA_VID_ENABLED", True))


def _release_vid_resources(clear_disk: bool = False) -> str:
    before_mb, lim_mb = _ram_tuple()
    jobs_cleared = 0
    try:
        from RUKA.plugins.ai_ruka import _VID_JOBS
        for job in list(_VID_JOBS.values()):
            p = job.get("img_path") if isinstance(job, dict) else None
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        jobs_cleared = len(_VID_JOBS)
        _VID_JOBS.clear()
    except Exception:
        pass

    unload_fn = getattr(builtins, "RUKA_UNLOAD_VIDEO", None)
    if unload_fn:
        info = unload_fn(clear_disk=clear_disk)
        tmp_removed = info.get("tmp_removed", 0)
        unloaded_pipe = info.get("unloaded_pipe", False)
        freed_disk = info.get("freed_disk_gb", 0.0)
        cache_left = info.get("cache_disk_gb", 0.0)
    else:
        builtins.RUKA_VID_ENABLED = False
        tmp_removed = 0
        unloaded_pipe = False
        freed_disk = 0.0
        cache_left = 0.0
        gc.collect()
        torch_mod = sys.modules.get("torch")
        if torch_mod is not None:
            try:
                if torch_mod.cuda.is_available():
                    torch_mod.cuda.empty_cache()
            except Exception:
                pass
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass

    after_mb, _ = _ram_tuple()
    delta = before_mb - after_mb
    delta_txt = f"-{delta} MB" if delta > 0 else "0 MB"
    disk_line = (
        f"• <b>Disk Freed:</b> <code>{freed_disk:.2f} GB</code> (Cache left: <code>{cache_left:.2f} GB</code>)\n"
        if clear_disk else
        f"• <b>Disk Cache Kept:</b> <code>{cache_left:.2f} GB</code> (use <code>/vidkill disk</code> to wipe)\n"
    )
    return (
        f"🛑 <b>Video Engine Killed &amp; Paused</b>\n\n"
        f"• <b>Status:</b> <code>OFF</code> (use <code>/vidon</code> to resume)\n"
        f"• <b>Pipeline Freed:</b> <code>{'Yes' if unloaded_pipe else 'Already idle'}</code> • <b>Jobs Cleared:</b> <code>{jobs_cleared}</code>\n"
        f"• <b>Temp Files Deleted:</b> <code>{tmp_removed}</code>\n"
        f"{disk_line}"
        f"• <b>RAM:</b> <code>{before_mb} MB → {after_mb} MB / {lim_mb} MB</code> (<i>{delta_txt}</i>)"
    )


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
            if res := await db.resolve_username(tok):
                return res[0], rest
    return None, ""


async def _resolve_name(bot, uid: int) -> str:
    if db_name := await db.get_user_display_name(uid):
        return db_name
    try:
        ch = await bot.get_chat(uid)
        return ch.full_name or ch.first_name or str(uid)
    except Exception:
        return f"User {str(uid)[-4:]}"


async def _send_long(message: Message, text: str, filename: str = "output.txt"):
    if len(text) <= 3500:
        return await message.reply(f"<pre><code>{html.escape(text)}</code></pre>", parse_mode="HTML")
    await message.reply_document(
        BufferedInputFile(text.encode("utf-8", errors="replace"), filename=filename),
        caption=f"📄 Output (<code>{len(text):,}</code> chars)",
        parse_mode="HTML",
    )


async def _run_netcheck(bot) -> list[tuple[str, str, int | None]]:
    async def _tg():
        t0 = time.time()
        try:
            await bot.get_me()
            return ("Telegram API", "OK", round((time.time() - t0) * 1000))
        except Exception:
            return ("Telegram API", "ERR", None)

    async def _pg():
        t0 = time.time()
        try:
            pool = await db.get_pool()
            async with pool.acquire() as c:
                await c.fetchval("SELECT 1")
            return ("PostgreSQL", "OK", round((time.time() - t0) * 1000))
        except Exception:
            return ("PostgreSQL", "ERR", None)

    async def _http(name: str, method: str, url: str, **kw):
        t0 = time.time()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
                async with s.request(method, url, **kw) as r:
                    ok = r.status < 500
                    return (name, "OK" if ok else f"HTTP {r.status}", round((time.time() - t0) * 1000))
        except Exception:
            return (name, "ERR", None)

    results = await asyncio.gather(
        _tg(),
        _pg(),
        _http("AniList GQL", "POST", "https://graphql.anilist.co", json={"query": "{SiteStatistics{anime{nodes{count}}}}"}),
        _http("Groq AI", "GET", "https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {os.getenv('GROQ_API_KEY', '')}"}),
        _http("Pollinations", "GET", "https://gen.pollinations.ai/"),
    )
    return list(results)


async def _probe_stats_ms(bot) -> tuple[str, str, str]:
    async def _api():
        t0 = time.time()
        try:
            await bot.get_me()
            return f"{round((time.time() - t0) * 1000)}ms"
        except Exception:
            return "ERR"

    async def _db():
        t0 = time.time()
        try:
            pool = await db.get_pool()
            async with pool.acquire() as c:
                await c.fetchval("SELECT 1")
            return f"{round((time.time() - t0) * 1000)}ms"
        except Exception:
            return "ERR"

    async def _llm():
        key = os.getenv("GROQ_API_KEY", "") or os.getenv("GROK_API_KEY", "")
        if not key:
            return "No Key"
        t0 = time.time()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
                async with s.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={"model": "openai/gpt-oss-20b", "messages": [{"role": "user", "content": "hi"}], "max_completion_tokens": 1},
                ) as r:
                    return f"{round((time.time() - t0) * 1000)}ms" if r.status == 200 else f"HTTP {r.status}"
        except Exception:
            return "ERR"

    return await asyncio.gather(_api(), _db(), _llm())


# ==============================================================================
# 1. /graph — EXOTIC 4K TELEMETRY & ECONOMY VISUALIZER
# ==============================================================================
async def _render_graph(bot, mode: str = "sys") -> BytesIO:
    pink, cyan, gold, mint = (255, 79, 163), (76, 230, 255), (255, 210, 87), (95, 240, 175)
    bg = _exotic_canvas(accent1=cyan if mode == "sys" else gold, accent2=pink, tint=(14, 13, 32, 182))
    d = ImageDraw.Draw(bg)

    if mode == "eco":
        _text(d, (54, 62), "RUKA ECONOMY ANALYTICS", font=_font(30), fill=gold)
        _pill(bg, (780, 39, 1038, 85), "LIVE POSTGRES", _font(21), bg=(46, 36, 16, 240), border=(*gold, 230), text_col=gold)

        pool = await db.get_pool()
        async with pool.acquire() as c:
            top = await c.fetch("SELECT user_id, gems FROM user_stats ORDER BY gems DESC LIMIT 6")
            u_cnt = await c.fetchval("SELECT COUNT(*) FROM user_stats")
            g_cnt = await c.fetchval("SELECT COUNT(*) FROM chat_settings")
            m_cnt = await c.fetchval("SELECT COUNT(*) FROM marriage_data")
            tot_gems = await c.fetchval("SELECT COALESCE(SUM(gems), 0) FROM user_stats")

        names = await asyncio.gather(*[_resolve_name(bot, r["user_id"]) for r in top])
        _glass(bg, (32, 112, 626, 680), radius=20, fill=(18, 22, 44, 218), border=(*gold, 195), width=2, sheen=True)
        d = ImageDraw.Draw(bg)
        _text(d, (54, 148), "TOP WEALTH HOLDERS", font=_font(24), fill=(255, 225, 140, 255))

        max_g = max([r["gems"] for r in top] + [1])
        y = 190
        for i, (r, nm) in enumerate(zip(top, names), 1):
            _text(d, (54, y + 18), f"{i}. {nm[:18]}", font=_font(22), fill=(255, 255, 255, 255))
            _text(d, (602, y + 18), f"{r['gems']:,}", font=_font(22), fill=gold, anchor="rm")
            d.rounded_rectangle((54, y + 40, 602, y + 60), radius=9, fill=(32, 36, 68, 255))
            bw = max(22, int(548 * (r["gems"] / max_g)))
            d.rounded_rectangle((54, y + 40, 54 + bw, y + 60), radius=9, fill=gold if i == 1 else (pink if i <= 3 else cyan))
            y += 78

        kpis = [
            (644, 112, 1048, 240, cyan, "REGISTERED USERS", f"{u_cnt:,}"),
            (644, 258, 1048, 386, pink, "PROTECTED GROUPS", f"{g_cnt:,}"),
            (644, 404, 1048, 532, mint, "ACTIVE MARRIAGES", f"{m_cnt // 2:,}"),
            (644, 550, 1048, 680, gold, "TOTAL CIRCULATION", f"{tot_gems:,} G"),
        ]
        for x1, y1, x2, y2, col, lbl, val in kpis:
            _glass(bg, (x1, y1, x2, y2), radius=18, fill=(18, 22, 44, 220), border=(*col, 200), width=2, sheen=True)
            d = ImageDraw.Draw(bg)
            _text(d, (x1 + 26, y1 + 38), lbl, font=_font(18), fill=(*col, 245))
            _text(d, (x1 + 26, y1 + 86), val, font=_fit_font(d, val, 345, 38, 22), fill=(255, 255, 255, 255))
        return _export(bg, "graph_eco.jpg")

    _text(d, (54, 62), "RUKA SYSTEM TELEMETRY", font=_font(30), fill=cyan)
    _pill(bg, (780, 39, 1038, 85), f"UP {get_uptime()}", _fit_font(d, f"UP {get_uptime()}", 220, 20, 14), bg=(20, 38, 68, 240), border=(*cyan, 230), text_col=cyan)

    used, lim = _ram_tuple()
    pct = round((used / lim) * 100, 1)
    rc = _runtime_counts()

    _glass(bg, (32, 112, 530, 358), radius=18, fill=(18, 22, 44, 220), border=(*pink, 195), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    _text(d, (54, 146), "MEMORY & RUNTIME", font=_font(22), fill=pink)
    _text(d, (54, 192), f"RAM: {used} / {lim} MB ({pct}%)", font=_font(26), fill=(255, 255, 255, 255))
    d.rounded_rectangle((54, 220, 506, 250), radius=12, fill=(32, 36, 68, 255))
    fw = max(24, int(452 * min(1.0, used / lim)))
    d.rounded_rectangle((54, 220, 54 + fw, 250), radius=12, fill=mint if pct < 65 else (gold if pct < 85 else (255, 85, 85)))
    _text(d, (54, 286), f"Duels: {rc['duels']}   Bosses: {rc['bosses']}   AI: {rc['ai_users']}", font=_font(20), fill=(195, 225, 250, 240))
    _text(d, (54, 322), f"AniList Cache: {rc['anilist']}   CAPTCHAs: {rc['captchas']}", font=_font(20), fill=(195, 225, 250, 240))

    _glass(bg, (550, 112, 1048, 358), radius=18, fill=(18, 22, 44, 220), border=(*cyan, 195), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    _text(d, (574, 146), "LIVE API & DB LATENCY", font=_font(22), fill=cyan)
    probes = await _run_netcheck(bot)
    py = 186
    for name, st, ms in probes[:4]:
        col = mint if (ms is not None and ms < 250) else (gold if ms is not None else (255, 85, 85))
        lbl = f"{ms}ms" if ms is not None else st
        _text(d, (574, py + 12), name, font=_font(20), fill=(255, 255, 255, 255))
        _text(d, (1024, py + 12), lbl, font=_font(20), fill=col, anchor="rm")
        bw = 450 if ms is None else max(28, min(260, int(260 * (ms / 600))))
        d.rounded_rectangle((740, py + 4, 1000, py + 20), radius=7, fill=(32, 36, 68, 255))
        if ms is not None:
            d.rounded_rectangle((740, py + 4, 740 + min(260, bw), py + 20), radius=7, fill=col)
        py += 40

    _glass(bg, (32, 376, 1048, 680), radius=20, fill=(18, 22, 44, 220), border=(*mint, 185), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    _text(d, (54, 410), f"RAM HISTORY ({len(_RAM_HIST)} SAMPLES)", font=_font(22), fill=mint)
    pts_raw = [v for _, v in _RAM_HIST] or [used]
    if len(pts_raw) == 1:
        pts_raw = [pts_raw[0], pts_raw[0]]
    gx1, gy1, gx2, gy2 = 88, 448, 1018, 646
    for frac, val in ((0.0, lim), (0.5, lim // 2), (1.0, 0)):
        ly = int(gy1 + (gy2 - gy1) * frac)
        d.line((gx1, ly, gx2, ly), fill=(90, 110, 155, 95), width=1)
        _text(d, (gx1 - 10, ly), f"{val}", font=_font(16), fill=(170, 195, 230, 220), anchor="rm", shadow=False)

    coords = []
    n = len(pts_raw)
    for idx, val in enumerate(pts_raw):
        px = int(gx1 + ((gx2 - gx1) * idx / max(1, n - 1)))
        py_pt = int(gy2 - ((gy2 - gy1) * min(1.0, max(0.0, val / lim))))
        coords.append((px, py_pt))
    d.line(coords, fill=cyan, width=4)
    for px, py_pt in coords:
        d.ellipse((px - 4, py_pt - 4, px + 4, py_pt + 4), fill=pink)

    return _export(bg, "graph_sys.jpg")


@router.message(Command("graph", prefix="/!"))
async def graph_cmd(message: Message):
    if not await is_sudo(message.from_user.id):
        return
    mode = "eco" if len(message.text.split()) > 1 and message.text.split()[1].lower().startswith("ec") else "sys"
    wait = await message.reply("📊 <i>Rendering live telemetry graph...</i>", parse_mode="HTML")
    img = await _render_graph(message.bot, mode)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📊 System", callback_data="own_graph_sys", style="success" if mode == "sys" else "primary"),
        InlineKeyboardButton(text="💎 Economy", callback_data="own_graph_eco", style="success" if mode == "eco" else "primary"),
        InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger"),
    ]])
    try:
        await wait.delete()
    except Exception:
        pass
    await message.reply_photo(
        BufferedInputFile(img.getvalue(), filename="graph.jpg"),
        caption=f"📈 <b>Ruka Command Graph</b> (<code>{mode.upper()}</code>)",
        reply_markup=kb,
        parse_mode="HTML",
    )


# ==============================================================================
# 2. MULTI-TAB /ownerpanel & LIVE LOGS (/logs, /errors, /netcheck)
# ==============================================================================
async def _panel_text_markup() -> tuple[str, InlineKeyboardMarkup]:
    m_on = (await db.get_bot_config("maintenance", "off")) == "on"
    fs = await db.get_bot_config("forcesub")
    vid_on = _vid_is_on()
    used, lim = _ram_tuple()
    pct = round((used / lim) * 100, 1)
    rc = _runtime_counts()
    txt = (
        f"👑 <b>Ruka Command Center</b>\n\n"
        f"⏱️ <b>Uptime:</b> <code>{get_uptime()}</code>\n"
        f"💾 <b>RAM:</b> {_bar(pct)} <code>{used}/{lim} MB ({pct}%)</code>\n"
        f"⚡ <b>Live:</b> <code>{rc['duels']} Duels</code> • <code>{rc['bosses']} Bosses</code> • <code>{rc['ai_users']} AI</code> • <code>{rc['captchas']} CAPTCHA</code>\n"
        f"🎬 <b>Video Engine:</b> <code>{'ON' if vid_on else 'OFF (RAM Released)'}</code>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚡ Net Probe", callback_data="own_net", style="primary"),
            InlineKeyboardButton(text="📜 Live Logs", callback_data="own_logs", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🖥️ System Specs", callback_data="own_sys", style="primary"),
            InlineKeyboardButton(text=f"🛠️ Maint: {'ON' if m_on else 'OFF'}", callback_data="own_maint", style="danger" if m_on else "success"),
        ],
        [
            InlineKeyboardButton(text=f"🎬 VID: {'ON' if vid_on else 'OFF'}", callback_data="own_vidtog", style="success" if vid_on else "danger"),
            InlineKeyboardButton(text=f"📢 ForceSub: {'ON' if fs else 'OFF'}", callback_data="own_fs", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🧹 Clear Caches", callback_data="own_cache", style="success"),
            InlineKeyboardButton(text="📋 Sync / Menu", callback_data="own_cmds", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🔄 Restart Bot", callback_data="own_rstask", style="danger"),
            InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger"),
        ],
    ])
    return txt, kb


@router.message(Command("ownerpanel", "devpanel", prefix="/!"))
async def owner_panel_cmd(message: Message):
    if not await is_dev(message.from_user.id):
        return
    txt, kb = await _panel_text_markup()
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


@router.message(Command("vidkill", "vidoff", "vidon", "vidmem", prefix="/!"))
async def vid_control_cmds(message: Message):
    if not await is_owner(message.from_user.id):
        return
    parts = message.text.split()
    cmd = parts[0].lstrip("/!").split("@")[0].lower()

    if cmd in ("vidkill", "vidoff"):
        clear_disk = len(parts) > 1 and parts[1].lower() in ("disk", "cache", "all", "--disk")
        res = _release_vid_resources(clear_disk=clear_disk)
        return await message.reply(res, parse_mode="HTML")

    if cmd == "vidon":
        set_fn = getattr(builtins, "RUKA_SET_VIDEO_ENABLED", None)
        if set_fn:
            set_fn(True)
        else:
            builtins.RUKA_VID_ENABLED = True
        return await message.reply("🎬 <b>Video Engine Re-Enabled!</b> <code>/vid</code> is ready again.", parse_mode="HTML")

    used, lim = _ram_tuple()
    st_fn = getattr(builtins, "RUKA_VIDEO_STATUS", None)
    st = st_fn() if st_fn else {
        "enabled": _vid_is_on(),
        "pipe_loaded": False,
        "weights_ready": False,
        "cache_disk_gb": 0.0,
        "torch_loaded": "torch" in sys.modules,
        "diffusers_loaded": "diffusers" in sys.modules,
    }
    jobs = 0
    try:
        from RUKA.plugins.ai_ruka import _VID_JOBS
        jobs = len(_VID_JOBS)
    except Exception:
        pass
    await message.reply(
        f"🎬 <b>Video Engine Telemetry</b>\n\n"
        f"• <b>Status:</b> <code>{'ON' if st['enabled'] else 'OFF (Paused)'}</code>\n"
        f"• <b>Pipeline in RAM:</b> <code>{'Loaded' if st['pipe_loaded'] else 'Unloaded'}</code> • <b>Jobs:</b> <code>{jobs}</code>\n"
        f"• <b>Modules Loaded:</b> <code>torch={'Yes' if st['torch_loaded'] else 'No'}</code> • <code>diffusers={'Yes' if st['diffusers_loaded'] else 'No'}</code>\n"
        f"• <b>Disk Cache:</b> <code>{st['cache_disk_gb']:.2f} GB</code>\n"
        f"• <b>RAM:</b> <code>{used}/{lim} MB ({round(used/lim*100,1)}%)</code>\n\n"
        f"<i>Use <code>/vidkill</code> to release RAM &amp; pause, <code>/vidkill disk</code> to also wipe cache, or <code>/vidon</code> to resume.</i>",
        parse_mode="HTML",
    )


@router.message(Command("logs", "errors", "netcheck", prefix="/!"))
async def diag_stream_cmds(message: Message):
    if not await is_dev(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "netcheck":
        m = await message.reply("⚡ <i>Probing APIs &amp; PostgreSQL...</i>", parse_mode="HTML")
        rows = await _run_netcheck(message.bot)
        lines = ["⚡ <b>Live Network Probe</b>\n"]
        for name, st, ms in rows:
            ic = "✅" if st == "OK" else "❌"
            lines.append(f"{ic} <b>{name}:</b> <code>{st}</code>" + (f" (<code>{ms}ms</code>)" if ms is not None else ""))
        return await m.edit_text("\n".join(lines), parse_mode="HTML")

    p = message.text.split()
    n = min(45, int(p[1])) if len(p) > 1 and p[1].isdigit() else 25
    err_only = cmd == "errors"
    items = [line for lvl, line in _LOG_RING if (not err_only or lvl in ("WARNING", "ERROR", "CRITICAL"))][-n:]
    body = "\n".join(items) if items else "No matching log entries yet."
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔄 Refresh", callback_data="own_errs" if err_only else "own_logs", style="primary"),
        InlineKeyboardButton(text="⚠️ Errors Only" if not err_only else "📜 All Logs", callback_data="own_logs" if err_only else "own_errs", style="danger" if not err_only else "success"),
    ]])
    await message.reply(
        f"{'⚠️ <b>Recent Errors</b>' if err_only else '📜 <b>Live Logs</b>'} (<code>{len(items)}</code>)\n<pre><code>{html.escape(body[-3400:])}</code></pre>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("own_"))
async def owner_callbacks(query: CallbackQuery):
    uid = query.from_user.id
    if not await is_dev(uid):
        return await query.answer()
    d = query.data
    parts = d.split("_")
    act = parts[1]
    back = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back", callback_data="own_back", style="primary")]])

    if act == "close":
        try: await query.message.delete()
        except Exception: pass
        return await query.answer()

    if act == "back":
        txt, kb = await _panel_text_markup()
        await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        return await query.answer()

    if act == "vidtog":
        if not await is_owner(uid):
            return await query.answer()
        if _vid_is_on():
            _release_vid_resources(clear_disk=False)
            note = "🛑 Video Engine killed & RAM freed!"
        else:
            set_fn = getattr(builtins, "RUKA_SET_VIDEO_ENABLED", None)
            if set_fn:
                set_fn(True)
            else:
                builtins.RUKA_VID_ENABLED = True
            note = "🎬 Video Engine re-enabled!"
        txt, kb = await _panel_text_markup()
        await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        return await query.answer(note, show_alert=True)

    if act == "graph":
        mode = parts[2]
        await query.answer("📊 Updating graph...")
        img = await _render_graph(query.bot, mode)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📊 System", callback_data="own_graph_sys", style="success" if mode == "sys" else "primary"),
            InlineKeyboardButton(text="💎 Economy", callback_data="own_graph_eco", style="success" if mode == "eco" else "primary"),
            InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger"),
        ]])
        try:
            await query.message.edit_media(
                InputMediaPhoto(media=BufferedInputFile(img.getvalue(), filename="graph.jpg"), caption=f"📈 <b>Ruka Command Graph</b> (<code>{mode.upper()}</code>)", parse_mode="HTML"),
                reply_markup=kb,
            )
        except TelegramBadRequest:
            pass
        return

    if act == "net":
        rows = await _run_netcheck(query.bot)
        lines = ["⚡ <b>Live Network Probe</b>\n"] + [
            f"{'✅' if st == 'OK' else '❌'} <b>{name}:</b> <code>{st}</code>" + (f" (<code>{ms}ms</code>)" if ms is not None else "")
            for name, st, ms in rows
        ]
        await query.message.edit_text("\n".join(lines), reply_markup=back, parse_mode="HTML")
        return await query.answer()

    if act in ("logs", "errs"):
        err_only = act == "errs"
        items = [line for lvl, line in _LOG_RING if (not err_only or lvl in ("WARNING", "ERROR", "CRITICAL"))][-25:]
        body = "\n".join(items) if items else "No matching log entries yet."
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Refresh", callback_data=d, style="primary"),
                InlineKeyboardButton(text="⚠️ Errors Only" if not err_only else "📜 All Logs", callback_data="own_errs" if not err_only else "own_logs", style="danger" if not err_only else "success"),
            ],
            [InlineKeyboardButton(text="🔙 Back", callback_data="own_back", style="primary")],
        ])
        try:
            await query.message.edit_text(
                f"{'⚠️ <b>Recent Errors</b>' if err_only else '📜 <b>Live Logs</b>'} (<code>{len(items)}</code>)\n<pre><code>{html.escape(body[-3400:])}</code></pre>",
                reply_markup=kb,
                parse_mode="HTML",
            )
        except TelegramBadRequest:
            pass
        return await query.answer()

    if act == "sys":
        used, lim = _ram_tuple()
        tot, d_used, _ = shutil.disk_usage("/")
        try:
            load = open("/proc/loadavg").read().split()[:3]
            load_s = " / ".join(load)
        except Exception:
            load_s = "N/A"
        pool = await db.get_pool()
        await query.message.edit_text(
            f"🖥️ <b>System Telemetry</b>\n\n"
            f"• <b>RAM:</b> <code>{used} / {lim} MB</code> ({round(used/lim*100,1)}%)\n"
            f"• <b>CPU Load:</b> <code>{load_s}</code> ({os.cpu_count() or 1} cores)\n"
            f"• <b>Disk:</b> <code>{d_used // (1024**3)} / {tot // (1024**3)} GB</code>\n"
            f"• <b>DB Pool:</b> <code>{pool.get_size() - pool.get_idle_size()} active / {pool.get_size()} total</code>\n"
            f"• <b>Python:</b> <code>{sys.version.split()[0]}</code> • <b>PID:</b> <code>{os.getpid()}</code>",
            reply_markup=back,
            parse_mode="HTML",
        )
        return await query.answer()

    if act == "maint":
        cur = await db.get_bot_config("maintenance", "off")
        nxt = "off" if cur == "on" else "on"
        await db.set_bot_config("maintenance", nxt)
        txt, kb = await _panel_text_markup()
        await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        return await query.answer(f"Maintenance → {nxt.upper()}!")

    if act == "fs":
        fs = await db.get_bot_config("forcesub")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Turn OFF ForceSub", callback_data="own_fsoff", style="danger")] if fs else [],
            [InlineKeyboardButton(text="🔙 Back", callback_data="own_back", style="primary")],
        ])
        await query.message.edit_text(
            f"📢 <b>ForceSub Status:</b> <code>{html.escape(fs or 'OFF')}</code>\n<i>Use <code>/forcesub @channel</code> to set or change.</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[r for r in kb.inline_keyboard if r]),
            parse_mode="HTML",
        )
        return await query.answer()

    if act == "fsoff":
        if not await is_owner(uid):
            return await query.answer()
        await db.set_bot_config("forcesub", None)
        txt, kb = await _panel_text_markup()
        await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        return await query.answer("📢 ForceSub turned OFF!")

    if act == "cache":
        _clear_all_caches()
        return await query.answer("🧹 All plugin RAM caches cleared!", show_alert=True)

    if act == "cmds":
        await query.bot.set_my_commands([
            BotCommand(command="start", description="Start Ruka"),
            BotCommand(command="help", description="Command Guide"),
            BotCommand(command="ruka", description="Chat with Ruka AI"),
            BotCommand(command="imagine", description="Generate AI Art"),
            BotCommand(command="vid", description="Generate AI Video"),
            BotCommand(command="edit", description="Edit Replied Photo"),
            BotCommand(command="anime", description="Search Anime"),
            BotCommand(command="search", description="Scan Media / Anime"),
            BotCommand(command="shop", description="15h Gear Shop"),
            BotCommand(command="duel", description="PvP Duel"),
            BotCommand(command="boss", description="Spawn Raid Boss"),
            BotCommand(command="info", description="Trainer Card"),
            BotCommand(command="settings", description="Group Settings"),
        ])
        return await query.answer("✅ Synced / Command Menu!", show_alert=True)

    if act == "rstask":
        if not await is_owner(uid):
            return await query.answer()
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⚠️ Confirm Restart", callback_data="own_rstgo", style="danger"),
            InlineKeyboardButton(text="🔙 Cancel", callback_data="own_back", style="success"),
        ]])
        await query.message.edit_text("🔄 <b>Confirm Bot Restart?</b>\nAll in-memory duels/bosses will reset.", reply_markup=kb, parse_mode="HTML")
        return await query.answer()

    if act == "rstgo":
        if not await is_owner(uid):
            return await query.answer()
        await query.answer("🔄 Restarting...", show_alert=True)
        os.execv(sys.executable, [sys.executable] + sys.argv)

    if act == "bc" and parts[2] == "abort":
        _ABORT_BC.add(parts[3])
        return await query.answer("🛑 Aborting broadcast...", show_alert=True)

    if act == "wi":
        if not await is_owner(uid):
            return await query.answer()
        sub, tid = parts[2], int(parts[3])
        if sub == "gems":
            await db.update_user_stats(tid, gems=1000)
            return await query.answer("💎 Added +1,000 Gems!", show_alert=True)
        if sub == "gban":
            cur = await db.is_gbanned(tid)
            await db.set_gban(tid, None if cur else "Owner GBan")
            return await query.answer("🌸 UnGBanned!" if cur else "🌐 GBanned!", show_alert=True)
        if sub == "bban":
            cur = await db.is_botbanned(tid)
            await db.set_botban(tid, None if cur else "Owner BotBan")
            return await query.answer("✅ BotUnbanned!" if cur else "🚫 BotBanned!", show_alert=True)
        if sub == "rst":
            pool = await db.get_pool()
            async with pool.acquire() as c:
                await c.execute("UPDATE user_stats SET gems=100, xp=0, wins=0, losses=0 WHERE user_id=$1", tid)
            return await query.answer("🔄 User stats reset!", show_alert=True)

    if act == "chats":
        await query.answer()
        txt, kb = await _build_chats_page(query.bot, int(parts[2]))
        try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return

    if act == "prune":
        if not await is_owner(uid):
            return await query.answer()
        pool = await db.get_pool()
        async with pool.acquire() as c:
            cids = [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
        removed = 0
        for cid in cids:
            try:
                await query.bot.get_chat(cid)
            except Exception:
                async with pool.acquire() as c:
                    await c.execute("DELETE FROM chat_settings WHERE chat_id=$1", cid)
                removed += 1
        await query.answer(f"🧹 Pruned {removed} dead chat(s)!", show_alert=True)
        txt, kb = await _build_chats_page(query.bot, 0)
        try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass


# ==============================================================================
# 3. GOD-EYE INSPECTORS (/whois, /chats, /chatinfo)
# ==============================================================================
@router.message(Command("whois", prefix="/!"))
async def whois_cmd(message: Message):
    if not await is_sudo(message.from_user.id):
        return
    tid, _ = await _resolve_uid_arg(message)
    if not tid and message.reply_to_message and message.reply_to_message.from_user:
        tid = message.reply_to_message.from_user.id
    if not tid:
        return await message.reply("🔍 Usage: <code>/whois &lt;@username|id|reply&gt;</code>", parse_mode="HTML")

    name = await _resolve_name(message.bot, tid)
    s, prof, pid, fam, inv = (
        await db.get_user_stats(tid), await db.get_profile(tid),
        await db.get_partner(tid), await db.get_family(tid), await db.get_inventory(tid),
    )
    al = await db.get_bot_config(f"anilist_{tid}") or "None"
    conn = (await db.get_connection(tid)).get("chat_id") or "None"
    staff = (await db.get_all_staff()).get(tid) or ("Owner" if tid in (CONFIG.OWNER_LIST or []) else "User")
    gb = await db.is_gbanned(tid)
    bb = await db.is_botbanned(tid)

    txt = (
        f"👁️ <b>God-Eye Dossier: {html.escape(name)}</b> (<code>{tid}</code>)\n\n"
        f"• <b>Role:</b> <code>{staff}</code> • <b>GBan:</b> <code>{html.escape(gb or 'No')}</code> • <b>BotBan:</b> <code>{html.escape(bb or 'No')}</code>\n"
        f"• <b>Gems:</b> <code>{s['gems']:,} 💎</code> • <b>XP:</b> <code>{s['xp']:,}</code> • <b>Rep:</b> <code>{s['rep']}</code>\n"
        f"• <b>Duels:</b> <code>{s['wins']}W - {s['losses']}L</code> • <b>Gear Items:</b> <code>{sum(inv.values())}</code>\n"
        f"• <b>Partner:</b> <code>{pid or 'Single'}</code> • <b>Family:</b> <code>{len(fam)}</code>\n"
        f"• <b>AniList:</b> <code>{html.escape(al)}</code> • <b>Connected:</b> <code>{conn}</code>\n"
        f"• <b>Bio:</b> <i>{html.escape(prof['bio'][:100])}</i>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="➕ 1,000 💎", callback_data=f"own_wi_gems_{tid}", style="success"),
            InlineKeyboardButton(text="🌐 Toggle GBan", callback_data=f"own_wi_gban_{tid}", style="danger"),
        ],
        [
            InlineKeyboardButton(text="🚫 Toggle BotBan", callback_data=f"own_wi_bban_{tid}", style="danger"),
            InlineKeyboardButton(text="🔄 Reset Stats", callback_data=f"own_wi_rst_{tid}", style="primary"),
        ],
    ]) if await is_owner(message.from_user.id) else None
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


async def _build_chats_page(bot, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    pool = await db.get_pool()
    async with pool.acquire() as c:
        total = await c.fetchval("SELECT COUNT(*) FROM chat_settings")
        rows = await c.fetch("SELECT chat_id FROM chat_settings ORDER BY chat_id LIMIT 10 OFFSET $1", page * 10)
    lines = [f"💬 <b>Protected Groups</b> (<code>{total}</code> total • Page <code>{page + 1}</code>)\n"]
    for r in rows:
        cid = r["chat_id"]
        try:
            ch = await bot.get_chat(cid)
            cnt = await bot.get_chat_member_count(cid)
            lines.append(f"• <b>{html.escape((ch.title or str(cid))[:24])}</b> (<code>{cid}</code>) — <code>{cnt:,}</code>")
        except Exception:
            lines.append(f"• 💀 <i>Dead/Kicked</i> (<code>{cid}</code>)")
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Prev", callback_data=f"own_chats_{page - 1}", style="primary"))
    if (page + 1) * 10 < total:
        nav.append(InlineKeyboardButton(text="➡️ Next", callback_data=f"own_chats_{page + 1}", style="primary"))
    btns = [nav] if nav else []
    btns.append([
        InlineKeyboardButton(text="🧹 Prune Dead Chats", callback_data="own_prune", style="danger"),
        InlineKeyboardButton(text="❌ Close", callback_data="own_close", style="danger"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=btns)


@router.message(Command("chats", "chatinfo", prefix="/!"))
async def chats_cmds(message: Message):
    if not await is_dev(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    if cmd == "chats":
        p = message.text.split()
        page = max(0, int(p[1]) - 1) if len(p) > 1 and p[1].isdigit() else 0
        txt, kb = await _build_chats_page(message.bot, page)
        return await message.reply(txt, reply_markup=kb, parse_mode="HTML")
    p = message.text.split()
    cid = int(p[1]) if len(p) > 1 and p[1].lstrip("-").isdigit() else message.chat.id
    ch = await message.bot.get_chat(cid)
    cnt = await message.bot.get_chat_member_count(cid)
    await message.reply(f"💬 <b>{html.escape(ch.title or ch.full_name or str(cid))}</b> (<code>{cid}</code>)\n• Type: <code>{ch.type}</code> • Members: <code>{cnt:,}</code>", parse_mode="HTML")


# ==============================================================================
# 4. ABORTABLE BROADCAST, ANNOUNCE, FORCESUB, MAINTENANCE
# ==============================================================================
@router.message(Command("broadcast", "announce", "forcesub", "maintenance", prefix="/!"))
async def global_ops(message: Message):
    if not await is_owner(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "forcesub":
        p = message.text.split()
        if len(p) < 2:
            return await message.reply(f"📢 ForceSub: <code>{html.escape(await db.get_bot_config('forcesub') or 'OFF')}</code>", parse_mode="HTML")
        val = None if p[1].lower() in ("off", "no", "none") else p[1]
        await db.set_bot_config("forcesub", val)
        return await message.reply(f"📢 ForceSub set to: <code>{html.escape(val or 'OFF')}</code>", parse_mode="HTML")

    if cmd == "maintenance":
        p = message.text.split(None, 2)
        if len(p) < 2 or p[1].lower() not in ("on", "off"):
            return await message.reply("🛠️ Usage: <code>/maintenance on [reason]</code> or <code>off</code>", parse_mode="HTML")
        await db.set_bot_config("maintenance", p[1].lower())
        if len(p) > 2:
            await db.set_bot_config("maintenance_reason", p[2])
        return await message.reply(f"🛠️ Maintenance: <b>{p[1].upper()}</b>", parse_mode="HTML")

    pool = await db.get_pool()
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
        return await message.reply("📢 Reply to a message with <code>/broadcast [-pin] [users|groups|all]</code>", parse_mode="HTML")
    toks = message.text.split()[1:]
    do_pin = "-pin" in toks
    toks = [t.lower() for t in toks if t != "-pin"]
    mode = toks[0] if toks and toks[0] in ("users", "groups", "all") else "all"

    targets = []
    async with pool.acquire() as c:
        if mode in ("users", "all"):
            targets += [r["user_id"] for r in await c.fetch("SELECT user_id FROM user_stats")]
        if mode in ("groups", "all"):
            targets += [r["chat_id"] for r in await c.fetch("SELECT chat_id FROM chat_settings")]
    targets = list(set(targets))
    bid = str(message.message_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🛑 Abort Broadcast", callback_data=f"own_bc_abort_{bid}", style="danger")]])
    st = await message.reply(f"📢 Broadcasting to <code>{len(targets)}</code> targets...", reply_markup=kb, parse_mode="HTML")

    ok = fail = 0
    for i, tid in enumerate(targets, 1):
        if bid in _ABORT_BC:
            _ABORT_BC.discard(bid)
            return await st.edit_text(f"🛑 <b>Broadcast Aborted!</b>\n✅ Sent: <code>{ok}</code> • ❌ Failed: <code>{fail}</code>", parse_mode="HTML")
        try:
            sent = await message.reply_to_message.copy_to(tid)
            if do_pin and tid < 0:
                try: await message.bot.pin_chat_message(tid, sent.message_id, disable_notification=True)
                except Exception: pass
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
        if i % 25 == 0:
            try: await st.edit_text(f"📢 Progress: <code>{i}/{len(targets)}</code> (✅ {ok} | ❌ {fail})", reply_markup=kb, parse_mode="HTML")
            except Exception: pass
        await asyncio.sleep(0.05)

    await st.edit_text(f"📢 <b>Broadcast Complete!</b>\n✅ Sent: <code>{ok}</code> • ❌ Failed: <code>{fail}</code>", parse_mode="HTML")


# ==============================================================================
# 5. DIAGNOSTICS, STAFF, BOT PROFILE & GOD-MODE
# ==============================================================================
@router.message(Command("stats", "botinfo", "sysinfo", "pipcheck", "env", "clearcache", prefix="/!"))
async def diag_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    used, lim = _ram_tuple()

    if cmd == "stats":
        api_ms, db_ms, llm_ms = await _probe_stats_ms(message.bot)
        return await message.reply(
            f"📊 <b>Uptime:</b> <code>{get_uptime()}</code> • <b>RAM:</b> <code>{used}/{lim} MB ({round(used/lim*100,1)}%)</code> • <b>Py:</b> <code>{sys.version.split()[0]}</code>\n"
            f"⚡ <b>API:</b> <code>{api_ms}</code> • <b>DB:</b> <code>{db_ms}</code> • <b>LLM:</b> <code>{llm_ms}</code>",
            parse_mode="HTML",
        )
    if not await is_dev(message.from_user.id):
        return
    if cmd == "botinfo":
        me = await message.bot.get_me()
        return await message.reply(f"🤖 <b>{html.escape(me.full_name)}</b> (<code>@{me.username}</code> | <code>{me.id}</code>)", parse_mode="HTML")
    if cmd == "sysinfo":
        tot, d_used, _ = shutil.disk_usage("/")
        return await message.reply(f"🖥️ <b>RAM:</b> <code>{used}/{lim} MB</code>\n💾 <b>Disk:</b> <code>{d_used//(1024**3)}/{tot//(1024**3)} GB</code>\n⏱️ <b>Uptime:</b> <code>{get_uptime()}</code>", parse_mode="HTML")
    if cmd == "pipcheck":
        pkgs = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())
        return await _send_long(message, "\n".join(pkgs), "packages.txt")
    if cmd == "clearcache":
        _clear_all_caches()
        return await message.reply("🧹 All plugin RAM caches cleared!", parse_mode="HTML")
    if cmd == "env" and await is_owner(message.from_user.id):
        keys = ["BOT_TOKEN", "API_ID", "API_HASH", "DB_URL", "GROQ_API_KEY", "ANILIST_CLIENT_ID", "POLLINATIONS_API_KEY", "SERPAPI_KEY", "LOGS_CHANNEL", "SUPPORT_CHAT_ID"]
        return await message.reply("🔐 <b>Environment Keys:</b>\n" + "\n".join(f"• <code>{k}</code>: {'✅' if os.getenv(k) else '❌'}" for k in keys), parse_mode="HTML")


@router.message(Command("send", "leavechat", "sudolist", "addsudo", "rmsudo", "adddev", "rmdev", prefix="/!"))
async def remote_staff_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()

    if cmd == "sudolist":
        return await message.reply(
            f"👑 <b>Owners:</b> <code>{CONFIG.OWNER_LIST}</code>\n"
            f"🛠️ <b>Devs:</b> <code>{CONFIG.DEV_LIST}</code>\n"
            f"⚡ <b>Sudos:</b> <code>{CONFIG.SUDO_LIST}</code>\n"
            f"🗄️ <b>DB Staff:</b> <code>{html.escape(str(await db.get_all_staff()))}</code>",
            parse_mode="HTML",
        )
    if not await is_owner(message.from_user.id):
        return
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
        await db.set_staff(uid, None)
        await message.reply(f"🗑️ Removed <code>{uid}</code> from DB staff!", parse_mode="HTML")
    else:
        role = "dev" if "dev" in cmd else "sudo"
        await db.set_staff(uid, role)
        await message.reply(f"✅ Promoted <code>{uid}</code> to <b>{role.upper()}</b>!", parse_mode="HTML")


@router.message(Command("setbotcmds", "clearbotcmds", "setbotname", "setbotdesc", "setbotshort", "webhookinfo", "flushupdates", prefix="/!"))
async def bot_profile_cmds(message: Message):
    if not await is_dev(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    if cmd == "setbotcmds":
        await message.bot.set_my_commands([
            BotCommand(command="start", description="Start Ruka"),
            BotCommand(command="help", description="Command Guide"),
            BotCommand(command="ruka", description="Chat with Ruka AI"),
            BotCommand(command="imagine", description="Generate AI Art"),
            BotCommand(command="vid", description="Generate AI Video"),
            BotCommand(command="edit", description="Edit Replied Photo"),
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
        return
    p = message.text.split(None, 1)
    if len(p) < 2:
        return
    if cmd == "setbotname": await message.bot.set_my_name(p[1][:64])
    elif cmd == "setbotdesc": await message.bot.set_my_description(p[1][:512])
    else: await message.bot.set_my_short_description(p[1][:120])
    await message.reply(f"✅ Updated <code>{cmd}</code>!", parse_mode="HTML")


@router.message(Command(
    "gban", "ungban", "gbanlist", "botban", "botunban",
    "addgems", "rmgems", "addxp", "giveallgems", "giveallxp",
    "giveitem", "takeitem", "toprich", "resetuser", "wipechat",
    "sql", "eval", "sh", "bash", "restart",
    prefix="/!",
))
async def god_cmds(message: Message):
    if not await is_sudo(message.from_user.id):
        return
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    pool = await db.get_pool()

    if cmd == "gbanlist":
        rows = await db.get_all_gbans()
        if not rows:
            return await message.reply("🌸 No active Global Bans.", parse_mode="HTML")
        names = await asyncio.gather(*[_resolve_name(message.bot, r["user_id"]) for r in rows[:25]])
        lines = [f"• <b>{html.escape(nm)}</b> (<code>{r['user_id']}</code>): <i>{html.escape(r['reason'])}</i>" for r, nm in zip(rows[:25], names)]
        return await message.reply(f"🌐 <b>Global Bans:</b>\n<blockquote expandable>{chr(10).join(lines)}</blockquote>", parse_mode="HTML")

    if cmd == "toprich":
        async with pool.acquire() as c:
            rows = await c.fetch("SELECT user_id, gems FROM user_stats ORDER BY gems DESC LIMIT 10")
        names = await asyncio.gather(*[_resolve_name(message.bot, r["user_id"]) for r in rows])
        lines = [f"<b>{i}.</b> {html.escape(nm[:22])} — <code>{r['gems']:,} 💎</code>" for i, (r, nm) in enumerate(zip(rows, names), 1)]
        return await message.reply("💎 <b>Top 10 Richest:</b>\n\n" + "\n".join(lines), parse_mode="HTML")

    if cmd in ("gban", "ungban", "botban", "botunban"):
        uid, rsn = await _resolve_uid_arg(message)
        if not uid:
            return await message.reply("Reply or pass User ID / @username!", parse_mode="HTML")
        if await is_sudo(uid) and cmd in ("gban", "botban"):
            return await message.reply("💢 Cannot ban bot staff!", parse_mode="HTML")
        if cmd == "gban":
            await db.set_gban(uid, rsn or "Global Ban")
            return await message.reply(f"🌐 <b>GBanned</b> <code>{uid}</code> (<i>{html.escape(rsn or 'Global Ban')}</i>)", parse_mode="HTML")
        if cmd == "ungban":
            await db.set_gban(uid, None)
            return await message.reply(f"🌸 <b>UnGBanned</b> <code>{uid}</code>!", parse_mode="HTML")
        if cmd == "botban":
            await db.set_botban(uid, rsn or "Banned from bot")
            return await message.reply(f"🚫 <b>Bot-Banned</b> <code>{uid}</code>!", parse_mode="HTML")
        await db.set_botban(uid, None)
        return await message.reply(f"✅ <b>Bot-Unbanned</b> <code>{uid}</code>!", parse_mode="HTML")

    if not await is_owner(message.from_user.id):
        return

    if cmd == "restart":
        await message.reply("🔄 <b>Restarting Ruka...</b> 💓", parse_mode="HTML")
        os.execv(sys.executable, [sys.executable] + sys.argv)

    if cmd in ("addgems", "rmgems", "addxp"):
        uid, rest = await _resolve_uid_arg(message)
        amt = int(rest.split()[0]) if rest and rest.split()[0].lstrip("-").isdigit() else None
        if not uid or amt is None:
            return await message.reply(f"Usage: <code>/{cmd} &lt;amount&gt;</code> (reply) or <code>/{cmd} &lt;id/@user&gt; &lt;amount&gt;</code>", parse_mode="HTML")
        g_val = amt if cmd == "addgems" else (-abs(amt) if cmd == "rmgems" else None)
        await db.update_user_stats(uid, gems=g_val, xp=(amt if cmd == "addxp" else None))
        s = await db.get_user_stats(uid)
        return await message.reply(f"💎 <code>{uid}</code> → <code>{s['gems']:,} 💎</code> | <code>{s['xp']:,} XP</code>", parse_mode="HTML")

    if cmd in ("giveitem", "takeitem"):
        uid, rest = await _resolve_uid_arg(message)
        toks = rest.split()
        key = toks[0].lower() if toks else ""
        qty = int(toks[1]) if len(toks) > 1 and toks[1].isdigit() else 1
        if not uid or key not in VALID_ITEMS:
            return await message.reply(
                f"🎒 Usage: <code>/{cmd} [@user] &lt;item&gt; [qty]</code>\nItems: <code>{', '.join(sorted(VALID_ITEMS))}</code>",
                parse_mode="HTML",
            )
        await db.add_inventory_item(uid, key, qty if cmd == "giveitem" else -qty)
        return await message.reply(f"🎒 {'Gave' if cmd == 'giveitem' else 'Removed'} <code>{qty}x {key}</code> for <code>{uid}</code>!", parse_mode="HTML")

    if cmd in ("giveallgems", "giveallxp"):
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
                out = "\n".join(str(dict(r)) for r in (await c.fetch(code))[:30]) if code.strip().lower().startswith("select") else f"✅ {await c.execute(code)}"
        except Exception as e:
            out = f"❌ {e}"
        return await _send_long(message, out, "sql_result.txt")

    if cmd == "eval":
        env = {
            "bot": message.bot, "message": message, "msg": message, "reply": message.reply_to_message,
            "pool": pool, "CONFIG": CONFIG, "db": db, "os": os, "sys": sys, "re": re,
            "json": json, "time": time, "html": html, "asyncio": asyncio,
        }
        stdout = StringIO()
        try:
            tree = ast.parse(code, mode="exec")
            if tree.body and isinstance(tree.body[-1], ast.Expr):
                tree.body[-1] = ast.Return(value=tree.body[-1].value)
                ast.fix_missing_locations(tree)
            fn_def = ast.AsyncFunctionDef(
                name="_ex",
                args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
                body=tree.body or [ast.Return(value=ast.Constant(value=None))],
                decorator_list=[],
            )
            mod = ast.fix_missing_locations(ast.Module(body=[fn_def], type_ignores=[]))
            exec(compile(mod, "<eval>", "exec"), env)
            with redirect_stdout(stdout):
                ret = await env["_ex"]()
            res = stdout.getvalue() + (repr(ret) if ret is not None else "")
            res = res.strip() or "✅ Executed (no output)."
        except Exception:
            res = traceback.format_exc()
        return await _send_long(message, res, "eval_output.txt")

    if cmd in ("sh", "bash"):
        try:
            proc = await asyncio.create_subprocess_shell(code, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
            out = out_b.decode("utf-8", errors="replace").strip() or f"✅ Exit code {proc.returncode}"
        except asyncio.TimeoutError:
            out = "⏳ Timed out after 20s!"
        except Exception as e:
            out = f"❌ {e}"
        return await _send_long(message, out, "shell_output.txt")