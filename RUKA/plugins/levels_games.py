import html
import time
import random
import asyncio
from io import BytesIO
from collections import OrderedDict

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

from RUKA.utils.image_gen import generate_4k_profile, generate_shop_banner
from RUKA.utils.db import (
    get_pool,
    get_user_stats,
    update_user_stats,
    add_inventory_item,
    get_inventory,
    get_profile,
    get_partner,
    get_family,
    get_bot_config,
    set_bot_config,
)

router = Router()

RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
RUKA_CACHE: bytes | None = None

ACTIVE_BOSS: dict[int, dict] = {}
LIVE_TRIVIA: dict[str, tuple[int, list[str], int]] = {}
ACTIVE_DUELS: dict[str, dict] = {}
BOSS_CD: dict[tuple[int, int], float] = {}
BOSS_BRACE: dict[tuple[int, int], float] = {}
XP_CD: dict[int, float] = {}
FREE_DUEL_CD: dict[tuple[int, int], float] = {}
LUCK_BUFF: dict[int, int] = {}      # remaining lucky casino spins
XP_BOOST: dict[int, float] = {}     # expiry timestamp for 2x XP


class _NameCache(OrderedDict):
    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        if len(self) > 400:
            self.popitem(last=False)


NAME_CACHE = _NameCache()

ALL_ITEMS = [
    {"key": "katana", "name": "Katana Blade", "price": 5000, "cat": "combat", "desc": "+15 Duel ATK & +40 Boss DMG"},
    {"key": "demon_blade", "name": "Demon Blade", "price": 8500, "cat": "combat", "desc": "+25 Duel ATK, +65 Boss & Pierce"},
    {"key": "armor", "name": "Heavy Armor", "price": 3000, "cat": "combat", "desc": "+25 Duel HP, blocks /rob & /kill"},
    {"key": "cloak", "name": "Stealth Cloak", "price": 2500, "cat": "combat", "desc": "+25% /rob success chance"},
    {"key": "gold_ring", "name": "Gold Ring", "price": 1800, "cat": "util", "desc": "+150 Daily & +100 /date Gems"},
    {"key": "smoke_bomb", "name": "Smoke Bomb", "price": 1200, "cat": "util", "desc": "0 /rob fine & 50% Duel bet refund"},
    {"key": "revive", "name": "Revive Potion", "price": 2200, "cat": "util", "desc": "Auto-revives if /killed"},
    {"key": "energy", "name": "Energy Drink", "price": 800, "cat": "util", "desc": "+150 XP or +30 HP/+2 Energy in Duel"},
    {"key": "lucky_charm", "name": "Lucky Charm", "price": 1500, "cat": "util", "desc": "+15% win odds on next 3 /bet or /slot"},
    {"key": "xp_boost", "name": "2x XP Scroll", "price": 1400, "cat": "util", "desc": "Double chat & duel XP for 30 mins"},
]
ITEM_MAP = {i["key"]: i for i in ALL_ITEMS}

RANKS = [
    (0, "Newbie"),
    (100, "Genin"),
    (300, "Chunin"),
    (600, "Jonin"),
    (1000, "Hashira"),
    (2000, "Hokage"),
    (3500, "Ruka's Favorite"),
    (6000, "Mythic Sovereign"),
]

FALLBACK_TRIVIA = [
    ("In 'Rent-a-Girlfriend', what is Ruka Sarashina's signature accessory?", ["Ribbon", "Glasses", "Hat", "Scarf"], 0),
    ("Who is the strongest jujutsu sorcerer of the modern era in JJK?", ["Megumi", "Gojo Satoru", "Geto", "Nanami"], 1),
    ("What is the name of Tanjiro's sister in Demon Slayer?", ["Kanao", "Mitsuri", "Nezuko", "Shinobu"], 2),
    ("Which guild does Natsu Dragneel belong to?", ["Phantom Lord", "Sabertooth", "Fairy Tail", "Blue Pegasus"], 2),
]

BOSS_ROSTER = {
    "Satoru Gojo": {
        "hp": 950,
        "title": "The Honored One",
        "enrage": "🌌 HOLLOW PURPLE!",
        "skills": [("♾️ Infinity Barrier", "shield"), ("👁️ Unlimited Void", "stun")],
    },
    "Ryomen Sukuna": {
        "hp": 1050,
        "title": "King of Curses",
        "enrage": "⛩️ MALEVOLENT SHRINE!",
        "skills": [("🔪 Cleave", "heal"), ("🩸 Dismantle Counter", "reflect")],
    },
    "Madara Uchiha": {
        "hp": 1000,
        "title": "Ghost of the Uchiha",
        "enrage": "☄️ TENGAI SHINSEI!",
        "skills": [("👁️ Limbo Clones", "dodge"), ("🌑 Chibaku Tensei", "stun")],
    },
    "Colossal Titan": {
        "hp": 1150,
        "title": "God of Destruction",
        "enrage": "🔥 NUCLEAR STEAM BLAST!",
        "skills": [("🪨 Crystal Hardening", "shield"), ("💨 Steam Eruption", "stun")],
    },
}

REEL_ICONS = ("🍫", "🍇", "🍋", "7️⃣")


def get_rank(xp: int) -> str:
    r = RANKS[0][1]
    for req, name in RANKS:
        if xp >= req:
            r = name
    return r


def get_next_rank_info(xp: int) -> tuple[str, int, int, int]:
    cur_req, cur_name = RANKS[0]
    for i, (req, name) in enumerate(RANKS):
        if xp >= req:
            cur_req, cur_name = req, name
            nxt = RANKS[i + 1] if i + 1 < len(RANKS) else None
    if not nxt:
        return cur_name, xp, xp, 100
    span = max(1, nxt[0] - cur_req)
    pct = min(100, max(0, int(((xp - cur_req) / span) * 100)))
    return cur_name, xp - cur_req, span, pct


def _hp_bar(cur: int, mx: int, width: int = 8) -> str:
    filled = max(0, min(width, round((max(0, cur) / max(1, mx)) * width)))
    return "🟩" * filled + "⬜" * (width - filled)


