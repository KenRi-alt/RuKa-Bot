import html
import time
import random
import hashlib
from io import BytesIO
from collections import OrderedDict
from datetime import datetime, timezone

import aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

from RUKA.utils.db import (
    get_pool,
    set_marriage,
    get_marriage_info,
    get_partner,
    remove_marriage,
    add_relation,
    remove_relation,
    runaway_family,
    get_family,
    set_profile,
    get_profile,
    get_user_stats,
    update_user_stats,
    get_inventory,
    add_inventory_item,
)
from RUKA.utils.image_gen import generate_family_tree

router = Router()

ROB_CD: dict[int, float] = {}
KILL_CD: dict[int, float] = {}
_HTTP: aiohttp.ClientSession | None = None


class _NameCache(OrderedDict):
    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        if len(self) > 400:
            self.popitem(last=False)


NAME_CACHE = _NameCache()


async def _session() -> aiohttp.ClientSession:
    global _HTTP
    if _HTTP is None or _HTTP.closed:
        _HTTP = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    return _HTTP


async def _fetch_json(url: str):
    try:
        s = await _session()
        async with s.get(url) as r:
            if r.status == 200:
                return await r.json()
    except Exception:
        pass
    return None


async def _get_gif(ep: str) -> str | None:
    d = await _fetch_json(f"https://api.waifu.pics/sfw/{ep}")
    if isinstance(d, dict) and d.get("url"):
        return d["url"]
    nb = await _fetch_json(f"https://nekos.best/api/v2/{ep}")
    if isinstance(nb, dict) and nb.get("results"):
        return nb["results"][0].get("url")
    og = await _fetch_json(f"https://api.otakugifs.xyz/gif?reaction={ep}")
    if isinstance(og, dict) and og.get("url"):
        return og["url"]
    return None


async def _get_pfp(bot, uid: int) -> BytesIO | None:
    try:
        ph = await bot.get_user_profile_photos(uid, limit=1)
        if ph.total_count > 0:
            f = await bot.get_file(ph.photos[0][-1].file_id)
            b = BytesIO()
            await bot.download_file(f.file_path, b)
            b.seek(0)
            return b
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


