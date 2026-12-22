import re
import html
import json
import time
import uuid
import urllib.parse
from io import BytesIO
from datetime import datetime, timedelta, timezone

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import (
    Message,
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

from RUKA import CONFIG
from RUKA.utils.image_gen import generate_4k_profile
from RUKA.utils.db import (
    get_pool, is_real_user, get_user_display_name,
    get_chat_settings, set_chat_field, set_chat_num,
    set_lock, get_locks, set_allowlist, get_allowlist,
    set_blacklist, get_blacklists_full,
    add_warn_log, get_warn_logs, remove_warn_by_id, clear_user_warns,
    set_rules, get_rules, save_note, get_note_full, get_notes, delete_note,
    approve_user, unapprove_user, is_approved, get_approved,
    set_log_channel, unset_log_channel, get_log_channel,
    create_fed, get_fed, delete_fed, join_fed, get_chat_fed, get_fed_chats,
    set_fed_admin, is_fed_admin, get_fed_admins, fban_user, funban_user,
    add_filter, get_filters_full, disable_cmd, get_disabled_cmds,
    set_connection, get_connection, set_afk, get_afk_info,
    get_user_stats, get_profile, get_partner, get_family, get_inventory,
    _cdel,
)
from RUKA.utils.perms import (
    require_admin, resolve_chat, resolve_target, is_user_admin, send_log,
)
from RUKA.utils.ui import (
    fmt_dur, parse_duration, format_template, extract_media,
    send_media_template, mention_html,
)

router = Router()

FLOOD_TRACKER: dict[tuple[int, int], list[tuple[float, int]]] = {}

LOCK_TYPES = {
    "all", "links", "url", "invitelink", "botlink", "stickers", "sticker", "gif",
    "photo", "video", "videonote", "audio", "voice", "document", "forwards",
    "forwardchannel", "forwarduser", "media", "spoiler", "email", "phone",
    "command", "anonchannel", "cjk", "cyrillic", "poll", "button",
    "story", "checklist", "paidmedia", "giveaway", "game", "contact", "location",
}
RANKS = [
    (0, "Newcomer"), (500, "Apprentice"), (1500, "Vanguard"), (3500, "Phantom"),
    (7500, "Archon"), (15000, "Grandmaster"), (30000, "Ruka's Favorite"), (60000, "Mythic Sovereign"),
]
SCAM_RE = re.compile(
    r"(claim\s+free\s+(ton|crypto|nitro|usdt)|airdrop\s*claim|tg://premium_gift|connect\s*wallet|seed\s*phrase)",
    re.I,
)

_BOOL_SETTINGS = {
    "captcha", "welcome", "goodbye", "clean_welcome", "private_rules",
    "lock_warns", "antichannel", "antiscam", "cleanservice", "cleancommand",
    "reports_on", "clear_flood", "bl_delete",
}
_INT_SETTINGS = {
    "warn_limit": (1, 20),
    "warn_time": (0, 2592000),
    "flood_limit": (0, 50),
    "flood_timer": (2, 60),
}
_VALID_MODES = {"nothing", "del", "warn", "ban", "mute", "kick", "tban", "tmute"}


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _get_rank(xp: int) -> str:
    r = RANKS[0][1]
    for req, name in RANKS:
        if xp >= req:
            r = name
    return r


def _url_allowed(url: str, allow: set[str]) -> bool:
    raw = url.strip().lower()
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    host = parsed.netloc.split("@")[-1].split(":")[0].removeprefix("www.")
    path = (parsed.path or "").rstrip("/")

    for a in allow:
        a = a.strip().lower()
        if not a:
            continue
        if a.startswith("@"):
            if host in ("t.me", "telegram.me") and path.lstrip("/").split("/")[0] == a[1:]:
                return True
        else:
            ac = a.removeprefix("https://").removeprefix("http://").removeprefix("www.")
            if "/" in ac:
                ahost, apath = ac.split("/", 1)
                if host == ahost and path.lstrip("/").startswith(apath.rstrip("/")):
                    return True
            elif host == ac or host.endswith("." + ac):
                return True
    return False


async def _send_ephemeral(chat_id: int, user_id: int, html_text: str) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
            async with s.post(
                f"https://api.telegram.org/bot{CONFIG.BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": chat_id, "text": html_text[:4096], "parse_mode": "HTML",
                    "ephemeral_message_parameters": {"receiver_user_id": user_id},
                },
            ) as r:
                return bool((await r.json()).get("ok"))
    except Exception:
        return False


async def _punish(bot, cid: int, uid: int, mode: str) -> bool:
    try:
        parts = mode.lower().split()
        act = parts[0]
        secs = parse_duration(parts[1]) if len(parts) > 1 else None
        until = (datetime.now(timezone.utc) + timedelta(seconds=secs)) if secs else None
        if act in ("ban", "tban"):
            await bot.ban_chat_member(cid, uid, until_date=until)
            return True
        if act == "kick":
            await bot.ban_chat_member(cid, uid)
            await bot.unban_chat_member(cid, uid)
            return True
        if act in ("mute", "tmute"):
            await bot.restrict_chat_member(cid, uid, ChatPermissions(can_send_messages=False), until_date=until)
            return True
    except Exception:
        pass
    return False


