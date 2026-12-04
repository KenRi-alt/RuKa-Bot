import html
import time
import random
import asyncio
from io import BytesIO
from datetime import datetime, timezone
from collections import OrderedDict

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile

from RUKA.utils.image_gen import generate_4k_profile, generate_shop_banner
from RUKA.utils.db import (
    get_pool, is_real_user, get_user_display_name, get_user_stats, update_user_stats,
    add_inventory_item, get_inventory, get_profile, get_partner, get_family, get_bot_config, set_bot_config,
)

router = Router()
RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
RUKA_CACHE: bytes | None = None

ACTIVE_BOSS: dict[int, dict] = {}
LIVE_TRIVIA: dict[str, tuple[int, list[str], int, float]] = {}
ACTIVE_DUELS: dict[str, dict] = {}
BOSS_CD: dict[tuple[int, int], float] = {}
XP_CD, LAST_TXT, CASINO_CD, FREE_DUEL_CD, LUCK_BUFF, XP_BOOST = {}, {}, {}, {}, {}, {}
CHAT_DAY, FREE_DUEL_DAY, MINI_DAY = {}, {}, {}
SPIN_LOCK: set[int] = set()


class _NameCache(OrderedDict):
    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        if len(self) > 400:
            self.popitem(last=False)


NAME_CACHE = _NameCache()

ALL_ITEMS = [
    {"key": "katana", "name": "Katana Blade", "price": 5000, "cat": "combat", "desc": "+15 Duel ATK, +55 Boss & 10% Pen"},
    {"key": "demon_blade", "name": "Demon Blade", "price": 8500, "cat": "combat", "desc": "+25 Duel ATK, +95 Boss & 25% Pen"},
    {"key": "armor", "name": "Heavy Armor", "price": 3000, "cat": "combat", "desc": "+25 Duel HP, +35 Raid HP & -30% Boss DMG"},
    {"key": "cloak", "name": "Stealth Cloak", "price": 2500, "cat": "combat", "desc": "+25% /rob success chance"},
    {"key": "gold_ring", "name": "Gold Ring", "price": 1800, "cat": "util", "desc": "+150 Daily & +100 /date Gems"},
    {"key": "smoke_bomb", "name": "Smoke Bomb", "price": 1200, "cat": "util", "desc": "0 /rob fine & 50% Duel bet refund"},
    {"key": "revive", "name": "Revive Potion", "price": 2200, "cat": "util", "desc": "Revives from /kill & Raid Death (1/raid)"},
    {"key": "energy", "name": "Energy Drink", "price": 800, "cat": "util", "desc": "+150 XP, Duel boost, or +45 Raid HP"},
    {"key": "lucky_charm", "name": "Lucky Charm", "price": 1500, "cat": "util", "desc": "+8% win odds on next 3 /bet or /slot"},
    {"key": "xp_boost", "name": "2x XP Scroll", "price": 1400, "cat": "util", "desc": "Double chat & duel XP for 30 mins"},
]
ITEM_MAP = {i["key"]: i for i in ALL_ITEMS}

RANKS = [
    (0, "Newcomer", 1), (500, "Apprentice", 2), (1500, "Vanguard", 3), (3500, "Phantom", 4),
    (7500, "Archon", 5), (15000, "Grandmaster", 6), (30000, "Ruka's Favorite", 7), (60000, "Mythic Sovereign", 8),
]

FALLBACK_TRIVIA = [
    ("Which anime features Ruka Sarashina as a main heroine?", ["Toradora", "Rent-a-Girlfriend", "Horimiya", "Clannad"], 1),
    ("Which studio animated Demon Slayer and Fate/stay night: UBW?", ["MAPPA", "Bones", "Ufotable", "Madhouse"], 2),
    ("What is the highest common TV anime resolution before 4K?", ["720p", "1080p", "480p", "360p"], 1),
]

BOSS_ROSTER = {
    "Chronos Sovereign": {
        "hp": 4500, "def": 0.18, "title": "Keeper of Fractured Time", "ult": "⏳ Temporal Sever",
        "kill_line": "Chronos severed time as {n} lunged—{n} tried to dodge, but the rift cleaved them fatally.",
        "skills": [("⏳ Time Barrier", "shield"), ("🌀 Chronos Stasis", "stun")],
    },
    "Abyssal Empress": {
        "hp": 5200, "def": 0.20, "title": "Queen of the Void", "ult": "🌑 Eclipse Guillotine",
        "kill_line": "Abyssal Empress unleashed Eclipse Guillotine—{n} rolled back, yet shadow blades took their head.",
        "skills": [("👁️ Mirage Veil", "dodge"), ("🩸 Soul Siphon", "heal")],
    },
    "Crimson Valiant": {
        "hp": 5800, "def": 0.22, "title": "Ashen Warlord", "ult": "🔥 Domain: Cataclysm",
        "kill_line": "As {n} attacked, Crimson Valiant opened Domain—{n} tried to dodge, but it sliced their head off.",
        "skills": [("🔥 Flame Counter", "reflect"), ("🌋 Magma Bastion", "shield")],
    },
    "Astral Leviathan": {
        "hp": 6800, "def": 0.25, "title": "Starfall Colossal", "ult": "☄️ Gravity Collapse",
        "kill_line": "Astral Leviathan crushed gravity as {n} dashed in—too slow to evade, {n} fell permanently.",
        "skills": [("💎 Starlight Aegis", "shield"), ("⚡ Gravity Crush", "stun")],
    },
}
REEL_ICONS = ("🍫", "🍇", "🍋", "7️⃣")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _rank_info(xp: int) -> tuple[str, int, int, int, int]:
    cur_req, cur_name, stars = RANKS[0]
    nxt_req = None
    for i, (req, name, st) in enumerate(RANKS):
        if xp >= req:
            cur_req, cur_name, stars = req, name, st
            nxt_req = RANKS[i + 1][0] if i + 1 < len(RANKS) else None
    if nxt_req is None:
        return cur_name, stars, xp, xp, 100
    span = max(1, nxt_req - cur_req)
    return cur_name, stars, max(0, xp - cur_req), span, min(100, int(((xp - cur_req) / span) * 100))


def get_rank(xp: int) -> str:
    return _rank_info(xp)[0]


def _bar(cur: int, mx: int, w: int = 8) -> str:
    f = max(0, min(w, round((max(0, cur) / max(1, mx)) * w)))
    return "🟩" * f + "⬜" * (w - f)


