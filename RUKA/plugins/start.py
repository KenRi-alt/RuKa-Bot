import html
import aiohttp
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA import CONFIG
from RUKA.utils.db import get_all_staff, set_bot_config, get_rules
from RUKA.utils.ui import header, field, section, mention_html

router = Router()

RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
UPDATES_URL = CONFIG.UPDATES_CHANNEL or "https://t.me/RukaSarashinaUpdates"
SUPPORT_URL = "https://t.me/sup_ruka_bot"
PHOTO_CACHE: dict[str, str] = {}


async def _is_staff(uid: int) -> bool:
    for grp in (CONFIG.OWNER_LIST, CONFIG.DEV_LIST, CONFIG.SUDO_LIST):
        if isinstance(grp, (list, tuple, set)) and uid in grp:
            return True
    return uid in (await get_all_staff())


def _pm_start_caption(full_name: str) -> str:
    hdr = header("RUKA SARASHINA", "🌸")
    sec_info = section("GUARDIAN CORE", [
        ("Identity", "All-in-One Group Defense & Anime Companion"),
        ("Version", "Enterprise Edition 2.5"),
        ("Interface", "Aesthetic 2026 Engine"),
    ], icon="🌸")
    sec_modules = section("ACTIVE MODULES", [
        ("Security", "Auto-Raid, CAPTCHA, 34 Locks, Warns, Anti-Flood"),
        ("Combat & RPG", "Turn-Based Duels, Raid Bosses, 15h Shop, Lineage"),
        ("Intelligence", "AniList GraphQL, Media Vision Scanner, Ruka AI"),
    ], icon="⚡")
    return (
        f"{hdr}\n"
        f"Kon'nichiwa, <b>{html.escape(full_name)}</b>! 💓\n\n"
        f"{sec_info}\n\n"
        f"{sec_modules}\n\n"
        f"📖 Tap <b>Command Guide</b> below or type <code>/help</code> to begin!"
    )


def get_pm_start_buttons(bot_username: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Ruka to Your Group", url=f"https://t.me/{bot_username}?startgroup=true", style="primary")],
        [
            InlineKeyboardButton(text="📢 Updates Channel", url=UPDATES_URL, style="success"),
            InlineKeyboardButton(text="💬 Support Group", url=SUPPORT_URL, style="success"),
        ],
        [
            InlineKeyboardButton(text="📚 Command Guide", callback_data="help_main_open", style="primary"),
            InlineKeyboardButton(text="💓 About Ruka", callback_data="about_ruka", style="danger"),
        ],
    ])


def get_help_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔴 Moderation", callback_data="help_admin", style="danger"),
            InlineKeyboardButton(text="🟠 Warns & Flood", callback_data="help_warns", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🟡 Locks & Filters", callback_data="help_locks", style="primary"),
            InlineKeyboardButton(text="🔵 Security & Feds", callback_data="help_feds", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🟣 Notes & Import", callback_data="help_notes", style="primary"),
            InlineKeyboardButton(text="🟢 Economy & Shop", callback_data="help_econ", style="success"),
        ],
        [
            InlineKeyboardButton(text="⚔️ Duels & Bosses", callback_data="help_games", style="danger"),
            InlineKeyboardButton(text="🌸 Marriage & Family", callback_data="help_family", style="success"),
        ],
        [
            InlineKeyboardButton(text="🎭 Social & GIFs", callback_data="help_social", style="primary"),
            InlineKeyboardButton(text="🎬 Anime & Search", callback_data="help_anime", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🤖 Ruka AI & Art", callback_data="help_ai", style="primary"),
            InlineKeyboardButton(text="⚙️ Connections & Misc", callback_data="help_misc", style="primary"),
        ],
        [InlineKeyboardButton(text="❌ Close Menu", callback_data="help_close", style="danger")],
    ])