def _energy_bar(cur: int, mx: int = 4) -> str:
    return "⚡" * cur + "▫️" * max(0, mx - cur)


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _parse_bet_arg(tok: str, balance: int) -> int | None:
    t = tok.strip().lower()
    if t in ("all", "max"):
        return balance if balance > 0 else 0
    if t == "half":
        return max(1, balance // 2) if balance > 0 else 0
    if t.isdigit():
        return int(t)
    return None


def _get_15h_deals() -> tuple[list[dict], set[str], int]:
    epoch = int(time.time() // 54000)
    rem = 54000 - (int(time.time()) % 54000)
    rng = random.Random(epoch)
    picks = rng.sample(ALL_ITEMS, 4)
    flash_keys = {picks[0]["key"], picks[1]["key"]}
    out = []
    for it in picks:
        copy = dict(it)
        if copy["key"] in flash_keys:
            copy["price"] = int(copy["price"] * 0.8)
            copy["name"] = f"{copy['name']} (-20%)"
        out.append(copy)
    return out, flash_keys, rem


def _item_price(key: str) -> int:
    _, flash_keys, _ = _get_15h_deals()
    base = ITEM_MAP[key]["price"]
    return int(base * 0.8) if key in flash_keys else base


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
    try:
        ch = await bot.get_chat(uid)
        name = ch.full_name or ch.first_name or str(uid)
        NAME_CACHE[uid] = name
        return name
    except Exception:
        return f"User {str(uid)[-4:]}"


# ==============================================================================
# 1. /rank, /bal, /leaderboard (Real Names + Your Rank)
# ==============================================================================
@router.message(Command("rank", "level", prefix="/!"))
async def rank_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    NAME_CACHE[t.id] = t.full_name or t.first_name
    s, prof, pid = await get_user_stats(t.id), await get_profile(t.id), await get_partner(t.id)
    rk, cur_p, span, pct = get_next_rank_info(s["xp"])
    sp_name, pfp = "Single", None
    if pid:
        sp_name = await _resolve_name(message.bot, pid)
    try:
        ph = await message.bot.get_user_profile_photos(t.id, limit=1)
        if ph.total_count > 0:
            f = await message.bot.get_file(ph.photos[0][-1].file_id)
            pfp = BytesIO()
            await message.bot.download_file(f.file_path, pfp)
            pfp.seek(0)
    except Exception:
        pass

    img = generate_4k_profile(
        t.first_name or "User", t.id, rank=rk, xp=s["xp"], gems=s["gems"],
        rep=s["rep"], wins=s["wins"], losses=s["losses"], gender=prof["gender"],
        spouse=sp_name, pfp_bytes=pfp,
    )
    cap = (
        f"📊 <b>{html.escape(t.full_name)}</b>\n"
        f"🏆 <b>Rank:</b> <code>{rk}</code> ({pct}% • <code>{cur_p}/{span} XP</code>)\n"
        f"💎 <b>Gems:</b> <code>{s['gems']:,}</code> • ✨ <b>XP:</b> <code>{s['xp']:,}</code> • ⭐ <b>Rep:</b> <code>{s['rep']}</code>\n"
        f"⚔️ <b>Duels:</b> <code>{s['wins']}W - {s['losses']}L</code>"
    )
    await message.reply_photo(BufferedInputFile(img.getvalue(), filename="rank.jpg"), caption=cap, parse_mode="HTML")


async def _lb_text(bot, uid: int, mode: str) -> tuple[str, InlineKeyboardMarkup]:
    col = {"xp": "xp", "gems": "gems", "rep": "rep", "wins": "wins"}.get(mode, "xp")
    title = {"xp": "✨ Top XP", "gems": "💎 Richest", "rep": "⭐ Most Respected", "wins": "⚔️ Top Duelists"}[col]
    pool = await get_pool()
    async with pool.acquire() as c:
        rows = await c.fetch(f"SELECT user_id, {col} FROM user_stats ORDER BY {col} DESC LIMIT 10")
        my_rank = await c.fetchval(f"SELECT COUNT(*) + 1 FROM user_stats WHERE {col} > (SELECT COALESCE((SELECT {col} FROM user_stats WHERE user_id=$1), 0))", uid)
        my_val = await c.fetchval(f"SELECT {col} FROM user_stats WHERE user_id=$1", uid) or 0

    names = await asyncio.gather(*[_resolve_name(bot, r["user_id"]) for r in rows])
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [f"🏆 <b>Leaderboard — {title}</b>\n"]
    for i, (r, nm) in enumerate(zip(rows, names), 1):
        badge = medals.get(i, f"<b>{i}.</b>")
        lines.append(f"{badge} {html.escape(nm[:22])} — <code>{r[col]:,}</code>")
    lines.append(f"\n📍 <b>Your Position:</b> <code>#{my_rank}</code> (<code>{my_val:,}</code>)")

    btns = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✨ XP", callback_data="lg_lb_xp", style="success" if col == "xp" else "primary"),
            InlineKeyboardButton(text="💎 Gems", callback_data="lg_lb_gems", style="success" if col == "gems" else "primary"),
        ],
        [
            InlineKeyboardButton(text="⭐ Rep", callback_data="lg_lb_rep", style="success" if col == "rep" else "primary"),
            InlineKeyboardButton(text="⚔️ Wins", callback_data="lg_lb_wins", style="success" if col == "wins" else "primary"),
        ],
    ])
    return "\n".join(lines), btns


@router.message(Command("leaderboard", "lb", prefix="/!"))
async def leaderboard_cmd(message: Message):
    NAME_CACHE[message.from_user.id] = message.from_user.full_name or message.from_user.first_name
    txt, btns = await _lb_text(message.bot, message.from_user.id, "xp")
    await message.reply(txt, reply_markup=btns, parse_mode="HTML")


@router.message(Command("bal", "balance", prefix="/!"))
async def balance_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    s, inv = await get_user_stats(t.id), await get_inventory(t.id)
    tot_items = sum(inv.values())
    tot_duels = s["wins"] + s["losses"]
    wr = f"{round((s['wins'] / tot_duels) * 100)}%" if tot_duels else "N/A"
    await message.reply(
        f"💰 <b>{html.escape(t.full_name)}</b>\n\n"
        f"💎 <b>Gems:</b> <code>{s['gems']:,}</code>\n"
        f"✨ <b>XP:</b> <code>{s['xp']:,}</code> (<i>{get_rank(s['xp'])}</i>)\n"
        f"⭐ <b>Rep:</b> <code>{s['rep']}</code> • 🎒 <b>Gear:</b> <code>{tot_items}</code>\n"
        f"⚔️ <b>Duel Record:</b> <code>{s['wins']}W-{s['losses']}L</code> (<i>WR: {wr}</i>)",
        parse_mode="HTML",
    )