# ==============================================================================
# 1. /export, /import & /zombies
# ==============================================================================
@router.message(Command("zombies", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def zombies_cmd(message: Message):
    ok, cid = await require_admin(message, right="can_restrict_members", bot_right="can_restrict_members", allow_connect=False)
    if not ok:
        return
    wait = await message.reply("🧟 <i>Scanning known members for deleted accounts...</i>", parse_mode="HTML")
    pool = await get_pool()
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT user_id FROM user_directory")
    cleaned = 0
    for r in rows:
        uid = r["user_id"]
        try:
            mem = await message.bot.get_chat_member(cid, uid)
            if mem.user.is_deleted and mem.status not in ("left", "kicked", "creator", "administrator"):
                await message.bot.ban_chat_member(cid, uid)
                await message.bot.unban_chat_member(cid, uid)
                cleaned += 1
        except Exception:
            pass
    await wait.edit_text(f"🧟 Cleaned <b>{cleaned}</b> deleted account(s)! No ghosts allowed~", parse_mode="HTML")


@router.message(Command("export", "import", prefix="/!"))
async def export_import_cmds(message: Message):
    ok, cid = await require_admin(message)
    if not ok:
        return
    cmd = _cmd(message)

    if cmd == "export":
        s = await get_chat_settings(cid)
        pool = await get_pool()
        async with pool.acquire() as c:
            note_rows = await c.fetch("SELECT note_name, content, media_type, file_id FROM chat_notes WHERE chat_id=$1", cid)
            flt_rows = await c.fetch("SELECT keyword, reply, media_type, file_id FROM chat_filters WHERE chat_id=$1", cid)
            bl_rows = await c.fetch("SELECT word, reason FROM chat_blacklists WHERE chat_id=$1", cid)
        payload = {
            "_format": "ruka_v1", "chat_id": cid, "rules": await get_rules(cid) or "",
            "locks": sorted(await get_locks(cid)), "allowlist": sorted(await get_allowlist(cid)),
            "disabled": await get_disabled_cmds(cid),
            "notes": [dict(r) for r in note_rows], "filters": [dict(r) for r in flt_rows], "blacklists": [dict(r) for r in bl_rows],
            "settings": {k: s.get(k) for k in tuple(_BOOL_SETTINGS) + tuple(_INT_SETTINGS) + ("warn_mode", "flood_mode", "bl_mode", "captcha_mode")},
        }
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        return await message.reply_document(
            BufferedInputFile(raw, filename=f"ruka_export_{cid}.json"),
            caption=f"📤 <b>Group Export Ready</b>\n• Notes: <code>{len(note_rows)}</code> • Filters: <code>{len(flt_rows)}</code> • Locks: <code>{len(payload['locks'])}</code> • Blocklists: <code>{len(bl_rows)}</code>",
            parse_mode="HTML",
        )

    doc = message.reply_to_message.document if message.reply_to_message else None
    if not doc or not (doc.file_name or "").endswith((".json", ".txt")) or (doc.file_size or 0) > 5 * 1024 * 1024:
        return await message.reply("📥 Reply to a Ruka <code>.json</code> or Rose export <code>.txt/.json</code> (≤5 MB) with <code>/import</code>!", parse_mode="HTML")

    msg = await message.reply("⏳ <i>Validating &amp; importing configuration...</i>", parse_mode="HTML")
    try:
        f = await message.bot.get_file(doc.file_id)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        raw_data = json.loads(buf.getvalue().decode("utf-8"))
        if not isinstance(raw_data, dict):
            raise ValueError("JSON root must be an object")
        data = raw_data.get("data", raw_data) if isinstance(raw_data.get("data"), dict) else raw_data
        counts = {"rules": 0, "notes": 0, "filters": 0, "locks": 0, "bl": 0, "allow": 0, "dis": 0}

        r_obj = data.get("rules")
        rules_txt = r_obj.get("content") if isinstance(r_obj, dict) else (r_obj if isinstance(r_obj, str) else "")
        if isinstance(rules_txt, str) and rules_txt.strip():
            await set_rules(cid, rules_txt[:4000])
            counts["rules"] = 1

        n_src = data.get("notes")
        n_list = n_src.get("notes", []) if isinstance(n_src, dict) else (n_src if isinstance(n_src, list) else [])
        for n in n_list[:200]:
            if not isinstance(n, dict):
                continue
            nm = str(n.get("note_name") or n.get("name") or "").strip().lstrip("#").lower()[:64]
            ct = n.get("content") if n.get("content") is not None else (n.get("text") or "")
            if nm and isinstance(ct, str) and (ct or n.get("file_id")):
                await save_note(cid, nm, ct[:4000], n.get("media_type"), n.get("file_id"))
                counts["notes"] += 1

        f_src = data.get("filters")
        f_list = f_src.get("filters", []) if isinstance(f_src, dict) else (f_src if isinstance(f_src, list) else [])
        for fl in f_list[:200]:
            if not isinstance(fl, dict):
                continue
            kw = str(fl.get("keyword") or fl.get("name") or "").strip().lower()[:64]
            rep = fl.get("reply") if fl.get("reply") is not None else (fl.get("text") or "")
            if kw and isinstance(rep, str) and (rep or fl.get("file_id")):
                await add_filter(cid, kw, rep[:4000], fl.get("media_type"), fl.get("file_id"))
                counts["filters"] += 1

        l_src = data.get("locks")
        l_items = l_src.get("locks", l_src) if isinstance(l_src, dict) else l_src
        if isinstance(l_items, dict):
            l_items = [k for k, v in l_items.items() if v]
        for lt in (l_items if isinstance(l_items, list) else []):
            lt_l = str(lt).lower()
            if lt_l in LOCK_TYPES:
                await set_lock(cid, lt_l, True)
                counts["locks"] += 1

        for al in (data.get("allowlist") if isinstance(data.get("allowlist"), list) else [])[:100]:
            if isinstance(al, str) and al.strip():
                await set_allowlist(cid, al.strip()[:120], True)
                counts["allow"] += 1

        b_src = data.get("blacklists")
        b_list = b_src.get("filters", []) if isinstance(b_src, dict) else (b_src if isinstance(b_src, list) else [])
        for b in b_list[:200]:
            if isinstance(b, dict):
                w = str(b.get("word") or b.get("name") or "").strip().lower()[:64]
                if w:
                    await set_blacklist(cid, w, True, str(b["reason"])[:120] if b.get("reason") else None)
                    counts["bl"] += 1
            elif isinstance(b, str) and b.strip():
                await set_blacklist(cid, b.strip().lower()[:64], True)
                counts["bl"] += 1

        d_src = data.get("disabled")
        d_list = d_src.get("disabled", []) if isinstance(d_src, dict) else (d_src if isinstance(d_src, list) else [])
        for dc in (d_list if isinstance(d_list, list) else [])[:100]:
            if isinstance(dc, str) and dc.strip():
                await disable_cmd(cid, dc.strip().lstrip("/!").lower()[:32])
                counts["dis"] += 1

        if isinstance(data.get("settings"), dict):
            for k, v in data["settings"].items():
                if k in _BOOL_SETTINGS and isinstance(v, bool):
                    await set_chat_field(cid, k, v)
                elif k in _INT_SETTINGS and isinstance(v, int) and not isinstance(v, bool):
                    lo, hi = _INT_SETTINGS[k]
                    await set_chat_field(cid, k, max(lo, min(hi, v)))
                elif k in ("warn_mode", "flood_mode", "bl_mode") and isinstance(v, str) and v.split()[0].lower() in _VALID_MODES:
                    await set_chat_field(cid, k, v.lower()[:20])
                elif k == "captcha_mode" and v in ("button", "math"):
                    await set_chat_field(cid, k, v)

        await send_log(message.bot, cid, "settings", f"📥 <b>Imported Config</b> by {mention_html(message.from_user)}")
        await msg.edit_text(
            f"✅ <b>Import Complete!</b>\n\n"
            f"• Rules: <code>{counts['rules']}</code> • Notes: <code>{counts['notes']}</code> • Filters: <code>{counts['filters']}</code>\n"
            f"• Locks: <code>{counts['locks']}</code> • Blocklists: <code>{counts['bl']}</code> • Allowlist: <code>{counts['allow']}</code>",
            parse_mode="HTML",
        )
    except Exception as e:
        await msg.edit_text(f"❌ <b>Import failed:</b> <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 2. WARNINGS
# ==============================================================================
@router.message(Command("warn", "dwarn", "swarn", "rmwarn", "unwarn", "resetwarn", "resetwarns", "warns", "warnlimit", "setwarnlimit", "warnmode", "setwarntime", prefix="/!"))
async def warn_cmds(message: Message):
    cmd = _cmd(message)
    if cmd == "warns":
        cid, _, _ = await resolve_chat(message)
        if not cid:
            return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
        tid, label, _ = await resolve_target(message)
        if not tid:
            tid, label = message.from_user.id, html.escape(message.from_user.full_name)
        s = await get_chat_settings(cid)
        wtime = s.get("warn_time", 0)
        logs = await get_warn_logs(cid, tid, wtime)
        lim = s.get("warn_limit", 3)
        if not logs:
            return await message.reply(f"✅ <b>{label}</b> has <code>0/{lim}</code> warnings!", parse_mode="HTML")
        rows = [f"<b>{i}.</b> {html.escape(l['reason'])}" for i, l in enumerate(logs, 1)]
        exp = f" • <i>Expires: {fmt_dur(wtime)}</i>" if wtime else ""
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩️ Remove Last", callback_data=f"lm_wrm_{cid}_{tid}", style="primary"),
            InlineKeyboardButton(text="🧹 Reset All", callback_data=f"lm_wrst_{cid}_{tid}", style="danger"),
        ]])
        return await message.reply(f"⚠️ <b>Warnings for {label}:</b> <code>{len(logs)}/{lim}</code>{exp}\n\n<blockquote expandable>{chr(10).join(rows)}</blockquote>", reply_markup=kb, parse_mode="HTML")

    ok, cid = await require_admin(message, right="can_restrict_members")
    if not ok:
        return
    if cmd in ("warn", "dwarn", "swarn"):
        tid, label, rest = await resolve_target(message)
        if not tid:
            return await message.reply(f"⚠️ Reply or pass <code>@username</code> / ID to <code>/{cmd}</code>!", parse_mode="HTML")
        if await is_user_admin(message.bot, cid, tid):
            return await message.reply("💢 I can't warn an admin!", parse_mode="HTML")
        if cmd == "dwarn" and message.reply_to_message:
            try: await message.reply_to_message.delete()
            except Exception: pass
        elif cmd == "swarn":
            try: await message.delete()
            except Exception: pass
        reason = rest.strip() or "Rule violation"
        s = await get_chat_settings(cid)
        lim, mode = s.get("warn_limit", 3), s.get("warn_mode", "ban")
        await get_warn_logs(cid, tid, s.get("warn_time", 0))
        w = await add_warn_log(cid, tid, message.from_user.id, reason)
        if w >= lim:
            await clear_user_warns(cid, tid)
            await _punish(message.bot, cid, tid, mode)
            await send_log(message.bot, cid, "admin", f"🔨 <b>Warn Limit ({lim}/{lim} → {mode}):</b> {label} (<code>{tid}</code>)\n📝 <i>{html.escape(reason)}</i>")
            if cmd != "swarn":
                return await message.reply(f"🔨 <b>{label}</b> hit <code>{lim}/{lim}</code> warnings → <b>{html.escape(mode.upper())}</b>!\n📝 <i>{html.escape(reason)}</i>", parse_mode="HTML")
            return
        await send_log(message.bot, cid, "admin", f"⚠️ <b>Warn ({w}/{lim}):</b> {label} by {mention_html(message.from_user)}\n📝 <i>{html.escape(reason)}</i>")
        if cmd != "swarn":
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="↩️ Undo Warn", callback_data=f"lm_wrm_{cid}_{tid}", style="danger")]])
            await message.reply(f"⚠️ <b>Warned {label}</b> (<code>{w}/{lim}</code>)\n📝 <b>Reason:</b> <i>{html.escape(reason)}</i>", reply_markup=kb, parse_mode="HTML")
    elif cmd in ("rmwarn", "unwarn"):
        tid, label, _ = await resolve_target(message)
        if not tid:
            return await message.reply("Reply or pass <code>@user</code>!", parse_mode="HTML")
        await message.reply(f"🌸 Removed 1 warn from <b>{label}</b>! Remaining: <code>{await remove_warn_by_id(cid, tid)}</code>", parse_mode="HTML")
    elif cmd in ("resetwarn", "resetwarns"):
        tid, label, _ = await resolve_target(message)
        if not tid:
            return await message.reply("Reply or pass <code>@user</code>!", parse_mode="HTML")
        await clear_user_warns(cid, tid)
        await message.reply(f"✨ Cleared all warnings for <b>{label}</b>!", parse_mode="HTML")
    elif cmd in ("warnlimit", "setwarnlimit"):
        p = message.text.split()
        if len(p) < 2 or not p[1].isdigit():
            return await message.reply("Usage: <code>/warnlimit 3</code>", parse_mode="HTML")
        val = max(1, min(20, int(p[1])))
        await set_chat_num(cid, "warn_limit", val)
        await message.reply(f"⚙️ Warn limit set to <b>{val}</b>!", parse_mode="HTML")
    elif cmd == "warnmode":
        p = message.text.split(None, 1)
        m_str = p[1].strip().lower() if len(p) > 1 else ""
        if not m_str or m_str.split()[0] not in ("ban", "mute", "kick", "tban", "tmute"):
            return await message.reply("Usage: <code>/warnmode ban | mute | kick | tban 1h | tmute 30m</code>", parse_mode="HTML")
        await set_chat_field(cid, "warn_mode", m_str)
        await message.reply(f"⚙️ Warn mode: <b>{html.escape(m_str)}</b>!", parse_mode="HTML")
    elif cmd == "setwarntime":
        p = message.text.split()
        if len(p) < 2:
            return await message.reply("Usage: <code>/setwarntime 12h</code> or <code>off</code>", parse_mode="HTML")
        sec = 0 if p[1].lower() in ("off", "0") else parse_duration(p[1])
        if sec is None:
            return await message.reply("💢 Invalid duration!", parse_mode="HTML")
        await set_chat_num(cid, "warn_time", sec)
        await message.reply(f"⏳ Warn expiry: <b>{fmt_dur(sec) if sec else 'Never'}</b>!", parse_mode="HTML")


