import html, time, random, asyncio, aiohttp
from io import BytesIO
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from RUKA.utils.image_gen import generate_4k_profile, generate_shop_banner
from RUKA.utils.db import (
    get_pool, get_user_stats, update_user_stats, add_inventory_item,
    get_inventory, get_profile, get_partner, get_family
)

router = Router()
RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
RUKA_CACHE: bytes | None = None
ACTIVE_BOSS, LIVE_TRIVIA, ACTIVE_DUELS = {}, {}, {}

ALL_ITEMS = [
    {"key": "katana", "name": "Katana Blade", "price": 5000, "desc": "+15 Duel ATK & +40 Boss DMG"},
    {"key": "demon_blade", "name": "Demon Blade", "price": 8500, "desc": "+25 Duel ATK & +30% /kill"},
    {"key": "armor", "name": "Heavy Armor", "price": 3000, "desc": "+25 Duel HP, blocks /rob & /kill"},
    {"key": "cloak", "name": "Stealth Cloak", "price": 2500, "desc": "+25% /rob success chance"},
    {"key": "smoke_bomb", "name": "Smoke Bomb", "price": 1200, "desc": "Escape failed /rob with 0 fine"},
    {"key": "revive", "name": "Revive Potion", "price": 2200, "desc": "Auto-revives if /killed"},
    {"key": "gold_ring", "name": "Gold Ring", "price": 1800, "desc": "+150 Daily & +100 /date Gems"},
    {"key": "energy", "name": "Energy Drink", "price": 800, "desc": "+150 Instant XP"},
]
ITEM_MAP = {i["key"]: i for i in ALL_ITEMS}

RANKS = [(0, "Newbie"), (100, "Genin"), (300, "Chunin"), (600, "Jonin"), (1000, "Hashira"), (2000, "Hokage"), (3500, "Ruka's Favorite")]
FALLBACK_TRIVIA = [
    ("In 'Rent-a-Girlfriend', what is Ruka Sarashina's signature accessory?", ["Ribbon", "Glasses", "Hat", "Scarf"], 0),
    ("Who is the main protagonist of 'Naruto'?", ["Sasuke", "Naruto", "Kakashi", "Itachi"], 1),
]
BOSS_ROSTER = {
    "Madara Uchiha": {"hp": 900, "skills": [("👁️ Limbo Clones", "reflect"), ("🌑 Chibaku Tensei", "stun")]},
    "Satoru Gojo": {"hp": 850, "skills": [("♾️ Infinity", "shield"), ("🌌 Unlimited Void", "stun")]},
    "Ryomen Sukuna": {"hp": 950, "skills": [("⛩️ Malevolent Shrine", "reflect"), ("🔪 Cleave", "heal")]},
    "Colossal Titan": {"hp": 1000, "skills": [("💨 Steam Eruption", "stun"), ("🪨 Hardening", "shield")]},
}
BOSS_CD: dict[tuple[int, int], float] = {}


def get_rank(xp: int) -> str:
    r = RANKS[0][1]
    for req, name in RANKS:
        if xp >= req: r = name
    return r


