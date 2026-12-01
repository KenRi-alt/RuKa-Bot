import html
import aiohttp
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from RUKA import CONFIG
from RUKA.utils.db import get_all_staff, set_bot_config, get_rules

router = Router()

RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
UPDATES_URL = CONFIG.UPDATES_CHANNEL or "https://t.me/RukaSarashinaUpdates"
SUPPORT_URL = "https://t.me/sup_ruka_bot"
PHOTO_CACHE: dict[str, str] = {}


async def _is_staff(uid: int) -> bool:
    if uid in (CONFIG.OWNER_LIST or []) or uid in (CONFIG.DEV_LIST or []) or uid in (CONFIG.SUDO_LIST or []):
        return True
    return uid in (await get_all_staff())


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
            InlineKeyboardButton(text="🟣 Notes & Rules", callback_data="help_notes", style="primary"),
            InlineKeyboardButton(text="🟢 Economy & Shop", callback_data="help_econ", style="success"),
        ],
        [
            InlineKeyboardButton(text="⚔️ Duels & Bosses", callback_data="help_games", style="danger"),
            InlineKeyboardButton(text="🌸 Marriage & Family", callback_data="help_family", style="success"),
        ],
        [
            InlineKeyboardButton(text="🎭 Social & GIFs", callback_data="help_social", style="primary"),
            InlineKeyboardButton(text="🎬 Anime & Media Scan", callback_data="help_anime", style="primary"),
        ],
        [
            InlineKeyboardButton(text="🤖 Ruka AI & Art", callback_data="help_ai", style="primary"),
            InlineKeyboardButton(text="⚙️ Connections & Misc", callback_data="help_misc", style="primary"),
        ],
        [InlineKeyboardButton(text="❌ Close Menu", callback_data="help_close", style="danger")],
    ])