def _mention(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={uid}">{html.escape(name or "User")}</a>'


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


async def _existing_rel(u1: int, u2: int) -> str | None:
    if await get_partner(u1) == u2:
        return "Spouse"
    for f in await get_family(u1):
        if f["relative_id"] == u2:
            return f["relation_type"]
    return None


async def _clear_heir_if(uid: int, target_id: int = None):
    s = await get_user_stats(uid)
    hid = s.get("heir_id")
    if not hid:
        return
    if target_id is None or hid == target_id:
        pool = await get_pool()
        async with pool.acquire() as c:
            await c.execute("UPDATE user_stats SET heir_id=NULL WHERE user_id=$1", uid)


async def _send_gif_or_text(message: Message, url: str | None, cap: str, kb: InlineKeyboardMarkup = None):
    if url:
        try:
            if url.lower().endswith(".gif"):
                return await message.reply_animation(url, caption=cap, reply_markup=kb, parse_mode="HTML")
            return await message.reply_photo(url, caption=cap, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    return await message.reply(cap, reply_markup=kb, parse_mode="HTML")


# ==============================================================================
# 1. 23 ANIME GIF REACTIONS (With Return-Action Buttons!)
# ==============================================================================
# (endpoint, targeted_tpl, solo_tpl, return_btn_label_or_None)
GIF_REACTIONS = {
    "hug": ("hug", "🤗 {u1} gives {u2} a warm hug!", "🤗 {u1} sends a warm hug to everyone!", "🤗 Hug Back"),
    "kiss": ("kiss", "💋 {u1} kisses {u2}!", "💋 {u1} blows a kiss~", "💋 Kiss Back"),
    "slap": ("slap", "💢 <b>SLAP!</b> {u1} slapped {u2}!", "💢 {u1} is slapping the air!", "💢 Slap Back"),
    "pat": ("pat", "👋 {u1} gently pats {u2}~", "👋 {u1} is looking for headpats~", "👋 Pat Back"),
    "cuddle": ("cuddle", "🌸 {u1} cuddles {u2}!", "🌸 {u1} wants cuddles~", "🌸 Cuddle Back"),
    "poke": ("poke", "👉 {u1} pokes {u2}!", "👉 {u1} pokes around~", "👉 Poke Back"),
    "wink": ("wink", "😉 {u1} winks at {u2}!", "😉 {u1} gives a playful wink~", None),
    "cringe": ("cringe", "😬 {u1} cringes at {u2}...", "😬 {u1} is cringing hard...", None),
    "bite": ("bite", "🧛 {u1} bites {u2}!", "🧛 {u1} looks hungry...", "🧛 Bite Back"),
    "bonk": ("bonk", "🔨 <b>BONK!</b> {u1} bonks {u2}!", "🔨 {u1} bonks themselves!", "🔨 Bonk Back"),
    "blush": ("blush", "😳 {u1} is blushing because of {u2}!", "😳 {u1} is blushing~", None),
    "cry": ("cry", "😭 {u1} is crying on {u2}'s shoulder...", "😭 {u1} is crying...", None),
    "dance": ("dance", "💃 {u1} dances with {u2}!", "💃 {u1} is vibing & dancing!", None),
    "smile": ("smile", "😊 {u1} smiles warmly at {u2}!", "😊 {u1} smiles brightly~", None),
    "wave": ("wave", "👋 {u1} waves at {u2}!", "👋 {u1} waves hello to everyone!", "👋 Wave Back"),
    "highfive": ("highfive", "🙌 {u1} high-fives {u2}!", "🙌 {u1} wants a high-five!", "🙌 High-Five"),
    "handhold": ("handhold", "🤝 {u1} holds hands with {u2}!", "🤝 {u1} reaches out a hand~", "🤝 Hold Back"),
    "tickle": ("tickle", "🤭 {u1} tickles {u2}!", "🤭 {u1} is in a ticklish mood!", "🤭 Tickle Back"),
    "yeet": ("yeet", "🚀 {u1} <b>YEETS</b> {u2} into orbit!", "🚀 {u1} yeets away!", "🚀 Yeet Back"),
    "happy": ("happy", "✨ {u1} is super happy with {u2}!", "✨ {u1} is bursting with joy!", None),
    "smug": ("smug", "😏 {u1} gives {u2} a smug look~", "😏 {u1} looks super smug~", None),
    "glare": ("glare", "👀 {u1} glares at {u2}...", "👀 {u1} is glaring suspiciously...", None),
    "sleep": ("sleep", "😴 {u1} fell asleep next to {u2}~", "😴 {u1} fell fast asleep~", None),
}


@router.message(Command(*GIF_REACTIONS.keys(), prefix="/!"))
async def gif_reaction_cmd(message: Message):
    cmd = _cmd(message)
    ep, tpl_t, tpl_s, ret_label = GIF_REACTIONS[cmd]
    u = message.from_user
    NAME_CACHE[u.id] = u.full_name or u.first_name
    url = await _get_gif(ep)
    if not url:
        return await message.reply("💢 Couldn't fetch anime GIF right now—try again in a moment!", parse_mode="HTML")

    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else None
    kb = None
    if t and t.id != u.id:
        NAME_CACHE[t.id] = t.full_name or t.first_name
        cap = tpl_t.format(u1=_mention(u.id, u.first_name), u2=_mention(t.id, t.first_name))
        if ret_label and not t.is_bot:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=ret_label, callback_data=f"soc_rx_{cmd}_{u.id}_{t.id}", style="primary")
            ]])
    else:
        cap = tpl_s.format(u1=_mention(u.id, u.first_name))
    await _send_gif_or_text(message, url, cap, kb)