def _get_15h_shop():
    epoch = int(time.time() // 54000)
    rem = 54000 - (int(time.time()) % 54000)
    picks = random.Random(epoch).sample(ALL_ITEMS, 4)
    return picks, rem


async def _ruka_bytes() -> BytesIO | None:
    global RUKA_CACHE
    if RUKA_CACHE: return BytesIO(RUKA_CACHE)
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(RUKA_PIC, timeout=10) as r:
                if r.status == 200: RUKA_CACHE = await r.read(); return BytesIO(RUKA_CACHE)
    except Exception: pass
    return None


# --- 1. /rank & /leaderboard (4-Mode Colored Buttons) ---
@router.message(Command("rank", "level", prefix="/!"))
async def rank_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message else message.from_user
    s, prof, pid = await get_user_stats(t.id), await get_profile(t.id), await get_partner(t.id)
    rk, sp_name, pfp = get_rank(s["xp"]), "Single", None
    if pid:
        try: sp_name = (await message.bot.get_chat(pid)).first_name or str(pid)
        except Exception: sp_name = str(pid)
    try:
        ph = await message.bot.get_user_profile_photos(t.id, limit=1)
        if ph.total_count > 0:
            f = await message.bot.get_file(ph.photos[0][-1].file_id)
            pfp = BytesIO(); await message.bot.download_file(f.file_path, pfp); pfp.seek(0)
    except Exception: pass
    img = generate_4k_profile(t.first_name, t.id, rank=rk, xp=s["xp"], gems=s["gems"], rep=s["rep"], wins=s["wins"], losses=s["losses"], gender=prof["gender"], spouse=sp_name, pfp_bytes=pfp)
    await message.reply_photo(BufferedInputFile(img.getvalue(), filename="rank.jpg"),
                              caption=f"📊 {t.full_name}\n🏆 {rk} | ✨ {s['xp']} XP | 💎 {s['gems']} Gems | ⭐ {s['rep']} Rep", parse_mode=None)


async def _lb_text(mode: str) -> tuple[str, InlineKeyboardMarkup]:
    col = {"xp": "xp", "gems": "gems", "rep": "rep", "wins": "wins"}.get(mode, "xp")
    title = {"xp": "✨ Top XP", "gems": "💎 Richest", "rep": "⭐ Most Respected", "wins": "⚔️ Top Duelists"}[col]
    pool = await get_pool()
    async with pool.acquire() as c:
        rows = await c.fetch(f"SELECT user_id, {col} FROM user_stats ORDER BY {col} DESC LIMIT 10")
    lines = [f"🏆 **Leaderboard — {title}**\n"] + [f"**{i}.** `{r['user_id']}` — `{r[col]}`" for i, r in enumerate(rows, 1)]
    btns = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✨ XP", callback_data="lb_xp", style="primary"), InlineKeyboardButton(text="💎 Gems", callback_data="lb_gems", style="success")],
        [InlineKeyboardButton(text="⭐ Rep", callback_data="lb_rep", style="primary"), InlineKeyboardButton(text="⚔️ Wins", callback_data="lb_wins", style="danger")],
    ])
    return "\n".join(lines), btns


@router.message(Command("leaderboard", "lb", prefix="/!"))
async def leaderboard_cmd(message: Message):
    txt, btns = await _lb_text("xp")
    await message.reply(txt, reply_markup=btns)