def _cmd(m: Message) -> str:
    return (m.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _max_25(bal: int, cap: int) -> int:
    return min(cap, bal // 4)


def _parse_bet(tok: str, bal: int, cap: int) -> tuple[int | None, str | None]:
    t = tok.strip().lower()
    mx = _max_25(bal, cap)
    if t in ("max", "25%"):
        return (mx, None) if mx >= 25 else (None, "💢 Need at least <code>100 💎</code> to bet 25% (min: <code>25 💎</code>)!")
    if not t.isdigit():
        return None, None
    amt = int(t)
    if amt < 25: return None, "💢 Minimum wager is <code>25 💎</code>!"
    if amt > bal: return None, f"💢 Insufficient Gems! Balance: <code>{bal:,} 💎</code>"
    if amt > mx: return None, f"💢 Max wager is <b>25% of your wealth</b> (<code>{mx:,} 💎</code>)!"
    return amt, None


def _get_15h_deals() -> tuple[list[dict], set[str], int]:
    epoch = int(time.time() // 54000)
    rem = 54000 - (int(time.time()) % 54000)
    picks = random.Random(epoch).sample(ALL_ITEMS, 4)
    flash = {picks[0]["key"], picks[1]["key"]}
    out = []
    for it in picks:
        c = dict(it)
        if c["key"] in flash:
            c["price"] = int(c["price"] * 0.8)
            c["name"] = f"{c['name']} (-20%)"
        out.append(c)
    return out, flash, rem


def _item_price(key: str) -> int:
    _, flash, _ = _get_15h_deals()
    return int(ITEM_MAP[key]["price"] * (0.8 if key in flash else 1.0))


async def _ruka_bytes() -> BytesIO | None:
    global RUKA_CACHE
    if RUKA_CACHE:
        return BytesIO(RUKA_CACHE)
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(RUKA_PIC, timeout=10) as r:
                if r.status == 200:
                    RUKA_CACHE = await r.read()
                    return BytesIO(RUKA_CACHE)
    except Exception:
        pass
    return None


async def _resolve_name(bot, uid: int) -> str:
    if uid in NAME_CACHE:
        return NAME_CACHE[uid]
    if db_n := await get_user_display_name(uid):
        NAME_CACHE[uid] = db_n
        return db_n
    try:
        ch = await bot.get_chat(uid)
        name = ch.full_name or ch.first_name or str(uid)
        NAME_CACHE[uid] = name
        return name
    except Exception:
        return f"User {str(uid)[-4:]}"


async def _slot_used(uid: int) -> tuple[str, int]:
    today = _today()
    raw = await get_bot_config(f"slot_day_{uid}", "")
    if raw.startswith(today + ":") and raw.split(":", 1)[1].isdigit():
        return today, int(raw.split(":", 1)[1])
    return today, 0


# ==============================================================================
# 1. /rank, /bal, /leaderboard
# ==============================================================================
@router.message(Command("rank", "level", prefix="/!"))
async def rank_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not is_real_user(t):
        return await message.reply("💢 Check a real user's rank!", parse_mode="HTML")
    NAME_CACHE[t.id] = t.full_name or t.first_name
    s, prof, pid = await get_user_stats(t.id), await get_profile(t.id), await get_partner(t.id)
    rk, stars, cur_p, span, pct = _rank_info(s["xp"])
    sp_name = await _resolve_name(message.bot, pid) if pid else "Single"
    pfp = None
    try:
        ph = await message.bot.get_user_profile_photos(t.id, limit=1)
        if ph.total_count > 0:
            f = await message.bot.get_file(ph.photos[0][-1].file_id)
            pfp = BytesIO()
            await message.bot.download_file(f.file_path, pfp)
            pfp.seek(0)
    except Exception:
        pass
    img = generate_4k_profile(t.first_name or "User", t.id, rank=rk, xp=s["xp"], gems=s["gems"], rep=s["rep"], wins=s["wins"], losses=s["losses"], gender=prof["gender"], spouse=sp_name, pfp_bytes=pfp)
    await message.reply_photo(
        BufferedInputFile(img.getvalue(), filename="rank.jpg"),
        caption=f"📊 <b>{html.escape(t.full_name)}</b>\n🏆 <code>{rk}</code> ({stars}★ • <code>+{stars * 3}% DMG</code>) | <code>{cur_p:,}/{span:,} XP</code> (<code>{pct}%</code>)\n💎 <code>{s['gems']:,}</code> • ⭐ <code>{s['rep']}</code> • ⚔️ <code>{s['wins']}W-{s['losses']}L</code>",
        parse_mode="HTML",
    )


async def _lb_text(bot, uid: int, mode: str) -> tuple[str, InlineKeyboardMarkup]:
    col = {"xp": "xp", "gems": "gems", "rep": "rep", "wins": "wins"}.get(mode, "xp")
    title = {"xp": "✨ Top XP", "gems": "💎 Richest", "rep": "⭐ Most Respected", "wins": "⚔️ Top Duelists"}[col]
    filt = "user_id > 0 AND user_id NOT IN (777000, 1087968824, 136817688)"
    pool = await get_pool()
    async with pool.acquire() as c:
        rows = await c.fetch(f"SELECT user_id, {col} FROM user_stats WHERE {filt} ORDER BY {col} DESC LIMIT 10")
        mr = await c.fetchval(f"SELECT COUNT(*) + 1 FROM user_stats WHERE {filt} AND {col} > COALESCE((SELECT {col} FROM user_stats WHERE user_id=$1), 0)", uid)
        mv = await c.fetchval(f"SELECT {col} FROM user_stats WHERE user_id=$1", uid) or 0
    names = await asyncio.gather(*[_resolve_name(bot, r["user_id"]) for r in rows])
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [f"🏆 <b>Leaderboard — {title}</b>\n"] + [f"{medals.get(i, f'<b>{i}.</b>')} {html.escape(nm[:22])} — <code>{r[col]:,}</code>" for i, (r, nm) in enumerate(zip(rows, names), 1)]
    lines.append(f"\n📍 <b>Your Rank:</b> <code>#{mr}</code> (<code>{mv:,}</code>)")
    btns = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✨ XP", callback_data="lg_lb_xp", style="success" if col == "xp" else "primary"), InlineKeyboardButton(text="💎 Gems", callback_data="lg_lb_gems", style="success" if col == "gems" else "primary")],
        [InlineKeyboardButton(text="⭐ Rep", callback_data="lg_lb_rep", style="success" if col == "rep" else "primary"), InlineKeyboardButton(text="⚔️ Wins", callback_data="lg_lb_wins", style="success" if col == "wins" else "primary")],
    ])
    return "\n".join(lines), btns


@router.message(Command("leaderboard", "lb", prefix="/!"))
async def leaderboard_cmd(message: Message):
    txt, btns = await _lb_text(message.bot, message.from_user.id, "xp")
    await message.reply(txt, reply_markup=btns, parse_mode="HTML")


@router.message(Command("bal", "balance", prefix="/!"))
async def balance_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if not is_real_user(t):
        return await message.reply("💢 Check a real user!", parse_mode="HTML")
    s, inv = await get_user_stats(t.id), await get_inventory(t.id)
    rk, stars, _, _, _ = _rank_info(s["xp"])
    _, su = await _slot_used(t.id)
    td = s["wins"] + s["losses"]
    wr = f"{round(s['wins'] / td * 100)}%" if td else "N/A"
    await message.reply(
        f"💰 <b>{html.escape(t.full_name)}</b>\n\n"
        f"💎 <b>Gems:</b> <code>{s['gems']:,}</code> (<i>Max 25%: {_max_25(s['gems'], 15000):,}</i>)\n"
        f"✨ <b>XP:</b> <code>{s['xp']:,}</code> (<i>{rk} {stars}★</i>)\n"
        f"⭐ <b>Rep:</b> <code>{s['rep']}</code> • 🎒 <b>Gear:</b> <code>{sum(inv.values())}</code> • 🎰 <b>Slots:</b> <code>{max(0, 10 - su)}/10</code>\n"
        f"⚔️ <b>Duels:</b> <code>{s['wins']}W-{s['losses']}L</code> (<i>WR: {wr}</i>)",
        parse_mode="HTML",
    )


# ==============================================================================
# 2. /daily, /gift, /bet (25% Wealth), /slot (10/Day + Real Reels)
# ==============================================================================
@router.message(Command("daily", prefix="/!"))
async def daily_cmd(message: Message):
    uid, now = message.from_user.id, time.time()
    s, inv = await get_user_stats(uid), await get_inventory(uid)
    diff = now - float(s.get("last_daily") or 0)
    if diff < 86400:
        h, m = divmod(int(86400 - diff) // 60, 60)
        return await message.reply(f"⏳ Already claimed! Back in <code>{h}h {m}m</code>~ 🌸", parse_mode="HTML")
    today = int(now // 86400)
    ld, st = map(int, (await get_bot_config(f"dstreak_{uid}", "0:0")).split(":"))
    st = (st + 1) if (today - ld == 1) else 1
    await set_bot_config(f"dstreak_{uid}", f"{today}:{st}")
    _, stars, _, _, _ = _rank_info(s["xp"])
    base, sb, rb, gb = random.randint(200, 320), min(140, (st - 1) * 20), stars * 20, (150 if inv.get("gold_ring") else 0)
    tot = base + sb + rb + gb
    await update_user_stats(uid, gems=tot, xp=45, daily_ts=now)
    await message.reply(
        f"🎁 <b>Daily Claimed!</b>\n💎 Base: <code>+{base}</code> • 🏆 Rank ({stars}★): <code>+{rb}</code> • 🔥 Streak (Day {st}): <code>+{sb}</code>"
        + (f" • 💍 Ring: <code>+{gb}</code>" if gb else "") + f"\n✨ <code>+45 XP</code>\n\n💰 <b>Total:</b> <code>+{tot:,} 💎</code>",
        parse_mode="HTML",
    )


@router.message(Command("gift", "give", prefix="/!"))
async def gift_gems_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("💸 Reply with <code>/gift &lt;amount&gt;</code>!", parse_mode="HTML")
    nums = [int(x) for x in message.text.split() if x.isdigit()]
    if not nums or nums[0] < 50:
        return await message.reply("💢 Minimum gift is <code>50 💎</code>!", parse_mode="HTML")
    amt, uid, tid = nums[0], message.from_user.id, message.reply_to_message.from_user.id
    if not is_real_user(message.reply_to_message.from_user) or uid == tid:
        return await message.reply("💢 You can only gift real users!", parse_mode="HTML")
    us = await get_user_stats(uid)
    if us["xp"] < 150:
        return await message.reply("🔒 Reach <code>150 XP</code> first to unlock <code>/gift</code>!", parse_mode="HTML")
    if us["gems"] < amt:
        return await message.reply("💢 Not enough Gems!", parse_mode="HTML")
    today = _today()
    rg = await get_bot_config(f"gift_day_{uid}", "")
    sent = int(rg.split(":")[1]) if rg.startswith(today + ":") else 0
    if sent + amt > 5000:
        return await message.reply(f"💢 Daily gift limit is <code>5,000 💎</code> (Left: <code>{max(0, 5000 - sent):,}</code>)!", parse_mode="HTML")
    await set_bot_config(f"gift_day_{uid}", f"{today}:{sent + amt}")
    is_fam = (await get_partner(uid) == tid) or any(f["relative_id"] == tid for f in await get_family(uid))
    tax = 0 if is_fam else max(1, int(amt * 0.05))
    rec = max(1, amt - tax)
    await update_user_stats(uid, gems=-amt)
    await update_user_stats(tid, gems=rec)
    await message.reply(f"💸 Sent <code>{rec:,} 💎</code> to <b>{html.escape(message.reply_to_message.from_user.full_name)}</b>! " + ("💝 <i>0% Family tax!</i>" if is_fam else f"<i>(5% tax: -{tax:,})</i>"), parse_mode="HTML")


async def _coinflip(uid: int, amt: int, pick: str) -> tuple[str, InlineKeyboardMarkup]:
    hl = LUCK_BUFF.get(uid, 0) > 0
    if hl: LUCK_BUFF[uid] -= 1
    won = random.random() < (0.58 if hl else 0.50)
    flip = pick if won else ("tails" if pick == "heads" else "heads")
    await update_user_stats(uid, gems=(amt if won else -amt))
    txt = f"🪙 Landed on <b>{flip.upper()}</b>!\n" + (f"🎉 <b>WON <code>+{amt:,} 💎</code>!</b>" if won else f"😭 <b>LOST <code>-{amt:,} 💎</code>!</b>")
    if hl: txt += f"\n🍀 <i>Lucky Charm ({LUCK_BUFF[uid]} left)</i>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"🔁 Bet {amt:,}", callback_data=f"lg_bet_{uid}_{amt}_{pick}", style="primary"),
        InlineKeyboardButton(text="⚡ Max 25%", callback_data=f"lg_bet_{uid}_0_{pick}", style="danger"),
    ]])
    return txt, kb


