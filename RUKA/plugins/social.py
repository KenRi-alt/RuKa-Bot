import time, random, aiohttp
from io import BytesIO
from datetime import datetime
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from RUKA.utils.db import (
    get_pool, set_marriage, get_marriage_info, get_partner, remove_marriage,
    add_relation, remove_relation, runaway_family, get_family,
    set_profile, get_profile, get_user_stats, update_user_stats,
    get_inventory, add_inventory_item
)
from RUKA.utils.image_gen import generate_family_tree

router = Router()
ROB_CD, KILL_CD = {}, {}


async def _fetch_json(url: str):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=10) as r:
                if r.status == 200: return await r.json()
    except Exception: pass
    return None


async def _get_gif(ep: str) -> str | None:
    d = await _fetch_json(f"https://api.waifu.pics/sfw/{ep}")
    if d and "url" in d: return d["url"]
    nb = await _fetch_json(f"https://nekos.best/api/v2/{ep}")
    return nb["results"][0].get("url") if nb and nb.get("results") else None


async def _get_pfp(bot, uid: int) -> BytesIO | None:
    try:
        ph = await bot.get_user_profile_photos(uid, limit=1)
        if ph.total_count > 0:
            f = await bot.get_file(ph.photos[0][-1].file_id)
            b = BytesIO(); await bot.download_file(f.file_path, b); b.seek(0); return b
    except Exception: pass
    return None


async def _existing_rel(u1: int, u2: int) -> str | None:
    if await get_partner(u1) == u2: return "Spouse"
    for f in await get_family(u1):
        if f["relative_id"] == u2: return f["relation_type"]
    return None


# --- 1. 23 ANIME GIF REACTIONS ---
GIF_REACTIONS = {
    "hug": ("hug", "🤗 {u1} hugs {u2}!"), "kiss": ("kiss", "💋 {u1} kisses {u2}!"),
    "slap": ("slap", "💢 *SLAP!* {u1} slapped {u2}!"), "pat": ("pat", "👋 {u1} pats {u2}~"),
    "cuddle": ("cuddle", "🌸 {u1} cuddles {u2}!"), "poke": ("poke", "👉 {u1} pokes {u2}!"),
    "wink": ("wink", "😉 {u1} winks at {u2}!"), "cringe": ("cringe", "😬 {u1} cringes at {u2}..."),
    "bite": ("bite", "🧛 {u1} bites {u2}!"), "bonk": ("bonk", "🔨 *BONK!* {u1} bonks {u2}!"),
    "blush": ("blush", "😳 {u1} is blushing!"), "cry": ("cry", "😭 {u1} is crying..."),
    "dance": ("dance", "💃 {u1} is dancing!"), "smile": ("smile", "😊 {u1} smiles!"),
    "wave": ("wave", "👋 {u1} waves at {u2}!"), "highfive": ("highfive", "🙌 {u1} high-fives {u2}!"),
    "handhold": ("handhold", "🤝 {u1} holds hands with {u2}!"), "tickle": ("tickle", "🤭 {u1} tickles {u2}!"),
    "yeet": ("yeet", "🚀 {u1} YEETS {u2}!"), "happy": ("happy", "✨ {u1} is super happy!"),
    "smug": ("smug", "😏 {u1} looks smug~"), "glare": ("glare", "👀 {u1} glares at {u2}..."),
    "sleep": ("sleep", "😴 {u1} fell asleep~"),
}


@router.message(Command(*GIF_REACTIONS.keys(), prefix="/!"))
async def gif_reaction_cmd(message: Message):
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    ep, tpl = GIF_REACTIONS[cmd]
    url = await _get_gif(ep)
    if not url: return await message.reply("❌ Couldn't fetch GIF right now!")
    u1 = message.from_user.full_name
    u2 = message.reply_to_message.from_user.full_name if message.reply_to_message and message.reply_to_message.from_user else "everyone"
    cap = tpl.format(u1=u1, u2=u2)
    await (message.reply_animation(url, caption=cap, parse_mode=None) if url.endswith(".gif") else message.reply_photo(url, caption=cap, parse_mode=None))