# ==============================================================================
# 2. REAL BALANCED RPG /rob & /kill (Family-Safe, KO-Checked, No Free Heir Gems)
# ==============================================================================
@router.message(Command("rob", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def rob_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("🥷 Reply to someone's message to rob them!", parse_mode="HTML")
    u, t = message.from_user, message.reply_to_message.from_user
    NAME_CACHE[u.id], NAME_CACHE[t.id] = u.full_name, t.full_name
    if t.id == u.id or t.is_bot:
        return await message.reply("💢 You can't rob yourself or a bot!", parse_mode="HTML")
    if await _existing_rel(u.id, t.id):
        return await message.reply("💝 You can't rob your own Spouse or Family!", parse_mode="HTML")

    now = time.time()
    us = await get_user_stats(u.id)
    if us["ko_until"] > now:
        return await message.reply(f"🏥 You're KO'd for <code>{int(us['ko_until'] - now)}s</code>! Rest up first.", parse_mode="HTML")
    if now - ROB_CD.get(u.id, 0) < 300:
        return await message.reply(f"⏳ Lay low! Wait <code>{int(300 - (now - ROB_CD[u.id]))}s</code> before robbing again.", parse_mode="HTML")

    ROB_CD[u.id] = now
    u_inv, t_inv = await get_inventory(u.id), await get_inventory(t.id)
    ts = await get_user_stats(t.id)
    gif = await _get_gif("yeet") or await _get_gif("bonk")

    chance = 0.45 + (0.25 if u_inv.get("cloak", 0) > 0 else 0) - (0.30 if t_inv.get("armor", 0) > 0 else 0)
    u_m, t_m = _mention(u.id, u.first_name), _mention(t.id, t.first_name)

    if ts["gems"] < 25:
        cap = f"💨 {u_m} checked {t_m}'s pockets... completely broke! (<i>Need ≥25 💎 to rob</i>)"
    elif random.random() < max(0.10, chance):
        stolen = random.randint(20, min(250, max(25, ts["gems"] // 4)))
        await update_user_stats(t.id, gems=-stolen)
        await update_user_stats(u.id, gems=stolen)
        armor_note = " <i>(Pierced Heavy Armor!)</i>" if t_inv.get("armor") else ""
        cap = f"🥷 <b>HEIST SUCCESS!</b>\n{u_m} stole <code>{stolen:,} 💎</code> from {t_m}!{armor_note}"
    else:
        if u_inv.get("smoke_bomb", 0) > 0:
            await add_inventory_item(u.id, "smoke_bomb", -1)
            cap = f"💣 <b>ESCAPED!</b>\n{u_m} got caught robbing {t_m}, but threw a <b>Smoke Bomb</b> for <code>0 💎</code> fine!"
        else:
            fine = min(35, us["gems"])
            if fine > 0:
                await update_user_stats(u.id, gems=-fine)
            cap = f"🚔 <b>BUSTED!</b>\n{u_m} failed to rob {t_m} and paid a <code>{fine} 💎</code> fine!"

    await _send_gif_or_text(message, gif, cap)


@router.message(Command("kill", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def kill_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("⚔️ Reply to someone's message to attack them!", parse_mode="HTML")
    u, t = message.from_user, message.reply_to_message.from_user
    NAME_CACHE[u.id], NAME_CACHE[t.id] = u.full_name, t.full_name
    if t.id == u.id or t.is_bot:
        return await message.reply("💢 You can't attack yourself or a bot!", parse_mode="HTML")
    if await _existing_rel(u.id, t.id):
        return await message.reply("💝 You can't attack your own Spouse or Family!", parse_mode="HTML")

    now = time.time()
    us, ts = await get_user_stats(u.id), await get_user_stats(t.id)
    if us["ko_until"] > now:
        return await message.reply(f"🏥 You're KO'd for <code>{int(us['ko_until'] - now)}s</code>!", parse_mode="HTML")
    if ts["ko_until"] > now:
        return await message.reply(f"🏥 {html.escape(t.first_name)} is already KO'd for <code>{int(ts['ko_until'] - now)}s</code>!", parse_mode="HTML")
    if now - KILL_CD.get(u.id, 0) < 300:
        return await message.reply(f"⏳ Weapon cooling down! Wait <code>{int(300 - (now - KILL_CD[u.id]))}s</code>.", parse_mode="HTML")

    KILL_CD[u.id] = now
    u_inv, t_inv = await get_inventory(u.id), await get_inventory(t.id)
    gif = await _get_gif("kill") or await _get_gif("slap")
    chance = (
        0.42
        + (0.30 if u_inv.get("demon_blade", 0) > 0 else (0.18 if u_inv.get("katana", 0) > 0 else 0))
        - (0.22 if t_inv.get("armor", 0) > 0 else 0)
    )
    u_m, t_m = _mention(u.id, u.first_name), _mention(t.id, t.first_name)

    if random.random() < max(0.15, chance):
        if t_inv.get("revive", 0) > 0:
            await add_inventory_item(t.id, "revive", -1)
            cap = f"🧪 <b>REVIVED!</b>\n{u_m} struck {t_m} down, but their <b>Revive Potion</b> brought them back!"
        else:
            loot = min(300, max(10, int(ts["gems"] * 0.15))) if ts["gems"] >= 20 else 0
            await update_user_stats(t.id, gems=-loot, ko_until=now + 120)
            await update_user_stats(u.id, gems=loot + 25, xp=20)
            cap = f"⚔️ <b>ELIMINATED!</b>\n{u_m} defeated {t_m} (KO 2m) and looted <code>{loot + 25:,} 💎</code>!"
            if loot > 0 and ts.get("heir_id") and ts["heir_id"] > 0:
                heir_id = ts["heir_id"]
                heir_payout = max(10, loot // 2)
                heir_name = await _resolve_name(message.bot, heir_id)
                await update_user_stats(heir_id, gems=heir_payout)
                cap += f"\n📜 <b>Inheritance:</b> {_mention(heir_id, heir_name)} received <code>{heir_payout:,} 💎</code>!"
    else:
        fine = min(20, us["gems"])
        if fine > 0:
            await update_user_stats(u.id, gems=-fine)
        cap = f"🛡️ <b>SURVIVED!</b>\n{t_m} dodged {u_m}'s attack! (<code>-{fine} 💎</code>)"

    await _send_gif_or_text(message, gif, cap)


# ==============================================================================
# 3. MARRIAGE, INTERACTIVE /date & /marriagestatus
# ==============================================================================
DATE_SPOTS = {
    "wheel": ("🎡 Ferris Wheel", "You watched the city lights sparkle together from the top of the Ferris wheel!"),
    "ramen": ("🍜 Midnight Ramen", "Shared steaming bowls of tonkotsu ramen at a cozy corner stall!"),
    "beach": ("🏖️ Sunset Beach", "Walked barefoot along the glowing shoreline while the waves rolled in!"),
    "shrine": ("⛩️ Summer Shrine", "Made a wish together under the lantern-lit torii gate!"),
}


@router.message(Command("marry", prefix="/!"))
async def marry_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("💍 Reply to someone to propose!", parse_mode="HTML")
    u, t = message.from_user, message.reply_to_message.from_user
    NAME_CACHE[u.id], NAME_CACHE[t.id] = u.full_name, t.full_name
    if t.id == u.id or t.is_bot:
        return await message.reply("💢 You can't marry yourself or a bot!", parse_mode="HTML")
    if await get_partner(u.id):
        return await message.reply("💢 You are already married!", parse_mode="HTML")
    if await get_partner(t.id):
        return await message.reply(f"💢 <b>{html.escape(t.full_name)}</b> is already married!", parse_mode="HTML")
    if rel := await _existing_rel(u.id, t.id):
        return await message.reply(f"💢 You are already <b>{html.escape(rel)}</b>!", parse_mode="HTML")

    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💍 Accept", callback_data=f"soc_m_acc_{t.id}_{u.id}", style="success"),
        InlineKeyboardButton(text="💔 Decline", callback_data=f"soc_m_rej_{t.id}_{u.id}", style="danger"),
    ]])
    await message.reply(
        f"💍 <b>Marriage Proposal!</b>\n\n{_mention(u.id, u.first_name)} proposes to {_mention(t.id, t.first_name)}! 🌸",
        reply_markup=btn,
        parse_mode="HTML",
    )


@router.message(Command("divorce", prefix="/!"))
async def divorce_cmd(message: Message):
    if not await get_partner(message.from_user.id):
        return await message.reply("💢 You aren't married!", parse_mode="HTML")
    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💔 Confirm Divorce", callback_data=f"soc_div_yes_{message.from_user.id}", style="danger"),
        InlineKeyboardButton(text="🌸 Stay Together", callback_data=f"soc_div_no_{message.from_user.id}", style="success"),
    ]])
    await message.reply("💔 Are you sure you want to divorce your partner?", reply_markup=btn, parse_mode="HTML")


@router.message(Command("partner", "marriagestatus", "date", prefix="/!"))
async def marriage_info_cmds(message: Message):
    cmd = _cmd(message)
    if cmd == "date":
        uid, now = message.from_user.id, time.time()
        pid = await get_partner(uid)
        if not pid:
            return await message.reply("💔 You need a partner first! Propose with <code>/marry</code>~ 🌸", parse_mode="HTML")
        s = await get_user_stats(uid)
        if now - float(s.get("last_date") or 0) < 86400:
            h, m = divmod(int(86400 - (now - float(s["last_date"]))) // 60, 60)
            return await message.reply(f"⏳ Already went on a date today! Next date in <code>{h}h {m}m</code>~", parse_mode="HTML")
        pname = await _resolve_name(message.bot, pid)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🎡 Ferris Wheel", callback_data=f"soc_date_{uid}_wheel", style="primary"),
                InlineKeyboardButton(text="🍜 Midnight Ramen", callback_data=f"soc_date_{uid}_ramen", style="success"),
            ],
            [
                InlineKeyboardButton(text="🏖️ Sunset Beach", callback_data=f"soc_date_{uid}_beach", style="primary"),
                InlineKeyboardButton(text="⛩️ Summer Shrine", callback_data=f"soc_date_{uid}_shrine", style="danger"),
            ],
        ])
        return await message.reply(
            f"🌹 <b>Date Night with {html.escape(pname)}!</b>\nPick where you want to go together~ 💓",
            reply_markup=kb,
            parse_mode="HTML",
        )

    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    info = await get_marriage_info(t.id)
    if not info:
        return await message.reply(f"🔎 <b>{html.escape(t.full_name)}</b> is currently single.", parse_mode="HTML")

    pname = await _resolve_name(message.bot, info["partner_id"])
    mdate = info["marriage_date"].replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - mdate
    hrs = delta.seconds // 3600
    mins = (delta.seconds % 3600) // 60
    ring = "✅ Equipped" if (await get_inventory(t.id)).get("gold_ring", 0) > 0 else "❌ None"
    await message.reply(
        f"💞 <b>Marriage Status — {html.escape(t.first_name)}</b>\n\n"
        f"💍 <b>Partner:</b> {_mention(info['partner_id'], pname)}\n"
        f"⏳ <b>Together For:</b> <code>{delta.days}d {hrs}h {mins}m</code>\n"
        f"✨ <b>Gold Ring:</b> {ring}",
        parse_mode="HTML",
    )