# ==============================================================================
# /start (Handles PM Welcome, Deep-Link Help, Private Rules, & AniList OAuth)
# ==============================================================================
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
        return await message.reply(
            f"💓 <b>Kon'nichiwa, {html.escape(user.first_name)}!</b>\n\n"
            f"I'm <b>Ruka Sarashina</b>, actively protecting <b>{html.escape(message.chat.title or 'this group')}</b>! 🌸\n"
            f"Tap below to explore my full command guide in private.",
            reply_markup=btns,
            parse_mode="HTML",
        )

    args = message.text.split(None, 1)[1].strip() if len(message.text.split(None, 1)) > 1 else ""

    if args.lower() == "help":
        return await help_cmd(message)

    # Private Rules Deep-Link (/start rules_<chat_id>)
    if args.startswith("rules_"):
        cid_s = args.split("_", 1)[1]
        if cid_s.lstrip("-").isdigit():
            rules = await get_rules(int(cid_s))
            return await message.reply(
                f"📜 <b>Group Rules</b>\n\n{html.escape(rules)}" if rules else "📜 No rules have been set for that group yet.",
                parse_mode="HTML",
            )

    # AniList OAuth Redirect Deep-Link (/start al_<username>)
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
                InlineKeyboardButton(text="🔗 AniList Profile", url=verified["siteUrl"], style="primary")
            ]])
            return await message.reply(
                f"💓 <b>AniList Connected Automatically!</b>\n\n"
                f"Welcome back, <b>{html.escape(user.first_name)}</b>! Your account is now synced to "
                f"<code>{html.escape(verified['name'])}</code> 🌸\n\n"
                f"Try <code>/myanilist</code>, <code>/watching</code>, <code>/nextep</code>, or <code>/compare</code>!",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return await message.reply("💢 Couldn't verify that AniList link—try <code>/setanilist &lt;username&gt;</code>.", parse_mode="HTML")

    photo = PHOTO_CACHE.get("ruka_main", RUKA_PIC)
    cap = (
        f"💓 <b>Kon'nichiwa, {html.escape(user.full_name)}!</b>\n\n"
        f"My heart races every time I meet someone new—I'm <b>Ruka Sarashina</b>, "
        f"your all-in-one <b>Group Guardian, Anime Encyclopedia &amp; RPG Companion</b>! 🌸\n\n"
        f"<blockquote>"
        f"🛡️ <b>Group Defense:</b> Smart CAPTCHA, Anti-Raid Shield, Lockdown, Locks, Warns, Flood, Filters, Notes &amp; Federations\n"
        f"⚔️ <b>RPG &amp; Economy:</b> Tactical PvP Duels, Multi-Phase Raid Bosses, 15h Gear Shop, Family Trees &amp; 4K Cards\n"
        f"🎬 <b>Anime &amp; AI:</b> Live AniList Sync, Media Vision Scanner (<code>/search</code>), Ruka AI Chat &amp; AI Art"
        f"</blockquote>\n\n"
        f"📖 Tap <b>Command Guide</b> or type <code>/help</code> anytime to see everything I can do!"
    )
    sent = await message.reply_photo(
        photo=photo,
        caption=cap,
        reply_markup=get_pm_start_buttons(me.username),
        parse_mode="HTML",
    )
    if "ruka_main" not in PHOTO_CACHE and sent.photo:
        PHOTO_CACHE["ruka_main"] = sent.photo[-1].file_id


# ==============================================================================
# /help & /dev
# ==============================================================================
@router.message(Command("help", prefix="/!"))
async def help_cmd(message: Message):
    await message.reply(
        "📚 <b>Ruka's Complete Command Guide</b>\n\n"
        "All commands support both <code>/</code> and <code>!</code> prefixes (e.g., <code>/ban</code> or <code>!ban</code>).\n"
        "Manage connected groups from PM anytime with <code>/connect</code>!\n\n"
        "Select a category below:",
        reply_markup=get_help_buttons(),
        parse_mode="HTML",
    )


@router.message(Command("dev", prefix="/!"))
async def dev_help_cmd(message: Message):
    if not message.from_user or not await _is_staff(message.from_user.id):
        return await message.reply("💢 Staff only!", parse_mode="HTML")
    await message.reply(
        "👑 <b>Staff Hierarchy &amp; Developer Guide</b>\n\n"
        "• <b>👑 Owner:</b> Full God-Mode (<code>/eval</code>, <code>/sh</code>, <code>/sql</code>, Gems/XP airdrops, Staff management, Broadcast, Maintenance, ForceSub, Restart, Backup).\n"
        "• <b>🛠️ Dev:</b> Diagnostics &amp; Menu (<code>/ownerpanel</code>, <code>/sysinfo</code>, <code>/apihealth</code>, <code>/testdb</code>, <code>/chatinfo</code>, <code>/setbotcmds</code>).\n"
        "• <b>⚡ Sudo:</b> Global Moderation (<code>/gban</code>, <code>/ungban</code>, <code>/botban</code>, <code>/botunban</code>, <code>/stats</code>, <code>/dbstats</code>, <code>/toprich</code>).",
        parse_mode="HTML",
    )


# ==============================================================================
# HELP & ABOUT CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith(("help_", "about_ruka", "rules_btn")))
async def help_callbacks(query: CallbackQuery):
    data = query.data
    back_btn = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔙 Back to Menu", callback_data="help_main", style="primary"),
        InlineKeyboardButton(text="❌ Close", callback_data="help_close", style="danger"),
    ]])

    if data == "about_ruka":
        me = await query.bot.get_me()
        txt = (
            f"💓 <b>About {html.escape(me.first_name)}</b>\n\n"
            f"• <b>Engine:</b> Python + Aiogram 3 + PostgreSQL + Pillow 4K Art\n"
            f"• <b>Creator:</b> <a href='https://t.me/Nocis_creed'>Keny</a>\n"
            f"• <b>Co-Creator:</b> <a href='https://t.me/dont_try_to_copy_mee'>Raven</a>\n"
            f"• <b>Updates:</b> <a href='{UPDATES_URL}'>Ruka Updates</a>\n"
            f"• <b>Support:</b> <a href='{SUPPORT_URL}'>Support Group</a>\n\n"
            f"<i>Built to surpass standard moderation &amp; anime bots with speed, style, and personality~</i> 🌸"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="📢 Updates", url=UPDATES_URL, style="success"),
                InlineKeyboardButton(text="💬 Support", url=SUPPORT_URL, style="primary"),
            ],
            [InlineKeyboardButton(text="❌ Close", callback_data="help_close", style="danger")],
        ])
        await query.message.reply(txt, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        return await query.answer()

    if data == "rules_btn":
        rules = await get_rules(query.message.chat.id)
        if rules:
            await query.answer(rules[:195], show_alert=True)
        else:
            await query.answer("📜 Be respectful, avoid spam, and listen to the group admins!", show_alert=True)
        return

    if data == "help_close":
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.answer()

    if data == "help_main_open":
        await query.message.reply(
            "📚 <b>Ruka's Complete Command Guide</b>\n\nSelect a category below:",
            reply_markup=get_help_buttons(),
            parse_mode="HTML",
        )
        return await query.answer()

    if data == "help_main":
        try:
            await query.message.edit_text(
                "📚 <b>Ruka's Complete Command Guide</b>\n\nAll commands support <code>/</code> and <code>!</code>.\nSelect a category below:",
                reply_markup=get_help_buttons(),
                parse_mode="HTML",
            )
        except TelegramBadRequest:
            pass
        return await query.answer()

    pages = {
        "help_admin": (
            "🔴 <b>Moderation Commands</b> <i>(Admins • Works via /connect)</i>\n\n"
            "• <code>/adminpanel</code> — Control panel + Group Health audit\n"
            "• <code>/lockdown [on|off]</code> — Freeze/restore group chat instantly\n"
            "• <code>/ban</code> | <code>/dban</code> | <code>/sban</code> | <code>/unban</code> — Reply, <code>@user</code>, or ID + reason\n"
            "• <code>/tban &lt;time&gt; [reason]</code> — Temp ban (e.g. <code>30m</code>, <code>2h</code>, <code>3d</code>)\n"
            "• <code>/kick</code> | <code>/dkick</code> | <code>/skick</code> | <code>/kickme</code>\n"
            "• <code>/mute</code> | <code>/dmute</code> | <code>/smute</code> | <code>/tmute &lt;time&gt;</code> | <code>/unmute</code>\n"
            "• <code>/purge</code> | <code>/spurge</code> | <code>/del</code> — Multi-batch fast purge\n"
            "• <code>/pin [loud]</code> | <code>/unpin</code> | <code>/unpinall</code>\n"
            "• <code>/promote</code> | <code>/fullpromote</code> | <code>/demote</code> | <code>/settitle &lt;title&gt;</code>\n"
            "• <code>/slowmode &lt;0|10s|1m&gt;</code> | <code>/invitelink</code> | <code>/revokeinvite</code>\n"
            "• <code>/setgtitle</code> | <code>/setgdesc</code> | <code>/delgpic</code> | <code>/admins</code> | <code>/bots</code>"
        ),
        "help_warns": (
            "🟠 <b>Warnings &amp; Anti-Flood</b>\n\n"
            "• <code>/warn [reason]</code> | <code>/dwarn</code> | <code>/swarn</code> — Supports <code>@user</code> &amp; reasons\n"
            "• <code>/rmwarn</code> | <code>/resetwarn</code> | <code>/warns</code> — View reasons &amp; undo with 1 tap\n"
            "• <code>/warnlimit &lt;num&gt;</code> | <code>/warnmode &lt;ban|mute|kick|tban|tmute&gt;</code> | <code>/setwarntime &lt;dur|off&gt;</code>\n"
            "• <code>/setflood &lt;num|off&gt;</code> | <code>/setfloodtimer &lt;msgs&gt; &lt;secs&gt;</code>\n"
            "• <code>/floodmode &lt;ban|mute|kick|tmute|tban&gt;</code> | <code>/clearflood on|off</code> | <code>/flood</code>"
        ),
        "help_locks": (
            "🟡 <b>Locks, Allowlist, Blocklists &amp; Filters</b>\n\n"
            "• <code>/lock &lt;type&gt;</code> | <code>/unlock &lt;type&gt;</code> | <code>/locks</code> | <code>/locktypes</code>\n"
            "• <code>/allowlist &lt;domain/@channel&gt;</code> | <code>/rmallowlist</code> — Bypass link locks\n"
            "• <code>/lockwarns on|off</code> | <code>/nightmode on|off</code> | <code>/antichannel on|off</code>\n"
            "• <code>/addblocklist &lt;word&gt;</code> | <code>/rmblocklist</code> | <code>/blocklist</code> | <code>/blocklistmode</code>\n"
            "• <code>/filter &lt;trigger&gt; &lt;reply&gt;</code> (supports media &amp; quotes) | <code>/stop</code> | <code>/stopall</code> | <code>/filters</code>"
        ),
        "help_feds": (
            "🔵 <b>Security, CAPTCHA, Topics &amp; Federations</b>\n\n"
            "• <code>/settings</code> — Multi-tab interactive dashboard\n"
            "• <code>/welcome on|off</code> | <code>/setwelcome</code> | <code>/resetwelcome</code> | <code>/cleanwelcome on|off</code>\n"
            "• <code>/goodbye on|off</code> | <code>/setgoodbye</code> | <code>/resetgoodbye</code> | <code>/testwelcome</code>\n"
            "• <code>/captcha</code> | <code>/captchamode &lt;button|math&gt;</code> | <code>/captchatime &lt;sec&gt;</code> | <code>/antiraid</code> | <code>/autoraid &lt;n|off&gt;</code>\n"
            "• <code>/cleanservice</code> | <code>/cleancommand</code> | <code>/autoapprove</code> | <code>/newtopic</code> | <code>/closetopic</code> | <code>/reopentopic</code>\n"
            "• <code>/approve</code> | <code>/unapprove</code> | <code>/approved</code> | <code>/unapproveall</code>\n"
            "• <code>/report</code> or <code>@admin</code> (<code>/reports on|off</code>) | <code>/setlog &lt;id&gt;</code> | <code>/unsetlog</code> | <code>/logchannel</code>\n"
            "• <b>Feds:</b> <code>/newfed</code> | <code>/delfed</code> | <code>/joinfed</code> | <code>/leavefed</code> | <code>/fedinfo</code> | <code>/fpromote</code> | <code>/fdemote</code> | <code>/fban</code> | <code>/funban</code> | <code>/fbanlist</code>"
        ),
        "help_notes": (
            "🟣 <b>Rules, Media Notes &amp; Disabling</b>\n\n"
            "• <code>/setrules &lt;text&gt;</code> | <code>/rules</code> | <code>/resetrules</code> | <code>/privaterules on|off</code>\n"
            "• <code>/save &lt;name&gt; [text]</code> (reply to media too!) | <code>/get &lt;name&gt;</code> or <code>#name</code>\n"
            "• <code>/notes</code> | <code>/clear &lt;name&gt;</code> | <code>/clearall</code>\n"
            "• <i>Supports <code>[Button](buttonurl://https://...)</code> and <code>:same</code>!</i>\n"
            "• <code>/disable &lt;cmd&gt;</code> | <code>/enable &lt;cmd&gt;</code> | <code>/disabled</code> | <code>/disabledel on|off</code>"
        ),
        "help_econ": (
            "🟢 <b>Gems Economy, ELITE Card &amp; 15h Shop</b>\n\n"
            "• <code>/info</code> (<code>/profile</code>) — Your 4K Trainer &amp; Social Dossier\n"
            "• <code>/rank</code> (<code>/level</code>) — Rank stars, Combat Power &amp; XP bar\n"
            "• <code>/leaderboard</code> (<code>/lb</code>) — Top XP, Gems, Rep &amp; Duel Wins\n"
            "• <code>/daily</code> — Daily Gems + Streak Bonus + Gold Ring bonus\n"
            "• <code>/bal</code> | <code>/gift &lt;amt&gt;</code> (0% tax for Spouse/Family!)\n"
            "• <code>/shop</code> — 2-Tab Gear &amp; 15h Flash Deals (-20% OFF)\n"
            "• <code>/inv</code> | <code>/use &lt;energy|lucky|xp&gt;</code>"
        ),
        "help_games": (
            "⚔️ <b>Tactical Duels, Raid Bosses &amp; Casino</b>\n\n"
            "• <code>/duel [bet]</code> — Turn-based PvP (Strike, Ultimate, Guard, Items, Timeout)\n"
            "• <code>/boss</code> — Multi-phase Raid Bosses with Party Combo &amp; Rare Drops\n"
            "• <code>/rob</code> | <code>/kill</code> — Gear-balanced heists &amp; eliminations (Family-safe)\n"
            "• <code>/bet &lt;amt|half|all&gt; [h|t]</code> | <code>/slot &lt;amt|half|all&gt;</code> (Real 🎰 Reels!)\n"
            "• <code>/rps [bet]</code> | <code>/guess [bet]</code> | <code>/trivia</code> | <code>/dart</code> | <code>/basket</code> | <code>/bowl</code>"
        ),
        "help_family": (
            "🌸 <b>Marriage, Interactive Dates &amp; Family Tree</b>\n\n"
            "• <code>/marry</code> | <code>/divorce</code> | <code>/partner</code> | <code>/marriagestatus</code>\n"
            "• <code>/date</code> — Interactive 4-location romantic date for couple Gems\n"
            "• <code>/adopt</code> | <code>/sibling</code> | <code>/makemom</code> | <code>/makedad</code> | <code>/cousin</code> | <code>/pet</code>\n"
            "• <code>/disown</code> | <code>/runaway</code> | <code>/familyinfo</code> | <code>/tree</code> (Visual Lineage)\n"
            "• <code>/setheir</code> | <code>/heir</code> — Set who inherits Gems if you get <code>/kill</code>ed"
        ),
        "help_social": (
            "🎭 <b>Reputation, Meters &amp; 23 Anime GIF Reactions</b>\n\n"
            "• <code>/rep</code> | <code>/toprep</code> | <code>/gender</code> | <code>/bio</code> | <code>/lovecalc</code>\n"
            "• <code>/simprate</code> | <code>/iq</code> | <code>/waifurate</code> | <code>/luck</code> | <code>/power</code> | <code>/love</code> | <code>/ship</code>\n"
            "• <b>GIFs (with Return Buttons!):</b> <code>/hug</code>, <code>/kiss</code>, <code>/slap</code>, <code>/pat</code>, <code>/cuddle</code>, <code>/poke</code>, <code>/wink</code>, <code>/cringe</code>, <code>/bonk</code>, <code>/blush</code>, <code>/dance</code>, <code>/yeet</code>, <code>/bite</code>, <code>/cry</code>, <code>/smile</code>, <code>/wave</code>, <code>/highfive</code>, <code>/handhold</code>, <code>/tickle</code>, <code>/happy</code>, <code>/smug</code>, <code>/glare</code>, <code>/sleep</code>"
        ),
        "help_anime": (
            "🎬 <b>AniList Encyclopedia &amp; Visual Scanner</b>\n\n"
            "• <code>/search [question]</code> — Reply to any photo, sticker, GIF, or video to identify characters, text &amp; anime episodes!\n"
            "• <code>/anime &lt;name&gt;</code> | <code>/manga &lt;name&gt;</code> — Interactive cards (Trailer, Synopsis, Cast, Similar, Prequel/Sequel)\n"
            "• <code>/character &lt;name&gt;</code> | <code>/staff &lt;name&gt;</code> | <code>/studio &lt;name&gt;</code>\n"
            "• <code>/setanilist</code> (Auto-Redirect!) | <code>/myanilist</code> | <code>/compare</code> | <code>/watching</code> | <code>/nextep</code>\n"
            "• <code>/topanime</code> | <code>/topmanga</code> | <code>/season</code> | <code>/airing</code> | <code>/schedule</code> | <code>/randomanime</code> | <code>/quote</code>"
        ),
        "help_ai": (
            "🤖 <b>Neuro-Linked Ruka AI &amp; Utilities</b>\n\n"
            "• <code>/ruka &lt;msg&gt;</code> (<code>/ai</code>, <code>/ask</code>) — Chat with Ruka\n"
            "• <code>/ai off</code> | <code>/ai on</code> | <code>/ai status</code> — Toggle auto-replies in DM or group\n"
            "• <code>/imagine &lt;prompt&gt;</code> — Generate custom AI artwork\n"
            "• <code>/roast</code> | <code>/compliment</code> | <code>/emojify</code> | <code>/summarize</code> | <code>/translate &lt;lang&gt;</code> | <code>/animeidea</code> | <code>/clearai</code>"
        ),
        "help_misc": (
            "⚙️ <b>Connections, Stylers &amp; Fun Tools</b>\n\n"
            "• <code>/connect</code> | <code>/disconnect</code> | <code>/reconnect</code> | <code>/connection</code> — Manage groups from PM\n"
            "• <code>/groupstats</code> | <code>/info</code> | <code>/id</code> | <code>/ping</code> | <code>/afk [reason]</code> | <code>/privacy</code>\n"
            "• <code>/poll Question | A | B</code> | <code>/choose A | B</code> | <code>/decide</code> | <code>/toss</code> | <code>/hugall</code> | <code>/insult</code>\n"
            "• <code>/spoiler</code> (text or media!) | <code>/mock</code> | <code>/reverse</code> | <code>/vapor</code> | <code>/clap</code> | <code>/morse</code> | <code>/tiny</code> | <code>/count</code>\n"
            "• <code>/define &lt;word&gt;</code> | <code>/fact</code> | <code>/joke</code> | <code>/cat</code> | <code>/dog</code>"
        ),
    }

    if data in pages:
        try:
            await query.message.edit_text(pages[data], reply_markup=back_btn, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
    await query.answer()