# ==============================================================================
# 3. FLOOD & BLOCKLISTS
# ==============================================================================
@router.message(Command("setflood", "antiflood", "setfloodtimer", "floodmode", "clearflood", "flood", "addblocklist", "blacklist", "rmblocklist", "unblacklist", "blocklist", "blacklists", "blocklistmode", "blocklistdelete", prefix="/!"))
async def flood_bl_cmds(message: Message):
    cmd = _cmd(message)
    if cmd in ("flood", "blocklist", "blacklists"):
        cid, _, _ = await resolve_chat(message)
        if not cid:
            return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
        if cmd == "flood":
            s = await get_chat_settings(cid)
            return await message.reply(f"🌊 <b>Anti-Flood:</b> <code>{s.get('flood_limit', 0) or 'OFF'}</code> msgs / <code>{s.get('flood_timer', 5)}s</code>\n🔨 <b>Mode:</b> <code>{html.escape(s.get('flood_mode', 'mute'))}</code> • 🧹 <b>Clear Msgs:</b> <code>{'ON' if s.get('clear_flood', True) else 'OFF'}</code>", parse_mode="HTML")
        bl = await get_blacklists_full(cid)
        if not bl:
            return await message.reply("🚫 Blocklist is empty.", parse_mode="HTML")
        rows = [f"• <code>{html.escape(w)}</code>" + (f" (<i>{html.escape(r)}</i>)" if r else "") for w, r in sorted(bl.items())]
        return await message.reply(f"🚫 <b>Blocklisted Words:</b>\n<blockquote expandable>{chr(10).join(rows)}</blockquote>", parse_mode="HTML")

    ok, cid = await require_admin(message)
    if not ok:
        return
    p = message.text.split(None, 1)
    if cmd in ("setflood", "antiflood"):
        arg = p[1].strip().lower() if len(p) > 1 else "0"
        val = 0 if arg in ("off", "no", "0") else (min(50, int(arg)) if arg.isdigit() else 0)
        await set_chat_num(cid, "flood_limit", val)
        return await message.reply(f"🌊 Anti-Flood: <b>{val} msgs</b>" if val > 0 else "🌊 Anti-Flood disabled.", parse_mode="HTML")
    if cmd == "setfloodtimer":
        toks = message.text.split()
        if len(toks) >= 3 and toks[1].isdigit() and toks[2].rstrip("s").isdigit():
            cnt, sec = max(2, min(50, int(toks[1]))), max(2, min(60, int(toks[2].rstrip("s"))))
            await set_chat_num(cid, "flood_limit", cnt)
            await set_chat_num(cid, "flood_timer", sec)
            return await message.reply(f"🌊 Anti-Flood: <b>{cnt} msgs / {sec}s</b>!", parse_mode="HTML")
        return await message.reply("Usage: <code>/setfloodtimer 5 4s</code>", parse_mode="HTML")
    if cmd == "clearflood":
        off = len(p) > 1 and p[1].lower() in ("off", "no")
        await set_chat_field(cid, "clear_flood", not off)
        return await message.reply(f"🧹 Clear flood spam: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")
    if cmd == "floodmode" and len(p) > 1 and p[1].strip().lower().split()[0] in ("ban", "mute", "kick", "tban", "tmute"):
        await set_chat_field(cid, "flood_mode", p[1].strip().lower())
        return await message.reply(f"🌊 Flood mode: <b>{html.escape(p[1].strip().lower())}</b>!", parse_mode="HTML")
    if cmd in ("addblocklist", "blacklist") and len(p) > 1:
        raw = p[1].strip()
        m = re.match(r'^"([^"]+)"(?:\s+(.*))?$', raw)
        if m:
            await set_blacklist(cid, m.group(1), True, (m.group(2) or "").strip() or None)
            return await message.reply(f"🚫 Blocklisted <code>{html.escape(m.group(1).lower())}</code>!", parse_mode="HTML")
        words = [w.strip() for w in raw.split() if w.strip()]
        for w in words:
            await set_blacklist(cid, w, True)
        return await message.reply(f"🚫 Added <code>{len(words)}</code> trigger(s)!", parse_mode="HTML")
    if cmd in ("rmblocklist", "unblacklist") and len(p) > 1:
        w = p[1].strip().strip('"').lower()
        await set_blacklist(cid, w, False)
        return await message.reply(f"✅ Removed <code>{html.escape(w)}</code>!", parse_mode="HTML")
    if cmd == "blocklistmode" and len(p) > 1 and p[1].strip().lower().split()[0] in ("nothing", "del", "warn", "ban", "mute", "kick", "tban", "tmute"):
        await set_chat_field(cid, "bl_mode", p[1].strip().lower())
        return await message.reply(f"🚫 Blocklist mode: <b>{html.escape(p[1].strip().lower())}</b>!", parse_mode="HTML")
    if cmd == "blocklistdelete":
        off = len(p) > 1 and p[1].lower() in ("off", "no")
        await set_chat_field(cid, "bl_delete", not off)
        return await message.reply(f"🧹 Delete blocklisted msgs: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")
    await message.reply(f"💢 Check arguments for <code>/{cmd}</code>!", parse_mode="HTML")