# ==============================================================================
# 2. /daily (WITH STREAKS), /gift, /bet (all/half + buffs), /slot (REAL REELS)
# ==============================================================================
@router.message(Command("daily", prefix="/!"))
async def daily_cmd(message: Message):
    uid, now = message.from_user.id, time.time()
    s, inv = await get_user_stats(uid), await get_inventory(uid)
    diff = now - float(s.get("last_daily") or 0)
    if diff < 86400:
        h, m = divmod(int(86400 - diff) // 60, 60)
        return await message.reply(f"⏳ Already claimed! Come back in <code>{h}h {m}m</code>~ 🌸", parse_mode="HTML")

    today = int(now // 86400)
    raw_st = await get_bot_config(f"dstreak_{uid}", "0:0")
    last_day, streak = map(int, raw_st.split(":")) if ":" in raw_st else (0, 0)
    streak = (streak + 1) if (today - last_day == 1) else 1
    await set_bot_config(f"dstreak_{uid}", f"{today}:{streak}")

    base = random.randint(200, 350)
    streak_bonus = min(150, (streak - 1) * 25)
    ring_bonus = 150 if inv.get("gold_ring", 0) > 0 else 0
    total = base + streak_bonus + ring_bonus

    await update_user_stats(uid, gems=total, xp=35)
    await update_user_stats(uid, daily_ts=now)
    lines = [
        "🎁 <b>Daily Reward Claimed!</b>\n",
        f"💎 <b>Base:</b> <code>+{base} Gems</code>",
        f"🔥 <b>Day {streak} Streak:</b> <code>+{streak_bonus} Gems</code>" if streak_bonus else f"🔥 <b>Streak:</b> <code>Day {streak}</code>",
    ]
    if ring_bonus:
        lines.append(f"💍 <b>Gold Ring:</b> <code>+{ring_bonus} Gems</code>")
    lines.append(f"✨ <b>Bonus XP:</b> <code>+35 XP</code>\n\n💰 <b>Total:</b> <code>+{total} 💎</code>")
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("gift", "give", prefix="/!"))
async def gift_gems_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("💸 Reply to someone with <code>/gift &lt;amount&gt;</code>!", parse_mode="HTML")
    nums = [int(x) for x in message.text.split() if x.isdigit()]
    if not nums or nums[0] <= 0:
        return await message.reply("💢 Specify a valid amount! Example: <code>/gift 500</code>", parse_mode="HTML")
    amt, uid, tid = nums[0], message.from_user.id, message.reply_to_message.from_user.id
    if uid == tid:
        return await message.reply("💢 You can't gift yourself!")
    if (await get_user_stats(uid))["gems"] < amt:
        return await message.reply("💢 Not enough 💎 Gems!")

    is_fam = (await get_partner(uid) == tid) or any(f["relative_id"] == tid for f in await get_family(uid))
    tax = 0 if is_fam else max(1, int(amt * 0.05))
    received = max(1, amt - tax)
    await update_user_stats(uid, gems=-amt)
    await update_user_stats(tid, gems=received)
    tname = html.escape(message.reply_to_message.from_user.full_name)
    note = "💝 <i>Family gift — 0% tax!</i>" if is_fam else f"<i>(5% tax: -{tax:,} 💎)</i>"
    await message.reply(f"💸 Sent <code>{received:,} 💎</code> to <b>{tname}</b>! {note}", parse_mode="HTML")


async def _resolve_coinflip(uid: int, amt: int, pick: str) -> tuple[str, InlineKeyboardMarkup]:
    has_luck = LUCK_BUFF.get(uid, 0) > 0
    if has_luck:
        LUCK_BUFF[uid] -= 1
    win_chance = 0.65 if has_luck else 0.50
    won = random.random() < win_chance
    flip = pick if won else ("tails" if pick == "heads" else "heads")

    if won:
        await update_user_stats(uid, gems=amt)
        txt = f"🪙 Landed on <b>{flip.upper()}</b>!\n🎉 <b>YOU WON <code>+{amt:,} 💎</code>!</b>"
    else:
        await update_user_stats(uid, gems=-amt)
        txt = f"🪙 Landed on <b>{flip.upper()}</b>...\n😭 <b>YOU LOST <code>-{amt:,} 💎</code>!</b>"
    if has_luck:
        txt += f"\n🍀 <i>Lucky Charm active ({LUCK_BUFF[uid]} left)</i>"

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"🔁 Bet {amt:,} Again", callback_data=f"lg_bet_{uid}_{amt}_{pick}", style="primary"),
        InlineKeyboardButton(text="⚡ Double", callback_data=f"lg_bet_{uid}_{amt * 2}_{pick}", style="danger"),
    ]])
    return txt, kb


@router.message(Command("bet", prefix="/!"))
async def bet_cmd(message: Message):
    p = message.text.split()
    uid = message.from_user.id
    bal = (await get_user_stats(uid))["gems"]
    amt = _parse_bet_arg(p[1], bal) if len(p) >= 2 else None
    if not amt or amt <= 0:
        return await message.reply("🪙 Usage: <code>/bet 500 h</code>, <code>/bet half t</code>, or <code>/bet all</code>", parse_mode="HTML")
    if bal < amt:
        return await message.reply(f"💢 Insufficient Gems! You have <code>{bal:,} 💎</code>.", parse_mode="HTML")

    if len(p) < 3:
        btns = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🟡 Heads", callback_data=f"lg_bet_{uid}_{amt}_heads", style="primary"),
            InlineKeyboardButton(text="🔵 Tails", callback_data=f"lg_bet_{uid}_{amt}_tails", style="success"),
        ]])
        return await message.reply(f"🪙 <b>Coin Flip: <code>{amt:,} 💎</code></b>\nPick your side!", reply_markup=btns, parse_mode="HTML")

    pick_raw = p[2].lower()
    if pick_raw not in ("h", "head", "heads", "t", "tail", "tails"):
        return await message.reply("💢 Pick <code>h</code> (heads) or <code>t</code> (tails)!", parse_mode="HTML")
    pick = "heads" if pick_raw.startswith("h") else "tails"
    txt, kb = await _resolve_coinflip(uid, amt, pick)
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


async def _run_slot(message: Message, uid: int, amt: int):
    bal = (await get_user_stats(uid))["gems"]
    if amt <= 0 or bal < amt:
        return await message.reply(f"💢 Insufficient Gems! Balance: <code>{bal:,} 💎</code>", parse_mode="HTML")

    dice = await message.reply_dice(emoji="🎰")
    await asyncio.sleep(2.1)

    v = dice.dice.value - 1
    r1, r2, r3 = v & 3, (v >> 2) & 3, (v >> 4) & 3
    reels = f"{REEL_ICONS[r1]} | {REEL_ICONS[r2]} | {REEL_ICONS[r3]}"

    luck_note = ""
    if LUCK_BUFF.get(uid, 0) > 0:
        LUCK_BUFF[uid] -= 1
        luck_note = f"\n🍀 <i>Lucky Charm ({LUCK_BUFF[uid]} left)</i>"

    if r1 == r2 == r3 == 3:
        win = amt * 8
        await update_user_stats(uid, gems=win)
        res = f"👑 <b>777 MEGA JACKPOT! +{win:,} 💎 (8x)</b>"
    elif r1 == r2 == r3:
        win = amt * 4
        await update_user_stats(uid, gems=win)
        res = f"🎰 <b>TRIPLE MATCH! +{win:,} 💎 (4x)</b>"
    elif (r1, r2, r3).count(3) == 2:
        win = amt * 2
        await update_user_stats(uid, gems=win)
        res = f"✨ <b>DOUBLE 7s! +{win:,} 💎 (2x)</b>"
    elif r1 == r2 or r2 == r3 or r1 == r3 or (LUCK_BUFF.get(uid, 0) >= 0 and luck_note and random.random() < 0.25):
        win = max(1, int(amt * 1.5))
        await update_user_stats(uid, gems=win)
        res = f"✨ <b>PAIR WIN! +{win:,} 💎 (1.5x)</b>"
    else:
        await update_user_stats(uid, gems=-amt)
        res = f"💨 <b>No match! -{amt:,} 💎</b>"

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"🎰 Spin {amt:,} Again", callback_data=f"lg_slot_{uid}_{amt}", style="primary")
    ]])
    await message.reply(f"🎰 <b>[ {reels} ]</b>\n{res}{luck_note}", reply_markup=kb, parse_mode="HTML")


@router.message(Command("slot", prefix="/!"))
async def slot_cmd(message: Message):
    p = message.text.split()
    uid = message.from_user.id
    bal = (await get_user_stats(uid))["gems"]
    amt = _parse_bet_arg(p[1], bal) if len(p) > 1 else 50
    if amt is None:
        return await message.reply("🎰 Usage: <code>/slot 100</code>, <code>/slot half</code>, or <code>/slot all</code>", parse_mode="HTML")
    await _run_slot(message, uid, amt)