# ==============================================================================
# 4. FAMILY, INHERITANCE (/setheir, /heir) & VISUAL /tree
# ==============================================================================
REL_MAP = {
    "adopt": ("Child", "Parent", "🏠 {u} wants to adopt {t}!"),
    "sibling": ("Sibling", "Sibling", "👫 {u} wants {t} as their Sibling!"),
    "makemom": ("Mom", "Child", "👩 {u} wants {t} to be their Mom!"),
    "makedad": ("Dad", "Child", "👨 {u} wants {t} to be their Dad!"),
    "cousin": ("Cousin", "Cousin", "🤝 {u} wants {t} as their Cousin!"),
    "pet": ("Pet", "Owner", "🐶 {u} wants {t} as the family Pet!"),
}


@router.message(Command(*REL_MAP.keys(), prefix="/!"))
async def family_request_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("🏡 Reply to someone to send a family request!", parse_mode="HTML")
    cmd = _cmd(message)
    u, t = message.from_user, message.reply_to_message.from_user
    NAME_CACHE[u.id], NAME_CACHE[t.id] = u.full_name, t.full_name
    if t.id == u.id or t.is_bot:
        return await message.reply("💢 Invalid target!", parse_mode="HTML")
    if rel := await _existing_rel(u.id, t.id):
        return await message.reply(f"💢 Already connected as <b>{html.escape(rel)}</b>!", parse_mode="HTML")

    if cmd in ("makemom", "makedad"):
        want = "Mom" if cmd == "makemom" else "Dad"
        if any(f["relation_type"] == want for f in await get_family(u.id)):
            return await message.reply(f"💢 You already have a <b>{want}</b>!", parse_mode="HTML")

    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Accept", callback_data=f"soc_fam_acc_{cmd}_{t.id}_{u.id}", style="success"),
        InlineKeyboardButton(text="❌ Decline", callback_data=f"soc_fam_rej_{cmd}_{t.id}_{u.id}", style="danger"),
    ]])
    await message.reply(
        REL_MAP[cmd][2].format(u=_mention(u.id, u.first_name), t=_mention(t.id, t.first_name)),
        reply_markup=btn,
        parse_mode="HTML",
    )