# ==============================================================================
# 4. LOCKS, ALLOWLIST, NIGHTMODE, SETTAG
# ==============================================================================
@router.message(Command("lock", "unlock", "locks", "locktypes", "nightmode", "lockwarns", "allowlist", "rmallowlist", "allowlists", prefix="/!"))
async def lock_cmds(message: Message):
    cmd = _cmd(message)
    if cmd == "locktypes":
        return await message.reply(f"🔒 <b>Available Lock Types ({len(LOCK_TYPES)}):</b>\n<blockquote expandable>{', '.join(f'<code>{t}</code>' for t in sorted(LOCK_TYPES))}</blockquote>", parse_mode="HTML")
    if cmd in ("locks", "allowlists"):
        cid, _, _ = await resolve_chat(message)
        if not cid:
            return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
        if cmd == "allowlists":
            al = await get_allowlist(cid)
            return await message.reply("✅ <b>Allowlist:</b>\n• " + "\n• ".join(f"<code>{html.escape(x)}</code>" for x in sorted(al)) if al else "Allowlist is empty.", parse_mode="HTML")
        ls = sorted(await get_locks(cid))
        if not ls:
            return await message.reply("🔓 No locks active.", parse_mode="HTML")
        btns = [[InlineKeyboardButton(text=f"🔓 {lt}", callback_data=f"lm_ulock_{cid}_{lt}", style="danger")] for lt in ls[:10]]
        return await message.reply("🔒 <b>Active Locks</b> (<i>Tap to unlock</i>):\n• " + ", ".join(f"<code>{x}</code>" for x in ls), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns), parse_mode="HTML")

    ok, cid = await require_admin(message, bot_right="can_delete_messages")
    if not ok:
        return
    if cmd == "nightmode":
        on = (message.text.split()[1].lower() if len(message.text.split()) > 1 else "on") == "on"
        await set_chat_field(cid, "nightmode", on)
        for lt in ("media", "stickers", "gif", "links"):
            await set_lock(cid, lt, on)
        return await message.reply("🌙 <b>Night Mode ON!</b>" if on else "☀️ <b>Night Mode OFF!</b>", parse_mode="HTML")
    if cmd == "lockwarns":
        off = len(message.text.split()) > 1 and message.text.split()[1].lower() in ("off", "no")
        await set_chat_field(cid, "lock_warns", not off)
        return await message.reply(f"⚠️ Lock Warnings: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")
    if cmd in ("allowlist", "rmallowlist"):
        p = message.text.split()[1:]
        if not p:
            return await message.reply(f"Usage: <code>/{cmd} youtube.com</code> or <code>@Channel</code>", parse_mode="HTML")
        for item in p:
            await set_allowlist(cid, item.strip(), cmd == "allowlist")
        return await message.reply(f"{'✅ Allowlisted' if cmd == 'allowlist' else '🗑️ Removed'}: <code>{html.escape(' '.join(p))}</code>", parse_mode="HTML")

    p = message.text.split()[1:]
    if not p:
        return await message.reply("Usage: <code>/lock &lt;type&gt;</code>", parse_mode="HTML")
    un = cmd == "unlock"
    changed = [lt.lower() for lt in p if lt.lower() in LOCK_TYPES]
    for lt in changed:
        await set_lock(cid, lt, not un)
    if not changed:
        return await message.reply("💢 Unknown lock type! Check <code>/locktypes</code>.", parse_mode="HTML")
    await send_log(message.bot, cid, "settings", f"{'🔓 Unlocked' if un else '🔒 Locked'}: <code>{', '.join(changed)}</code> by {mention_html(message.from_user)}")
    await message.reply(f"{'🔓 Unlocked' if un else '🔒 Locked'} <b>{', '.join(changed)}</b>!", parse_mode="HTML")