# ==============================================================================
# 3. 2-TAB INTERACTIVE SHOP, FLASH DEALS, /inv & /use
# ==============================================================================
def _shop_caption_markup(tab: str, gems: int, inv: dict[str, int]) -> tuple[str, InlineKeyboardMarkup]:
    deals, flash_keys, rem = _get_15h_deals()
    h, m = divmod(rem // 60, 60)

    if tab == "feat":
        items = deals
        header = f"🔥 <b>Featured & 15h Flash Deals</b> (<i>Resets in {h}h {m}m</i>)"
    elif tab == "combat":
        items = [dict(i, price=_item_price(i["key"])) for i in ALL_ITEMS if i["cat"] == "combat"]
        header = "⚔️ <b>Combat & Raid Gear</b>"
    else:
        items = [dict(i, price=_item_price(i["key"])) for i in ALL_ITEMS if i["cat"] == "util"]
        header = "🧪 <b>Utility & Boosters</b>"

    lines = [header, f"💎 <b>Your Balance:</b> <code>{gems:,} Gems</code>\n"]
    btns = []
    for it in items:
        owned = inv.get(it["key"], 0)
        tag = " 🔥" if it["key"] in flash_keys and tab != "feat" else ""
        lines.append(f"• <b>{it['name']}{tag}</b> — <code>{it['price']:,} 💎</code> (<i>Owned: {owned}</i>)\n  <i>{it['desc']}</i>")
        btns.append([InlineKeyboardButton(
            text=f"🛒 Buy {it['name'].replace(' (-20%)', '')} ({it['price']:,} 💎)",
            callback_data=f"lg_buy_{tab}_{it['key']}",
            style="success" if gems >= it["price"] else "danger",
        )])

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
    cap, kb = _shop_caption_markup("feat", s["gems"], inv)
    await message.reply_photo(BufferedInputFile(img.getvalue(), filename="shop.jpg"), caption=cap, reply_markup=kb, parse_mode="HTML")


async def _use_item(uid: int, key: str) -> tuple[bool, str]:
    inv = await get_inventory(uid)
    if inv.get(key, 0) <= 0:
        return False, "💢 You don't own that item!"
    if key == "energy":
        await add_inventory_item(uid, "energy", -1)
        await update_user_stats(uid, xp=150)
        return True, "⚡ Chugged an Energy Drink! <b>+150 XP</b>!"
    if key == "lucky_charm":
        await add_inventory_item(uid, "lucky_charm", -1)
        LUCK_BUFF[uid] = LUCK_BUFF.get(uid, 0) + 3
        return True, f"🍀 Lucky Charm activated! (+15% win odds for <b>{LUCK_BUFF[uid]}</b> spins/flips)"
    if key == "xp_boost":
        await add_inventory_item(uid, "xp_boost", -1)
        XP_BOOST[uid] = max(time.time(), XP_BOOST.get(uid, 0)) + 1800
        return True, "🔥 <b>2x XP Scroll</b> activated for 30 minutes!"
    return False, "🛡️ Passive gear works automatically in Duels, Bosses, /rob, and /daily!"


@router.message(Command("inv", "inventory", prefix="/!"))
async def inv_cmd(message: Message):
    uid = message.from_user.id
    inv = await get_inventory(uid)
    if not inv:
        return await message.reply("🎒 Your bag is empty! Visit <code>/shop</code>~ 🌸", parse_mode="HTML")

    lines = ["🎒 <b>Your Gear & Inventory:</b>\n"]
    btns = []
    for k, q in inv.items():
        if k in ITEM_MAP:
            it = ITEM_MAP[k]
            lines.append(f"• <b>{it['name']}</b> <code>x{q}</code> — <i>{it['desc']}</i>")
            if k in ("energy", "lucky_charm", "xp_boost"):
                btns.append([InlineKeyboardButton(text=f"⚡ Use {it['name']}", callback_data=f"lg_use_{uid}_{k}", style="success")])

    if LUCK_BUFF.get(uid, 0) > 0:
        lines.append(f"\n🍀 <b>Active Luck:</b> <code>{LUCK_BUFF[uid]} plays left</code>")
    if XP_BOOST.get(uid, 0) > time.time():
        rem_m = int((XP_BOOST[uid] - time.time()) // 60) + 1
        lines.append(f"🔥 <b>Active 2x XP:</b> <code>{rem_m}m left</code>")

    kb = InlineKeyboardMarkup(inline_keyboard=btns) if btns else None
    await message.reply("\n".join(lines), reply_markup=kb, parse_mode="HTML")


@router.message(Command("use", prefix="/!"))
async def use_cmd(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2:
        return await message.reply("⚡ Usage: <code>/use energy</code>, <code>/use lucky</code>, or <code>/use xp</code>", parse_mode="HTML")
    q = p[1].strip().lower()
    key = next((k for k in ("energy", "lucky_charm", "xp_boost") if q in k or q in ITEM_MAP[k]["name"].lower()), None)
    if not key:
        return await message.reply("💢 Usable items: <code>energy</code>, <code>lucky</code>, <code>xp</code>.", parse_mode="HTML")
    _, msg = await _use_item(message.from_user.id, key)
    await message.reply(msg, parse_mode="HTML")


# ==============================================================================
# 4. REAL TACTICAL TURN-BASED /duel (Escrow, Energy, Bleed, Gear, Timeout)
# ==============================================================================
def _duel_view(d: dict) -> tuple[str, InlineKeyboardMarkup]:
    p1, p2 = d["p1"], d["p2"]
    turn_name = d["n1"] if d["turn"] == p1 else d["n2"]
    bet_str = f"💰 Pot: <code>{d['bet'] * 2:,} 💎</code>" if d["bet"] else "🌸 Friendly Match"

    def _status_line(uid: int) -> str:
        st = []
        if d["guard"][uid]: st.append("🛡️Guard")
        if d["bleed"][uid] > 0: st.append(f"🩸Bleed({d['bleed'][uid]})")
        return (" [" + " ".join(st) + "]") if st else ""

    logs = "\n".join(f"• {x}" for x in d["logs"][-2:])
    txt = (
        f"⚔️ <b>DUEL ARENA</b> — {bet_str}\n\n"
        f"<b>{html.escape(d['n1'])}</b>{_status_line(p1)}\n"
        f"{_hp_bar(d['hp'][p1], d['max'][p1])} <code>{d['hp'][p1]}/{d['max'][p1]} HP</code> | {_energy_bar(d['en'][p1])}\n\n"
        f"<b>{html.escape(d['n2'])}</b>{_status_line(p2)}\n"
        f"{_hp_bar(d['hp'][p2], d['max'][p2])} <code>{d['hp'][p2]}/{d['max'][p2]} HP</code> | {_energy_bar(d['en'][p2])}\n\n"
        f"<blockquote>{logs}</blockquote>\n\n"
        f"👉 <b>Turn:</b> {html.escape(turn_name)}"
    )
    did = d["id"]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚔️ Strike (+1⚡)", callback_data=f"lg_duel_mv_{did}_strike", style="danger"),
            InlineKeyboardButton(text="💥 Ultimate (2⚡)", callback_data=f"lg_duel_mv_{did}_ult", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🛡️ Guard", callback_data=f"lg_duel_mv_{did}_guard", style="success"),
            InlineKeyboardButton(text="🎒 Item", callback_data=f"lg_duel_mv_{did}_item", style="primary"),
        ],
        [
            InlineKeyboardButton(text="⏱️ Claim AFK", callback_data=f"lg_duel_to_{did}", style="primary"),
            InlineKeyboardButton(text="🏳️ Surrender", callback_data=f"lg_duel_ff_{did}", style="danger"),
        ],
    ])
    return txt, kb


@router.message(Command("duel", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def duel_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("⚔️ Reply to a player with <code>/duel [bet]</code>!", parse_mode="HTML")
    p1, p2 = message.from_user, message.reply_to_message.from_user
    if p1.id == p2.id or p2.is_bot:
        return await message.reply("💢 You can't duel yourself or a bot!")
    if any(d["started"] and (p1.id in (d["p1"], d["p2"]) or p2.id in (d["p1"], d["p2"])) for d in ACTIVE_DUELS.values()):
        return await message.reply("⏳ One of you is already in an active duel!")

    p = message.text.split()
    bet = 0
    if len(p) > 1:
        b = _parse_bet_arg(p[1], (await get_user_stats(p1.id))["gems"])
        if b is None or b < 0:
            return await message.reply("💢 Invalid bet amount! Example: <code>/duel 500</code>", parse_mode="HTML")
        bet = b

    if bet > 0 and ((await get_user_stats(p1.id))["gems"] < bet or (await get_user_stats(p2.id))["gems"] < bet):
        return await message.reply(f"💢 Both players need at least <code>{bet:,} 💎</code> to duel!", parse_mode="HTML")

    did = str(random.randint(10000, 99999))
    ACTIVE_DUELS[did] = {
        "id": did, "p1": p1.id, "n1": p1.first_name or "P1",
        "p2": p2.id, "n2": p2.first_name or "P2",
        "bet": bet, "started": False, "ts": time.time(),
    }
    btns = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚔️ Accept Duel", callback_data=f"lg_duel_acc_{did}", style="success"),
        InlineKeyboardButton(text="🏃 Decline", callback_data=f"lg_duel_dec_{did}", style="danger"),
    ]])
    pot_txt = f" (Bet: <code>{bet:,} 💎</code> each)" if bet else " (Friendly Match)"
    await message.reply(
        f"⚔️ <b>{html.escape(p1.full_name)}</b> challenges <b>{html.escape(p2.full_name)}</b> to a Duel!{pot_txt}",
        reply_markup=btns,
        parse_mode="HTML",
    )