# --- 2. /daily, /bal, /gift (Global + 0% Family Tax), /bet (H/T), /slot ---
@router.message(Command("daily", prefix="/!"))
async def daily_cmd(message: Message):
    uid, now = message.from_user.id, time.time()
    s, inv = await get_user_stats(uid), await get_inventory(uid)
    diff = now - float(s.get("last_daily") or 0)
    if diff < 86400:
        h, m = divmod(int(86400 - diff) // 60, 60)
        return await message.reply(f"⏳ Already claimed! Come back in **{h}h {m}m**~")
    bonus = 150 if inv.get("gold_ring", 0) > 0 else 0
    reward = random.randint(200, 350) + bonus
    await update_user_stats(uid, gems=reward, xp=25, daily_ts=now)
    await message.reply(f"🎁 **Daily Claimed!**\n💎 `+{reward} Gems`" + (" *(💍 +150 Ring!)*" if bonus else "") + "\n✨ `+25 XP`")


@router.message(Command("bal", "balance", prefix="/!"))
async def balance_cmd(message: Message):
    t = message.reply_to_message.from_user if message.reply_to_message else message.from_user
    s = await get_user_stats(t.id)
    await message.reply(f"💰 {t.full_name}\n💎 Gems: {s['gems']} | ✨ XP: {s['xp']} ({get_rank(s['xp'])}) | ⭐ Rep: {s['rep']}", parse_mode=None)


@router.message(Command("gift", "give", prefix="/!"))
async def gift_gems_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("Reply to someone with `/gift <amount>` or `/gift gems <amount>`!")
    nums = [int(x) for x in message.text.split() if x.isdigit()]
    if not nums or nums[0] <= 0:
        return await message.reply("Specify a valid amount! Example: `/gift gems 500`")
    amt, uid, tid = nums[0], message.from_user.id, message.reply_to_message.from_user.id
    if uid == tid: return await message.reply("❌ Can't gift yourself!")
    if (await get_user_stats(uid))["gems"] < amt: return await message.reply("❌ Not enough 💎 Gems!")

    is_fam = (await get_partner(uid) == tid) or any(f["relative_id"] == tid for f in await get_family(uid))
    tax = 0 if is_fam else max(1, int(amt * 0.05))
    received = max(1, amt - tax)
    await update_user_stats(uid, gems=-amt); await update_user_stats(tid, gems=received)
    note = "💝 *Family gift — 0% tax!*" if is_fam else f"*(5% tax: -{tax} 💎)*"
    await message.reply(f"💸 Sent `{received} 💎` to {message.reply_to_message.from_user.full_name}! {note}", parse_mode=None)


@router.message(Command("bet", prefix="/!"))
async def bet_cmd(message: Message):
    p = message.text.split()
    if len(p) < 2 or not p[1].isdigit():
        return await message.reply("Usage: `/bet 1000 h` or `/bet 1000 tails`")
    amt, uid = int(p[1]), message.from_user.id
    if amt <= 0 or (await get_user_stats(uid))["gems"] < amt:
        return await message.reply("❌ Insufficient 💎 Gems!")
    if len(p) < 3:
        btns = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🟡 Heads", callback_data=f"bet_{uid}_{amt}_heads", style="primary"),
            InlineKeyboardButton(text="🔵 Tails", callback_data=f"bet_{uid}_{amt}_tails", style="success"),
        ]])
        return await message.reply(f"🪙 **Coin Bet: `{amt} 💎`**\nPick Heads or Tails!", reply_markup=btns)
    pick_raw = p[2].lower()
    if pick_raw not in ("h", "head", "heads", "t", "tail", "tails"):
        return await message.reply("Pick `h` (heads) or `t` (tails)!")
    pick = "heads" if pick_raw.startswith("h") else "tails"
    flip = random.choice(["heads", "tails"])
    if pick == flip:
        await update_user_stats(uid, gems=amt)
        await message.reply(f"🪙 Landed on **{flip.upper()}**!\n🎉 **YOU WON `+{amt} 💎`!**")
    else:
        await update_user_stats(uid, gems=-amt)
        await message.reply(f"🪙 Landed on **{flip.upper()}**...\n😭 **YOU LOST `-{amt} 💎`!**")


@router.message(Command("slot", prefix="/!"))
async def slot_cmd(message: Message):
    p = message.text.split()
    amt = int(p[1]) if len(p) > 1 and p[1].isdigit() else 50
    uid = message.from_user.id
    if amt <= 0 or (await get_user_stats(uid))["gems"] < amt:
        return await message.reply("❌ Not enough 💎 Gems! Usage: `/slot <amount>`")
    dice = await message.reply_dice(emoji="🎰"); await asyncio.sleep(2.2)
    if dice.dice.value in (1, 22, 43, 64):
        await update_user_stats(uid, gems=amt * 4); await message.reply(f"🎰 **JACKPOT! +{amt * 4} 💎!**")
    elif dice.dice.value % 4 == 0:
        await update_user_stats(uid, gems=amt); await message.reply(f"✨ **Nice Spin! +{amt} 💎!**")
    else:
        await update_user_stats(uid, gems=-amt); await message.reply(f"💨 **No luck! -{amt} 💎**")


# --- 3. 15-HOUR ROTATING GEAR SHOP & INVENTORY ---
@router.message(Command("shop", prefix="/!"))
async def shop_cmd(message: Message):
    s = await get_user_stats(message.from_user.id)
    items, rem = _get_15h_shop()
    h, m = divmod(rem // 60, 60)
    img = generate_shop_banner(s["gems"], items, f"{h}h {m}m", await _ruka_bytes())
    btns = [[InlineKeyboardButton(text=f"Buy {it['name']} ({it['price']} 💎)", callback_data=f"buy_{it['key']}", style="primary")] for it in items]
    await message.reply_photo(
        BufferedInputFile(img.getvalue(), filename="shop.jpg"),
        caption=f"🛒 **15h Rotating Gear Shop** | Resets in `{h}h {m}m`",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=btns)
    )