# --- 2. REAL RPG /rob & /kill (Anime GIFs + Gear Perks + Inheritance!) ---
@router.message(Command("rob", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def rob_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("🥷 Reply to someone to rob them!")
    u, t = message.from_user, message.reply_to_message.from_user
    if t.id == u.id or t.is_bot: return await message.reply("❌ Can't rob yourself or a bot!")
    now = time.time()
    if now - ROB_CD.get(u.id, 0) < 300:
        return await message.reply(f"⏳ Lay low! Wait `{int(300 - (now - ROB_CD[u.id]))}s` before robbing again!")
    if (await get_user_stats(u.id))["ko_until"] > now:
        return await message.reply("🏥 You're currently KO'd! Rest up before robbing!")

    ROB_CD[u.id] = now
    u_inv, t_inv = await get_inventory(u.id), await get_inventory(t.id)
    gif = await _get_gif("yeet") or await _get_gif("bonk")

    if t_inv.get("armor", 0) > 0:
        cap = f"🛡️ BLOCKED! {t.full_name}'s Heavy Armor stopped {u.full_name}'s robbery!"
        if u_inv.get("smoke_bomb", 0) > 0:
            await add_inventory_item(u.id, "smoke_bomb", -1)
            cap += "\n💣 You threw a Smoke Bomb and escaped with 0 fine!"
        else:
            await update_user_stats(u.id, gems=-35)
            cap += "\n💸 Fined 35 💎 Gems!"
        return await (message.reply_animation(gif, caption=cap, parse_mode=None) if gif else message.reply(cap, parse_mode=None))

    chance = 0.45 + (0.25 if u_inv.get("cloak", 0) > 0 else 0)
    ts = await get_user_stats(t.id)
    if random.random() < chance and ts["gems"] >= 30:
        stolen = random.randint(25, min(200, max(30, ts["gems"] // 4)))
        await update_user_stats(t.id, gems=-stolen); await update_user_stats(u.id, gems=stolen)
        cap = f"🥷 HEIST SUCCESS! {u.full_name} stole {stolen} 💎 Gems from {t.full_name}!"
    else:
        if u_inv.get("smoke_bomb", 0) > 0:
            await add_inventory_item(u.id, "smoke_bomb", -1)
            cap = f"💣 Caught robbing {t.full_name}, but used a Smoke Bomb to escape with 0 fine!"
        else:
            await update_user_stats(u.id, gems=-30)
            cap = f"🚔 CAUGHT! {u.full_name} failed to rob {t.full_name} and paid a 30 💎 fine!"
    await (message.reply_animation(gif, caption=cap, parse_mode=None) if gif else message.reply(cap, parse_mode=None))


@router.message(Command("kill", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def kill_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("⚔️ Reply to someone to attack them!")
    u, t = message.from_user, message.reply_to_message.from_user
    if t.id == u.id or t.is_bot: return await message.reply("❌ Can't kill yourself or a bot!")
    now = time.time()
    if now - KILL_CD.get(u.id, 0) < 300:
        return await message.reply(f"⏳ Weapon cooling down! Wait `{int(300 - (now - KILL_CD[u.id]))}s`.")

    KILL_CD[u.id] = now
    u_inv, t_inv = await get_inventory(u.id), await get_inventory(t.id)
    gif = await _get_gif("kill")
    chance = 0.40 + (0.30 if u_inv.get("demon_blade", 0) > 0 else (0.20 if u_inv.get("katana", 0) > 0 else 0)) - (0.25 if t_inv.get("armor", 0) > 0 else 0)

    if random.random() < chance:
        if t_inv.get("revive", 0) > 0:
            await add_inventory_item(t.id, "revive", -1)
            cap = f"🧪 REVIVED! {u.full_name} struck {t.full_name} down, but their Revive Potion brought them back!"
        else:
            ts = await get_user_stats(t.id)
            loot = max(10, int(ts["gems"] * 0.15)) if ts["gems"] >= 20 else 0
            await update_user_stats(t.id, gems=-loot, ko_until=now + 120)
            await update_user_stats(u.id, gems=loot + 30, xp=20)
            cap = f"⚔️ ELIMINATED! {u.full_name} defeated {t.full_name} and looted {loot + 30} 💎 Gems!"
            if ts.get("heir_id"):
                heir_payout = max(25, loot // 2)
                await update_user_stats(ts["heir_id"], gems=heir_payout)
                cap += f"\n📜 Inheritance: {t.full_name}'s Heir ({ts['heir_id']}) received {heir_payout} 💎 Gems!"
    else:
        await update_user_stats(u.id, gems=-20)
        cap = f"🛡️ SURVIVED! {t.full_name} dodged {u.full_name}'s attack! (-20 💎)"
    await (message.reply_animation(gif, caption=cap, parse_mode=None) if gif else message.reply(cap, parse_mode=None))


# --- 3. MARRIAGE, /date & /marriagestatus ---
@router.message(Command("marry", prefix="/!"))
async def marry_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user: return await message.reply("💍 Reply to propose!")
    u, t = message.from_user, message.reply_to_message.from_user
    if t.id == u.id or t.is_bot: return await message.reply("❌ Can't marry yourself or a bot!")
    if await get_partner(u.id): return await message.reply("❌ You are already married!")
    if await get_partner(t.id): return await message.reply(f"❌ {t.full_name} is already married!", parse_mode=None)
    if rel := await _existing_rel(u.id, t.id): return await message.reply(f"❌ Already **{rel}**!", parse_mode=None)
    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💍 Accept", callback_data=f"m_acc_{t.id}_{u.id}", style="success"),
        InlineKeyboardButton(text="💔 Reject", callback_data=f"m_rej_{t.id}", style="danger"),
    ]])
    await message.reply(f"💍 {u.full_name} proposes to {t.full_name}!", reply_markup=btn, parse_mode=None)


@router.callback_query(F.data.startswith("m_"))
async def marriage_cb(query: CallbackQuery):
    p = query.data.split("_"); act, tid = p[1], int(p[2])
    if query.from_user.id != tid: return await query.answer("❌ Not for you!", show_alert=True)
    if act == "acc": await set_marriage(int(p[3]), tid); await query.message.edit_text(f"💖 Official! {query.from_user.full_name} is now married! 🌸", parse_mode=None)
    else: await query.message.edit_text("💔 Proposal rejected. 😭")
    await query.answer()


@router.message(Command("divorce", prefix="/!"))
async def divorce_cmd(message: Message):
    if not await get_partner(message.from_user.id): return await message.reply("❌ You aren't married!")
    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💔 Confirm Divorce", callback_data=f"div_yes_{message.from_user.id}", style="danger"),
        InlineKeyboardButton(text="🌸 Cancel", callback_data=f"div_no_{message.from_user.id}", style="success"),
    ]])
    await message.reply("💔 Are you sure you want to divorce your partner?", reply_markup=btn)


@router.callback_query(F.data.startswith("div_"))
async def divorce_cb(query: CallbackQuery):
    _, act, uid = query.data.split("_")
    if query.from_user.id != int(uid): return await query.answer("❌ Not yours!", show_alert=True)
    if act == "yes": await remove_marriage(int(uid)); await query.message.edit_text("💔 Divorced. The bond has ended...")
    else: await query.message.edit_text("🌸 Divorce cancelled! Stay happy together~")
    await query.answer()


@router.message(Command("partner", "marriagestatus", "date", prefix="/!"))
async def marriage_info_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "date":
        uid, now = message.from_user.id, time.time()
        pid = await get_partner(uid)
        if not pid: return await message.reply("💔 You need a partner first! Use `/marry`~")
        s = await get_user_stats(uid)
        if now - float(s.get("last_date") or 0) < 86400:
            h, m = divmod(int(86400 - (now - float(s["last_date"]))) // 60, 60)
            return await message.reply(f"⏳ Already went on a date today! Next date in **{h}h {m}m**~")
        bonus = 100 if (await get_inventory(uid)).get("gold_ring", 0) > 0 else 0
        reward = 150 + bonus
        await update_user_stats(uid, gems=reward, xp=30, date_ts=now)
        await update_user_stats(pid, gems=reward, xp=30)
        return await message.reply(f"🌹 **Romantic Date Night!**\nYou & your partner both earned **`+{reward} 💎 Gems`** & **`+30 XP`**!" + (" *(💍 +100 Ring Bonus!)*" if bonus else ""))

    t = message.reply_to_message.from_user if message.reply_to_message else message.from_user
    info = await get_marriage_info(t.id)
    if not info: return await message.reply(f"🔎 {t.full_name} is single.", parse_mode=None)
    delta = datetime.utcnow() - info["marriage_date"].replace(tzinfo=None)
    hrs = delta.seconds // 3600
    await message.reply(f"💞 {t.full_name}'s Partner ID: `{info['partner_id']}`\n⏳ Together for: **{delta.days} days, {hrs} hours** ✨", parse_mode=None)


# --- 4. FAMILY, INHERITANCE (/setheir) & VISUAL /tree ---
REL_MAP = {
    "adopt": ("Child", "Parent", "🏠 {u} wants to adopt {t}!"),
    "sibling": ("Sibling", "Sibling", "👫 {u} wants {t} as their Sibling!"),
    "makemom": ("Mom", "Child", "👩 {u} wants {t} as their Mom!"),
    "makedad": ("Dad", "Child", "👨 {u} wants {t} as their Dad!"),
    "cousin": ("Cousin", "Cousin", "🤝 {u} wants {t} as their Cousin!"),
    "pet": ("Pet", "Owner", "🐶 {u} wants {t} as the family Pet!"),
}


@router.message(Command(*REL_MAP.keys(), prefix="/!"))
async def family_request_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user: return await message.reply("Reply to someone!")
    cmd = message.text.split()[0].lstrip("/!").lower(); u, t = message.from_user, message.reply_to_message.from_user
    if t.id == u.id or t.is_bot: return await message.reply("❌ Invalid target!")
    if rel := await _existing_rel(u.id, t.id): return await message.reply(f"❌ Already **{rel}**!", parse_mode=None)
    btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Accept", callback_data=f"fam_acc_{cmd}_{t.id}_{u.id}", style="success"),
        InlineKeyboardButton(text="❌ Decline", callback_data=f"fam_rej_{cmd}_{t.id}_{u.id}", style="danger"),
    ]])
    await message.reply(REL_MAP[cmd][2].format(u=u.full_name, t=t.full_name), reply_markup=btn, parse_mode=None)