@router.message(Command("settag", "rmtag", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def member_tag_cmd(message: Message):
    ok, cid = await require_admin(message, right="can_manage_chat")
    if not ok:
        return
    tid, label, rest = await resolve_target(message)
    if not tid:
        return await message.reply("🏷️ Reply or pass <code>@username</code> to set a tag!", parse_mode="HTML")
    tag = "" if _cmd(message) == "rmtag" else rest.strip()[:16]
    if _cmd(message) == "settag" and not tag:
        return await message.reply("🏷️ Usage: <code>/settag [@user] &lt;tag&gt;</code>", parse_mode="HTML")
    try:
        fn = getattr(message.bot, "set_chat_member_tag", None)
        if fn:
            await fn(chat_id=cid, user_id=tid, tag=tag)
        else:
            async with aiohttp.ClientSession() as s:
                async with s.post(f"https://api.telegram.org/bot{CONFIG.BOT_TOKEN}/setChatMemberTag", json={"chat_id": cid, "user_id": tid, "tag": tag}, timeout=10) as r:
                    res = await r.json()
                    if not res.get("ok"):
                        raise RuntimeError(res.get("description", "API error"))
        await message.reply(f"🏷️ Tag set for <b>{label}</b>: <code>{html.escape(tag)}</code>" if tag else f"🏷️ Cleared tag for <b>{label}</b>!", parse_mode="HTML")
    except Exception as e:
        await message.reply(f"💢 Couldn't set member tag: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 5. APPROVALS, REPORTS, LOGS & FEDERATIONS
# ==============================================================================
@router.message(Command("approve", "unapprove", "approval", "approved", "unapproveall", prefix="/!"))
async def approval_cmds(message: Message):
    cmd = _cmd(message)
    cid, _, _ = await resolve_chat(message)
    if not cid:
        return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
    if cmd == "approval":
        tid, label, _ = await resolve_target(message)
        if not tid:
            tid, label = message.from_user.id, html.escape(message.from_user.full_name)
        return await message.reply(f"🛡️ <b>{label}</b>: {'✅ Approved' if await is_approved(cid, tid) else '❌ Not Approved'}", parse_mode="HTML")
    if cmd == "approved":
        uids = await get_approved(cid)
        return await message.reply("✅ <b>Approved Users:</b>\n" + "\n".join(f"• <code>{u}</code>" for u in uids) if uids else "No approved users.", parse_mode="HTML")
    ok, cid = await require_admin(message)
    if not ok:
        return
    if cmd == "unapproveall":
        pool = await get_pool()
        async with pool.acquire() as c:
            await c.execute("DELETE FROM approved_users WHERE chat_id=$1", cid)
        _cdel(f"appr:{cid}")
        return await message.reply("🧹 Unapproved all users.", parse_mode="HTML")
    tid, label, _ = await resolve_target(message)
    if not tid:
        return await message.reply(f"Reply or pass <code>@user</code> for <code>/{cmd}</code>!", parse_mode="HTML")
    if cmd == "approve":
        await approve_user(cid, tid)
        await send_log(message.bot, cid, "admin", f"✅ <b>Approved:</b> {label} by {mention_html(message.from_user)}")
        await message.reply(f"✅ Approved <b>{label}</b>!", parse_mode="HTML")
    else:
        await unapprove_user(cid, tid)
        await message.reply(f"❌ Unapproved <b>{label}</b>.", parse_mode="HTML")


@router.message(Command("report", "reports", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
@router.message(F.text.lower().contains("@admin"), F.chat.type.in_({"group", "supergroup"}))
async def report_cmds(message: Message):
    if (message.text or "").lower().startswith(("/reports", "!reports")):
        ok, cid = await require_admin(message, allow_connect=False)
        if not ok:
            return
        off = len(message.text.split()) > 1 and message.text.split()[1].lower() in ("off", "no")
        await set_chat_field(cid, "reports_on", not off)
        return await message.reply("🔕 Reports <b>OFF</b>." if off else "🔔 Reports <b>ON</b>.", parse_mode="HTML")
    cid = message.chat.id
    if not (await get_chat_settings(cid)).get("reports_on", True):
        return
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("🚨 Reply to a rule-breaker with <code>/report</code> or <code>@admin</code>!", parse_mode="HTML")
    if await is_user_admin(message.bot, cid, message.from_user.id):
        return await message.reply("🛡️ You're an admin—punish them directly!", parse_mode="HTML")
    t = message.reply_to_message.from_user
    if await is_user_admin(message.bot, cid, t.id):
        return await message.reply("🛡️ You can't report an admin!", parse_mode="HTML")
    adms = await message.bot.get_chat_administrators(cid)
    pings = "".join(f'<a href="tg://user?id={m.user.id}">\u200b</a>' for m in adms if not m.user.is_bot)
    btn = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚠️ Warn", callback_data=f"lm_rep_warn_{t.id}_{message.reply_to_message.message_id}", style="primary"),
         InlineKeyboardButton(text="🔇 Mute", callback_data=f"lm_rep_mute_{t.id}_{message.reply_to_message.message_id}", style="primary"),
         InlineKeyboardButton(text="🔨 Ban", callback_data=f"lm_rep_ban_{t.id}_{message.reply_to_message.message_id}", style="danger")],
        [InlineKeyboardButton(text="🗑️ Delete", callback_data=f"lm_rep_del_{t.id}_{message.reply_to_message.message_id}", style="danger"),
         InlineKeyboardButton(text="✅ Dismiss", callback_data="lm_rep_dismiss_0_0", style="success")],
    ])
    await message.reply(f"🚨 <b>Reported {mention_html(t)}</b> to Admins!{pings}", reply_markup=btn, parse_mode="HTML")
    await send_log(message.bot, cid, "reports", f"🚨 <b>Report:</b> {mention_html(t)} reported by {mention_html(message.from_user)}")


@router.message(Command("setlog", "unsetlog", "logchannel", "newfed", "delfed", "joinfed", "leavefed", "fedinfo", "myfeds", "fpromote", "fdemote", "fedadmins", "fban", "sfban", "dfban", "funban", "fbanlist", prefix="/!"))
async def log_fed_cmds(message: Message):
    cmd, uid = _cmd(message), message.from_user.id
    p = message.text.split(None, 1)
    if cmd == "newfed":
        if len(p) < 2:
            return await message.reply("Usage: <code>/newfed &lt;Name&gt;</code>", parse_mode="HTML")
        fid = str(uuid.uuid4())[:8]
        await create_fed(fid, p[1].strip()[:64], uid)
        return await message.reply(f"🌐 <b>Federation Created!</b>\n• Name: <b>{html.escape(p[1].strip())}</b>\n• Fed ID: <code>{fid}</code>", parse_mode="HTML")
    if cmd == "myfeds":
        pool = await get_pool()
        async with pool.acquire() as c:
            owned = await c.fetch("SELECT fed_id, fed_name FROM federations WHERE owner_id=$1", uid)
            admd = await c.fetch("SELECT f.fed_id, f.fed_name FROM federations f JOIN fed_admins a ON f.fed_id=a.fed_id WHERE a.user_id=$1", uid)
        if not owned and not admd:
            return await message.reply("🌐 No federations yet.", parse_mode="HTML")
        lines = ["🌐 <b>Your Federations:</b>\n"] + [f"👑 <b>{html.escape(r['fed_name'])}</b> — <code>{r['fed_id']}</code>" for r in owned] + [f"⭐ <b>{html.escape(r['fed_name'])}</b> — <code>{r['fed_id']}</code>" for r in admd]
        return await message.reply("\n".join(lines), parse_mode="HTML")
    if cmd == "delfed":
        if len(p) < 2:
            return await message.reply("Usage: <code>/delfed &lt;id&gt;</code>", parse_mode="HTML")
        fed = await get_fed(p[1].strip())
        if not fed or fed["owner_id"] != uid:
            return await message.reply("💢 Fed Owner only!", parse_mode="HTML")
        await delete_fed(fed["fed_id"])
        return await message.reply(f"🗑️ Federation <code>{fed['fed_id']}</code> deleted.", parse_mode="HTML")

    cid, _, _ = await resolve_chat(message)
    if cmd == "logchannel":
        if not cid:
            return await message.reply("🌸 Connect or run in a group!", parse_mode="HTML")
        lid = await get_log_channel(cid)
        return await message.reply(f"📜 Log Channel: <code>{lid}</code>" if lid else "No log channel set.", parse_mode="HTML")
    if cmd in ("setlog", "unsetlog", "joinfed", "leavefed"):
        ok, cid = await require_admin(message)
        if not ok:
            return
        if cmd == "setlog" and len(p) > 1 and p[1].strip().lstrip("-").isdigit():
            await set_log_channel(cid, int(p[1].strip()))
            return await message.reply(f"📜 Log set to <code>{p[1].strip()}</code>!", parse_mode="HTML")
        if cmd == "unsetlog":
            await unset_log_channel(cid)
            return await message.reply("📜 Log channel unset.", parse_mode="HTML")
        if cmd == "joinfed" and len(p) > 1:
            fed = await get_fed(p[1].strip())
            if not fed:
                return await message.reply("💢 Federation ID not found!", parse_mode="HTML")
            await join_fed(cid, fed["fed_id"])
            return await message.reply(f"🌐 Joined <b>{html.escape(fed['fed_name'])}</b>!", parse_mode="HTML")
        if cmd == "leavefed":
            pool = await get_pool()
            async with pool.acquire() as c:
                await c.execute("DELETE FROM fed_chats WHERE chat_id=$1", cid)
            return await message.reply("🌐 Left federation.", parse_mode="HTML")
        return await message.reply(f"💢 Check usage for <code>/{cmd}</code>!", parse_mode="HTML")

    fid = (await get_chat_fed(cid)) if cid else None
    if not fid:
        return await message.reply("💢 Not in a Federation! Use <code>/joinfed &lt;id&gt;</code>.", parse_mode="HTML")
    fed = await get_fed(fid)
    if cmd == "fedinfo":
        chats, adms = await get_fed_chats(fid), await get_fed_admins(fid)
        pool = await get_pool()
        async with pool.acquire() as c:
            bans = await c.fetchval("SELECT COUNT(*) FROM fed_bans WHERE fed_id=$1", fid)
        return await message.reply(f"🌐 <b>{html.escape(fed['fed_name'])}</b> (<code>{fid}</code>)\n• Owner: <code>{fed['owner_id']}</code> • Admins: <code>{len(adms) + 1}</code> • Chats: <code>{len(chats)}</code> • FBans: <code>{bans}</code>", parse_mode="HTML")
    if cmd == "fedadmins":
        return await message.reply("🌐 <b>Fed Admins:</b>\n👑 <code>" + str(fed["owner_id"]) + "</code>\n" + "\n".join(f"⭐ <code>{a}</code>" for a in await get_fed_admins(fid)), parse_mode="HTML")
    if cmd == "fbanlist":
        pool = await get_pool()
        async with pool.acquire() as c:
            rows = await c.fetch("SELECT user_id, reason FROM fed_bans WHERE fed_id=$1 LIMIT 30", fid)
        return await message.reply("🌐 <b>FedBans:</b>\n<blockquote expandable>" + "\n".join(f"• <code>{r['user_id']}</code> — <i>{html.escape(r['reason'])}</i>" for r in rows) + "</blockquote>", parse_mode="HTML") if rows else await message.reply("🌸 No FedBans.", parse_mode="HTML")
    if cmd in ("fpromote", "fdemote"):
        if fed["owner_id"] != uid:
            return await message.reply("💢 Fed Owner only!", parse_mode="HTML")
        tid, label, _ = await resolve_target(message)
        if not tid:
            return await message.reply("Reply or pass <code>@user</code>!", parse_mode="HTML")
        await set_fed_admin(fid, tid, cmd == "fpromote")
        return await message.reply(f"🌐 {'Promoted' if cmd == 'fpromote' else 'Demoted'} <b>{label}</b>!", parse_mode="HTML")
    if not await is_fed_admin(fid, uid):
        return await message.reply("💢 Fed Admins only!", parse_mode="HTML")
    tid, label, rest = await resolve_target(message)
    if not tid:
        return await message.reply(f"Reply or pass <code>@user</code> for <code>/{cmd}</code>!", parse_mode="HTML")
    if cmd == "funban":
        await funban_user(fid, tid)
        for fc in await get_fed_chats(fid):
            try: await message.bot.unban_chat_member(fc, tid, only_if_banned=True)
            except Exception: pass
        return await message.reply(f"🌸 <b>Fed-Unbanned {label}</b>!", parse_mode="HTML")
    if cmd == "dfban" and message.reply_to_message:
        try: await message.reply_to_message.delete()
        except Exception: pass
    elif cmd == "sfban":
        try: await message.delete()
        except Exception: pass
    rsn = rest.strip() or "Fed Banned"
    await fban_user(fid, tid, rsn)
    cnt = 0
    for fc in await get_fed_chats(fid):
        try:
            await message.bot.ban_chat_member(fc, tid)
            cnt += 1
        except Exception:
            pass
    await send_log(message.bot, cid, "feds", f"🌐 <b>FBan:</b> {label} (<code>{tid}</code>) in {cnt} chats\n📝 <i>{html.escape(rsn)}</i>")
    if cmd != "sfban":
        await message.reply(f"🌐 <b>Fed-Banned {label}</b> across <code>{cnt}</code> group(s)!\n📝 <i>{html.escape(rsn)}</i>", parse_mode="HTML")


# ==============================================================================
# 6. RULES, NOTES, CONNECT, INFO, ID, PING, AFK
# ==============================================================================
@router.message(Command("setrules", "rules", "resetrules", "privaterules", "save", "get", "notes", "clear", "clearall", "connect", "disconnect", "reconnect", "connection", "privacy", "info", "mybio", "profile", "id", "ping", "afk", "kickme", "groupstats", prefix="/!"))
async def util_cmds(message: Message):
    cmd, uid = _cmd(message), message.from_user.id
    if cmd == "privacy":
        return await message.reply("🔒 Ruka stores only Telegram IDs, XP, Gems, Marriage/Family, Inventory &amp; Group Settings. Contact @Nocis_creed for removal.", parse_mode="HTML")
    if cmd == "id":
        lines = [f"💬 <b>Chat ID:</b> <code>{message.chat.id}</code> (<i>{message.chat.type}</i>)", f"👤 <b>Your ID:</b> <code>{uid}</code>"]
        if message.message_thread_id:
            lines.append(f"🧵 <b>Topic ID:</b> <code>{message.message_thread_id}</code>")
        if r := message.reply_to_message:
            if r.from_user:
                lines.append(f"↩️ <b>Replied User:</b> <code>{r.from_user.id}</code>")
            if r.forward_origin and getattr(r.forward_origin, "chat", None):
                lines.append(f"📢 <b>Forwarded Chat:</b> <code>{r.forward_origin.chat.id}</code>")
            mt, fid, _ = extract_media(r)
            if fid:
                lines.append(f"📎 <b>{mt.title()} ID:</b> <code>{fid}</code>")
        return await message.reply("\n".join(lines), parse_mode="HTML")
    if cmd == "ping":
        t0 = time.time()
        m = await message.reply("🏓 <i>Pinging...</i>", parse_mode="HTML")
        api_ms = round((time.time() - t0) * 1000, 2)
        t1 = time.time()
        try:
            pool = await get_pool()
            async with pool.acquire() as c:
                await c.fetchval("SELECT 1")
            db_ms = f"{round((time.time() - t1) * 1000, 2)}ms"
        except Exception:
            db_ms = "err"
        return await m.edit_text(f"💓 <b>Pong!</b> API: <code>{api_ms}ms</code> • DB: <code>{db_ms}</code>", parse_mode="HTML")
    if cmd == "afk":
        rsn = message.text.split(None, 1)[1].strip() if len(message.text.split(None, 1)) > 1 else "Busy!"
        await set_afk(uid, time.time(), rsn)
        return await message.reply(f"💤 <b>{html.escape(message.from_user.full_name)}</b> is AFK: <i>{html.escape(rsn)}</i>", parse_mode="HTML")
    if cmd == "kickme" and message.chat.type in ("group", "supergroup"):
        try:
            await message.bot.ban_chat_member(message.chat.id, uid)
            await message.bot.unban_chat_member(message.chat.id, uid)
            return await message.reply("👋 Bye!", parse_mode="HTML")
        except Exception:
            return await message.reply("💢 I can't kick you!", parse_mode="HTML")

    if cmd in ("info", "mybio", "profile"):
        tid, _, _ = await resolve_target(message)
        if tid:
            t_name = await get_user_display_name(tid) or str(tid)
            t_user = None
            try:
                ch = await message.bot.get_chat(tid)
                t_name, t_user = ch.full_name or t_name, ch.username
            except Exception:
                pass
        else:
            tid, t_name, t_user = uid, message.from_user.full_name, message.from_user.username
        await message.bot.send_chat_action(message.chat.id, "upload_photo")
        s, prof, pid, fam, inv = await get_user_stats(tid), await get_profile(tid), await get_partner(tid), await get_family(tid), await get_inventory(tid)
        sp_name = (await get_user_display_name(pid) or str(pid)) if pid else "Single"
        pfp = None
        try:
            ph = await message.bot.get_user_profile_photos(tid, limit=1)
            if ph.total_count > 0:
                f = await message.bot.get_file(ph.photos[0][-1].file_id)
                pfp = BytesIO()
                await message.bot.download_file(f.file_path, pfp)
                pfp.seek(0)
        except Exception:
            pass
        img = generate_4k_profile(t_name, tid, rank=_get_rank(s["xp"]), xp=s["xp"], gems=s["gems"], rep=s["rep"], wins=s["wins"], losses=s["losses"], gender=prof["gender"], spouse=sp_name, pfp_bytes=pfp)
        gear = ", ".join(k.replace("_", " ").title() for k in inv) or "None"
        res = await message.reply_photo(BufferedInputFile(img.getvalue(), filename="info.jpg"), caption=f"👤 <b>{html.escape(t_name)}</b>" + (f" (@{html.escape(t_user)})" if t_user else "") + f"\n📝 <b>Bio:</b> <i>{html.escape(prof['bio'])}</i>\n🏡 <b>Family:</b> <code>{len(fam)}</code> • 🎒 <b>Gear:</b> <code>{html.escape(gear)}</code>", parse_mode="HTML")
        img.close()
        if pfp:
            pfp.close()
        return res

    if cmd in ("connect", "disconnect", "reconnect", "connection"):
        c = await get_connection(uid)
        if cmd == "disconnect":
            await set_connection(uid, None)
            return await message.reply("🔌 Disconnected.", parse_mode="HTML")
        if cmd == "reconnect" and c.get("last_chat_id"):
            await set_connection(uid, c["last_chat_id"])
            return await message.reply(f"🔗 Reconnected to <code>{c['last_chat_id']}</code>!", parse_mode="HTML")
        if cmd == "connection":
            return await message.reply(f"🔗 Connected: <code>{c.get('chat_id') or 'None'}</code>", parse_mode="HTML")
        if message.chat.type != "private":
            if not await is_user_admin(message.bot, message.chat.id, uid):
                return await message.reply("💢 Admins only!", parse_mode="HTML")
            await set_connection(uid, message.chat.id)
            return await message.reply(f"🔗 Connected to <b>{html.escape(message.chat.title or 'Group')}</b>!", parse_mode="HTML")
        p = message.text.split()
        if len(p) > 1 and p[1].lstrip("-").isdigit():
            tcid = int(p[1])
            if not await is_user_admin(message.bot, tcid, uid):
                return await message.reply("💢 You must be an admin there!", parse_mode="HTML")
            await set_connection(uid, tcid)
            return await message.reply(f"🔗 Connected to <code>{tcid}</code>!", parse_mode="HTML")
        return await message.reply("Usage in PM: <code>/connect -1001234567890</code>", parse_mode="HTML")

    cid, title, _ = await resolve_chat(message)
    if not cid:
        return await message.reply("🌸 Use in a group or <code>/connect</code> first!", parse_mode="HTML")
    if cmd == "groupstats":
        cnt = await message.bot.get_chat_member_count(cid)
        return await message.reply(f"📊 <b>{html.escape(title)}</b>\n• <b>Members:</b> <code>{cnt:,}</code> • <b>Locks:</b> <code>{len(await get_locks(cid))}</code>", parse_mode="HTML")
    if cmd == "rules":
        r = await get_rules(cid)
        if not r:
            return await message.reply("📜 No rules set yet!", parse_mode="HTML")
        s = await get_chat_settings(cid)
        if s.get("private_rules") and message.chat.type != "private":
            if await _send_ephemeral(message.chat.id, uid, f"📜 <b>{html.escape(title)} — Rules (Private View):</b>\n\n<blockquote>{html.escape(r)}</blockquote>"):
                return
            me = await message.bot.get_me()
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📜 Read Rules in PM", url=f"https://t.me/{me.username}?start=rules_{cid}", style="primary")]])
            return await message.reply("📜 Tap below to view rules privately!", reply_markup=kb, parse_mode="HTML")
        return await message.reply(f"📜 <b>{html.escape(title)} — Rules:</b>\n\n<blockquote>{html.escape(r)}</blockquote>", parse_mode="HTML")
    if cmd == "notes":
        ns = await get_notes(cid)
        return await message.reply("📝 <b>Saved Notes</b> (<i>Use #name or /get name</i>):\n• " + "\n• ".join(f"<code>#{html.escape(n)}</code>" for n in ns) if ns else "📝 No notes saved.", parse_mode="HTML")
    if cmd == "get" and len(message.text.split()) > 1:
        n = await get_note_full(cid, message.text.split()[1].lstrip("#"))
        if not n:
            return await message.reply("💢 Note not found!", parse_mode="HTML")
        txt, kb = format_template(n["content"] or "", message.from_user, title)
        return await send_media_template(message.bot, message.chat.id, txt, n["media_type"], n["file_id"], markup=kb, reply_to=message.message_id)

    ok, cid = await require_admin(message)
    if not ok:
        return
    if cmd == "privaterules":
        off = len(message.text.split()) > 1 and message.text.split()[1].lower() in ("off", "no")
        await set_chat_field(cid, "private_rules", not off)
        return await message.reply(f"📜 Private Rules: <b>{'OFF' if off else 'ON'}</b>", parse_mode="HTML")
    if cmd == "setrules" and len(message.text.split(None, 1)) > 1:
        await set_rules(cid, message.text.split(None, 1)[1])
        return await message.reply("📜 Group rules saved!", parse_mode="HTML")
    if cmd == "resetrules":
        await set_rules(cid, "")
        return await message.reply("📜 Group rules cleared.", parse_mode="HTML")
    if cmd == "clearall":
        pool = await get_pool()
        async with pool.acquire() as c:
            await c.execute("DELETE FROM chat_notes WHERE chat_id=$1", cid)
        return await message.reply("🗑️ Cleared ALL saved notes!", parse_mode="HTML")
    if cmd == "clear" and len(message.text.split()) > 1:
        await delete_note(cid, message.text.split()[1].lstrip("#"))
        return await message.reply("🗑️ Note deleted!", parse_mode="HTML")
    if cmd == "save":
        p = message.text.split(None, 2)
        mtype, fid, rtxt = extract_media(message.reply_to_message) if message.reply_to_message else (None, None, "")
        name = p[1].lstrip("#").lower() if len(p) >= 2 else ""
        content = p[2] if len(p) >= 3 else rtxt
        if not name or (not content and not fid):
            return await message.reply("📝 Usage: <code>/save rules Be nice!</code>", parse_mode="HTML")
        await save_note(cid, name, content or "", mtype, fid)
        return await message.reply(f"📝 Saved <code>#{html.escape(name)}</code>!", parse_mode="HTML")


# ==============================================================================
# 7. CALLBACKS & SECURITY WATCHER
# ==============================================================================
@router.callback_query(F.data.startswith("lm_"))
async def locks_misc_cb(query: CallbackQuery):
    parts = query.data.split("_")
    sub = parts[1]
    if sub == "rep":
        act, tid, mid = parts[2], int(parts[3]), int(parts[4])
        cid = query.message.chat.id
        if not await is_user_admin(query.bot, cid, query.from_user.id):
            return await query.answer("❌ Admins only!", show_alert=True)
        try:
            if act == "warn":
                w = await add_warn_log(cid, tid, query.from_user.id, "Reported")
                await query.message.edit_text(f"⚠️ Warned <code>{tid}</code> (<code>{w}</code>)", parse_mode="HTML")
            elif act == "ban":
                await query.bot.ban_chat_member(cid, tid)
                await query.message.edit_text(f"🔨 Banned <code>{tid}</code>", parse_mode="HTML")
            elif act == "mute":
                await query.bot.restrict_chat_member(cid, tid, ChatPermissions(can_send_messages=False))
                await query.message.edit_text(f"🔇 Muted <code>{tid}</code>", parse_mode="HTML")
            elif act == "del":
                await query.bot.delete_message(cid, mid)
                await query.message.edit_text("🗑️ Deleted!", parse_mode="HTML")
            else:
                await query.message.edit_text("✅ Report dismissed.", parse_mode="HTML")
        except Exception as e:
            return await query.answer(f"❌ {e}", show_alert=True)
        return await query.answer()
    if sub in ("wrm", "wrst"):
        cid, tid = int(parts[2]), int(parts[3])
        if not await is_user_admin(query.bot, cid, query.from_user.id):
            return await query.answer("❌ Admins only!", show_alert=True)
        if sub == "wrm":
            await query.message.edit_text(f"🌸 Removed 1 warn from <code>{tid}</code> (Left: <code>{await remove_warn_by_id(cid, tid)}</code>)", parse_mode="HTML")
        else:
            await clear_user_warns(cid, tid)
            await query.message.edit_text(f"🧹 All warnings cleared for <code>{tid}</code>!", parse_mode="HTML")
        return await query.answer()
    if sub == "ulock":
        cid, lt = int(parts[2]), parts[3]
        if not await is_user_admin(query.bot, cid, query.from_user.id):
            return await query.answer("❌ Admins only!", show_alert=True)
        await set_lock(cid, lt, False)
        ls = sorted(await get_locks(cid))
        if not ls:
            await query.message.edit_text("🔓 All locks cleared!", parse_mode="HTML")
        else:
            btns = [[InlineKeyboardButton(text=f"🔓 {x}", callback_data=f"lm_ulock_{cid}_{x}", style="danger")] for x in ls[:10]]
            await query.message.edit_text("🔒 <b>Active Locks</b>:\n• " + ", ".join(f"<code>{x}</code>" for x in ls), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns), parse_mode="HTML")
        return await query.answer(f"🔓 Unlocked {lt}!")


def _extract_urls(message: Message, txt: str) -> list[str]:
    urls = re.findall(r"(?:https?://|t\.me/)[^\s]+", txt, re.I)
    for ent in (message.entities or []) + (message.caption_entities or []):
        if ent.type == "text_link" and ent.url:
            urls.append(ent.url)
        elif ent.type == "url" and txt:
            urls.append(txt[ent.offset : ent.offset + ent.length])
    return urls


@router.message(F.chat.type.in_({"group", "supergroup"}), ~F.text.startswith(("/", "!")))
async def security_watcher(message: Message):
    cid = message.chat.id
    txt = message.text or message.caption or ""
    s = await get_chat_settings(cid)

    if message.sender_chat and message.sender_chat.id != cid and not message.is_automatic_forward:
        if s.get("antichannel") or "anonchannel" in await get_locks(cid):
            try:
                await message.delete()
                await message.bot.ban_chat_sender_chat(cid, message.sender_chat.id)
            except Exception:
                pass
            return

    if not is_real_user(message.from_user):
        raise SkipHandler()
    uid = message.from_user.id

    if txt.startswith("#") and len(txt.split()[0]) > 1:
        if n := await get_note_full(cid, txt.split()[0][1:].lower()):
            ntxt, kb = format_template(n["content"] or "", message.from_user, message.chat.title or "Group")
            await send_media_template(message.bot, cid, ntxt, n["media_type"], n["file_id"], markup=kb, reply_to=message.message_id)
            raise SkipHandler()

    if afk_info := await get_afk_info(uid):
        since, _ = afk_info
        await set_afk(uid, None)
        await message.reply(f"🌸 Welcome back, {mention_html(message.from_user)}! (<i>Away {fmt_dur(time.time() - since)}</i>)", parse_mode="HTML")
    elif message.reply_to_message and message.reply_to_message.from_user:
        if r_afk := await get_afk_info(message.reply_to_message.from_user.id):
            since, rsn = r_afk
            await message.reply(f"💤 <b>{html.escape(message.reply_to_message.from_user.first_name)}</b> is AFK (<code>{fmt_dur(time.time() - since)}</code> ago)\n📝 <i>{html.escape(rsn)}</i>", parse_mode="HTML")

    if txt:
        low = txt.lower()
        for kw, fdata in (await get_filters_full(cid)).items():
            pat = re.escape(kw).replace(r"\*", ".*")
            if re.search(rf"(?<!\w){pat}(?!\w)" if "*" not in kw else pat, low):
                ftxt, kb = format_template(fdata["reply"] or "", message.from_user, message.chat.title or "Group")
                await send_media_template(message.bot, cid, ftxt, fdata["media_type"], fdata["file_id"], markup=kb, reply_to=message.message_id)
                break

    if await is_user_admin(message.bot, cid, uid) or await is_approved(cid, uid):
        raise SkipHandler()

    if txt and s.get("antiscam") and SCAM_RE.search(txt):
        try:
            await message.delete()
            await _punish(message.bot, cid, uid, "mute")
            await message.answer(f"🛡️ <b>Scam blocked</b> from {mention_html(message.from_user)}!", parse_mode="HTML")
        except Exception:
            pass
        return

    fl = s.get("flood_limit", 0)
    if fl > 0:
        now = time.time()
        win = max(2, int(s.get("flood_timer", 5)))
        if len(FLOOD_TRACKER) > 500:
            for k in [k for k, v in FLOOD_TRACKER.items() if not v or now - v[-1][0] > 60]:
                FLOOD_TRACKER.pop(k, None)
        ts = [(t, mid) for t, mid in FLOOD_TRACKER.get((cid, uid), []) if now - t < win] + [(now, message.message_id)]
        FLOOD_TRACKER[(cid, uid)] = ts
        if len(ts) > fl:
            FLOOD_TRACKER.pop((cid, uid), None)
            if s.get("clear_flood", True):
                try: await message.bot.delete_messages(cid, [mid for _, mid in ts[-10:]])
                except Exception: pass
            fm = s.get("flood_mode", "mute")
            await _punish(message.bot, cid, uid, fm)
            await send_log(message.bot, cid, "automated", f"🌊 <b>Flood ({fm}):</b> {mention_html(message.from_user)}")
            await message.answer(f"🌊 {mention_html(message.from_user)} punished (<b>{html.escape(fm)}</b>) for flooding!", parse_mode="HTML")
            return

    if txt:
        low = txt.lower()
        for w, reason in (await get_blacklists_full(cid)).items():
            if re.search(re.escape(w).replace(r"\*", ".*"), low):
                if s.get("bl_delete", True):
                    try: await message.delete()
                    except Exception: pass
                blm = s.get("bl_mode", "del")
                if blm == "warn":
                    lim = s.get("warn_limit", 3)
                    wc = await add_warn_log(cid, uid, 0, reason or f"Blocklist: {w}")
                    if wc >= lim:
                        await clear_user_warns(cid, uid)
                        await _punish(message.bot, cid, uid, s.get("warn_mode", "ban"))
                        await message.answer(f"🔨 {mention_html(message.from_user)} hit <code>{lim}/{lim}</code> warns!", parse_mode="HTML")
                    else:
                        await message.answer(f"⚠️ {mention_html(message.from_user)} warned (<code>{wc}/{lim}</code>) — <i>{html.escape(reason or 'Forbidden word')}</i>", parse_mode="HTML")
                elif blm not in ("nothing", "del"):
                    await _punish(message.bot, cid, uid, blm)
                    await message.answer(f"🚫 {mention_html(message.from_user)} punished (<b>{html.escape(blm)}</b>)!", parse_mode="HTML")
                return

    locks = await get_locks(cid)
    if s.get("antilink"):
        locks = set(locks) | {"links"}
    if not locks:
        raise SkipHandler()

    urls = _extract_urls(message, txt)
    if urls and ("links" in locks or "url" in locks):
        allow = await get_allowlist(cid)
        if allow and all(_url_allowed(u, allow) for u in urls):
            urls = []

    fwd_orig = message.forward_origin
    fwd_type = getattr(fwd_orig, "type", "") if fwd_orig else ""
    hit_lock = (
        "all" in locks or (("stickers" in locks or "sticker" in locks) and message.sticker)
        or ("gif" in locks and message.animation) or ("photo" in locks and message.photo)
        or ("video" in locks and message.video) or ("videonote" in locks and message.video_note)
        or ("audio" in locks and message.audio) or ("voice" in locks and message.voice)
        or ("document" in locks and message.document) or ("poll" in locks and message.poll)
        or ("button" in locks and message.reply_markup) or ("game" in locks and message.game)
        or ("contact" in locks and message.contact) or ("location" in locks and message.location)
        or ("story" in locks and getattr(message, "story", None)) or ("checklist" in locks and getattr(message, "checklist", None))
        or ("paidmedia" in locks and getattr(message, "paid_media", None)) or ("giveaway" in locks and getattr(message, "giveaway", None))
        or ("forwards" in locks and (message.forward_date or fwd_orig))
        or ("forwardchannel" in locks and fwd_type == "channel") or ("forwarduser" in locks and fwd_type == "user")
        or ("media" in locks and (message.photo or message.video or message.animation or message.document))
        or (("links" in locks or "url" in locks) and bool(urls))
        or ("invitelink" in locks and bool(re.search(r"(t\.me/\+|joinchat)", txt, re.I)))
        or ("botlink" in locks and (bool(message.via_bot) or bool(re.search(r"@\w+bot\b", txt, re.I))))
        or ("email" in locks and bool(re.search(r"\S+@\S+\.\S+", txt)))
        or ("phone" in locks and bool(re.search(r"\+?\d[\d\s\-]{7,}\d", txt)))
        or ("spoiler" in locks and (any(e.type == "spoiler" for e in (message.entities or [])) or getattr(message, "has_media_spoiler", False)))
        or ("cjk" in locks and bool(re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", txt)))
        or ("cyrillic" in locks and bool(re.search(r"[\u0400-\u04FF]", txt)))
    )
    if hit_lock:
        try: await message.delete()
        except Exception: pass
        if s.get("lock_warns"):
            lim = s.get("warn_limit", 3)
            wc = await add_warn_log(cid, uid, 0, "Locked content")
            if wc >= lim:
                await clear_user_warns(cid, uid)
                await _punish(message.bot, cid, uid, s.get("warn_mode", "ban"))
                await message.answer(f"🔨 {mention_html(message.from_user)} hit <code>{lim}/{lim}</code> warns (locked content)!", parse_mode="HTML")
        return
    raise SkipHandler()