@router.message(Command("bet", prefix="/!"))
async def bet_cmd(message: Message):
    uid, now = message.from_user.id, time.time()
    if now - CASINO_CD.get(uid, 0) < 6:
        return await message.reply(f"⏳ Wait <code>{int(6 - (now - CASINO_CD[uid])) + 1}s</code>.", parse_mode="HTML")
    p, bal = message.text.split(), (await get_user_stats(uid))["gems"]
    if len(p) < 2:
        return await message.reply(f"🪙 Usage: <code>/bet &lt;amt|25%|max&gt; [h|t]</code>\n<i>Max 25% bet: <code>{_max_25(bal, 15000):,} 💎</code></i>", parse_mode="HTML")
    amt, err = _parse_bet(p[1], bal, 15000)
    if err: return await message.reply(err, parse_mode="HTML")
    if amt is None: return await message.reply("🪙 Usage: <code>/bet 200 h</code>", parse_mode="HTML")
    if len(p) < 3:
        return await message.reply(f"🪙 <b>Coin Flip: <code>{amt:,} 💎</code></b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🟡 Heads", callback_data=f"lg_bet_{uid}_{amt}_heads", style="primary"), InlineKeyboardButton(text="🔵 Tails", callback_data=f"lg_bet_{uid}_{amt}_tails", style="success")]]), parse_mode="HTML")
    pr = p[2].lower()
    if pr not in ("h", "head", "heads", "t", "tail", "tails"):
        return await message.reply("💢 Pick <code>h</code> or <code>t</code>!", parse_mode="HTML")
    CASINO_CD[uid] = now
    txt, kb = await _coinflip(uid, amt, "heads" if pr.startswith("h") else "tails")
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


async def _run_slot(msg: Message, uid: int, amt: int):
    if uid in SPIN_LOCK:
        return await msg.reply("⏳ Spin already running!", parse_mode="HTML")
    today, used = await _slot_used(uid)
    if used >= 10:
        return await msg.reply("🎰 <b>Daily Limit Reached!</b> You used all <code>10/10</code> slot spins today (resets <code>00:00 UTC</code>).", parse_mode="HTML")
    bal = (await get_user_stats(uid))["gems"]
    cap = _max_25(bal, 5000)
    if amt < 25 or amt > bal or amt > cap:
        return await msg.reply(f"💢 Slot bet must be <code>25</code> to <code>{max(0, cap):,} 💎</code> (25% wealth cap).", parse_mode="HTML")
    SPIN_LOCK.add(uid)
    try:
        await set_bot_config(f"slot_day_{uid}", f"{today}:{used + 1}")
        dice = await msg.reply_dice(emoji="🎰")
        await asyncio.sleep(2.1)
    finally:
        SPIN_LOCK.discard(uid)

    v = dice.dice.value - 1
    r1, r2, r3 = v & 3, (v >> 2) & 3, (v >> 4) & 3
    reels = f"{REEL_ICONS[r1]} | {REEL_ICONS[r2]} | {REEL_ICONS[r3]}"
    ln = f"\n🍀 <i>Lucky Charm ({LUCK_BUFF[uid] - 1} left)</i>" if LUCK_BUFF.get(uid, 0) > 0 else ""
    if ln: LUCK_BUFF[uid] -= 1
    if r1 == r2 == r3 == 3: win = amt * 6; await update_user_stats(uid, gems=win); res = f"👑 <b>777 MEGA JACKPOT! +{win:,} 💎 (6x)</b>"
    elif r1 == r2 == r3: win = int(amt * 3.5); await update_user_stats(uid, gems=win); res = f"🎰 <b>TRIPLE MATCH! +{win:,} 💎 (3.5x)</b>"
    elif (r1, r2, r3).count(3) == 2: win = int(amt * 1.8); await update_user_stats(uid, gems=win); res = f"✨ <b>DOUBLE 7s! +{win:,} 💎 (1.8x)</b>"
    elif r1 == r2 or r2 == r3 or r1 == r3: win = max(1, int(amt * 1.2)); await update_user_stats(uid, gems=win); res = f"✨ <b>PAIR WIN! +{win:,} 💎 (1.2x)</b>"
    else: await update_user_stats(uid, gems=-amt); res = f"💨 <b>No match! -{amt:,} 💎</b>"
    rem = 10 - (used + 1)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"🎰 Spin Again ({rem}/10 left)", callback_data=f"lg_slot_{uid}_{amt}", style="primary")]]) if rem > 0 else None
    await msg.reply(f"🎰 <b>[ {reels} ]</b>\n{res}{ln}\n<i>Spins left today: <code>{rem}/10</code></i>", reply_markup=kb, parse_mode="HTML")


@router.message(Command("slot", prefix="/!"))
async def slot_cmd(message: Message):
    uid, now = message.from_user.id, time.time()
    if now - CASINO_CD.get(uid, 0) < 5:
        return await message.reply("⏳ Wait a few seconds before spinning again!", parse_mode="HTML")
    p, bal = message.text.split(), (await get_user_stats(uid))["gems"]
    if len(p) < 2:
        _, u = await _slot_used(uid)
        return await message.reply(f"🎰 Usage: <code>/slot &lt;amt|25%|max&gt;</code>\n<i>Max 25% bet: <code>{_max_25(bal, 5000):,} 💎</code> • Spins left: <code>{max(0, 10 - u)}/10</code></i>", parse_mode="HTML")
    amt, err = _parse_bet(p[1], bal, 5000)
    if err: return await message.reply(err, parse_mode="HTML")
    if amt is None: return await message.reply("🎰 Usage: <code>/slot 100</code> or <code>/slot 25%</code>", parse_mode="HTML")
    CASINO_CD[uid] = now
    await _run_slot(message, uid, amt)