@router.callback_query(F.data.startswith("fam_"))
async def family_cb(query: CallbackQuery):
    _, act, cmd, tid, uid = query.data.split("_"); tid, uid = int(tid), int(uid)
    if query.from_user.id != tid: return await query.answer("❌ Not for you!", show_alert=True)
    if act == "rej": await query.message.edit_text("❌ Declined."); return await query.answer()
    if rel := await _existing_rel(uid, tid): await query.message.edit_text(f"❌ Already {rel}!"); return await query.answer()
    r1, r2, _ = REL_MAP[cmd]
    await add_relation(uid, tid, r1); await add_relation(tid, uid, r2)
    await query.message.edit_text(f"🏡 {query.from_user.full_name} accepted `{cmd}`! 🌸", parse_mode=None)
    await query.answer("Accepted!")


@router.message(Command("disown", "runaway", "setheir", "familyinfo", prefix="/!"))
async def family_manage_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "runaway": await runaway_family(message.from_user.id); return await message.reply("🏃💨 Ran away from family!")
    if cmd == "setheir":
        if not message.reply_to_message: return await message.reply("📜 Reply to your Spouse or Family Member to make them your Heir!")
        t = message.reply_to_message.from_user
        if not await _existing_rel(message.from_user.id, t.id): return await message.reply("❌ Your Heir must be your Spouse or Family Member!")
        await update_user_stats(message.from_user.id, heir_id=t.id)
        return await message.reply(f"📜 {t.full_name} is now your official **Heir**!", parse_mode=None)
    if cmd == "disown":
        if not message.reply_to_message: return await message.reply("Reply to a family member!")
        t = message.reply_to_message.from_user
        if not await _existing_rel(message.from_user.id, t.id): return await message.reply("❌ Not in your family!")
        await remove_relation(message.from_user.id, t.id); return await message.reply(f"❌ Disowned {t.full_name}!", parse_mode=None)
    fam, info = await get_family(message.from_user.id), await get_marriage_info(message.from_user.id)
    if not fam and not info: return await message.reply("🏡 Your family is empty!")
    lines = [f"🏡 {message.from_user.full_name}'s Family\n"] + ([f"• 💍 Spouse: {info['partner_id']}"] if info else []) + [f"• {f['relation_type']}: {f['relative_id']}" for f in fam]
    await message.reply("\n".join(lines), parse_mode=None)