# ==============================================================================
# 5. REAL MULTI-PHASE ANIME RAID BOSS (/boss)
# ==============================================================================
def _boss_view(b: dict) -> tuple[str, InlineKeyboardMarkup]:
    hp, mx = b["hp"], b["max"]
    phase = "💢 ENRAGED (PHASE 2)" if b["enraged"] else "⚡ PHASE 1"
    state_txt = {
        "shield": "♾️ <b>Barrier Active!</b> <i>(Use 🔥 Burst to shatter!)</i>\n",
        "reflect": "🩸 <b>Counter Stance!</b> <i>(Strike reflects—🛡️ Brace!)</i>\n",
        "dodge": "👁️ <b>Limbo Dodge!</b> <i>(Light Strikes may miss—use 🔥 Burst!)</i>\n",
    }.get(b["state"], "")

    top3 = sorted(b["dmg_log"].items(), key=lambda x: x[1][1], reverse=True)[:3]
    board = " | ".join(f"{html.escape(n)}: <code>{dmg}</code>" for _, (n, dmg) in top3) or "No hits yet!"

    txt = (
        f"👹 <b>RAID BOSS: {html.escape(b['name'].upper())}</b>\n"
        f"<i>{b['title']}</i> • <b>{phase}</b>\n\n"
        f"{_hp_bar(hp, mx, 10)} <code>{hp:,} / {mx:,} HP</code>\n"
        f"🔥 <b>Party Combo:</b> <code>+{b['combo'] * 5}% DMG</code>\n"
        f"{state_txt}\n"
        f"<blockquote>{html.escape(b['last_log'])}</blockquote>\n"
        f"🏆 <b>Top DPS:</b> {board}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚔️ Strike (8s)", callback_data="lg_boss_strike", style="danger"),
            InlineKeyboardButton(text="🔥 Burst (18s)", callback_data="lg_boss_burst", style="primary"),
        ],
        [InlineKeyboardButton(text="🛡️ Brace & Buff (12s)", callback_data="lg_boss_brace", style="success")],
    ])
    return txt, kb


@router.message(Command("boss", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def spawn_boss(message: Message):
    cid = message.chat.id
    if cid in ACTIVE_BOSS:
        b = ACTIVE_BOSS[cid]
        if time.time() - b["last_hit"] < 900:
            return await message.reply(f"👹 <b>{html.escape(b['name'])}</b> is already active! (<code>{b['hp']}/{b['max']} HP</code>)", parse_mode="HTML")
        ACTIVE_BOSS.pop(cid, None)

    name = random.choice(list(BOSS_ROSTER.keys()))
    info = BOSS_ROSTER[name]
    hp = info["hp"]
    ACTIVE_BOSS[cid] = {
        "name": name, "title": info["title"], "hp": hp, "max": hp,
        "enraged": False, "state": None, "combo": 0,
        "dmg_log": {}, "last_hit": time.time(),
        "last_log": "The Raid Boss has entered the battlefield! Team up to defeat them!",
    }
    txt, kb = _boss_view(ACTIVE_BOSS[cid])
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


# ==============================================================================
# 6. OWNER-LOCKED MINI-GAMES (/rps, /guess, /trivia, /dart, /basket, /bowl)
# ==============================================================================
@router.message(Command("rps", "trivia", "guess", "dart", "basket", "bowl", prefix="/!"))
async def mini_games(message: Message):
    cmd = _cmd(message)
    uid = message.from_user.id
    if cmd in ("dart", "basket", "bowl"):
        return await message.reply_dice(emoji={"dart": "🎯", "basket": "🏀", "bowl": "🎳"}[cmd])

    p = message.text.split()
    bet = 0
    if cmd in ("rps", "guess") and len(p) > 1:
        bal = (await get_user_stats(uid))["gems"]
        b = _parse_bet_arg(p[1], bal)
        if b is None or b <= 0 or bal < b:
            return await message.reply(f"💢 Invalid bet! Balance: <code>{bal:,} 💎</code>", parse_mode="HTML")
        bet = b

    if cmd == "rps":
        tag = f" (Bet: <code>{bet:,} 💎</code>)" if bet else ""
        return await message.reply(
            f"🎮 <b>Rock, Paper, Scissors!</b>{tag}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🪨 Rock", callback_data=f"lg_rps_{uid}_{bet}_rock", style="primary"),
                InlineKeyboardButton(text="📄 Paper", callback_data=f"lg_rps_{uid}_{bet}_paper", style="success"),
                InlineKeyboardButton(text="✂️ Scissors", callback_data=f"lg_rps_{uid}_{bet}_scissors", style="danger"),
            ]]),
            parse_mode="HTML",
        )

    if cmd == "guess":
        sec = random.randint(1, 5)
        tag = f" (Bet: <code>{bet:,} 💎</code> → 3x Win!)" if bet else ""
        return await message.reply(
            f"🔢 <b>Guess the Number (1–5)!</b>{tag}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=str(n), callback_data=f"lg_guess_{uid}_{bet}_{sec}_{n}", style="primary")
                for n in range(1, 6)
            ]]),
            parse_mode="HTML",
        )

    q, opts, cor = None, None, 0
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://opentdb.com/api.php?amount=1&category=31&type=multiple", timeout=8) as r:
                d = await r.json()
                if d.get("results"):
                    it = d["results"][0]
                    q = html.escape(html.unescape(it["question"]))
                    ans = html.unescape(it["correct_answer"])
                    opts = [html.escape(html.unescape(x)) for x in it["incorrect_answers"]] + [html.escape(ans)]
                    random.shuffle(opts)
                    cor = opts.index(html.escape(ans))
    except Exception:
        pass
    if not q:
        q_raw, opts_raw, cor = random.choice(FALLBACK_TRIVIA)
        q, opts = html.escape(q_raw), [html.escape(o) for o in opts_raw]
    tid = str(random.randint(10000, 99999))
    LIVE_TRIVIA[tid] = (uid, opts, cor)
    await message.reply(
        f"🧠 <b>Anime Trivia!</b>\n\n<blockquote>{q}</blockquote>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=o, callback_data=f"lg_triv_{tid}_{i}", style="primary")]
            for i, o in enumerate(opts)
        ]),
        parse_mode="HTML",
    )