# ==============================================================================
# 3. 2-TAB SHOP, /inv, /use, /sell
# ==============================================================================
def _shop_ui(tab: str, gems: int, inv: dict[str, int]) -> tuple[str, InlineKeyboardMarkup]:
    deals, flash, rem = _get_15h_deals()
    h, m = divmod(rem // 60, 60)
    if tab == "feat": items, hdr = deals, f"🔥 <b>15h Flash Deals</b> (<i>{h}h {m}m left</i>)"
    elif tab == "combat": items, hdr = [dict(i, price=_item_price(i["key"])) for i in ALL_ITEMS if i["cat"] == "combat"], "⚔️ <b>Combat &amp; Raid Gear</b>"
    else: items, hdr = [dict(i, price=_item_price(i["key"])) for i in ALL_ITEMS if i["cat"] == "util"], "🧪 <b>Utility &amp; Boosters</b>"

    lines, btns = [hdr, f"💎 <b>Balance:</b> <code>{gems:,}</code>\n"], []
    for it in items:
        tag = " 🔥" if it["key"] in flash and tab != "feat" else ""
        lines.append(f"• <b>{it['name']}{tag}</b> — <code>{it['price']:,} 💎</code> (<i>Owned: {inv.get(it['key'], 0)}</i>)\n  <i>{it['desc']}</i>")
        btns.append([InlineKeyboardButton(text=f"🛒 {it['name'].replace(' (-20%)', '')} ({it['price']:,} 💎)", callback_data=f"lg_buy_{tab}_{it['key']}", style="success" if gems >= it["price"] else "danger")])
    btns.append([
        InlineKeyboardButton(text="🔥 Featured", callback_data="lg_shop_feat", style="success" if tab == "feat" else "primary"),
        InlineKeyboardButton(text="⚔️ Combat", callback_data="lg_shop_combat", style="success" if tab == "combat" else "primary"),
        InlineKeyboardButton(text="🧪 Boosts", callback_data="lg_shop_util", style="success" if tab == "util" else "primary"),
    ])
    return "\n".join(lines)[:1024], InlineKeyboardMarkup(inline_keyboard=btns)


@router.message(Command("shop", prefix="/!"))
async def shop_cmd(message: Message):
    uid = message.from_user.id
    s, inv = await get_user_stats(uid), await get_inventory(uid)
    deals, _, rem = _get_15h_deals()
    h, m = divmod(rem // 60, 60)
    img = generate_shop_banner(s["gems"], deals, f"{h}h {m}m", await _ruka_bytes())
    cap, kb = _shop_ui("feat", s["gems"], inv)
    await message.reply_photo(BufferedInputFile(img.getvalue(), filename="shop.jpg"), caption=cap, reply_markup=kb, parse_mode="HTML")


async def _use_item(uid: int, key: str) -> str:
    if (await get_inventory(uid)).get(key, 0) <= 0:
        return "💢 You don't own that item!"
    if key == "energy":
        await add_inventory_item(uid, "energy", -1); await update_user_stats(uid, xp=150)
        return "⚡ Drank Energy Drink! +150 XP!"
    if key == "lucky_charm":
        await add_inventory_item(uid, "lucky_charm", -1); LUCK_BUFF[uid] = LUCK_BUFF.get(uid, 0) + 3
        return f"🍀 Lucky Charm active ({LUCK_BUFF[uid]} plays left)!"
    if key == "xp_boost":
        await add_inventory_item(uid, "xp_boost", -1); XP_BOOST[uid] = max(time.time(), XP_BOOST.get(uid, 0)) + 1800
        return "🔥 2x XP Scroll active for 30 minutes!"
    return "🛡️ Passive gear applies automatically in Duels, Bosses, /rob & /daily!"


@router.message(Command("inv", "inventory", prefix="/!"))
async def inv_cmd(message: Message):
    uid = message.from_user.id
    inv = await get_inventory(uid)
    if not inv:
        return await message.reply("🎒 Your bag is empty! Visit <code>/shop</code>~ 🌸", parse_mode="HTML")
    lines, btns = ["🎒 <b>Your Gear &amp; Inventory:</b>\n"], []
    for k, q in inv.items():
        if k in ITEM_MAP:
            lines.append(f"• <b>{ITEM_MAP[k]['name']}</b> <code>x{q}</code> — <i>{ITEM_MAP[k]['desc']}</i>")
            if k in ("energy", "lucky_charm", "xp_boost"):
                btns.append([InlineKeyboardButton(text=f"⚡ Use {ITEM_MAP[k]['name']}", callback_data=f"lg_use_{uid}_{k}", style="success")])
    lines.append("\n<i>Tip: Sell spares with <code>/sell &lt;item&gt; [qty]</code> for 50% value!</i>")
    await message.reply("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns) if btns else None, parse_mode="HTML")


@router.message(Command("use", "sell", prefix="/!"))
async def use_sell_cmd(message: Message):
    cmd, uid = _cmd(message), message.from_user.id
    p = message.text.split()
    if len(p) < 2:
        return await message.reply(f"Usage: <code>/{cmd} &lt;item_name&gt;</code>", parse_mode="HTML")
    q = p[1].lower()
    key = next((k for k, v in ITEM_MAP.items() if q in k or q in v["name"].lower()), None)
    if not key:
        return await message.reply("💢 Item not found!", parse_mode="HTML")
    if cmd == "use":
        return await message.reply(html.escape(await _use_item(uid, key)), parse_mode="HTML")
    qty = int(p[2]) if len(p) > 2 and p[2].isdigit() and int(p[2]) > 0 else 1
    owned = (await get_inventory(uid)).get(key, 0)
    if owned < qty:
        return await message.reply(f"💢 You only own <code>{owned}x {ITEM_MAP[key]['name']}</code>!", parse_mode="HTML")
    refund = (ITEM_MAP[key]["price"] // 2) * qty
    await add_inventory_item(uid, key, -qty)
    await update_user_stats(uid, gems=refund)
    await message.reply(f"💰 Sold <code>{qty}x {ITEM_MAP[key]['name']}</code> for <code>+{refund:,} 💎</code>!", parse_mode="HTML")


# ==============================================================================
# 4. TACTICAL PVP /duel & HARDCORE MULTI-PHASE /boss (Real DEF, Pen, Fatalities)
# ==============================================================================
def _duel_view(d: dict) -> tuple[str, InlineKeyboardMarkup]:
    p1, p2 = d["p1"], d["p2"]
    def _st(u):
        parts = []
        if d["guard"][u]: parts.append("🛡️Guard")
        if d["bleed"][u]: parts.append(f"🩸Bleed({d['bleed'][u]})")
        return (" [" + " ".join(parts) + "]") if parts else ""
    en1 = "⚡" * d["en"][p1] + "▫️" * (4 - d["en"][p1])
    en2 = "⚡" * d["en"][p2] + "▫️" * (4 - d["en"][p2])
    pot = f"💰 Pot: <code>{d['bet'] * 2:,} 💎</code>" if d["bet"] else "🌸 Friendly"
    logs = "\n".join(f"• {html.escape(x)}" for x in d["logs"][-2:])
    turn_n = d["n1"] if d["turn"] == p1 else d["n2"]
    txt = (
        f"⚔️ <b>DUEL ARENA</b> — {pot}\n\n"
        f"<b>{html.escape(d['n1'])}</b>{_st(p1)}\n{_bar(d['hp'][p1], d['max'][p1])} <code>{d['hp'][p1]}/{d['max'][p1]} HP</code> | {en1}\n\n"
        f"<b>{html.escape(d['n2'])}</b>{_st(p2)}\n{_bar(d['hp'][p2], d['max'][p2])} <code>{d['hp'][p2]}/{d['max'][p2]} HP</code> | {en2}\n\n"
        f"<blockquote>{logs}</blockquote>\n\n👉 <b>Turn:</b> {html.escape(turn_n)}"
    )
    did = d["id"]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Strike (+1⚡)", callback_data=f"lg_duel_mv_{did}_strike", style="danger"), InlineKeyboardButton(text="💥 Ultimate (2⚡)", callback_data=f"lg_duel_mv_{did}_ult", style="primary")],
        [InlineKeyboardButton(text="🛡️ Guard", callback_data=f"lg_duel_mv_{did}_guard", style="success"), InlineKeyboardButton(text="🎒 Item", callback_data=f"lg_duel_mv_{did}_item", style="primary")],
        [InlineKeyboardButton(text="⏱️ Claim AFK", callback_data=f"lg_duel_to_{did}", style="primary"), InlineKeyboardButton(text="🏳️ Surrender", callback_data=f"lg_duel_ff_{did}", style="danger")],
    ])
    return txt, kb


@router.message(Command("duel", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def duel_cmd(message: Message):
    now = time.time()
    for k in [k for k, v in ACTIVE_DUELS.items() if now - v["ts"] > (900 if v["started"] else 120)]:
        ACTIVE_DUELS.pop(k, None)
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("⚔️ Reply to a player with <code>/duel [bet]</code>!", parse_mode="HTML")
    p1, p2 = message.from_user, message.reply_to_message.from_user
    if not is_real_user(p2) or p1.id == p2.id:
        return await message.reply("💢 Challenge a real member!", parse_mode="HTML")
    if any(d["started"] and (p1.id in (d["p1"], d["p2"]) or p2.id in (d["p1"], d["p2"])) for d in ACTIVE_DUELS.values()):
        return await message.reply("⏳ One of you is already fighting!", parse_mode="HTML")
    p, bet = message.text.split(), 0
    if len(p) > 1:
        b = int(p[1]) if p[1].isdigit() else None
        if b is None or b < 25 or b > 25000:
            return await message.reply("💢 Duel bet must be <code>25</code>–<code>25,000 💎</code>!", parse_mode="HTML")
        bet = b
        if (await get_user_stats(p1.id))["gems"] < bet or (await get_user_stats(p2.id))["gems"] < bet:
            return await message.reply(f"💢 Both players need <code>{bet:,} 💎</code>!", parse_mode="HTML")
    did = str(random.randint(10000, 99999))
    ACTIVE_DUELS[did] = {"id": did, "p1": p1.id, "n1": p1.first_name or "P1", "p2": p2.id, "n2": p2.first_name or "P2", "bet": bet, "started": False, "ts": now}
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚔️ Accept", callback_data=f"lg_duel_acc_{did}", style="success"),
        InlineKeyboardButton(text="🏃 Decline", callback_data=f"lg_duel_dec_{did}", style="danger"),
    ]])
    await message.reply(f"⚔️ <b>{html.escape(p1.full_name)}</b> challenges <b>{html.escape(p2.full_name)}</b>!" + (f" (Bet: <code>{bet:,} 💎</code>)" if bet else " (Friendly)"), reply_markup=kb, parse_mode="HTML")


def _boss_view(b: dict) -> tuple[str, InlineKeyboardMarkup]:
    hp, mx = b["hp"], b["max"]
    pct = hp / max(1, mx)
    phase, def_pct = ("💢 P3: DOMAIN", int((b["def"] + 0.12) * 100)) if pct <= 0.30 else (("⚡ P2: AWAKENED", int((b["def"] + 0.06) * 100)) if pct <= 0.65 else ("🔥 P1", int(b["def"] * 100)))
    rem_m = max(0, int((b["expires"] - time.time()) // 60))
    alive = sum(1 for r in b["raiders"].values() if not r["dead"])
    dead = sum(1 for r in b["raiders"].values() if r["dead"])
    st_msg = {"shield": "🛡️ <b>Barrier!</b> (🔥 Burst to shatter)\n", "reflect": "🩸 <b>Counter Stance!</b> (🛡️ Guard!)\n", "dodge": "👁️ <b>Mirage Veil!</b> (Light hits miss)\n"}.get(b["state"], "")
    top3 = sorted(b["dmg_log"].items(), key=lambda x: x[1][1], reverse=True)[:3]
    board = " | ".join(f"{html.escape(n)}: <code>{d:,}</code>" for _, (n, d) in top3) or "None yet"
    txt = (
        f"👹 <b>RAID: {html.escape(b['name'].upper())}</b>\n<i>{b['title']}</i> • <b>{phase}</b> (DEF <code>{def_pct}%</code>) • ⏱️ <code>{rem_m}m</code>\n\n"
        f"{_bar(hp, mx, 10)} <code>{hp:,} / {mx:,} HP</code>\n"
        f"💢 <b>Rage:</b> <code>{b['rage']}%</code> • 🔥 <b>Combo:</b> <code>+{b['combo'] * 4}%</code> • 👥 <b>Alive:</b> <code>{alive}</code> 💀<code>{dead}</code>\n"
        f"{st_msg}\n<blockquote>{html.escape(b['last_log'])}</blockquote>\n🏆 <b>Top DPS (≥350 for Loot):</b> {board}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Strike (8s)", callback_data="lg_boss_strike", style="danger"), InlineKeyboardButton(text="🔥 Burst (20s)", callback_data="lg_boss_burst", style="primary")],
        [InlineKeyboardButton(text="🛡️ Guard & Heal (12s)", callback_data="lg_boss_guard", style="success"), InlineKeyboardButton(text="🧪 Potion / Revive", callback_data="lg_boss_pot", style="primary")],
    ])
    return txt, kb