@router.message(Command("disown", "runaway", "setheir", "heir", "familyinfo", prefix="/!"))
async def family_manage_cmds(message: Message):
    cmd = _cmd(message)
    uid = message.from_user.id

    if cmd == "runaway":
        await runaway_family(uid)
        await _clear_heir_if(uid)
        return await message.reply("🏃💨 You ran away from your family! (<i>Heir reset</i>)", parse_mode="HTML")

    if cmd == "heir":
        s = await get_user_stats(uid)
        hid = s.get("heir_id")
        if not hid:
            return await message.reply("📜 You haven't set an Heir yet! Reply to your Spouse/Family with <code>/setheir</code>.", parse_mode="HTML")
        hname = await _resolve_name(message.bot, hid)
        return await message.reply(f"📜 Your official Heir is {_mention(hid, hname)}!", parse_mode="HTML")

    if cmd == "setheir":
        if not message.reply_to_message or not message.reply_to_message.from_user:
            return await message.reply("📜 Reply to your Spouse or Family Member to make them your Heir!", parse_mode="HTML")
        t = message.reply_to_message.from_user
        if not await _existing_rel(uid, t.id):
            return await message.reply("💢 Your Heir must be your Spouse or Family Member!", parse_mode="HTML")
        await update_user_stats(uid, heir_id=t.id)
        return await message.reply(f"📜 {_mention(t.id, t.first_name)} is now your official <b>Heir</b>!", parse_mode="HTML")

    if cmd == "disown":
        if not message.reply_to_message or not message.reply_to_message.from_user:
            return await message.reply("💢 Reply to a family member to disown them!", parse_mode="HTML")
        t = message.reply_to_message.from_user
        if not await _existing_rel(uid, t.id) or await get_partner(uid) == t.id:
            return await message.reply("💢 That user is not in your non-spouse family! (Use <code>/divorce</code> for spouse.)", parse_mode="HTML")
        await remove_relation(uid, t.id)
        await _clear_heir_if(uid, t.id)
        await _clear_heir_if(t.id, uid)
        return await message.reply(f"❌ Disowned <b>{html.escape(t.full_name)}</b>!", parse_mode="HTML")

    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    info, fam, s = await get_marriage_info(t.id), await get_family(t.id), await get_user_stats(t.id)
    if not fam and not info:
        return await message.reply(f"🏡 <b>{html.escape(t.first_name)}</b>'s family tree is empty!", parse_mode="HTML")

    hid = s.get("heir_id")
    lines = [f"🏡 <b>{html.escape(t.first_name)}'s Family</b>\n"]
    if info:
        pname = await _resolve_name(message.bot, info["partner_id"])
        htag = " 📜<i>(Heir)</i>" if hid == info["partner_id"] else ""
        lines.append(f"• 💍 <b>Spouse:</b> {_mention(info['partner_id'], pname)}{htag}")
    for f in fam:
        rname = await _resolve_name(message.bot, f["relative_id"])
        htag = " 📜<i>(Heir)</i>" if hid == f["relative_id"] else ""
        lines.append(f"• <b>{html.escape(f['relation_type'])}:</b> {_mention(f['relative_id'], rname)}{htag}")
    await message.reply("\n".join(lines), parse_mode="HTML")