@router.message(CommandStart())
async def start_cmd(message: Message):
    user = message.from_user
    if not user:
        return
    me = await message.bot.get_me()

    if message.chat.type in ("group", "supergroup"):
        btns = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📚 Open Help in PM", url=f"https://t.me/{me.username}?start=help", style="primary"),
            InlineKeyboardButton(text="💬 Support", url=SUPPORT_URL, style="success"),
        ]])
        txt = (
            f"{header('GROUP GUARDIAN ACTIVE', '🛡️')}\n"
            f"Kon'nichiwa, {mention_html(user)}! 🌸\n\n"
            f"I am actively monitoring <b>{html.escape(message.chat.title or 'this group')}</b>.\n"
            f"Tap below to review the full command dossier privately."
        )
        return await message.reply(txt, reply_markup=btns, parse_mode="HTML")

    args = message.text.split(None, 1)[1].strip() if len(message.text.split(None, 1)) > 1 else ""

    if args.lower() == "help":
        return await help_cmd(message)

    if args.startswith("rules_"):
        cid_s = args.split("_", 1)[1]
        if cid_s.lstrip("-").isdigit():
            rules = await get_rules(int(cid_s))
            return await message.reply(
                f"{header('GROUP RULES', '📜')}\n\n<blockquote>{html.escape(rules)}</blockquote>" if rules else "📜 No rules configured yet.",
                parse_mode="HTML",
            )

    if args.startswith("al_"):
        uname = args[3:].strip()
        verified = None
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(
                    "https://graphql.anilist.co",
                    json={"query": "query($n:String){User(name:$n){name siteUrl}}", "variables": {"n": uname}},
                    timeout=10,
                ) as r:
                    if r.status == 200:
                        verified = ((await r.json()).get("data") or {}).get("User")
        except Exception:
            pass
        if verified:
            await set_bot_config(f"anilist_{user.id}", verified["name"])
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔗 Open AniList", url=verified["siteUrl"], style="primary")
            ]])
            return await message.reply(
                f"{header('ANILIST SYNCED', '💓')}\n\n"
                f"Account verified for {mention_html(user)}!\n"
                f"Linked Username: <code>{html.escape(verified['name'])}</code>\n\n"
                f"Access your cards with <code>/myanilist</code>, <code>/watching</code>, or <code>/nextep</code>.",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return await message.reply("💢 Verification failed—link manually with <code>/setanilist &lt;username&gt;</code>.", parse_mode="HTML")

    photo = PHOTO_CACHE.get("ruka_main", RUKA_PIC)
    sent = await message.reply_photo(
        photo=photo,
        caption=_pm_start_caption(user.full_name),
        reply_markup=get_pm_start_buttons(me.username),
        parse_mode="HTML",
    )
    if "ruka_main" not in PHOTO_CACHE and sent.photo:
        PHOTO_CACHE["ruka_main"] = sent.photo[-1].file_id


@router.message(Command("help", prefix="/!"))
async def help_cmd(message: Message):
    txt = (
        f"{header('COMMAND DOSSIER', '📚')}\n"
        f"Command prefix: <code>/</code> or <code>!</code>\n"
        f"Manage connected groups in PM anytime via <code>/connect</code>.\n\n"
        f"Select a command sector below:"
    )
    await message.reply(txt, reply_markup=get_help_buttons(), parse_mode="HTML")


@router.message(Command("dev", prefix="/!"))
async def dev_help_cmd(message: Message):
    if not message.from_user or not await _is_staff(message.from_user.id):
        return await message.reply("💢 Staff clearance required.", parse_mode="HTML")
    txt = (
        f"{header('STAFF COMMAND CENTER', '👑')}\n\n"
        f"┏━⦿ <b>ACCESS TIERS:</b>\n"
        f"┣ 👑 <b>Owner:</b> God-Mode (<code>/sql</code>, <code>/eval</code>, <code>/sh</code>, Economy airdrops, Backups, Maintenance)\n"
        f"┣ 🛠️ <b>Dev:</b> Telemetry (<code>/ownerpanel</code>, <code>/graph</code>, <code>/logs</code>, <code>/netcheck</code>, <code>/chats</code>)\n"
        f"┣ ⚡ <b>Sudo:</b> Global Moderation (<code>/whois</code>, <code>/gban</code>, <code>/botban</code>, <code>/toprich</code>)\n"
        f"┗━━━━━━━━━━━━⦿\n\n"
        f"┏━⦿ <b>SYSTEM CONTROLS:</b>\n"
        f"┣ <code>/ownerpanel</code> — Interactive telemetry console\n"
        f"┣ <code>/graph [eco]</code> — Telemetry &amp; Economy visualizer\n"
        f"┣ <code>/logs [n]</code> • <code>/errors [n]</code> • <code>/netcheck</code>\n"
        f"┣ <code>/whois &lt;target&gt;</code> • <code>/chats [page]</code> • <code>/clearcache</code>\n"
        f"┣ <code>/broadcast [-pin]</code> • <code>/announce</code> • <code>/send &lt;cid&gt;</code>\n"
        f"┣ <code>/addgems</code> • <code>/rmgems</code> • <code>/addxp</code> • <code>/giveitem</code>\n"
        f"┣ <code>/backup [gz]</code> • <code>/restore</code> • <code>/dbinfo</code> • <code>/vacuum</code>\n"
        f"┣ <code>/gban</code> • <code>/ungban</code> • <code>/botban</code> • <code>/botunban</code>\n"
        f"┣ <code>/sql</code> • <code>/eval</code> • <code>/sh</code> • <code>/restart</code>\n"
        f"┗━━━━━━━━━━━━⦿"
    )
    await message.reply(txt, parse_mode="HTML")


@router.callback_query(F.data.startswith(("help_", "about_ruka", "start_back", "rules_btn")))
async def help_callbacks(query: CallbackQuery):
    data = query.data
    back_btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔙 Back to Menu", callback_data="help_main", style="primary"),
        InlineKeyboardButton(text="❌ Close", callback_data="help_close", style="danger"),
    ]])

    if data == "about_ruka":
        me = await query.bot.get_me()
        about_txt = (
            f"{header('ABOUT RUKA', '💓')}\n"
            f"<i>“A real girlfriend never lets her group down!”</i> 🌸\n\n"
            f"{section('SYSTEM DOSSIER', [\n"
            f"    ('Identity', 'Ruka Sarashina'),\n"
            f"    ('Architecture', 'Python + Aiogram 3 + AsyncPG'),\n"
            f"    ('Creator', 'Keny (@Nocis_creed)'),\n"
            f"    ('Co-Creator', 'Raven (@dont_try_to_copy_mee)'),\n"
            f"    ('Updates', '@RukaSarashinaUpdates'),\n"
            f"    ('Support', '@sup_ruka_bot'),\n"
            f"], icon='🌸')}\n\n"
            f"Built for modern Telegram communities requiring uncompromising defense, "
            f"deep progression systems, and expressive anime aesthetics."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="📢 Updates", url=UPDATES_URL, style="success"),
                InlineKeyboardButton(text="💬 Support", url=SUPPORT_URL, style="primary"),
            ],
            [InlineKeyboardButton(text="🔙 Back", callback_data="start_back", style="danger")],
        ])
        try:
            if query.message.photo:
                await query.message.edit_caption(caption=about_txt, reply_markup=kb, parse_mode="HTML")
            else:
                await query.message.edit_text(about_txt, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
        return await query.answer()

    if data == "start_back":
        me = await query.bot.get_me()
        cap = _pm_start_caption(query.from_user.full_name)
        kb = get_pm_start_buttons(me.username)
        try:
            if query.message.photo:
                await query.message.edit_caption(caption=cap, reply_markup=kb, parse_mode="HTML")
            else:
                await query.message.edit_text(cap, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
        return await query.answer()

    if data == "rules_btn":
        rules = await get_rules(query.message.chat.id)
        await query.answer(rules[:195] if rules else "📜 Be respectful, avoid spam, and follow admin directives!", show_alert=True)
        return

    if data == "help_close":
        try: await query.message.delete()
        except Exception: pass
        return await query.answer()

    if data == "help_main_open":
        txt = (
            f"{header('COMMAND DOSSIER', '📚')}\n"
            f"Select a command sector below to inspect syntax and operations:"
        )
        await query.message.reply(txt, reply_markup=get_help_buttons(), parse_mode="HTML")
        return await query.answer()

    if data == "help_main":
        txt = (
            f"{header('COMMAND DOSSIER', '📚')}\n"
            f"Select a command sector below:"
        )
        try:
            await query.message.edit_text(txt, reply_markup=get_help_buttons(), parse_mode="HTML")
        except TelegramBadRequest:
            pass
        return await query.answer()

    pages = {
        "help_admin": (
            f"{header('MODERATION SECTOR', '🔴')}\n"
            f"<i>Admins only • Compatible with /connect in PM</i>\n\n"
            f"┏━⦿ <b>CORE CONTROLS:</b>\n"
            f"┣ <code>/adminpanel</code> — Graphical admin console\n"
            f"┣ <code>/lockdown [on|off]</code> — Mute/unmute entire chat\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ENFORCEMENT:</b>\n"
            f"┣ <code>/ban &lt;target&gt; [reason]</code> — Permanent ban\n"
            f"┣ <code>/tban &lt;target&gt; &lt;time&gt; [reason]</code> — Temp ban (e.g. <code>2h</code>)\n"
            f"┣ <code>/unban &lt;target&gt;</code> — Remove ban\n"
            f"┣ <code>/dban [reason]</code> — Delete replied message &amp; ban\n"
            f"┣ <code>/sban</code> — Silent ban (deletes command)\n"
            f"┣ <code>/kick &lt;target&gt; [reason]</code> — Remove user\n"
            f"┣ <code>/dkick</code> • <code>/skick</code> • <code>/kickme</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>RESTRICTIONS:</b>\n"
            f"┣ <code>/mute &lt;target&gt; [reason]</code> — Restrict chatting\n"
            f"┣ <code>/tmute &lt;target&gt; &lt;time&gt; [reason]</code> — Temp mute\n"
            f"┣ <code>/unmute &lt;target&gt;</code> — Restore permissions\n"
            f"┣ <code>/dmute</code> • <code>/smute</code>\n"
            f"┣ <code>/purge</code> • <code>/spurge</code> • <code>/del</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ROLES &amp; CHAT CONFIG:</b>\n"
            f"┣ <code>/promote</code> • <code>/fullpromote</code> • <code>/demote</code>\n"
            f"┣ <code>/settitle &lt;text&gt;</code> — Admin badge\n"
            f"┣ <code>/settag &lt;text&gt;</code> / <code>/rmtag</code> — Member tag\n"
            f"┣ <code>/pin [loud]</code> • <code>/unpin</code> • <code>/unpinall</code>\n"
            f"┣ <code>/slowmode &lt;0|5s|10s|1m|1h&gt;</code>\n"
            f"┣ <code>/invitelink</code> • <code>/revokeinvite</code>\n"
            f"┣ <code>/setgtitle</code> • <code>/setgdesc</code> • <code>/delgpic</code>\n"
            f"┣ <code>/admins</code> • <code>/bots</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_warns": (
            f"{header('WARNINGS & ANTI-FLOOD', '🟠')}\n\n"
            f"┏━⦿ <b>WARNING ENGINE:</b>\n"
            f"┣ <code>/warn &lt;target&gt; [reason]</code> — Issue warning\n"
            f"┣ <code>/dwarn</code> — Delete replied message &amp; warn\n"
            f"┣ <code>/swarn</code> — Silent warning\n"
            f"┣ <code>/rmwarn &lt;target&gt;</code> — Undo last warning\n"
            f"┣ <code>/resetwarn &lt;target&gt;</code> — Reset to 0\n"
            f"┣ <code>/warns &lt;target&gt;</code> — Detailed warning log\n"
            f"┣ <code>/warnlimit &lt;n&gt;</code> — Limit (default: <code>3</code>)\n"
            f"┣ <code>/warnmode &lt;ban|mute|kick|tban|tmute&gt;</code>\n"
            f"┣ <code>/setwarntime &lt;dur|off&gt;</code> — Auto-expiry\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ANTI-FLOOD SHIELD:</b>\n"
            f"┣ <code>/setflood &lt;n|off&gt;</code> — Threshold limit\n"
            f"┣ <code>/setfloodtimer &lt;msgs&gt; &lt;secs&gt;</code> — Window\n"
            f"┣ <code>/floodmode &lt;ban|mute|kick|tmute|tban&gt;</code>\n"
            f"┣ <code>/clearflood &lt;on|off&gt;</code> — Purge flood burst\n"
            f"┣ <code>/flood</code> — View active settings\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_locks": (
            f"{header('CONTENT LOCKS & FILTERS', '🟡')}\n\n"
            f"┏━⦿ <b>LOCKS ENGINE (34 TYPES):</b>\n"
            f"┣ <code>/lock &lt;type...&gt;</code> — Activate content lock\n"
            f"┣ <code>/unlock &lt;type...&gt;</code> — Remove lock\n"
            f"┣ <code>/locks</code> — Interactive toggle panel\n"
            f"┣ <code>/locktypes</code> — List all 34 types\n"
            f"┣ <code>/allowlist &lt;domain/@channel&gt;</code>\n"
            f"┣ <code>/rmallowlist</code> • <code>/allowlists</code>\n"
            f"┣ <code>/lockwarns &lt;on|off&gt;</code>\n"
            f"┣ <code>/nightmode &lt;on|off&gt;</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>WORD BLOCKLIST:</b>\n"
            f"┣ <code>/addblocklist &lt;word|\"phrase\"&gt; [reason]</code>\n"
            f"┣ <code>/rmblocklist &lt;word&gt;</code> • <code>/blocklist</code>\n"
            f"┣ <code>/blocklistmode &lt;del|warn|mute|ban&gt;</code>\n"
            f"┣ <code>/blocklistdelete &lt;on|off&gt;</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>RESPONSE FILTERS:</b>\n"
            f"┣ <code>/filter &lt;trigger&gt; &lt;reply&gt;</code>\n"
            f"┣ <code>/stop &lt;trigger&gt;</code> • <code>/stopall</code> • <code>/filters</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_feds": (
            f"{header('SECURITY & FEDERATIONS', '🔵')}\n\n"
            f"┏━⦿ <b>SECURITY SUITE:</b>\n"
            f"┣ <code>/settings</code> — Comprehensive security console\n"
            f"┣ <code>/welcome &lt;on|off&gt;</code> • <code>/cleanwelcome</code>\n"
            f"┣ <code>/setwelcome</code> • <code>/resetwelcome</code> • <code>/testwelcome</code>\n"
            f"┣ <code>/goodbye &lt;on|off&gt;</code> • <code>/setgoodbye</code>\n"
            f"┣ <code>/captcha &lt;on|off&gt;</code> • <code>/captchamode &lt;button|math&gt;</code>\n"
            f"┣ <code>/captchatime &lt;sec&gt;</code> • <code>/captchakick</code>\n"
            f"┣ <code>/antiraid &lt;on|off&gt;</code> • <code>/autoraid &lt;n|off&gt;</code>\n"
            f"┣ <code>/antichannel &lt;on|off&gt;</code> • <code>/antiscam</code>\n"
            f"┣ <code>/cleanservice</code> • <code>/cleancommand</code>\n"
            f"┣ <code>/autoapprove &lt;on|off&gt;</code>\n"
            f"┣ <code>/approve</code> • <code>/unapprove</code> • <code>/approved</code>\n"
            f"┣ <code>/report</code> or <code>@admin</code> (<code>/reports on|off</code>)\n"
            f"┣ <code>/setlog &lt;id&gt;</code> • <code>/unsetlog</code> • <code>/logchannel</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>FEDERATIONS (GLOBAL SHIELD):</b>\n"
            f"┣ <code>/newfed &lt;name&gt;</code> • <code>/delfed</code> • <code>/myfeds</code>\n"
            f"┣ <code>/joinfed &lt;id&gt;</code> • <code>/leavefed</code> • <code>/fedinfo</code>\n"
            f"┣ <code>/fpromote</code> • <code>/fdemote</code> • <code>/fedadmins</code>\n"
            f"┣ <code>/fban &lt;target&gt; [reason]</code> • <code>/funban</code>\n"
            f"┣ <code>/dfban</code> • <code>/sfban</code> • <code>/fbanlist</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_notes": (
            f"{header('NOTES & DATA MIGRATION', '🟣')}\n\n"
            f"┏━⦿ <b>RULES &amp; DIRECTIVES:</b>\n"
            f"┣ <code>/setrules &lt;text&gt;</code> — Configure rules\n"
            f"┣ <code>/rules</code> — Display rules\n"
            f"┣ <code>/resetrules</code> — Clear rules\n"
            f"┣ <code>/privaterules &lt;on|off&gt;</code> — Deliver in PM\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>MEDIA NOTES:</b>\n"
            f"┣ <code>/save &lt;name&gt; [text]</code> — Save text or media\n"
            f"┣ <code>/get &lt;name&gt;</code> or <code>#name</code> — Retrieve note\n"
            f"┣ <code>/notes</code> — Index all saved notes\n"
            f"┣ <code>/clear &lt;name&gt;</code> • <code>/clearall</code>\n"
            f"┣ <i>Buttons: <code>[Label](buttonurl://url:same)</code></i>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>MIGRATION &amp; OVERRIDES:</b>\n"
            f"┣ <code>/export</code> — Full JSON backup\n"
            f"┣ <code>/import</code> — 1-click import from Ruka or Rose\n"
            f"┣ <code>/disable &lt;cmd&gt;</code> • <code>/enable &lt;cmd&gt;</code>\n"
            f"┣ <code>/disabled</code> • <code>/disabledel &lt;on|off&gt;</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_econ": (
            f"{header('ECONOMY & GEAR SHOP', '🟢')}\n\n"
            f"┏━⦿ <b>DOSSIER &amp; RANK:</b>\n"
            f"┣ <code>/info [target]</code> — Full 4K Trainer Dossier\n"
            f"┣ <code>/rank [target]</code> — Progression &amp; Perks\n"
            f"┣ <i>Perks: +3% DMG &amp; +20 Daily 💎 per Rank Star</i>\n"
            f"┣ <code>/leaderboard</code> (<code>/lb</code>) — Global Top 10\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>VAULT &amp; ROTATING SHOP:</b>\n"
            f"┣ <code>/daily</code> — Base gems + Rank + Streak bonus\n"
            f"┣ <code>/bal [target]</code> — Check wealth balance\n"
            f"┣ <code>/gift &lt;amount&gt;</code> — Transfer (0% family tax)\n"
            f"┣ <code>/shop</code> — 15h Flash Deals (-20% OFF)\n"
            f"┣ <code>/inv</code> — Inventory with 1-tap activation\n"
            f"┣ <code>/use &lt;energy|lucky|xp&gt;</code> — Activate booster\n"
            f"┣ <code>/sell &lt;item&gt; [qty]</code> — Liquidate for 50% value\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_games": (
            f"{header('TACTICAL COMBAT & CASINO', '⚔️')}\n\n"
            f"┏━⦿ <b>TACTICAL PVP DUELS:</b>\n"
            f"┣ <code>/duel [bet]</code> — Turn-based combat\n"
            f"┣ Actions: Strike (Crit), Ultimate (Bleed),\n"
            f"┣ Guard (Counter), Items (Energy/Smoke Bomb)\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>MYTHIC RAID BOSSES:</b>\n"
            f"┣ <code>/boss</code> — Multi-phase co-op raid\n"
            f"┣ Mechanics: Armor Penetration, Rage Ultimates,\n"
            f"┣ Raider HP &amp; Fatal Executions (Max 2/day)\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>STEALS &amp; HEISTS:</b>\n"
            f"┣ <code>/rob</code> — Siphon gems (Stealth/Armor check)\n"
            f"┣ <code>/kill</code> — Eliminate target &amp; loot 15% (Heir sync)\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>CASINO &amp; MINI-GAMES (25% CAP):</b>\n"
            f"┣ <code>/bet &lt;amt|25%|max&gt; [h|t]</code> — Coin Flip\n"
            f"┣ <code>/slot &lt;amt|25%&gt;</code> — 3-Reel Slots (6x 777)\n"
            f"┣ <code>/rps [bet]</code> • <code>/guess [bet]</code> • <code>/trivia</code>\n"
            f"┣ <code>/dart</code> • <code>/basket</code> • <code>/bowl</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_family": (
            f"{header('ROMANCE & FAMILY LINEAGE', '🌸')}\n\n"
            f"┏━⦿ <b>MARRIAGE &amp; DATING:</b>\n"
            f"┣ <code>/marry</code> — Propose marriage to partner\n"
            f"┣ <code>/divorce</code> — Dissolve union &amp; reset heir\n"
            f"┣ <code>/partner</code> — Duration &amp; Ring status\n"
            f"┣ <code>/date</code> — 4-location couple excursion\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>NAKAMA LINEAGE:</b>\n"
            f"┣ <code>/adopt</code> — Add Child to family\n"
            f"┣ <code>/sibling</code> — Auto-matches Brother/Sister\n"
            f"┣ <code>/makemom</code> • <code>/makedad</code> • <code>/cousin</code> • <code>/pet</code>\n"
            f"┣ <code>/disown</code> • <code>/runaway</code> • <code>/familyinfo</code>\n"
            f"┣ <code>/tree</code> — Render graphical Family Tree\n"
            f"┣ <code>/setheir</code> • <code>/heir</code> — Legacy gem inheritance\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_social": (
            f"{header('IDENTITY & EXPRESSION', '🎭')}\n\n"
            f"┏━⦿ <b>PROFILE &amp; REPUTATION:</b>\n"
            f"┣ <code>/rep</code> — Grant +1 respect (1h cooldown)\n"
            f"┣ <code>/toprep</code> — Global respect leaderboard\n"
            f"┣ <code>/gender &lt;male|female|other&gt;</code>\n"
            f"┣ <code>/bio &lt;text&gt;</code> — Set 180-char profile bio\n"
            f"┣ <code>/lovecalc [a b]</code> — Compatibility &amp; Ship\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>DAILY-SEEDED METERS:</b>\n"
            f"┣ <code>/simprate</code> • <code>/iq</code> • <code>/waifurate</code>\n"
            f"┣ <code>/luck</code> • <code>/power</code> • <code>/love</code> • <code>/ship</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ANIME GIF REACTIONS:</b>\n"
            f"┣ <code>/hug</code> • <code>/kiss</code> • <code>/slap</code> • <code>/pat</code> • <code>/cuddle</code>\n"
            f"┣ <code>/poke</code> • <code>/wink</code> • <code>/cringe</code> • <code>/bite</code> • <code>/bonk</code>\n"
            f"┣ <code>/blush</code> • <code>/cry</code> • <code>/dance</code> • <code>/smile</code> • <code>/wave</code>\n"
            f"┣ <code>/highfive</code> • <code>/handhold</code> • <code>/tickle</code> • <code>/yeet</code>\n"
            f"┣ <code>/happy</code> • <code>/smug</code> • <code>/glare</code> • <code>/sleep</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_anime": (
            f"{header('ANILIST & MEDIA SCANNER', '🎬')}\n\n"
            f"┏━⦿ <b>LIVE VISION &amp; REVERSE SCAN:</b>\n"
            f"┣ <code>/search [query]</code> — Multi-engine scanner\n"
            f"┣ Reply to image/sticker/video to extract:\n"
            f"┣ Visual ID, Anime Episode &amp; Timestamp,\n"
            f"┣ SauceNAO Source &amp; Google Lens results\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ENCYCLOPEDIA:</b>\n"
            f"┣ <code>/anime &lt;query&gt;</code> • <code>/manga &lt;query&gt;</code>\n"
            f"┣ <code>/character &lt;name&gt;</code> (Height/Bust/Seiyuu)\n"
            f"┣ <code>/staff &lt;name&gt;</code> • <code>/studio &lt;name&gt;</code>\n"
            f"┣ <code>/topanime</code> • <code>/topmanga</code> • <code>/season</code>\n"
            f"┣ <code>/airing &lt;name&gt;</code> • <code>/schedule</code>\n"
            f"┣ <code>/randomanime</code> • <code>/quote</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>ACCOUNT SYNCHRONIZATION:</b>\n"
            f"┣ <code>/setanilist [username]</code> — 1-Tap OAuth sync\n"
            f"┣ <code>/myanilist</code> — Profiles &amp; Favorites\n"
            f"┣ <code>/watching</code> • <code>/nextep</code> • <code>/compare</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_ai": (
            f"{header('AI INTELLIGENCE & UTILITIES', '🤖')}\n\n"
            f"┏━⦿ <b>NEURAL CONVERSATION:</b>\n"
            f"┣ <code>/ruka &lt;query&gt;</code> — Chat with Ruka AI\n"
            f"┣ <code>/ai off|on|status</code> — Toggle auto-chat\n"
            f"┣ <code>/clearai</code> — Flush conversation context\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>CREATIVE &amp; TRANSCRIPTION:</b>\n"
            f"┣ <code>/imagine &lt;prompt&gt;</code> — FLUX.1 AI artwork\n"
            f"┣ <code>/transcribe</code> (<code>/stt</code>) — Voice notes to text\n"
            f"┣ <code>/roast</code> • <code>/compliment</code> • <code>/animeidea</code>\n"
            f"┣ <code>/emojify</code> • <code>/summarize</code> • <code>/translate</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
        "help_misc": (
            f"{header('CONNECTIONS & UTILITIES', '⚙️')}\n\n"
            f"┏━⦿ <b>REMOTE MANAGEMENT:</b>\n"
            f"┣ <code>/connect [chat_id]</code> — Manage group from PM\n"
            f"┣ <code>/disconnect</code> • <code>/reconnect</code> • <code>/connection</code>\n"
            f"┣ <code>/groupstats</code> • <code>/id</code> • <code>/ping</code>\n"
            f"┣ <code>/afk [reason]</code> • <code>/privacy</code>\n"
            f"┗━━━━━━━━━━━━⦿\n\n"
            f"┏━⦿ <b>UTILITY SUITE:</b>\n"
            f"┣ <code>/cat</code> (<code>/catbox</code>) — Upload media to Catbox\n"
            f"┣ <code>/qr &lt;text|url&gt;</code> — Generate QR Code\n"
            f"┣ <code>/short &lt;url&gt;</code> — Link shortener\n"
            f"┣ <code>/paste &lt;text&gt;</code> — Create online paste\n"
            f"┣ <code>/poll Q | Opt1 | Opt2</code> — Native poll\n"
            f"┣ <code>/choose</code> • <code>/decide</code> • <code>/toss</code> • <code>/insult</code>\n"
            f"┣ <code>/spoiler</code> • <code>/mock</code> • <code>/reverse</code> • <code>/vapor</code>\n"
            f"┣ <code>/morse</code> • <code>/tiny</code> • <code>/count</code> • <code>/define</code>\n"
            f"┣ <code>/fact</code> • <code>/joke</code> • <code>/catpic</code> • <code>/dog</code>\n"
            f"┗━━━━━━━━━━━━⦿"
        ),
    }

    if data in pages:
        try:
            await query.message.edit_text(pages[data], reply_markup=back_btn, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
    await query.answer()