@router.message(Command("family", "tree", prefix="/!"))
async def family_tree_cmd(message: Message):
    u = message.from_user
    await message.bot.send_chat_action(message.chat.id, "upload_photo")
    info, fam = await get_marriage_info(u.id), await get_family(u.id)
    sp_name, sp_pfp, dur = None, None, ""
    if info:
        pid = info["partner_id"]
        dur = f"({(datetime.utcnow() - info['marriage_date'].replace(tzinfo=None)).days}d)"
        try: sp_name = (await message.bot.get_chat(pid)).first_name or str(pid)
        except Exception: sp_name = str(pid)
        sp_pfp = await _get_pfp(message.bot, pid)
    members = []
    for f in fam[:4]:
        rid = f["relative_id"]
        try: rname = (await message.bot.get_chat(rid)).first_name or str(rid)
        except Exception: rname = str(rid)
        members.append((rname, f["relation_type"], await _get_pfp(message.bot, rid)))
    img = generate_family_tree(u.first_name, await _get_pfp(message.bot, u.id), sp_name, sp_pfp, members, dur)
    await message.reply_photo(BufferedInputFile(img.getvalue(), filename="tree.jpg"), caption=f"🌳 {u.full_name}'s Family Tree", parse_mode=None)


# --- 5. REPUTATION (/rep, /toprep) & PROFILE (/gender, /bio, /lovecalc) ---
@router.message(Command("rep", "toprep", "gender", "bio", "lovecalc", prefix="/!"))
async def rep_profile_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "toprep":
        pool = await get_pool()
        async with pool.acquire() as c: rows = await c.fetch("SELECT user_id, rep FROM user_stats ORDER BY rep DESC LIMIT 10")
        return await message.reply("⭐ **Most Respected:**\n" + "\n".join(f"**{i}.** `{r['user_id']}` — `{r['rep']} Rep`" for i, r in enumerate(rows, 1)))
    if cmd == "rep":
        if not message.reply_to_message or not message.reply_to_message.from_user: return await message.reply("⭐ Reply to someone helpful to give +1 Rep!")
        u, t = message.from_user, message.reply_to_message.from_user
        if t.id == u.id or t.is_bot: return await message.reply("❌ Can't rep yourself or a bot!")
        now, s = time.time(), await get_user_stats(u.id)
        if now - float(s.get("last_rep") or 0) < 3600:
            return await message.reply(f"⏳ Wait `{int(3600 - (now - float(s['last_rep']))) // 60}m` before giving Rep again!")
        await update_user_stats(u.id, rep_ts=now); await update_user_stats(t.id, rep=1)
        return await message.reply(f"⭐ {u.full_name} gave **+1 Rep** to {t.full_name}!", parse_mode=None)
    if cmd == "gender":
        p = message.text.split()
        if len(p) < 2 or p[1].lower() not in ("male", "female"): return await message.reply("Usage: `/gender male` or `/gender female`")
        await set_profile(message.from_user.id, gender=p[1].capitalize()); return await message.reply(f"✅ Gender saved: **{p[1].capitalize()}**!")
    if cmd == "bio":
        p = message.text.split(None, 1)
        if len(p) < 2: return await message.reply("Usage: `/bio <text>`")
        await set_profile(message.from_user.id, bio=p[1]); return await message.reply("📝 Bio saved! View it with `/info` or `/mybio`.")
    if not message.reply_to_message: return await message.reply("Reply to someone!")
    await message.reply(f"💘 {message.from_user.full_name} ❤️ {message.reply_to_message.from_user.full_name} = {random.randint(1, 100)}%", parse_mode=None)