@router.message(Command("family", "tree", prefix="/!"))
async def family_tree_cmd(message: Message):
    u = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    await message.bot.send_chat_action(message.chat.id, "upload_photo")
    info, fam = await get_marriage_info(u.id), await get_family(u.id)
    sp_name, sp_pfp, dur = None, None, ""
    if info:
        pid = info["partner_id"]
        days = (datetime.now(timezone.utc) - info["marriage_date"].replace(tzinfo=timezone.utc)).days
        dur = f"({days}d)"
        sp_name = await _resolve_name(message.bot, pid)
        sp_pfp = await _get_pfp(message.bot, pid)

    members = []
    for f in fam[:4]:
        rid = f["relative_id"]
        rname = await _resolve_name(message.bot, rid)
        members.append((rname, f["relation_type"], await _get_pfp(message.bot, rid)))

    img = generate_family_tree(u.first_name or "User", await _get_pfp(message.bot, u.id), sp_name, sp_pfp, members, dur)
    await message.reply_photo(
        BufferedInputFile(img.getvalue(), filename="tree.jpg"),
        caption=f"🌳 <b>{html.escape(u.full_name)}'s Family Tree</b>",
        parse_mode="HTML",
    )


# ==============================================================================
# 5. REPUTATION (/rep, /toprep), PROFILE (/gender, /bio) & /lovecalc
# ==============================================================================
@router.message(Command("rep", "toprep", "gender", "bio", "lovecalc", prefix="/!"))
async def rep_profile_cmds(message: Message):
    cmd = _cmd(message)
    uid = message.from_user.id

    if cmd == "toprep":
        pool = await get_pool()
        async with pool.acquire() as c:
            rows = await c.fetch("SELECT user_id, rep FROM user_stats ORDER BY rep DESC LIMIT 10")
        names = await asyncio.gather(*[_resolve_name(message.bot, r["user_id"]) for r in rows])
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = ["⭐ <b>Most Respected Users:</b>\n"]
        for i, (r, nm) in enumerate(zip(rows, names), 1):
            lines.append(f"{medals.get(i, f'<b>{i}.</b>')} {html.escape(nm[:22])} — <code>{r['rep']} Rep</code>")
        return await message.reply("\n".join(lines), parse_mode="HTML")

    if cmd == "rep":
        if not message.reply_to_message or not message.reply_to_message.from_user:
            return await message.reply("⭐ Reply to someone helpful to give them <b>+1 Rep</b>!", parse_mode="HTML")
        u, t = message.from_user, message.reply_to_message.from_user
        if t.id == u.id or t.is_bot:
            return await message.reply("💢 You can't give Rep to yourself or a bot!", parse_mode="HTML")
        now, s = time.time(), await get_user_stats(u.id)
        if now - float(s.get("last_rep") or 0) < 3600:
            rem_m = int(3600 - (now - float(s["last_rep"]))) // 60 + 1
            return await message.reply(f"⏳ Wait <code>{rem_m}m</code> before giving Rep again!", parse_mode="HTML")
        await update_user_stats(u.id, rep_ts=now)
        await update_user_stats(t.id, rep=1)
        ts = await get_user_stats(t.id)
        return await message.reply(
            f"⭐ {_mention(u.id, u.first_name)} gave <b>+1 Rep</b> to {_mention(t.id, t.first_name)}! (<i>Total: {ts['rep']}</i>)",
            parse_mode="HTML",
        )

    if cmd == "gender":
        p = message.text.split()
        if len(p) < 2 or p[1].lower() not in ("male", "female", "other"):
            return await message.reply("🌸 Usage: <code>/gender male</code>, <code>female</code>, or <code>other</code>", parse_mode="HTML")
        await set_profile(uid, gender=p[1].capitalize())
        return await message.reply(f"✅ Gender saved: <b>{p[1].capitalize()}</b>!", parse_mode="HTML")

    if cmd == "bio":
        p = message.text.split(None, 1)
        if len(p) < 2:
            return await message.reply("📝 Usage: <code>/bio &lt;your short bio&gt;</code>", parse_mode="HTML")
        bio_txt = p[1].strip()[:180]
        await set_profile(uid, bio=bio_txt)
        return await message.reply(f"📝 Bio saved! View it anytime with <code>/info</code>.\n<blockquote>{html.escape(bio_txt)}</blockquote>", parse_mode="HTML")

    # /lovecalc (daily-seeded + ship name + heart bar!)
    if message.reply_to_message and message.reply_to_message.from_user:
        n1, n2 = message.from_user.first_name or "User", message.reply_to_message.from_user.first_name or "User"
    else:
        p = message.text.split(None, 2)
        if len(p) < 3:
            return await message.reply("💘 Reply to someone or use <code>/lovecalc Name1 Name2</code>!", parse_mode="HTML")
        n1, n2 = p[1], p[2]

    pair = sorted([n1.lower(), n2.lower()])
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    seed = int(hashlib.sha256(f"lc:{day}:{pair[0]}|{pair[1]}".encode()).hexdigest()[:10], 16)
    pct = random.Random(seed).randint(1, 100)
    ship = (n1[: max(2, len(n1) // 2)] + n2[len(n2) // 2 :]).capitalize()
    hearts = "💖" * max(1, round(pct / 20)) + "🤍" * (5 - max(1, round(pct / 20)))
    verdict = (
        "Destined soulmates! 💍" if pct >= 85 else
        "Electric chemistry~ ⚡" if pct >= 60 else
        "Cute potential! 🌸" if pct >= 35 else
        "Better off as chaotic rivals 😅"
    )
    await message.reply(
        f"💘 <b>Love Calculator</b>\n\n"
        f"<b>{html.escape(n1)}</b> ❤️ <b>{html.escape(n2)}</b>\n"
        f"✨ <b>Ship Name:</b> <code>{html.escape(ship)}</code>\n"
        f"{hearts} <b>{pct}%</b>\n"
        f"<i>{verdict}</i>",
        parse_mode="HTML",
    )


# ==============================================================================
# 6. ALL SOCIAL CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith("soc_"))
async def social_callbacks(query: CallbackQuery):
    d = query.data
    uid = query.from_user.id

    # --- Reaction Back ---
    if d.startswith("soc_rx_"):
        _, _, cmd, orig_s, tgt_s = d.split("_")
        orig_id, tgt_id = int(orig_s), int(tgt_s)
        if uid != tgt_id:
            return await query.answer("❌ Only the tagged person can react back!", show_alert=True)
        ep, tpl_t, _, _ = GIF_REACTIONS[cmd]
        url = await _get_gif(ep)
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        orig_name = await _resolve_name(query.bot, orig_id)
        cap = tpl_t.format(u1=_mention(uid, query.from_user.first_name), u2=_mention(orig_id, orig_name))
        if url:
            try:
                if url.lower().endswith(".gif"):
                    await query.message.reply_animation(url, caption=cap, parse_mode="HTML")
                else:
                    await query.message.reply_photo(url, caption=cap, parse_mode="HTML")
                return await query.answer()
            except Exception:
                pass
        await query.message.reply(cap, parse_mode="HTML")
        return await query.answer()

    # --- Marriage ---
    if d.startswith("soc_m_"):
        _, _, act, tid_s, uid_s = d.split("_")
        tid, prop_id = int(tid_s), int(uid_s)
        if uid != tid:
            return await query.answer("❌ This proposal isn't for you!", show_alert=True)
        if act == "rej":
            await query.message.edit_text("💔 Proposal declined... 😭", parse_mode="HTML")
            return await query.answer()
        if await get_partner(prop_id) or await get_partner(tid):
            await query.message.edit_text("💢 One of you is already married!", parse_mode="HTML")
            return await query.answer()
        await set_marriage(prop_id, tid)
        pname = await _resolve_name(query.bot, prop_id)
        await query.message.edit_text(
            f"💖 <b>It's Official!</b>\n{_mention(prop_id, pname)} 💍 {_mention(tid, query.from_user.first_name)} are now married! 🌸",
            parse_mode="HTML",
        )
        return await query.answer("💍 Congratulations!")

    # --- Divorce ---
    if d.startswith("soc_div_"):
        _, _, act, o_s = d.split("_")
        if uid != int(o_s):
            return await query.answer("❌ Not yours!", show_alert=True)
        if act == "yes":
            pid = await get_partner(uid)
            await remove_marriage(uid)
            await _clear_heir_if(uid, pid)
            if pid:
                await _clear_heir_if(pid, uid)
            await query.message.edit_text("💔 Divorced. Both partners are single again...", parse_mode="HTML")
        else:
            await query.message.edit_text("🌸 Divorce cancelled! Stay happy together~", parse_mode="HTML")
        return await query.answer()

    # --- Interactive Date ---
    if d.startswith("soc_date_"):
        _, _, o_s, spot = d.split("_")
        if uid != int(o_s):
            return await query.answer("❌ Plan your own date with /date!", show_alert=True)
        pid = await get_partner(uid)
        if not pid:
            return await query.answer("💔 You're no longer married!", show_alert=True)
        now = time.time()
        s = await get_user_stats(uid)
        if now - float(s.get("last_date") or 0) < 86400:
            return await query.answer("⏳ Already went on a date today!", show_alert=True)

        bonus = 100 if (await get_inventory(uid)).get("gold_ring", 0) > 0 else 0
        reward = random.randint(150, 220) + bonus
        await update_user_stats(uid, gems=reward, xp=35, date_ts=now)
        await update_user_stats(pid, gems=reward, xp=35)
        title, story = DATE_SPOTS[spot]
        pname = await _resolve_name(query.bot, pid)
        ring_txt = " <i>(💍 +100 Gold Ring!)</i>" if bonus else ""
        await query.message.edit_text(
            f"🌹 <b>Romantic Date — {title}</b>\n\n"
            f"<blockquote>{story}</blockquote>\n\n"
            f"💞 {_mention(uid, query.from_user.first_name)} & {_mention(pid, pname)} each earned "
            f"<code>+{reward:,} 💎</code> & <code>+35 XP</code>!{ring_txt}",
            parse_mode="HTML",
        )
        return await query.answer("🌹 Sweet date!")

    # --- Family ---
    if d.startswith("soc_fam_"):
        _, _, act, cmd, tid_s, uid_s = d.split("_")
        tid, prop_id = int(tid_s), int(uid_s)
        if uid != tid:
            return await query.answer("❌ Not for you!", show_alert=True)
        if act == "rej":
            await query.message.edit_text("❌ Family request declined.", parse_mode="HTML")
            return await query.answer()
        if rel := await _existing_rel(prop_id, tid):
            await query.message.edit_text(f"💢 Already connected as <b>{html.escape(rel)}</b>!", parse_mode="HTML")
            return await query.answer()
        r1, r2, _ = REL_MAP[cmd]
        await add_relation(prop_id, tid, r1)
        await add_relation(tid, prop_id, r2)
        pname = await _resolve_name(query.bot, prop_id)
        await query.message.edit_text(
            f"🏡 {_mention(tid, query.from_user.first_name)} & {_mention(prop_id, pname)} are now family (<b>{r1} / {r2}</b>)! 🌸",
            parse_mode="HTML",
        )
        return await query.answer("✅ Welcome to the family!")