@router.message(Command("inv", "inventory", prefix="/!"))
async def inv_cmd(message: Message):
    inv = await get_inventory(message.from_user.id)
    if not inv: return await message.reply("🎒 Your bag is empty! Visit `/shop`~")
    lines = ["🎒 **Your Gear & Items:**\n"] + [f"• **{ITEM_MAP[k]['name']}** `x{q}` — *{ITEM_MAP[k]['desc']}*" for k, q in inv.items() if k in ITEM_MAP]
    await message.reply("\n".join(lines))


# --- 4. REAL TURN-BASED INTERACTIVE /duel (With Colored Buttons!) ---
@router.message(Command("duel", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def duel_cmd(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await message.reply("⚔️ Reply to a friend with `/duel [bet_gems]`!")
    p1, p2 = message.from_user, message.reply_to_message.from_user
    if p1.id == p2.id or p2.is_bot: return await message.reply("❌ Can't duel yourself or a bot!")
    p = message.text.split()
    bet = int(p[1]) if len(p) > 1 and p[1].isdigit() else 0
    if bet > 0 and ((await get_user_stats(p1.id))["gems"] < bet or (await get_user_stats(p2.id))["gems"] < bet):
        return await message.reply(f"❌ Both players need at least `{bet} 💎` to duel!")

    did = str(random.randint(10000, 99999))
    ACTIVE_DUELS[did] = {"p1": p1.id, "p1_n": p1.first_name, "p2": p2.id, "p2_n": p2.first_name, "bet": bet, "started": False}
    btns = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚔️ Accept Duel", callback_data=f"duel_acc_{did}", style="success"),
        InlineKeyboardButton(text="🏃 Decline", callback_data=f"duel_dec_{did}", style="danger"),
    ]])
    await message.reply(f"⚔️ **{p1.full_name}** challenges **{p2.full_name}** to a Duel!" + (f" (Bet: `{bet} 💎`)" if bet else ""), reply_markup=btns, parse_mode=None)