@router.message(Command("boss", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def spawn_boss(message: Message):
    cid, now = message.chat.id, time.time()
    if cid in ACTIVE_BOSS:
        b = ACTIVE_BOSS[cid]
        if now < b["expires"]:
            return await message.reply(f"👹 <b>{html.escape(b['name'])}</b> is active! (<code>{b['hp']:,}/{b['max']:,} HP</code>)", parse_mode="HTML")
        ACTIVE_BOSS.pop(cid, None)

    today = _today()
    raw = await get_bot_config(f"boss_day_{cid}", "")
    parts = raw.split(":") if raw.startswith(today + ":") else [today, "0", "0"]
    cnt, last_ts = int(parts[1]), float(parts[2])
    if cnt >= 2:
        return await message.reply("⏳ This group already fought <code>2/2</code> Raid Bosses today (resets <code>00:00 UTC</code>)!", parse_mode="HTML")
    if cnt == 1 and now - last_ts < 10800:
        h, m = divmod(int(10800 - (now - last_ts)) // 60, 60)
        return await message.reply(f"⏳ Next Raid Boss summon available in <code>{h}h {m}m</code>!", parse_mode="HTML")

    await set_bot_config(f"boss_day_{cid}", f"{today}:{cnt + 1}:{int(now)}")
    name = random.choice(list(BOSS_ROSTER.keys()))
    info = BOSS_ROSTER[name]
    ACTIVE_BOSS[cid] = {
        "name": name, "title": info["title"], "hp": info["hp"], "max": info["hp"], "def": info["def"],
        "rage": 0, "state": None, "combo": 0, "dmg_log": {}, "raiders": {},
        "expires": now + 1200, "last_log": "The Raid Boss emerged! If your Raid HP hits 0, you fall permanently!",
    }
    txt, kb = _boss_view(ACTIVE_BOSS[cid])
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


# ==============================================================================
# 5. MINI-GAMES (25% Cap + 10s CD + 5/Day Free Win Cap)
# ==============================================================================
@router.message(Command("rps", "trivia", "guess", "dart", "basket", "bowl", prefix="/!"))
async def mini_games(message: Message):
    cmd, uid, now = _cmd(message), message.from_user.id, time.time()
    if cmd in ("dart", "basket", "bowl"):
        return await message.reply_dice(emoji={"dart": "🎯", "basket": "🏀", "bowl": "🎳"}[cmd])
    if now - CASINO_CD.get(uid, 0) < 10:
        return await message.reply("⏳ Wait a moment before starting another game!", parse_mode="HTML")
    CASINO_CD[uid] = now
    p, bet = message.text.split(), 0
    if cmd in ("rps", "guess") and len(p) > 1:
        bet, err = _parse_bet(p[1], (await get_user_stats(uid))["gems"], 2500)
        if err: return await message.reply(err, parse_mode="HTML")
        if bet is None: return await message.reply(f"Usage: <code>/{cmd} [amt|25%]</code>", parse_mode="HTML")
    if cmd == "rps":
        tag = f" (<code>{bet:,} 💎</code>)" if bet else ""
        return await message.reply(f"🎮 <b>Rock, Paper, Scissors!</b>{tag}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🪨 Rock", callback_data=f"lg_rps_{uid}_{bet}_rock", style="primary"), InlineKeyboardButton(text="📄 Paper", callback_data=f"lg_rps_{uid}_{bet}_paper", style="success"), InlineKeyboardButton(text="✂️ Scissors", callback_data=f"lg_rps_{uid}_{bet}_scissors", style="danger")]]), parse_mode="HTML")
    if cmd == "guess":
        sec = random.randint(1, 5)
        tag = f" (<code>{bet:,} 💎</code> → 3x)" if bet else ""
        return await message.reply(f"🔢 <b>Guess (1–5)!</b>{tag}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=str(n), callback_data=f"lg_guess_{uid}_{bet}_{sec}_{n}", style="primary") for n in range(1, 6)]]), parse_mode="HTML")

    q, opts, cor = None, None, 0
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://opentdb.com/api.php?amount=1&category=31&type=multiple", timeout=6) as r:
                d = await r.json()
                if d.get("results"):
                    it = d["results"][0]; q = html.escape(html.unescape(it["question"])); ans = html.escape(html.unescape(it["correct_answer"]))
                    opts = [html.escape(html.unescape(x)) for x in it["incorrect_answers"]] + [ans]; random.shuffle(opts); cor = opts.index(ans)
    except Exception:
        pass
    if not q:
        qr, oraw, cor = random.choice(FALLBACK_TRIVIA)
        q, opts = html.escape(qr), [html.escape(o) for o in oraw]
    tid = str(random.randint(10000, 99999))
    LIVE_TRIVIA[tid] = (uid, opts, cor, now)
    await message.reply(f"🧠 <b>Anime Trivia!</b>\n\n<blockquote>{q}</blockquote>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=o, callback_data=f"lg_triv_{tid}_{i}", style="primary")] for i, o in enumerate(opts)]), parse_mode="HTML")


# ==============================================================================
# 6. CALLBACKS
# ==============================================================================
def _free_mini_reward(uid: int) -> bool:
    today = _today()
    cur = MINI_DAY.get(uid, [today, 0])
    if cur[0] != today: cur = [today, 0]
    if cur[1] >= 5: return False
    cur[1] += 1; MINI_DAY[uid] = cur; return True


@router.callback_query(F.data.startswith("lg_"))
async def games_cb(query: CallbackQuery):
    d, uid, now = query.data, query.from_user.id, time.time()
    NAME_CACHE[uid] = query.from_user.full_name or query.from_user.first_name

    if d.startswith("lg_lb_"):
        txt, btns = await _lb_text(query.bot, uid, d.split("_")[2])
        try: await query.message.edit_text(txt, reply_markup=btns, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer()

    if d.startswith("lg_bet_"):
        _, _, os_s, amt_s, pick = d.split("_")
        if uid != int(os_s): return await query.answer("❌ Not your bet!", show_alert=True)
        if now - CASINO_CD.get(uid, 0) < 5: return await query.answer("⏳ Wait a few seconds!", show_alert=True)
        bal = (await get_user_stats(uid))["gems"]
        amt = _max_25(bal, 15000) if int(amt_s) == 0 else int(amt_s)
        if amt < 25 or amt > _max_25(bal, 15000): return await query.answer("💢 Exceeds 25% of your wealth!", show_alert=True)
        CASINO_CD[uid] = now
        txt, kb = await _coinflip(uid, amt, pick)
        try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer()

    if d.startswith("lg_slot_"):
        _, _, os_s, amt_s = d.split("_")
        if uid != int(os_s): return await query.answer("❌ Not your slot!", show_alert=True)
        try: await query.message.edit_reply_markup(reply_markup=None)
        except Exception: pass
        await query.answer("🎰 Spinning...")
        return await _run_slot(query.message, uid, int(amt_s))

    if d.startswith("lg_shop_"):
        s, inv = await get_user_stats(uid), await get_inventory(uid)
        cap, kb = _shop_ui(d.split("_")[2], s["gems"], inv)
        try: await query.message.edit_caption(caption=cap, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer()

    if d.startswith("lg_buy_"):
        _, _, tab, key = d.split("_", 3)
        price = _item_price(key)
        if (await get_user_stats(uid))["gems"] < price: return await query.answer(f"💢 Need {price:,} 💎!", show_alert=True)
        await update_user_stats(uid, gems=-price); await add_inventory_item(uid, key, 1)
        s2, inv2 = await get_user_stats(uid), await get_inventory(uid)
        cap, kb = _shop_ui(tab, s2["gems"], inv2)
        try: await query.message.edit_caption(caption=cap, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer(f"✅ Bought {ITEM_MAP[key]['name']}!", show_alert=True)

    if d.startswith("lg_use_"):
        _, _, os_s, key = d.split("_", 3)
        if uid != int(os_s): return await query.answer("❌ Not yours!", show_alert=True)
        return await query.answer(await _use_item(uid, key), show_alert=True)

    if d.startswith("lg_duel_"):
        parts = d.split("_"); act, did = parts[2], parts[3]
        duel = ACTIVE_DUELS.get(did)
        if not duel: return await query.answer("⌛ Duel expired!", show_alert=True)
        if act == "dec":
            if uid not in (duel["p1"], duel["p2"]): return await query.answer("❌ Not your duel!", show_alert=True)
            ACTIVE_DUELS.pop(did, None); await query.message.edit_text("🏃 Duel declined.", parse_mode="HTML"); return await query.answer()
        if act == "acc":
            if uid != duel["p2"]: return await query.answer("❌ Only challenged player can accept!", show_alert=True)
            if duel["started"]: return await query.answer("Already started!")
            bet = duel["bet"]
            if bet > 0:
                if (await get_user_stats(duel["p1"]))["gems"] < bet or (await get_user_stats(duel["p2"]))["gems"] < bet:
                    ACTIVE_DUELS.pop(did, None); await query.message.edit_text("💢 Cancelled—insufficient Gems!", parse_mode="HTML"); return await query.answer()
                await update_user_stats(duel["p1"], gems=-bet); await update_user_stats(duel["p2"], gems=-bet)
            i1, i2 = await get_inventory(duel["p1"]), await get_inventory(duel["p2"])
            s1, s2 = await get_user_stats(duel["p1"]), await get_user_stats(duel["p2"])
            st1, st2 = _rank_info(s1["xp"])[1], _rank_info(s2["xp"])[1]
            h1, h2 = 100 + (25 if i1.get("armor") else 0), 100 + (25 if i2.get("armor") else 0)
            duel.update({
                "started": True, "turn": duel["p1"], "turns": 0, "ts": now, "ed_used": set(),
                "max": {duel["p1"]: h1, duel["p2"]: h2}, "hp": {duel["p1"]: h1, duel["p2"]: h2},
                "en": {duel["p1"]: 1, duel["p2"]: 1}, "guard": {duel["p1"]: False, duel["p2"]: False}, "bleed": {duel["p1"]: 0, duel["p2"]: 0},
                "atk": {duel["p1"]: (25 if i1.get("demon_blade") else (15 if i1.get("katana") else 0)) + st1 * 2,
                        duel["p2"]: (25 if i2.get("demon_blade") else (15 if i2.get("katana") else 0)) + st2 * 2},
                "logs": ["Duel started! Rank & gear perks active."],
            })
            txt, kb = _duel_view(duel); await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML"); return await query.answer("⚔️ Fight!")
        if act == "to":
            if uid not in (duel["p1"], duel["p2"]) or uid == duel["turn"]: return await query.answer("⏳ Only waiting player can claim!", show_alert=True)
            if now - duel["ts"] < 60: return await query.answer(f"⏳ Wait {int(60 - (now - duel['ts']))}s!", show_alert=True)
            ACTIVE_DUELS.pop(did, None); opp = duel["p1"] if uid == duel["p2"] else duel["p2"]
            prize = (duel["bet"] * 2 - (int(duel["bet"] * 0.1) if duel["bet"] >= 500 else 0)) if duel["bet"] else 30
            await update_user_stats(uid, gems=prize, xp=20, wins=1); await update_user_stats(opp, losses=1)
            winner_n = duel["n1"] if uid == duel["p1"] else duel["n2"]
            await query.message.edit_text(f"⏱️ <b>{html.escape(winner_n)} WINS BY TIMEOUT!</b> (+<code>{prize:,} 💎</code>)", parse_mode="HTML"); return await query.answer()
        if act == "ff":
            if uid not in (duel["p1"], duel["p2"]): return await query.answer("❌ Not yours!", show_alert=True)
            ACTIVE_DUELS.pop(did, None); wid = duel["p2"] if uid == duel["p1"] else duel["p1"]
            prize = (duel["bet"] * 2 - (int(duel["bet"] * 0.1) if duel["bet"] >= 500 else 0)) if duel["bet"] else 0
            if prize: await update_user_stats(wid, gems=prize, wins=1); await update_user_stats(uid, losses=1)
            wn = duel["n2"] if uid == duel["p1"] else duel["n1"]
            await query.message.edit_text(f"🏳️ <b>Forfeit!</b> Winner: <b>{html.escape(wn)}</b>" + (f" (+<code>{prize:,} 💎</code>)" if prize else ""), parse_mode="HTML"); return await query.answer()
        if act == "mv":
            mv = parts[4]
            if uid != duel["turn"]: return await query.answer("⏳ Not your turn!", show_alert=True)
            opp = duel["p2"] if uid == duel["p1"] else duel["p1"]
            un, on = (duel["n1"], duel["n2"]) if uid == duel["p1"] else (duel["n2"], duel["n1"])
            if mv == "ult" and duel["en"][uid] < 2: return await query.answer("⚡ Need 2 Energy!", show_alert=True)
            if mv == "item":
                inv = await get_inventory(uid)
                if inv.get("energy", 0) > 0 and uid not in duel["ed_used"]:
                    duel["ed_used"].add(uid); await add_inventory_item(uid, "energy", -1)
                    duel["hp"][uid] = min(duel["max"][uid], duel["hp"][uid] + 30); duel["en"][uid] = min(4, duel["en"][uid] + 2)
                    duel["logs"].append(f"⚡ {un} used Energy Drink (+30 HP, +2⚡)!")
                elif inv.get("smoke_bomb", 0) > 0 and duel["bet"] > 0:
                    await add_inventory_item(uid, "smoke_bomb", -1); ACTIVE_DUELS.pop(did, None)
                    ref = duel["bet"] // 2; await update_user_stats(uid, gems=ref); await update_user_stats(opp, gems=duel["bet"] * 2 - ref)
                    await query.message.edit_text(f"💣 <b>{html.escape(un)} escaped!</b> Refunded <code>{ref:,} 💎</code>.", parse_mode="HTML"); return await query.answer("💣 Escaped!")
                else: return await query.answer("🎒 No usable item (1 Energy Drink max per duel)!", show_alert=True)
            elif mv == "guard":
                duel["guard"][uid] = True; duel["hp"][uid] = min(duel["max"][uid], duel["hp"][uid] + 12); duel["en"][uid] = min(4, duel["en"][uid] + 1)
                duel["logs"].append(f"🛡️ {un} guarded (+12 HP, +1⚡)!")
            else:
                if mv == "strike":
                    dmg = random.randint(18, 30) + duel["atk"][uid]; duel["en"][uid] = min(4, duel["en"][uid] + 1)
                    crit = random.random() < 0.18; dmg = int(dmg * 1.5) if crit else dmg; tag = "💥 CRIT! " if crit else "⚔️ "
                else:
                    duel["en"][uid] -= 2; dmg = random.randint(34, 52) + duel["atk"][uid]; duel["bleed"][opp] = 2; tag = "🔥 ULT! "
                if duel["guard"][opp]:
                    duel["guard"][opp] = False
                    if mv == "ult":
                        ref = int(dmg * 0.35); dmg = max(8, dmg // 2); duel["hp"][uid] = max(1, duel["hp"][uid] - ref)
                        duel["logs"].append(f"🛡️ {on} countered {ref} DMG!")
                    else: dmg = max(5, dmg // 2)
                duel["hp"][opp] = max(0, duel["hp"][opp] - dmg); duel["logs"].append(f"{tag}{un} hit {on} for {dmg}!")
            if duel["hp"][opp] > 0 and duel["bleed"][opp] > 0:
                duel["bleed"][opp] -= 1; duel["hp"][opp] = max(0, duel["hp"][opp] - 8); duel["logs"].append(f"🩸 {on} bled 8 DMG!")
            duel["turns"] += 1; duel["ts"] = now
            if duel["hp"][opp] == 0:
                ACTIVE_DUELS.pop(did, None); bet = duel["bet"]
                if bet > 0:
                    fee = int(bet * 2 * 0.05) if bet >= 500 else 0
                    prize = bet * 2 - fee
                    xp_g = 50 if XP_BOOST.get(uid, 0) > now else 25
                    await update_user_stats(uid, gems=prize, xp=xp_g, wins=1); await update_user_stats(opp, losses=1)
                    rtxt = f"💎 Won: <code>+{prize:,}</code>" + (f" (<i>-{fee} fee</i>)" if fee else "") + f" • ✨ <code>+{xp_g} XP</code>"
                else:
                    today = _today(); fd = FREE_DUEL_DAY.get(uid, [today, 0])
                    if fd[0] != today: fd = [today, 0]
                    if duel["turns"] >= 3 and now - FREE_DUEL_CD.get(uid, 0) >= 300 and fd[1] < 6:
                        FREE_DUEL_CD[uid] = now; fd[1] += 1; FREE_DUEL_DAY[uid] = fd
                        await update_user_stats(uid, gems=40, xp=25, wins=1); await update_user_stats(opp, losses=1)
                        rtxt = f"💎 <code>+40</code> • ✨ <code>+25 XP</code> (<i>{fd[1]}/6 daily</i>)"
                    else:
                        await update_user_stats(uid, wins=1); await update_user_stats(opp, losses=1); rtxt = "🌸 Friendly Win!"
                await query.message.edit_text(f"🏆 <b>{html.escape(un)} WINS!</b>\n\n<blockquote>{html.escape(duel['logs'][-1])}</blockquote>\n{rtxt}", parse_mode="HTML"); return await query.answer("🏆 Victory!")
            duel["turn"] = opp; txt, kb = _duel_view(duel); await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML"); return await query.answer()

    if d.startswith("lg_boss_"):
        act, cid = d.split("_")[2], query.message.chat.id
        boss = ACTIVE_BOSS.get(cid)
        if not boss or now >= boss["expires"]:
            ACTIVE_BOSS.pop(cid, None)
            try: await query.message.edit_text("💨 <b>The Raid Boss escaped!</b> (Time limit expired—0 loot.)", parse_mode="HTML")
            except Exception: pass
            return await query.answer("💨 Boss escaped!", show_alert=True)

        inv, s = await get_inventory(uid), await get_user_stats(uid)
        _, stars, _, _, _ = _rank_info(s["xp"])
        max_rhp = 100 + (35 if inv.get("armor") else 0)
        un = query.from_user.first_name or "Hero"
        raider = boss["raiders"].setdefault(uid, {"hp": max_rhp, "max": max_rhp, "guard": False, "burn": 0, "dead": False, "revived": False, "name": un})
        raider["name"] = un
        if len(boss["raiders"]) > 3 and len(boss["raiders"]) > boss.get("scaled", 3):
            boss["scaled"] = len(boss["raiders"]); boss["hp"] += 750; boss["max"] += 750

        if act == "pot":
            if raider["dead"]:
                if raider["revived"]: return await query.answer("💀 Already used your 1 Revive in this raid!", show_alert=True)
                if inv.get("revive", 0) <= 0: return await query.answer("💀 You are dead! Need a Revive Potion from /shop.", show_alert=True)
                await add_inventory_item(uid, "revive", -1); raider["dead"] = False; raider["revived"] = True; raider["hp"] = max_rhp
                boss["last_log"] = f"🧪 {un} used a Revive Potion and rejoined the fight!"
                txt, kb = _boss_view(boss)
                try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
                except TelegramBadRequest: pass
                return await query.answer("🧪 Revived!", show_alert=True)
            if inv.get("energy", 0) > 0:
                await add_inventory_item(uid, "energy", -1); raider["hp"] = min(max_rhp, raider["hp"] + 45); raider["burn"] = 0; BOSS_CD[(cid, uid)] = 0
                return await query.answer("⚡ +45 Raid HP, Burn cleared & CD reset!", show_alert=True)
            return await query.answer("🧪 Need an Energy Drink!", show_alert=True)

        if raider["dead"]:
            return await query.answer("💀 You died in this raid and cannot attack! (Use 🧪 Revive Potion if unused)", show_alert=True)
        cd = BOSS_CD.get((cid, uid), 0)
        if now < cd: return await query.answer(f"⏳ Cooldown: {int(cd - now)}s!", show_alert=True)

        if act == "guard":
            BOSS_CD[(cid, uid)] = now + 12; raider["guard"] = True; raider["hp"] = min(max_rhp, raider["hp"] + 25)
            boss["combo"] = min(11, boss["combo"] + 2); boss["last_log"] = f"🛡️ {un} raised Guard (+25 HP, Combo +{boss['combo'] * 4}%)!"
            txt, kb = _boss_view(boss)
            try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
            except TelegramBadRequest: pass
            return await query.answer(f"🛡️ Guarded! HP: {raider['hp']}/{max_rhp}")

        # Hardcore Damage + Armor Mitigation + Penetration + Crit Math
        is_b = act == "burst"
        raw = random.randint(135, 210) if is_b else random.randint(55, 95)
        gb = 95 if inv.get("demon_blade") else (55 if inv.get("katana") else 0)
        pen = (0.25 if inv.get("demon_blade") else (0.10 if inv.get("katana") else 0.0)) + (0.45 if is_b else 0.0)
        hp_pct = boss["hp"] / max(1, boss["max"])
        phase_def = boss["def"] + (0.12 if hp_pct <= 0.30 else (0.06 if hp_pct <= 0.65 else 0.0))
        eff_def = max(0.0, phase_def * (1.0 - min(0.95, pen)))
        crit = random.random() < (0.15 + stars * 0.01)
        mult = (1.0 + stars * 0.03 + boss["combo"] * 0.04) * (1.65 if crit else 1.0)
        dmg = int((raw + gb) * mult * (1.0 - eff_def))

        note = " 💥CRIT!" if crit else ""
        if boss["state"] == "shield":
            if is_b or inv.get("demon_blade"): boss["state"] = None; note += " [SHIELD SHATTERED]"
            else: dmg = max(15, dmg // 3); note += " [Shielded -66%]"
        elif boss["state"] == "dodge":
            if is_b: boss["state"] = None; note += " [VEIL PIERCED]"
            elif random.random() < 0.45: dmg = 0; note = " [DODGED]"
        elif boss["state"] == "reflect":
            boss["state"] = None
            ret = int((55 if not raider["guard"] else 15) * (0.70 if inv.get("armor") else 1.0))
            raider["hp"] = max(0, raider["hp"] - ret); raider["burn"] = 2
            note += f" [Reflected -{ret} HP + 🔥Burn]"

        boss["hp"] = max(0, boss["hp"] - dmg); boss["combo"] = min(11, boss["combo"] + 1)
        boss["dmg_log"][uid] = (un, boss["dmg_log"].get(uid, (un, 0))[1] + dmg)
        BOSS_CD[(cid, uid)] = now + (20 if is_b else 8)
        boss["rage"] = min(100, boss["rage"] + (28 if hp_pct <= 0.30 else 18))

        if raider["burn"] > 0 and raider["hp"] > 0:
            raider["burn"] -= 1; raider["hp"] = max(0, raider["hp"] - 12); note += " [🔥-12]"

        event_line = f"{un} dealt {dmg} DMG!{note} (HP {raider['hp']}/{max_rhp})"
        if boss["hp"] > 0 and boss["rage"] >= 100:
            boss["rage"] = 0
            base_ult = 85 if hp_pct <= 0.30 else 65
            # Direct fatal/dodge check on the attacker + AoE on party
            atk_hit = int((base_ult * (0.30 if raider["guard"] else 1.0)) * (0.70 if inv.get("armor") else 1.0))
            raider["guard"] = False; raider["hp"] = max(0, raider["hp"] - atk_hit)
            for rid, rr in boss["raiders"].items():
                if rid != uid and not rr["dead"]:
                    r_inv = await get_inventory(rid)
                    splash = int((35 * (0.30 if rr["guard"] else 1.0)) * (0.70 if r_inv.get("armor") else 1.0))
                    rr["guard"] = False; rr["hp"] = max(0, rr["hp"] - splash)
                    if rr["hp"] == 0: rr["dead"] = True
            if raider["hp"] == 0:
                raider["dead"] = True
                event_line = BOSS_ROSTER[boss["name"]]["kill_line"].format(n=un)
            else:
                event_line = f"{BOSS_ROSTER[boss['name']]['ult']} hit {un} for {atk_hit} HP! ({raider['hp']}/{max_rhp})"
        elif boss["hp"] > 0 and random.random() < 0.34:
            sn, st = random.choice(BOSS_ROSTER[boss["name"]]["skills"])
            if st == "stun" and not raider["guard"]:
                BOSS_CD[(cid, uid)] += 10; boss["combo"] = max(0, boss["combo"] - 2); event_line += f" | ⚡ {sn} (+10s)"
            elif st == "heal":
                drain = 25 if not raider["guard"] else 8
                raider["hp"] = max(0, raider["hp"] - drain); heal = drain * 12
                boss["hp"] = min(boss["max"], boss["hp"] + heal); event_line += f" | 🩸 {sn} (-{drain} HP, +{heal} Boss)"
            else:
                boss["state"] = st; event_line += f" | 🌀 {sn}"

        if raider["hp"] == 0 and not raider["dead"]:
            raider["dead"] = True
            event_line = f"💀 {un} collapsed from wounds and can no longer attack!"

        # Check total party wipe
        if boss["hp"] > 0 and boss["raiders"] and all(r["dead"] for r in boss["raiders"].values()):
            ACTIVE_BOSS.pop(cid, None)
            await query.message.edit_text(
                f"💀 <b>TOTAL PARTY WIPE!</b>\n\n<blockquote>{html.escape(event_line)}</blockquote>\n\n"
                f"👹 <b>{html.escape(boss['name'])}</b> slayed all raiders and vanished with <code>0</code> loot!",
                parse_mode="HTML",
            )
            return await query.answer("💀 Party Wiped!", show_alert=True)

        if boss["hp"] == 0:
            ACTIVE_BOSS.pop(cid, None)
            ranked = sorted(boss["dmg_log"].items(), key=lambda x: x[1][1], reverse=True)
            mvp_id, (mvp_n, mvp_d) = ranked[0]
            await update_user_stats(mvp_id, gems=350, xp=120)
            if uid != mvp_id: await update_user_stats(uid, gems=220, xp=90)
            for idx, (pid, (_, pd)) in enumerate(ranked[1:], 2):
                if pid != uid and pd >= 350:
                    await update_user_stats(pid, gems=(150 if idx <= 3 else 75), xp=(75 if idx <= 3 else 50))
            drop = ""
            if random.random() < 0.35:
                dk = random.choice(("smoke_bomb", "energy", "lucky_charm", "xp_boost"))
                await add_inventory_item(mvp_id, dk, 1); drop = f"\n🎁 <b>MVP Drop:</b> <code>{ITEM_MAP[dk]['name']}</code>!"
            await query.message.edit_text(f"🏆 <b>{html.escape(boss['name'].upper())} SLAIN!</b>\n👑 <b>MVP:</b> {html.escape(mvp_n)} (<code>{mvp_d:,} DMG</code>, <code>+350 💎</code>)\n⚔️ <b>Final Blow:</b> {html.escape(un)} (<code>+220 💎</code>){drop}", parse_mode="HTML")
            return await query.answer("🏆 BOSS SLAIN!")

        boss["last_log"] = event_line
        txt, kb = _boss_view(boss)
        try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest: pass
        return await query.answer("💀 You died!" if raider["dead"] else f"💥 {dmg} DMG! | HP: {raider['hp']}/{max_rhp}", show_alert=raider["dead"])

    if d.startswith("lg_rps_"):
        _, _, os_s, bs, up = d.split("_"); oid, bet = int(os_s), int(bs)
        if uid != oid: return await query.answer("❌ Start your own /rps!", show_alert=True)
        bp = random.choice(["rock", "paper", "scissors"]); win = (up, bp) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]
        if up == bp: res = "🤝 <b>Tie!</b>"
        elif win:
            gain = bet if bet else (20 if _free_mini_reward(uid) else 0)
            if gain: await update_user_stats(uid, gems=gain)
            res = "🎉 <b>You win!</b>" + (f" <code>+{gain:,} 💎</code>" if gain else " (<i>Daily free cap reached</i>)")
        else:
            if bet: await update_user_stats(uid, gems=-bet)
            res = "💓 <b>Ruka wins!</b>" + (f" <code>-{bet:,} 💎</code>" if bet else "")
        await query.message.edit_text(f"🎮 You: <b>{up.title()}</b> | Ruka: <b>{bp.title()}</b>\n\n{res}", parse_mode="HTML")
        return await query.answer()

    if d.startswith("lg_guess_"):
        _, _, os_s, bs, sec, pick = d.split("_"); oid, bet = int(os_s), int(bs)
        if uid != oid: return await query.answer("❌ Start your own /guess!", show_alert=True)
        if sec == pick:
            gain = bet * 3 if bet else (25 if _free_mini_reward(uid) else 0)
            if gain: await update_user_stats(uid, gems=gain)
            await query.message.edit_text(f"🎉 <b>Spot on!</b> It was <code>{sec}</code>!" + (f" (<code>+{gain:,} 💎</code>)" if gain else ""), parse_mode="HTML")
        else:
            if bet: await update_user_stats(uid, gems=-bet)
            await query.message.edit_text(f"😅 <b>Nope!</b> It was <code>{sec}</code>!" + (f" (<code>-{bet:,} 💎</code>)" if bet else ""), parse_mode="HTML")
        return await query.answer()

    if d.startswith("lg_triv_"):
        _, _, tid, idx_s = d.split("_")
        tr = LIVE_TRIVIA.pop(tid, None)
        if not tr or now - tr[3] > 60: return await query.answer("⌛ Trivia expired!", show_alert=True)
        _, opts, cor, _ = tr
        if int(idx_s) == cor:
            gain = 30 if _free_mini_reward(uid) else 0
            await update_user_stats(uid, gems=gain, xp=15)
            await query.message.edit_text(f"✅ <b>Correct!</b> <code>{opts[cor]}</code>\n💎 <code>+{gain}</code> • ✨ <code>+15 XP</code>", parse_mode="HTML")
        else:
            await query.message.edit_text(f"❌ <b>Wrong!</b> Answer: <code>{opts[cor]}</code>", parse_mode="HTML")
        return await query.answer()


# ==============================================================================
# 7. ANTI-SPAM CHAT XP LISTENER
# ==============================================================================
@router.message(F.chat.type.in_({"group", "supergroup"}), F.text, ~F.text.startswith(("/", "!")))
async def xp_listener(message: Message):
    u = message.from_user
    txt = message.text.strip()
    if is_real_user(u) and not message.sender_chat and len(txt) >= 8:
        NAME_CACHE[u.id] = u.full_name or u.first_name
        now, today = time.time(), _today()
        if now - XP_CD.get(u.id, 0) >= 60 and LAST_TXT.get(u.id) != txt.lower():
            LAST_TXT[u.id] = txt.lower(); XP_CD[u.id] = now
            cd = CHAT_DAY.get(u.id, [today, 0, 0])
            if cd[0] != today: cd = [today, 0, 0]
            if cd[1] < 150 or cd[2] < 75:
                xp_g = (random.randint(3, 6) * (2 if XP_BOOST.get(u.id, 0) > now else 1)) if cd[1] < 150 else 0
                gm_g = random.randint(1, 2) if cd[2] < 75 else 0
                cd[1] += xp_g; cd[2] += gm_g; CHAT_DAY[u.id] = cd
                old_xp = (await get_user_stats(u.id))["xp"]; old_rk = get_rank(old_xp)
                await update_user_stats(u.id, gems=gm_g, xp=xp_g)
                new_rk = get_rank(old_xp + xp_g)
                if new_rk != old_rk:
                    try: await message.reply(f"🎊 <b>RANK UP!</b> 🌸 <b>{html.escape(u.first_name)}</b> advanced to <b>{new_rk}</b>! 💓", parse_mode="HTML")
                    except Exception: pass
    raise SkipHandler()