# ==============================================================================
# 7. ALL GAME, SHOP, BOSS & DUEL CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith("lg_"))
async def games_cb(query: CallbackQuery):
    d = query.data
    uid = query.from_user.id
    NAME_CACHE[uid] = query.from_user.full_name or query.from_user.first_name

    # --- Leaderboard ---
    if d.startswith("lg_lb_"):
        mode = d.split("_")[2]
        txt, btns = await _lb_text(query.bot, uid, mode)
        try:
            await query.message.edit_text(txt, reply_markup=btns, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    # --- Coinflip ---
    if d.startswith("lg_bet_"):
        _, _, o_id_s, amt_s, pick = d.split("_")
        o_id, amt = int(o_id_s), int(amt_s)
        if uid != o_id:
            return await query.answer("❌ Not your bet!", show_alert=True)
        if (await get_user_stats(uid))["gems"] < amt:
            return await query.answer("💢 Not enough Gems!", show_alert=True)
        txt, kb = await _resolve_coinflip(uid, amt, pick)
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    # --- Slot Re-Spin ---
    if d.startswith("lg_slot_"):
        _, _, o_id_s, amt_s = d.split("_")
        if uid != int(o_id_s):
            return await query.answer("❌ Not your slot machine!", show_alert=True)
        await query.answer("🎰 Spinning...")
        return await _run_slot(query.message, uid, int(amt_s))

    # --- Shop Tabs & Purchases ---
    if d.startswith("lg_shop_"):
        tab = d.split("_")[2]
        s, inv = await get_user_stats(uid), await get_inventory(uid)
        cap, kb = _shop_caption_markup(tab, s["gems"], inv)
        try:
            await query.message.edit_caption(caption=cap, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    if d.startswith("lg_buy_"):
        _, _, tab, key = d.split("_", 3)
        price = _item_price(key)
        s = await get_user_stats(uid)
        if s["gems"] < price:
            return await query.answer(f"💢 Need {price:,} 💎 Gems!", show_alert=True)
        await update_user_stats(uid, gems=-price)
        await add_inventory_item(uid, key, 1)
        s2, inv2 = await get_user_stats(uid), await get_inventory(uid)
        cap, kb = _shop_caption_markup(tab, s2["gems"], inv2)
        try:
            await query.message.edit_caption(caption=cap, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer(f"✅ Bought {ITEM_MAP[key]['name']}!", show_alert=True)

    # --- Inventory Use ---
    if d.startswith("lg_use_"):
        _, _, o_id_s, key = d.split("_", 3)
        if uid != int(o_id_s):
            return await query.answer("❌ Not your inventory!", show_alert=True)
        ok, msg = await _use_item(uid, key)
        return await query.answer(msg.replace("<b>", "").replace("</b>", ""), show_alert=True)

    # --- Duels ---
    if d.startswith("lg_duel_"):
        parts = d.split("_")
        act, did = parts[2], parts[3]
        duel = ACTIVE_DUELS.get(did)
        if not duel:
            return await query.answer("⌛ Duel expired!", show_alert=True)

        if act == "dec":
            if uid not in (duel["p1"], duel["p2"]):
                return await query.answer("❌ Not your duel!", show_alert=True)
            ACTIVE_DUELS.pop(did, None)
            await query.message.edit_text("🏃 Duel declined.", parse_mode="HTML")
            return await query.answer()

        if act == "acc":
            if uid != duel["p2"]:
                return await query.answer("❌ Only the challenged player can accept!", show_alert=True)
            if duel["started"]:
                return await query.answer("Already started!")
            bet = duel["bet"]
            if bet > 0:
                if (await get_user_stats(duel["p1"]))["gems"] < bet or (await get_user_stats(duel["p2"]))["gems"] < bet:
                    ACTIVE_DUELS.pop(did, None)
                    await query.message.edit_text("💢 Duel cancelled—one player no longer has enough Gems!", parse_mode="HTML")
                    return await query.answer()
                await update_user_stats(duel["p1"], gems=-bet)
                await update_user_stats(duel["p2"], gems=-bet)

            inv1, inv2 = await get_inventory(duel["p1"]), await get_inventory(duel["p2"])
            hp1 = 100 + (25 if inv1.get("armor") else 0)
            hp2 = 100 + (25 if inv2.get("armor") else 0)
            duel.update({
                "started": True,
                "turn": duel["p1"],
                "turns_played": 0,
                "ts": time.time(),
                "max": {duel["p1"]: hp1, duel["p2"]: hp2},
                "hp": {duel["p1"]: hp1, duel["p2"]: hp2},
                "en": {duel["p1"]: 1, duel["p2"]: 1},
                "guard": {duel["p1"]: False, duel["p2"]: False},
                "bleed": {duel["p1"]: 0, duel["p2"]: 0},
                "atk": {
                    duel["p1"]: 25 if inv1.get("demon_blade") else (15 if inv1.get("katana") else 0),
                    duel["p2"]: 25 if inv2.get("demon_blade") else (15 if inv2.get("katana") else 0),
                },
                "logs": ["Duel started! Gear & stats locked in."],
            })
            txt, kb = _duel_view(duel)
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
            return await query.answer("⚔️ Fight!")

        if act == "to":
            if uid not in (duel["p1"], duel["p2"]) or uid == duel["turn"]:
                return await query.answer("⏳ Only the waiting player can claim timeout!", show_alert=True)
            rem = int(60 - (time.time() - duel["ts"]))
            if rem > 0:
                return await query.answer(f"⏳ Wait {rem}s before claiming AFK win!", show_alert=True)
            ACTIVE_DUELS.pop(did, None)
            opp = duel["p1"] if uid == duel["p2"] else duel["p2"]
            uname = duel["n1"] if uid == duel["p1"] else duel["n2"]
            win_gems = duel["bet"] * 2 if duel["bet"] else 40
            await update_user_stats(uid, gems=win_gems, xp=25, wins=1)
            await update_user_stats(opp, losses=1)
            await query.message.edit_text(f"⏱️ <b>{html.escape(uname)} WINS BY TIMEOUT!</b>\n💎 Prize: <code>+{win_gems:,} Gems</code>", parse_mode="HTML")
            return await query.answer()

        if act == "ff":
            if uid not in (duel["p1"], duel["p2"]):
                return await query.answer("❌ Not your duel!", show_alert=True)
            ACTIVE_DUELS.pop(did, None)
            win_id = duel["p2"] if uid == duel["p1"] else duel["p1"]
            win_name = duel["n2"] if uid == duel["p1"] else duel["n1"]
            lose_name = duel["n1"] if uid == duel["p1"] else duel["n2"]
            win_gems = duel["bet"] * 2 if duel["bet"] else 0
            if win_gems:
                await update_user_stats(win_id, gems=win_gems, wins=1)
                await update_user_stats(uid, losses=1)
            await query.message.edit_text(
                f"🏳️ <b>{html.escape(lose_name)} surrendered!</b>\n🏆 Winner: <b>{html.escape(win_name)}</b>"
                + (f" (<code>+{win_gems:,} 💎</code>)" if win_gems else ""),
                parse_mode="HTML",
            )
            return await query.answer()

        if act == "mv":
            mv = parts[4]
            if uid != duel["turn"]:
                return await query.answer("⏳ Not your turn!", show_alert=True)
            opp = duel["p2"] if uid == duel["p1"] else duel["p1"]
            uname = duel["n1"] if uid == duel["p1"] else duel["n2"]
            oname = duel["n2"] if uid == duel["p1"] else duel["n1"]

            if mv == "ult" and duel["en"][uid] < 2:
                return await query.answer("⚡ Need 2 Energy for Ultimate!", show_alert=True)

            if mv == "item":
                inv = await get_inventory(uid)
                if inv.get("energy", 0) > 0:
                    await add_inventory_item(uid, "energy", -1)
                    duel["hp"][uid] = min(duel["max"][uid], duel["hp"][uid] + 30)
                    duel["en"][uid] = min(4, duel["en"][uid] + 2)
                    duel["logs"].append(f"⚡ {uname} drank Energy Drink (+30 HP, +2⚡)!")
                elif inv.get("smoke_bomb", 0) > 0 and duel["bet"] > 0:
                    await add_inventory_item(uid, "smoke_bomb", -1)
                    ACTIVE_DUELS.pop(did, None)
                    refund = duel["bet"] // 2
                    await update_user_stats(uid, gems=refund)
                    await update_user_stats(opp, gems=duel["bet"] + (duel["bet"] - refund))
                    await query.message.edit_text(f"💣 <b>{html.escape(uname)} threw a Smoke Bomb and escaped!</b>\n💸 Refunded <code>{refund:,} 💎</code>!", parse_mode="HTML")
                    return await query.answer("💣 Escaped!")
                else:
                    return await query.answer("🎒 Need an Energy Drink or Smoke Bomb to use!", show_alert=True)
            elif mv == "guard":
                duel["guard"][uid] = True
                duel["hp"][uid] = min(duel["max"][uid], duel["hp"][uid] + 12)
                duel["en"][uid] = min(4, duel["en"][uid] + 1)
                duel["logs"].append(f"🛡️ {uname} guarded (+12 HP, +1⚡)!")
            else:
                if mv == "strike":
                    dmg = random.randint(18, 30) + duel["atk"][uid]
                    duel["en"][uid] = min(4, duel["en"][uid] + 1)
                    crit = random.random() < 0.18
                    if crit:
                        dmg = int(dmg * 1.5)
                    tag = "💥 CRIT! " if crit else "⚔️ "
                else:
                    duel["en"][uid] -= 2
                    dmg = random.randint(34, 54) + duel["atk"][uid]
                    duel["bleed"][opp] = 2
                    tag = "🔥 ULT! "

                if duel["guard"][opp]:
                    duel["guard"][opp] = False
                    if mv == "ult":
                        ref = int(dmg * 0.35)
                        dmg = max(8, dmg // 2)
                        duel["hp"][uid] = max(1, duel["hp"][uid] - ref)
                        duel["logs"].append(f"🛡️ {oname} countered for {ref} DMG!")
                    else:
                        dmg = max(5, dmg // 2)

                duel["hp"][opp] = max(0, duel["hp"][opp] - dmg)
                duel["logs"].append(f"{tag}{uname} hit {oname} for {dmg} DMG!")

            # Bleed tick at start of opponent's turn
            if duel["hp"][opp] > 0 and duel["bleed"][opp] > 0:
                duel["bleed"][opp] -= 1
                duel["hp"][opp] = max(0, duel["hp"][opp] - 8)
                duel["logs"].append(f"🩸 {oname} took 8 Bleed DMG!")

            duel["turns_played"] += 1
            duel["ts"] = time.time()

            if duel["hp"][opp] == 0:
                ACTIVE_DUELS.pop(did, None)
                bet = duel["bet"]
                pair = tuple(sorted((duel["p1"], duel["p2"])))
                if bet > 0:
                    prize = bet * 2
                    xp_gain = 80 if XP_BOOST.get(uid, 0) > time.time() else 40
                    await update_user_stats(uid, gems=prize, xp=xp_gain, wins=1)
                    await update_user_stats(opp, losses=1)
                    reward_txt = f"💎 Won: <code>+{prize:,} Gems</code> • ✨ <code>+{xp_gain} XP</code>"
                else:
                    if time.time() - FREE_DUEL_CD.get(pair, 0) >= 180 and duel["turns_played"] >= 3:
                        FREE_DUEL_CD[pair] = time.time()
                        xp_gain = 60 if XP_BOOST.get(uid, 0) > time.time() else 30
                        await update_user_stats(uid, gems=60, xp=xp_gain, wins=1)
                        await update_user_stats(opp, losses=1)
                        reward_txt = f"💎 Reward: <code>+60 Gems</code> • ✨ <code>+{xp_gain} XP</code>"
                    else:
                        await update_user_stats(uid, wins=1)
                        await update_user_stats(opp, losses=1)
                        reward_txt = "🌸 Friendly Victory!"

                logs = "\n".join(f"• {html.escape(x)}" for x in duel["logs"][-2:])
                await query.message.edit_text(
                    f"🏆 <b>{html.escape(uname)} WINS THE DUEL!</b>\n\n<blockquote>{logs}</blockquote>\n\n{reward_txt}",
                    parse_mode="HTML",
                )
                return await query.answer("🏆 Victory!")

            duel["turn"] = opp
            txt, kb = _duel_view(duel)
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
            return await query.answer()

    # --- Raid Boss ---
    if d.startswith("lg_boss_"):
        act = d.split("_")[2]
        cid = query.message.chat.id
        boss = ACTIVE_BOSS.get(cid)
        if not boss:
            return await query.answer("🏆 Boss already defeated or escaped!", show_alert=True)
        now = time.time()
        cd = BOSS_CD.get((cid, uid), 0)
        if now < cd:
            return await query.answer(f"⏳ Cooldown: {int(cd - now)}s left!", show_alert=True)

        inv = await get_inventory(uid)
        uname = query.from_user.first_name or "Hero"
        boss["last_hit"] = now

        if act == "brace":
            BOSS_CD[(cid, uid)] = now + 12
            BOSS_BRACE[(cid, uid)] = now + 35
            boss["combo"] = min(10, boss["combo"] + 2)
            await update_user_stats(uid, gems=12, xp=10)
            boss["last_log"] = f"🛡️ {uname} braced & boosted Party Combo to +{boss['combo']*5}%!"
            txt, kb = _boss_view(boss)
            try:
                await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
            except TelegramBadRequest:
                pass
            return await query.answer("🛡️ Braced! +2 Combo (+12 💎)")

        is_burst = act == "burst"
        base = random.randint(85, 145) if is_burst else random.randint(40, 75)
        gear_bonus = 65 if inv.get("demon_blade") else (40 if inv.get("katana") else 0)
        dmg = int((base + gear_bonus) * (1 + boss["combo"] * 0.05))
        note = ""

        if boss["state"] == "shield":
            if is_burst or inv.get("demon_blade"):
                boss["state"] = None
                note = " [💥SHIELD BROKEN!]"
            else:
                dmg = max(12, dmg // 3)
                note = " [♾️Blocked 66%]"
        elif boss["state"] == "dodge":
            if is_burst:
                boss["state"] = None
                note = " [💥LIMBO PIERCED!]"
            elif random.random() < 0.45:
                dmg = 0
                note = " [👁️DODGED!]"
        elif boss["state"] == "reflect":
            boss["state"] = None
            if BOSS_BRACE.get((cid, uid), 0) > now or inv.get("armor"):
                note = " [🛡️Counter Blocked]"
            else:
                await update_user_stats(uid, gems=-25)
                note = " [🩸Countered -25💎]"

        boss["hp"] = max(0, boss["hp"] - dmg)
        boss["combo"] = min(10, boss["combo"] + 1)
        prev_d = boss["dmg_log"].get(uid, (uname, 0))[1]
        boss["dmg_log"][uid] = (uname, prev_d + dmg)

        next_cd = 18 if is_burst else 8
        skill_msg = ""
        if boss["hp"] > 0:
            if not boss["enraged"] and boss["hp"] <= boss["max"] // 2:
                boss["enraged"] = True
                boss["state"] = "shield"
                skill_msg = f" | {BOSS_ROSTER[boss['name']]['enrage']}"
            elif random.random() < 0.30:
                sname, stype = random.choice(BOSS_ROSTER[boss["name"]]["skills"])
                if stype == "stun":
                    if BOSS_BRACE.get((cid, uid), 0) <= now:
                        next_cd += 8
                        skill_msg = f" | ⚡ {sname} (+8s Stun)"
                elif stype == "heal":
                    heal = 85 if not boss["enraged"] else 120
                    boss["hp"] = min(boss["max"], boss["hp"] + heal)
                    skill_msg = f" | 🩸 {sname} (+{heal} HP)"
                else:
                    boss["state"] = stype
                    skill_msg = f" | 🌀 {sname}!"

        BOSS_CD[(cid, uid)] = now + next_cd
        await update_user_stats(uid, gems=15, xp=12)

        if boss["hp"] == 0:
            ACTIVE_BOSS.pop(cid, None)
            mvp_uid, (mvp_n, mvp_d) = max(boss["dmg_log"].items(), key=lambda x: x[1][1])
            await update_user_stats(uid, gems=250, xp=75)
            await update_user_stats(mvp_uid, gems=180, xp=50)
            for p_uid, (_, p_dmg) in boss["dmg_log"].items():
                if p_uid not in (uid, mvp_uid):
                    await update_user_stats(p_uid, gems=min(90, 30 + p_dmg // 10), xp=25)

            drop_txt = ""
            if random.random() < 0.25:
                drop_k = random.choice(("smoke_bomb", "energy", "lucky_charm", "xp_boost"))
                await add_inventory_item(mvp_uid, drop_k, 1)
                drop_txt = f"\n🎁 <b>Rare Drop ({html.escape(mvp_n)}):</b> <code>{ITEM_MAP[drop_k]['name']}</code>!"

            await query.message.edit_text(
                f"🏆 <b>{html.escape(boss['name'].upper())} DEFEATED!</b>\n\n"
                f"⚔️ <b>Final Blow:</b> {html.escape(query.from_user.full_name)} (<code>+250 💎</code>)\n"
                f"👑 <b>MVP:</b> {html.escape(mvp_n)} (<code>{mvp_d:,} DMG</code>, <code>+180 💎</code>)"
                f"{drop_txt}\n\n✨ <i>All raiders received bonus Gems & XP!</i>",
                parse_mode="HTML",
            )
            return await query.answer("🏆 BOSS SLAIN!")

        boss["last_log"] = f"{uname} used {'BURST' if is_burst else 'Strike'} for {dmg} DMG!{note}{skill_msg}"
        txt, kb = _boss_view(boss)
        try:
            await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer(f"💥 {dmg} DMG! (+15 💎)")

    # --- Mini-Games (Owner-Locked) ---
    if d.startswith("lg_rps_"):
        _, _, o_s, bet_s, up = d.split("_")
        o_id, bet = int(o_s), int(bet_s)
        if uid != o_id:
            return await query.answer("❌ Start your own /rps!", show_alert=True)
        if bet > 0 and (await get_user_stats(uid))["gems"] < bet:
            return await query.answer("💢 Not enough Gems!", show_alert=True)
        bp = random.choice(["rock", "paper", "scissors"])
        win = (up, bp) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]
        if up == bp:
            res = "🤝 <b>Tie!</b> No Gems lost."
        elif win:
            gain = bet if bet else 25
            await update_user_stats(uid, gems=gain)
            res = f"🎉 <b>You win!</b> <code>+{gain:,} 💎</code>"
        else:
            if bet:
                await update_user_stats(uid, gems=-bet)
            res = f"💓 <b>Ruka wins!</b>" + (f" <code>-{bet:,} 💎</code>" if bet else "")
        await query.message.edit_text(f"🎮 You: <b>{up.title()}</b> | Ruka: <b>{bp.title()}</b>\n\n{res}", parse_mode="HTML")
        return await query.answer()

    if d.startswith("lg_guess_"):
        _, _, o_s, bet_s, sec, pick = d.split("_")
        o_id, bet = int(o_s), int(bet_s)
        if uid != o_id:
            return await query.answer("❌ Start your own /guess!", show_alert=True)
        if bet > 0 and (await get_user_stats(uid))["gems"] < bet:
            return await query.answer("💢 Not enough Gems!", show_alert=True)
        if sec == pick:
            gain = bet * 3 if bet else 30
            await update_user_stats(uid, gems=gain)
            await query.message.edit_text(f"🎉 <b>Spot on!</b> It was <code>{sec}</code>! (<code>+{gain:,} 💎</code>)", parse_mode="HTML")
        else:
            if bet:
                await update_user_stats(uid, gems=-bet)
            await query.message.edit_text(f"😅 <b>Nope!</b> It was <code>{sec}</code>, not <code>{pick}</code>!" + (f" (<code>-{bet:,} 💎</code>)" if bet else ""), parse_mode="HTML")
        return await query.answer()

    if d.startswith("lg_triv_"):
        _, _, tid, idx_s = d.split("_")
        tr = LIVE_TRIVIA.pop(tid, None)
        if not tr:
            return await query.answer("⌛ Trivia expired!", show_alert=True)
        _, opts, cor = tr
        if int(idx_s) == cor:
            await update_user_stats(uid, gems=40, xp=20)
            await query.message.edit_text(f"✅ <b>Correct!</b> <code>{opts[cor]}</code>\n💎 <code>+40 Gems</code> • ✨ <code>+20 XP</code>", parse_mode="HTML")
        else:
            await query.message.edit_text(f"❌ <b>Wrong!</b> Answer: <code>{opts[cor]}</code>", parse_mode="HTML")
        return await query.answer()


# ==============================================================================
# 8. ANTI-SPAM XP LISTENER + RANK-UP CELEBRATION
# ==============================================================================
@router.message(F.chat.type.in_({"group", "supergroup"}), F.text, ~F.text.startswith(("/", "!")))
async def xp_listener(message: Message):
    u = message.from_user
    if u and not u.is_bot and len(message.text.strip()) >= 3:
        NAME_CACHE[u.id] = u.full_name or u.first_name
        now = time.time()
        if now - XP_CD.get(u.id, 0) >= 40:
            XP_CD[u.id] = now
            old_xp = (await get_user_stats(u.id))["xp"]
            old_rank = get_rank(old_xp)
            gain = random.randint(6, 12) * (2 if XP_BOOST.get(u.id, 0) > now else 1)
            await update_user_stats(u.id, gems=3, xp=gain)
            new_rank = get_rank(old_xp + gain)
            if new_rank != old_rank:
                try:
                    await message.reply(
                        f"🎊 <b>RANK UP!</b>\n🌸 <b>{html.escape(u.first_name)}</b> advanced from <i>{old_rank}</i> → <b>{new_rank}</b>! 💓",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
    raise SkipHandler()