# --- 5. /boss & Mini-Games ---
@router.message(Command("boss", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def spawn_boss(message: Message):
    cid = message.chat.id
    if cid in ACTIVE_BOSS:
        b = ACTIVE_BOSS[cid]; return await message.reply(f"👹 **{b['name']}** is already active! (`{b['hp']}/{b['max']} HP`)")
    name = random.choice(list(BOSS_ROSTER.keys())); hp = BOSS_ROSTER[name]["hp"]
    ACTIVE_BOSS[cid] = {"name": name, "hp": hp, "max": hp, "state": None, "dmg_log": {}}
    await message.reply(
        f"👹 **RAID BOSS: {name.upper()}!**\n❤️❤️❤️❤️❤️ `{hp} / {hp} HP`\n⚡ *Beware their Domain & Special Abilities!*",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚔️ Attack Boss!", callback_data="boss_atk", style="danger")]])
    )


@router.message(Command("rps", "trivia", "guess", "dart", "basket", "bowl", prefix="/!"))
async def mini_games(message: Message):
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    if cmd in ("dart", "basket", "bowl"): return await message.reply_dice(emoji={"dart": "🎯", "basket": "🏀", "bowl": "🎳"}[cmd])
    if cmd == "rps":
        return await message.reply("🎮 **Rock, Paper, Scissors!**", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🪨 Rock", callback_data="rps_rock", style="primary"),
            InlineKeyboardButton(text="📄 Paper", callback_data="rps_paper", style="success"),
            InlineKeyboardButton(text="✂️ Scissors", callback_data="rps_scissors", style="danger"),
        ]]))
    if cmd == "guess":
        sec = random.randint(1, 5)
        return await message.reply("🔢 **Guess (1–5)!**", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=str(n), callback_data=f"guess_{sec}_{n}", style="primary") for n in range(1, 6)]]))
    q, opts, cor = None, None, 0
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://opentdb.com/api.php?amount=1&category=31&type=multiple", timeout=8) as r:
                d = await r.json()
                if d.get("results"):
                    it = d["results"][0]; q, ans = html.unescape(it["question"]), html.unescape(it["correct_answer"])
                    opts = [html.unescape(x) for x in it["incorrect_answers"]] + [ans]; random.shuffle(opts); cor = opts.index(ans)
    except Exception: pass
    if not q: q, opts, cor = random.choice(FALLBACK_TRIVIA)
    tid = str(random.randint(10000, 99999)); LIVE_TRIVIA[tid] = (opts, cor)
    await message.reply(f"🧠 **Anime Trivia!**\n\n{q}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=o, callback_data=f"triv_{tid}_{i}", style="primary")] for i, o in enumerate(opts)]), parse_mode=None)


# --- 6. ALL GAME & DUEL CALLBACKS ---
@router.callback_query(F.data.startswith(("lb_", "bet_", "buy_", "duel_", "boss_atk", "rps_", "triv_", "guess_")))
async def games_cb(query: CallbackQuery):
    d, uid = query.data, query.from_user.id
    if d.startswith("lb_"):
        txt, btns = await _lb_text(d.split("_")[1])
        try: await query.message.edit_text(txt, reply_markup=btns)
        except Exception: pass
        return await query.answer()

    if d.startswith("bet_"):
        _, o_id, amt_s, pick = d.split("_"); o_id, amt = int(o_id), int(amt_s)
        if uid != o_id: return await query.answer("❌ Not your bet!", show_alert=True)
        if (await get_user_stats(uid))["gems"] < amt: return await query.answer("❌ Not enough Gems!", show_alert=True)
        flip = random.choice(["heads", "tails"])
        if pick == flip:
            await update_user_stats(uid, gems=amt)
            await query.message.edit_text(f"🪙 Landed on **{flip.upper()}**!\n🎉 **YOU WON `+{amt} 💎`!**")
        else:
            await update_user_stats(uid, gems=-amt)
            await query.message.edit_text(f"🪙 Landed on **{flip.upper()}**...\n😭 **YOU LOST `-{amt} 💎`!**")
        return await query.answer()

    if d.startswith("buy_"):
        k = d.split("_", 1)[1]; item = ITEM_MAP[k]
        if (await get_user_stats(uid))["gems"] < item["price"]: return await query.answer("❌ Not enough 💎 Gems!", show_alert=True)
        await update_user_stats(uid, gems=-item["price"])
        if k == "energy": await update_user_stats(uid, xp=150); return await query.answer("⚡ +150 XP!", show_alert=True)
        await add_inventory_item(uid, k, 1); return await query.answer(f"✅ Bought {item['name']}!", show_alert=True)

    if d.startswith("duel_"):
        parts = d.split("_"); act, did = parts[1], parts[2]
        duel = ACTIVE_DUELS.get(did)
        if not duel: return await query.answer("Duel expired!", show_alert=True)
        if act == "dec":
            if uid not in (duel["p1"], duel["p2"]): return await query.answer("❌ Not your duel!", show_alert=True)
            ACTIVE_DUELS.pop(did, None); return await query.message.edit_text("🏃 Duel declined.")
        if act == "acc":
            if uid != duel["p2"]: return await query.answer("❌ Only the challenged player can accept!", show_alert=True)
            inv1, inv2 = await get_inventory(duel["p1"]), await get_inventory(duel["p2"])
            duel.update({
                "started": True, "turn": duel["p1"], "guard": {duel["p1"]: False, duel["p2"]: False},
                "hp": {duel["p1"]: 100 + (25 if inv1.get("armor") else 0), duel["p2"]: 100 + (25 if inv2.get("armor") else 0)},
                "atk": {duel["p1"]: (25 if inv1.get("demon_blade") else (15 if inv1.get("katana") else 0)), duel["p2"]: (25 if inv2.get("demon_blade") else (15 if inv2.get("katana") else 0))},
            })
            btns = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⚔️ Strike", callback_data=f"duel_mv_{did}_strike", style="danger"),
                InlineKeyboardButton(text="⚡ Special", callback_data=f"duel_mv_{did}_spec", style="primary"),
                InlineKeyboardButton(text="🛡️ Guard", callback_data=f"duel_mv_{did}_guard", style="success"),
            ]])
            return await query.message.edit_text(
                f"⚔️ **DUEL STARTED!**\n• {duel['p1_n']}: `{duel['hp'][duel['p1']]} HP`\n• {duel['p2_n']}: `{duel['hp'][duel['p2']]} HP`\n\n👉 Turn: **{duel['p1_n']}**",
                reply_markup=btns, parse_mode=None
            )
        if act == "mv":
            mv = parts[3]
            if uid != duel["turn"]: return await query.answer("⏳ Not your turn!", show_alert=True)
            opp = duel["p2"] if uid == duel["p1"] else duel["p1"]
            uname = duel["p1_n"] if uid == duel["p1"] else duel["p2_n"]
            oname = duel["p2_n"] if uid == duel["p1"] else duel["p1_n"]
            if mv == "guard":
                duel["guard"][uid] = True; duel["hp"][uid] += 12; log = f"🛡️ {uname} guarded (+12 HP)!"
            else:
                base = random.randint(20, 34) if mv == "strike" else random.randint(10, 52)
                dmg = base + duel["atk"][uid]
                if duel["guard"][opp]: dmg = max(5, dmg // 2); duel["guard"][opp] = False
                duel["hp"][opp] = max(0, duel["hp"][opp] - dmg); log = f"💥 {uname} used {mv.upper()} for {dmg} DMG!"
            if duel["hp"][opp] == 0:
                ACTIVE_DUELS.pop(did, None); bet = duel["bet"]
                await update_user_stats(uid, gems=(bet if bet else 75), xp=35, wins=1)
                await update_user_stats(opp, gems=(-bet if bet else 0), losses=1)
                return await query.message.edit_text(f"🏆 **{uname} WINS THE DUEL!**\n{log}\n💎 Reward: `+{bet if bet else 75} Gems` | `+35 XP`!", parse_mode=None)
            duel["turn"] = opp
            btns = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⚔️ Strike", callback_data=f"duel_mv_{did}_strike", style="danger"),
                InlineKeyboardButton(text="⚡ Special", callback_data=f"duel_mv_{did}_spec", style="primary"),
                InlineKeyboardButton(text="🛡️ Guard", callback_data=f"duel_mv_{did}_guard", style="success"),
            ]])
            return await query.message.edit_text(
                f"⚔️ {log}\n• {duel['p1_n']}: `{duel['hp'][duel['p1']]} HP`\n• {duel['p2_n']}: `{duel['hp'][duel['p2']]} HP`\n\n👉 Turn: **{oname}**",
                reply_markup=btns, parse_mode=None
            )

    if d == "boss_atk":
        cid = query.message.chat.id; boss = ACTIVE_BOSS.get(cid)
        if not boss: return await query.answer("Boss already defeated!", show_alert=True)
        now, cd = time.time(), BOSS_CD.get((cid, uid), 0)
        if now < cd: return await query.answer(f"⏳ Cooldown! Wait {int(cd - now)}s!", show_alert=True)
        inv = await get_inventory(uid)
        dmg = random.randint(45, 110) + (60 if inv.get("demon_blade") else (40 if inv.get("katana") else 0))
        effect_msg, next_cd = "", 10
        if boss["state"] == "shield":
            if inv.get("demon_blade"): effect_msg = "\n⚔️ *Demon Blade pierced the Boss Barrier!*"
            else: dmg = max(10, dmg // 3); effect_msg = "\n🛡️ *Barrier blocked 65% DMG!*"
            boss["state"] = None
        elif boss["state"] == "reflect":
            boss["state"] = None
            if not inv.get("armor"): await update_user_stats(uid, gems=-20); effect_msg = "\n🩸 *Countered! -20 💎*"
            else: effect_msg = "\n🛡️ *Heavy Armor blocked counter!*"
        boss["hp"] = max(0, boss["hp"] - dmg)
        boss["dmg_log"][uid] = (query.from_user.first_name, boss["dmg_log"].get(uid, ("", 0))[1] + dmg)
        skill_alert = ""
        if boss["hp"] > 0 and random.random() < 0.35:
            sname, stype = random.choice(BOSS_ROSTER[boss["name"]]["skills"])
            if stype == "stun": next_cd = 18; skill_alert = f"\n⚡ **{boss['name']} cast {sname}!** (18s Stun!)"
            elif stype == "heal": boss["hp"] = min(boss["max"], boss["hp"] + 90); skill_alert = f"\n🩸 **{boss['name']} used {sname}!** (+90 HP)"
            else: boss["state"] = stype; skill_alert = f"\n🌀 **{boss['name']} activated {sname}!**"
        BOSS_CD[(cid, uid)] = now + next_cd; await update_user_stats(uid, gems=15, xp=12)
        if boss["hp"] == 0:
            ACTIVE_BOSS.pop(cid, None); mvp_uid, (mvp_n, mvp_d) = max(boss["dmg_log"].items(), key=lambda x: x[1][1])
            await update_user_stats(uid, gems=200, xp=60); await update_user_stats(mvp_uid, gems=150, xp=40)
            return await query.message.edit_text(f"🏆 **{boss['name']} DEFEATED!**\n⚔️ Final Blow: {query.from_user.full_name} (`+200 💎`)\n👑 MVP: {mvp_n} (`{mvp_d} DMG`, `+150 💎`)", parse_mode=None)
        hearts = "❤️" * max(1, (boss["hp"] * 5) // boss["max"]) + "🖤" * (5 - max(1, (boss["hp"] * 5) // boss["max"]))
        await query.message.edit_text(f"👹 **{boss['name']}**\n{hearts} `{boss['hp']}/{boss['max']} HP`\n💥 {query.from_user.first_name}: `{dmg}` DMG!{effect_msg}{skill_alert}", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚔️ Attack Boss!", callback_data="boss_atk", style="danger")]]))
        return await query.answer(f"💥 {dmg} DMG! (+15 💎)")

    if d.startswith("rps_"):
        up, bp = d.split("_")[1], random.choice(["rock", "paper", "scissors"])
        win = (up, bp) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]
        if win: await update_user_stats(uid, gems=25)
        await query.message.edit_text(f"You: **{up}** | Ruka: **{bp}**\n\n" + ("🤝 Tie!" if up == bp else ("🎉 You win! (+25 💎)" if win else "💓 Ruka wins!")))
    elif d.startswith("triv_"):
        _, tid, idx = d.split("_")
        if tid not in LIVE_TRIVIA: return await query.answer("Expired!", show_alert=True)
        opts, cor = LIVE_TRIVIA.pop(tid)
        if int(idx) == cor: await update_user_stats(uid, gems=35, xp=15); await query.message.edit_text(f"✅ {opts[cor]} (+35 💎)", parse_mode=None)
        else: await query.message.edit_text(f"❌ Wrong! Answer: {opts[cor]}", parse_mode=None)
    elif d.startswith("guess_"):
        _, sec, pick = d.split("_")
        if sec == pick: await update_user_stats(uid, gems=25); await query.message.edit_text(f"🎉 Spot on! **{sec}** (+25 💎)!")
        else: await query.message.edit_text(f"😅 Nope! It was **{sec}**, not {pick}!")
    await query.answer()


@router.message(F.chat.type.in_({"group", "supergroup"}), F.text, ~F.text.startswith(("/", "!")))
async def xp_listener(message: Message):
    if message.from_user and not message.from_user.is_bot:
        await update_user_stats(message.from_user.id, gems=2, xp=random.randint(5, 10))
    raise SkipHandler()