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
    for grp in (CONFIG.OWNER_LIST, CONFIG.DEV_LIST, CONFIG.SUDO_LIST):
        if isinstance(grp, (list, tuple, set)) and uid in grp:
            return True
    return uid in (await get_all_staff())


def _pm_start_caption(full_name: str) -> str:
    return (
        f"💓 <b>Kon'nichiwa, {html.escape(full_name)}!</b>\n\n"
        f"My heart races every time I meet someone new—I'm <b>Ruka Sarashina</b>, "
        f"your all-in-one <b>Group Guardian, Anime Encyclopedia &amp; RPG Companion</b>! 🌸\n\n"
        f"<blockquote>"
        f"🛡️ <b>Group Defense:</b> Smart CAPTCHA, Auto-Raid Shield, Lockdown, 34 Locks, Warns, Flood, Filters, Media Notes, Rose Import/Export &amp; Federations\n"
        f"⚔️ <b>RPG &amp; Economy:</b> Tactical PvP Duels, Hardcore Multi-Phase Raid Bosses, 15h Gear Shop, Family Trees &amp; ELITE Trainer Cards\n"
        f"🎬 <b>Anime &amp; AI:</b> Live AniList Sync, Visual &amp; Web Scanner (<code>/search</code>), Ruka AI Chat, Voice Transcription &amp; FLUX AI Art"
        f"</blockquote>\n\n"
        f"📖 Tap <b>Command Guide</b> or type <code>/help</code> anytime to explore every feature in detail!"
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


# ==============================================================================
# /start (PM Welcome, Deep-Link Help, Private Rules, & AniList OAuth Sync)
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
            f"Tap below to view my full command guide in private.",
            reply_markup=btns,
            parse_mode="HTML",
        )

    args = message.text.split(None, 1)[1].strip() if len(message.text.split(None, 1)) > 1 else ""

    if args.lower() == "help":
        return await help_cmd(message)

    if args.startswith("rules_"):
        cid_s = args.split("_", 1)[1]
        if cid_s.lstrip("-").isdigit():
            rules = await get_rules(int(cid_s))
            return await message.reply(
                f"📜 <b>Group Rules</b>\n\n<blockquote>{html.escape(rules)}</blockquote>" if rules else "📜 No rules have been set for that group yet.",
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
    sent = await message.reply_photo(
        photo=photo,
        caption=_pm_start_caption(user.full_name),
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
        "Every command works with both <code>/</code> and <code>!</code> prefixes (for example: <code>/ban</code> or <code>!ban</code>).\n"
        "Admins can also manage any group privately from DM using <code>/connect</code>!\n\n"
        "Select a category below for full explanations and examples:",
        reply_markup=get_help_buttons(),
        parse_mode="HTML",
    )


@router.message(Command("dev", prefix="/!"))
async def dev_help_cmd(message: Message):
    if not message.from_user or not await _is_staff(message.from_user.id):
        return await message.reply("💢 You are not allowed to use this command.", parse_mode="HTML")
    await message.reply(
        "👑 <b>Staff Hierarchy &amp; Command Center</b>\n\n"
        "<b>1. Role Tiers:</b>\n"
        "• <b>👑 Owner:</b> Full God-Mode—<code>/sql</code>, <code>/eval</code>, <code>/sh</code>, Economy grants/airdrops, Staff promotion, Broadcasts, Maintenance, ForceSub, DB Backups/Restore, and Restart.\n"
        "• <b>🛠️ Dev:</b> Telemetry &amp; Group Audits—<code>/ownerpanel</code>, <code>/graph</code>, <code>/logs</code>, <code>/errors</code>, <code>/netcheck</code>, <code>/chats</code>, <code>/sysinfo</code>, <code>/pipcheck</code>, and menu syncing.\n"
        "• <b>⚡ Sudo:</b> Global Moderation &amp; Inspection—<code>/whois</code>, <code>/gban</code>, <code>/ungban</code>, <code>/botban</code>, <code>/botunban</code>, <code>/stats</code>, and <code>/toprich</code>.\n\n"
        "<b>2. Staff &amp; Database Commands:</b>\n"
        "• <code>/ownerpanel</code> — Live RAM, runtime counters, toggles &amp; quick tools\n"
        "• <code>/graph [eco]</code> — Live System/Latency sparkline &amp; Economy analytics chart\n"
        "• <code>/logs [n]</code> • <code>/errors [n]</code> • <code>/netcheck</code> • <code>/plugins</code> • <code>/cfg</code>\n"
        "• <code>/whois &lt;@user|id|reply&gt;</code> • <code>/chats [page]</code> • <code>/chatinfo [id]</code>\n"
        "• <code>/zombies</code> • <code>/syncusers</code> • <code>/auditlogs</code> • <code>/clearcache</code>\n"
        "• <code>/broadcast [-pin] &lt;users|groups|all&gt;</code> • <code>/announce &lt;text&gt;</code> • <code>/send &lt;cid&gt;</code>\n"
        "• <code>/forcesub &lt;@ch|off&gt;</code> • <code>/maintenance &lt;on|off&gt; [reason]</code>\n"
        "• <code>/addgems</code> • <code>/rmgems</code> • <code>/addxp</code> • <code>/giveitem</code> • <code>/takeitem</code> • <code>/giveallgems</code> • <code>/giveallxp</code>\n"
        "• <code>/addsudo</code> • <code>/rmsudo</code> • <code>/adddev</code> • <code>/rmdev</code> • <code>/sudolist</code>\n"
        "• <code>/gban</code> • <code>/ungban</code> • <code>/gbanlist</code> • <code>/botban</code> • <code>/botunban</code> • <code>/resetuser</code>\n"
        "• <code>/backup [gz|table]</code> • <code>/autobackup &lt;daily|12h|off&gt;</code> • <code>/restore</code> • <code>/dbinfo</code> • <code>/dbwake</code> • <code>/vacuum</code> • <code>/dbkeepalive</code>\n"
        "• <code>/sql</code> • <code>/eval</code> • <code>/sh</code> • <code>/wipechat</code> • <code>/restart</code>",
        parse_mode="HTML",
    )


# ==============================================================================
# HELP, START & ABOUT CALLBACKS
# ==============================================================================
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
            f"💓 <b>About {html.escape(me.first_name)}</b>\n\n"
            f"<i>“A real guardian never lets her group down!”</i> 🌸\n\n"
            f"I'm <b>Ruka Sarashina</b>—crafted to keep your Telegram communities safe, vibrant, and unforgettable. "
            f"From smart raid shields and effortless group defense to tactical anime duels, raid bosses, family trees, "
            f"AniList syncing, visual scanning, and sharp AI chats—I handle everything with style!\n\n"
            f"• <b>Creator:</b> <a href='https://t.me/Nocis_creed'>Keny</a>\n"
            f"• <b>Co-Creator:</b> <a href='https://t.me/dont_try_to_copy_mee'>Raven</a>\n"
            f"• <b>Updates:</b> <a href='{UPDATES_URL}'>Ruka Updates</a> • <b>Support:</b> <a href='{SUPPORT_URL}'>Support Chat</a>"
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
        await query.answer(rules[:195] if rules else "📜 Be respectful, avoid spam, and listen to the group admins!", show_alert=True)
        return

    if data == "help_close":
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.answer()

    if data == "help_main_open":
        await query.message.reply(
            "📚 <b>Ruka's Complete Command Guide</b>\n\n"
            "Every command works with both <code>/</code> and <code>!</code> prefixes.\n"
            "Select a category below for detailed explanations:",
            reply_markup=get_help_buttons(),
            parse_mode="HTML",
        )
        return await query.answer()

    if data == "help_main":
        try:
            await query.message.edit_text(
                "📚 <b>Ruka's Complete Command Guide</b>\n\n"
                "All commands work with both <code>/</code> and <code>!</code> prefixes.\n"
                "Select a category below for full explanations:",
                reply_markup=get_help_buttons(),
                parse_mode="HTML",
            )
        except TelegramBadRequest:
            pass
        return await query.answer()

    pages = {
        "help_admin": (
            "🔴 <b>Moderation Commands</b> <i>(Group Admins • Works via /connect)</i>\n\n"
            "• <code>/adminpanel</code> — Opens an interactive button panel for quick actions, lockdown &amp; Bot Health check.\n"
            "• <code>/lockdown [on|off]</code> — Instantly freezes or restores chatting for all non-admins in the group.\n\n"
            "<b>Bans &amp; Kicks:</b>\n"
            "• <code>/ban [@user|id] [reason]</code> — Permanently bans a user (works by reply, <code>@username</code>, or ID) with a 1-tap Unban button.\n"
            "• <code>/unban [@user|id]</code> — Unbans a previously banned member.\n"
            "• <code>/tban [@user|id] &lt;time&gt; [reason]</code> — Temporarily bans a user. Example: <code>/tban @spammer 2h raid</code>.\n"
            "• <code>/dban [reason]</code> — Reply to a message to delete it AND ban the sender.\n"
            "• <code>/sban</code> — Silently bans the targeted user and deletes your command.\n"
            "• <code>/kick [@user|id] [reason]</code> — Removes a user from the group (they can rejoin via link).\n"
            "• <code>/dkick</code> — Reply to delete a message and kick the sender.\n"
            "• <code>/skick</code> — Silently kicks the user and deletes your command.\n"
            "• <code>/kickme</code> — Lets any member kick themselves out of the group.\n\n"
            "<b>Mutes &amp; Message Cleaning:</b>\n"
            "• <code>/mute [@user|id] [reason]</code> — Stops a user from sending messages.\n"
            "• <code>/unmute [@user|id]</code> — Restores the group's full default permissions to the user.\n"
            "• <code>/tmute [@user|id] &lt;time&gt; [reason]</code> — Temporarily mutes a user (e.g. <code>/tmute 30m spamming</code>).\n"
            "• <code>/dmute</code> / <code>/smute</code> — Delete &amp; mute, or silent mute.\n"
            "• <code>/purge</code> — Reply to an older message to delete everything from it down to your command.\n"
            "• <code>/spurge</code> — Same as <code>/purge</code>, without sending a confirmation message.\n"
            "• <code>/del</code> — Deletes the replied message and your command.\n\n"
            "<b>Pins, Promotions, Tags &amp; Group Info:</b>\n"
            "• <code>/pin [loud]</code> — Pins the replied message silently (add <code>loud</code> to notify members).\n"
            "• <code>/unpin</code> / <code>/unpinall</code> — Unpins the replied/latest message, or all pinned messages.\n"
            "• <code>/promote [@user] [title]</code> — Grants standard admin rights (and optional custom title).\n"
            "• <code>/fullpromote [@user]</code> — Grants full admin rights matching Ruka's permissions.\n"
            "• <code>/demote [@user]</code> — Removes a user's admin status.\n"
            "• <code>/settitle [@user] &lt;title&gt;</code> — Sets a custom admin badge (max 16 chars).\n"
            "• <code>/settag [@user] &lt;tag&gt;</code> / <code>/rmtag</code> — Sets or clears a custom member tag.\n"
            "• <code>/slowmode &lt;0|5s|10s|30s|1m|5m|15m|1h&gt;</code> — Sets chat slowmode delay.\n"
            "• <code>/invitelink</code> / <code>/revokeinvite</code> — Shows or resets the group's invite link.\n"
            "• <code>/setgtitle &lt;name&gt;</code> / <code>/setgdesc &lt;text&gt;</code> / <code>/delgpic</code> — Edits group title, bio, or photo.\n"
            "• <code>/admins</code> / <code>/bots</code> — Lists all human admins or admin bots in the group."
        ),
        "help_warns": (
            "🟠 <b>Warnings &amp; Anti-Flood</b> <i>(Group Admins • Works via /connect)</i>\n\n"
            "<b>Warning System:</b>\n"
            "• <code>/warn [@user|id] [reason]</code> — Gives 1 warning with a saved reason and an inline Undo button.\n"
            "• <code>/dwarn [reason]</code> — Deletes the replied message AND warns the sender.\n"
            "• <code>/swarn [reason]</code> — Silently warns the user and deletes your command.\n"
            "• <code>/rmwarn</code> (<code>/unwarn</code>) — Removes the most recent warning from a user.\n"
            "• <code>/resetwarn</code> (<code>/resetwarns</code>) — Clears all warnings for a user back to 0.\n"
            "• <code>/warns [@user|id]</code> — Shows a user's warning count, saved reasons, expiry, and Undo/Reset buttons.\n"
            "• <code>/warnlimit &lt;number&gt;</code> — Sets max warnings before punishment (default: <code>3</code>).\n"
            "• <code>/warnmode &lt;ban|mute|kick|tban 1h|tmute 30m&gt;</code> — Sets the punishment at max warns.\n"
            "• <code>/setwarntime &lt;time|off&gt;</code> — Auto-expires old warnings after a duration (e.g. <code>/setwarntime 12h</code>).\n\n"
            "<b>Anti-Flood System:</b>\n"
            "• <code>/setflood &lt;count|off&gt;</code> — Punishes anyone sending over <code>&lt;count&gt;</code> messages in the flood window.\n"
            "• <code>/setfloodtimer &lt;msgs&gt; &lt;secs&gt;</code> — Customizes both message count and time window (e.g. <code>/setfloodtimer 6 4s</code>).\n"
            "• <code>/floodmode &lt;ban|mute|kick|tban 1h|tmute 15m&gt;</code> — Chooses the punishment for flooders.\n"
            "• <code>/clearflood &lt;on|off&gt;</code> — Automatically deletes the spam burst when flood triggers.\n"
            "• <code>/flood</code> — Views current anti-flood configuration."
        ),
        "help_locks": (
            "🟡 <b>Locks, Allowlist, Blocklists &amp; Filters</b>\n\n"
            "<b>Content Locks:</b>\n"
            "• <code>/lock &lt;type...&gt;</code> — Auto-deletes locked content from non-admins (supports multiple, e.g. <code>/lock links gif</code>).\n"
            "• <code>/unlock &lt;type...&gt;</code> — Unlocks one or more content types.\n"
            "• <code>/locks</code> — Shows active locks with 1-tap Unlock buttons.\n"
            "• <code>/locktypes</code> — Lists all 34 lock types: <code>all</code>, <code>links</code>, <code>url</code>, <code>invitelink</code>, <code>botlink</code>, <code>stickers</code>, <code>gif</code>, <code>photo</code>, <code>video</code>, <code>videonote</code>, <code>audio</code>, <code>voice</code>, <code>document</code>, <code>forwards</code>, <code>forwardchannel</code>, <code>forwarduser</code>, <code>media</code>, <code>spoiler</code>, <code>email</code>, <code>phone</code>, <code>command</code>, <code>anonchannel</code>, <code>cjk</code>, <code>cyrillic</code>, <code>poll</code>, <code>button</code>, <code>story</code>, <code>checklist</code>, <code>paidmedia</code>, <code>giveaway</code>, <code>game</code>, <code>contact</code>, <code>location</code>.\n"
            "• <code>/allowlist &lt;domain/@channel&gt;</code> / <code>/rmallowlist</code> / <code>/allowlists</code> — Lets trusted links/channels bypass link locks.\n"
            "• <code>/lockwarns &lt;on|off&gt;</code> — Automatically warns users when they send locked content.\n"
            "• <code>/nightmode &lt;on|off&gt;</code> — Quickly locks/unlocks <code>media</code>, <code>stickers</code>, <code>gif</code>, and <code>links</code> together.\n\n"
            "<b>Word Blocklists:</b>\n"
            "• <code>/addblocklist &lt;word|\"phrase\"&gt; [reason]</code> — Blocks words or wildcards (e.g. <code>free*nitro</code>) with optional reason.\n"
            "• <code>/rmblocklist &lt;word&gt;</code> / <code>/blocklist</code> — Removes or views blocklisted words.\n"
            "• <code>/blocklistmode &lt;nothing|del|warn|mute|tmute|ban|tban|kick&gt;</code> — Sets action taken on match.\n"
            "• <code>/blocklistdelete &lt;on|off&gt;</code> — Toggles deleting messages containing blocklisted words.\n\n"
            "<b>Auto-Filters:</b>\n"
            "• <code>/filter &lt;trigger|\"phrase\"&gt; &lt;reply&gt;</code> — Auto-replies on exact word match (supports media replies &amp; buttons!).\n"
            "• <code>/stop &lt;trigger&gt;</code> / <code>/stopall</code> / <code>/filters</code> — Removes one filter, wipes all, or lists active filters."
        ),
        "help_feds": (
            "🔵 <b>Security, CAPTCHA, Topics &amp; Federations</b>\n\n"
            "<b>Dashboard &amp; Welcome/Goodbye:</b>\n"
            "• <code>/settings</code> — Multi-tab interactive control panel + Bot Health permissions check.\n"
            "• <code>/welcome &lt;on|off&gt;</code> / <code>/cleanwelcome &lt;on|off&gt;</code> — Toggles welcomes and auto-deleting old welcome messages.\n"
            "• <code>/setwelcome &lt;text&gt;</code> / <code>/resetwelcome</code> / <code>/testwelcome</code> — Sets custom welcome (supports media replies, <code>{mention}</code>, <code>{first}</code>, <code>{username}</code>, <code>{id}</code>, <code>{chat}</code>, <code>{count}</code>, and buttons!).\n"
            "• <code>/goodbye &lt;on|off&gt;</code> / <code>/setgoodbye &lt;text&gt;</code> / <code>/resetgoodbye</code> — Configures leave messages.\n\n"
            "<b>CAPTCHA, Anti-Raid &amp; Protections:</b>\n"
            "• <code>/captcha &lt;on|off&gt;</code> / <code>/captchamode &lt;button|math&gt;</code> — Requires new members to verify before chatting.\n"
            "• <code>/captchatime &lt;30-600&gt;</code> / <code>/captchakick &lt;on|off&gt;</code> — Sets verification timeout and kick-on-fail.\n"
            "• <code>/antiraid &lt;on|off&gt;</code> — Immediately kicks all new joins during a raid.\n"
            "• <code>/autoraid &lt;count|off&gt;</code> — Auto-enables 15m Raid Shield if <code>&lt;count&gt;</code> users join within 10s.\n"
            "• <code>/antichannel &lt;on|off&gt;</code> — Deletes &amp; bans users commenting disguised as channels.\n"
            "• <code>/antiscam &lt;on|off&gt;</code> — Auto-mutes &amp; deletes crypto drainer / phishing spam.\n"
            "• <code>/cleanservice &lt;on|off&gt;</code> / <code>/cleancommand &lt;on|off&gt;</code> — Cleans join/leave/pin service logs or user commands.\n"
            "• <code>/autoapprove &lt;on|off&gt;</code> — Auto-approves join requests (while blocking GBanned/FBanned users).\n\n"
            "<b>Topics, Approvals, Reports &amp; Logs:</b>\n"
            "• <code>/newtopic &lt;name&gt;</code> / <code>/closetopic</code> / <code>/reopentopic</code> / <code>/deletetopic</code> — Manages Forum Topics.\n"
            "• <code>/approve</code> / <code>/unapprove</code> / <code>/approval</code> / <code>/approved</code> / <code>/unapproveall</code> — Approved members bypass locks, flood &amp; blocklists.\n"
            "• <code>/report</code> or <code>@admin</code> (<code>/reports on|off</code>) — Alerts admins with Warn/Mute/Ban/Delete buttons.\n"
            "• <code>/setlog &lt;channel_id&gt;</code> / <code>/unsetlog</code> / <code>/logchannel</code> — Sends admin &amp; auto-mod logs to a channel.\n\n"
            "<b>Federations (Cross-Group Bans):</b>\n"
            "• <code>/newfed &lt;name&gt;</code> / <code>/delfed &lt;id&gt;</code> / <code>/myfeds</code> — Create, delete, or list your federations.\n"
            "• <code>/joinfed &lt;id&gt;</code> / <code>/leavefed</code> / <code>/fedinfo</code> — Link your group to a federation.\n"
            "• <code>/fpromote</code> / <code>/fdemote</code> / <code>/fedadmins</code> — Manage Federation Admins.\n"
            "• <code>/fban [@user] [reason]</code> / <code>/dfban</code> / <code>/sfban</code> / <code>/funban</code> / <code>/fbanlist</code> — Ban/unban across all groups in the federation."
        ),
        "help_notes": (
            "🟣 <b>Rules, Notes, Import/Export &amp; Disabling</b>\n\n"
            "<b>Group Rules:</b>\n"
            "• <code>/setrules &lt;text&gt;</code> — Saves the official rules for your group.\n"
            "• <code>/rules</code> — Displays the saved rules (uses private ephemeral view in groups when Private Rules is ON).\n"
            "• <code>/resetrules</code> — Clears the group's rules.\n"
            "• <code>/privaterules &lt;on|off&gt;</code> — Sends rules privately instead of spamming chat.\n\n"
            "<b>Media &amp; Text Notes:</b>\n"
            "• <code>/save &lt;name&gt; [text]</code> — Saves a reusable note (reply to photos, GIFs, videos, stickers, or docs to save media notes!).\n"
            "• <code>/get &lt;name&gt;</code> or <code>#name</code> — Fetches a saved note anytime in chat.\n"
            "• <code>/notes</code> — Lists all saved notes in the chat.\n"
            "• <code>/clear &lt;name&gt;</code> / <code>/clearall</code> — Deletes one note or wipes all notes.\n"
            "• <i>Button Syntax:</i> Add <code>[Visit](buttonurl://https://example.com)</code> in notes/filters/welcomes (append <code>:same</code> for side-by-side buttons).\n\n"
            "<b>Group Export </b>\n"
            "• <code>/export</code> — Exports all rules, notes, filters, locks, allowlist, blocklists &amp; settings as a JSON file.\n"
            "• <code>/import</code> — Reply to a Ruka <code>.json</code> or Miss Rose export <code>.txt/.json</code> file to import everything in 1 command!\n\n"
            "<b>Command Disabling:</b>\n"
            "• <code>/disable &lt;cmd&gt;</code> — Blocks non-admins from using a command in the group.\n"
            "• <code>/enable &lt;cmd&gt;</code> / <code>/disabled</code> — Re-enables a command or lists disabled ones.\n"
            "• <code>/disabledel &lt;on|off&gt;</code> — Auto-deletes attempts to run disabled commands."
        ),
        "help_econ": (
            "🟢 <b>Gems Economy, ELITE Cards &amp; 15h Gear Shop</b>\n\n"
            "<b>Profile &amp; Progression:</b>\n"
            "• <code>/info</code> (<code>/mybio</code>, <code>/profile</code>) — Generates your ELITE Trainer Card with Rank-colored aura, Stars, Combat Power, Gems, XP, Rep, Duel W/L, Bio, Family &amp; Gear.\n"
            "• <code>/rank</code> (<code>/level</code>) — Shows your Rank Card, Combat/Daily Rank Perks (<code>+3% DMG</code> &amp; <code>+20 Daily 💎</code> per ★), and XP progress.\n"
            "• <i>Ranks:</i> <code>Newcomer</code> → <code>Apprentice</code> → <code>Vanguard</code> → <code>Phantom</code> → <code>Archon</code> → <code>Grandmaster</code> → <code>Ruka's Favorite</code> → <code>Mythic Sovereign</code>.\n"
            "• <code>/leaderboard</code> (<code>/lb</code>) — Interactive leaderboard for Top XP, Richest Gems, Top Rep &amp; Duel Wins.\n\n"
            "<b>Currency &amp; 15h Shop:</b>\n"
            "• <code>/daily</code> — Claims <code>200–320 💎</code> + Rank★ bonus + Streak bonus + Gold Ring bonus every 24h.\n"
            "• <code>/bal</code> (<code>/balance</code>) — Shows Gems, 25% max wager, XP, Rank, Rep, Gear, Slots left &amp; Duel Winrate.\n"
            "• <code>/gift &lt;amount&gt;</code> (<code>/give</code>) — Reply to send Gems (requires 150 XP; max 5,000/day; <b>0% tax</b> for Spouse &amp; Family!).\n"
            "• <code>/shop</code> — 2-tab shop: <b>15h Flash Deals (-20% OFF)</b>, <b>Combat Gear</b>, and <b>Boosters</b>.\n"
            "• <code>/inv</code> (<code>/inventory</code>) — Lists owned gear with 1-tap Use buttons.\n"
            "• <code>/use &lt;energy|lucky|xp&gt;</code> — Uses an Energy Drink (<code>+150 XP</code>), Lucky Charm (+8% casino odds), or 2x XP Scroll (30m).\n"
            "• <code>/sell &lt;item&gt; [qty]</code> — Sells spare gear or drops back to the shop for 50% Gem value."
        ),
        "help_games": (
            "⚔️ <b>Tactical Duels, Hardcore Raid Bosses &amp; Casino</b>\n\n"
            "<b>Combat &amp; Boss Raids:</b>\n"
            "• <code>/duel [bet]</code> — Reply to challenge a player (<code>25–25,000 💎</code>)! Uses escrowed bets, Energy, <b>Strike</b> (18% Crit), <b>Ultimate</b> (Bleed), <b>Guard</b> (Counter), <b>Items</b> (Energy Drink / Smoke Bomb), 60s AFK Claim &amp; Surrender.\n"
            "• <code>/boss</code> — Summons a 3-Phase Mythic Raid Boss (max <b>2/group/day</b>, 3h cooldown). Features Boss DEF, Armor Penetration, Rage Ultimates, personal Raider HP, and <b>permanent Raid Death</b> (unless revived once with a Revive Potion)!\n\n"
            "<b>RPG Steals &amp; Eliminations:</b>\n"
            "• <code>/rob</code> — Reply to steal Gems (boosted by Stealth Cloak, resisted by Heavy Armor, escaped with Smoke Bomb; Family-safe).\n"
            "• <code>/kill</code> — Reply to eliminate &amp; loot 15% Gems (boosted by Katana/Demon Blade, countered by Revive Potion, triggers Heir Inheritance!).\n\n"
            "<b>Casino &amp; Mini-Games</b> <i>(Max wager = 25% of your wealth!)</i>:\n"
            "• <code>/bet &lt;amt|25%|max&gt; [h|t]</code> — Coin flip with Re-bet &amp; Max 25% buttons.\n"
            "• <code>/slot &lt;amt|25%|max&gt;</code> — Real 3-reel 🎰 slot machine (up to <b>6x 777 Jackpot</b>; <b>10 spins/day</b> limit).\n"
            "• <code>/rps [bet]</code> / <code>/guess [bet]</code> — Owner-locked games with optional 25%-capped Gem bets.\n"
            "• <code>/trivia</code> / <code>/dart</code> / <code>/basket</code> / <code>/bowl</code> — Live Anime Trivia &amp; animated Telegram mini-games."
        ),
        "help_family": (
            "🌸 <b>Marriage, Interactive Dates &amp; Family Tree</b>\n\n"
            "<b>Marriage &amp; Romance:</b>\n"
            "• <code>/marry</code> — Reply to propose marriage with Accept/Decline buttons.\n"
            "• <code>/divorce</code> — Ends your current marriage (asks confirmation &amp; updates Heir).\n"
            "• <code>/partner</code> (<code>/marriagestatus</code>) — Shows your partner, exact time together, and Gold Ring status.\n"
            "• <code>/date</code> — Interactive 4-location romantic date for couple Gems &amp; XP (boosted by Gold Ring!).\n\n"
            "<b>Family Lineage &amp; Inheritance:</b>\n"
            "• <code>/adopt</code> — Reply to adopt someone as your Child.\n"
            "• <code>/sibling</code> — Reply to add someone as your Sibling (auto-matches <b>Brother</b> / <b>Sister</b> from their gender!).\n"
            "• <code>/makemom</code> / <code>/makedad</code> — Reply to set someone as your Mom or Dad (max 1 each).\n"
            "• <code>/cousin</code> / <code>/pet</code> — Reply to add a Cousin or family Pet.\n"
            "• <code>/disown</code> / <code>/runaway</code> — Remove a replied relative, or leave your current family.\n"
            "• <code>/familyinfo</code> — Detailed text breakdown of your Spouse, Family &amp; Heir.\n"
            "• <code>/tree</code> (<code>/family</code>) — Generates a visual Family Tree image (works by reply too!).\n"
            "• <code>/setheir</code> / <code>/heir</code> — Appoints your Spouse or Family member as your Heir to inherit legacy Gems if you get <code>/kill</code>ed."
        ),
        "help_social": (
            "🎭 <b>Reputation, Profile &amp; 23 Anime GIF Reactions</b>\n\n"
            "<b>Reputation &amp; Identity:</b>\n"
            "• <code>/rep</code> — Reply to give someone helpful <code>+1 Rep</code> (1h cooldown).\n"
            "• <code>/toprep</code> — Shows the top 10 most respected users.\n"
            "• <code>/gender &lt;male|female|other&gt;</code> — Sets your gender on your Trainer Card and syncs Sibling titles.\n"
            "• <code>/bio &lt;text&gt;</code> — Saves your custom bio (up to 180 chars, shown in <code>/info</code>).\n"
            "• <code>/lovecalc [name1 name2]</code> — Daily-seeded compatibility meter, Ship Name &amp; verdict (works by reply too!).\n\n"
            "<b>Daily-Seeded Fun Meters:</b>\n"
            "• <code>/simprate</code> — Measures someone's daily Simp %.\n"
            "• <code>/iq</code> — Checks someone's daily IQ score.\n"
            "• <code>/waifurate</code> — Rates waifu material out of 100.\n"
            "• <code>/luck</code> — Checks today's luck %.\n"
            "• <code>/power</code> — Scans your daily anime Power Level.\n"
            "• <code>/love</code> / <code>/ship</code> — Daily-seeded ship meter between 2 names or replied users.\n\n"
            "<b>Anime GIF Reactions</b> <i>(Targeted reactions include a Return button!)</i>:\n"
            "• <code>/hug</code> • <code>/kiss</code> • <code>/slap</code> • <code>/pat</code> • <code>/cuddle</code> • <code>/poke</code> • <code>/wink</code> • <code>/cringe</code>\n"
            "• <code>/bite</code> • <code>/bonk</code> • <code>/blush</code> • <code>/cry</code> • <code>/dance</code> • <code>/smile</code> • <code>/wave</code> • <code>/highfive</code>\n"
            "• <code>/handhold</code> • <code>/tickle</code> • <code>/yeet</code> • <code>/happy</code> • <code>/smug</code> • <code>/glare</code> • <code>/sleep</code>"
        ),
        "help_anime": (
            "🎬 <b>AniList Encyclopedia &amp; Visual/Web Scanner</b>\n\n"
            "<b>Live Reverse Image &amp; Web Scanner:</b>\n"
            "• <code>/search [query]</code> (<code>/scan</code>, <code>/sauce</code>) — Reply to any photo, sticker, GIF, or video to identify characters, art sources, anime episodes &amp; timestamps (with Google Lens, Yandex &amp; TinEye links)—or type <code>/search &lt;query&gt;</code> for live web &amp; Wikipedia answers!\n\n"
            "<b>Search &amp; Discovery:</b>\n"
            "• <code>/anime &lt;name&gt;</code> / <code>/manga &lt;name&gt;</code> — Interactive AniList cards with Trailer, Synopsis, Cast, Similar, Prequel/Sequel &amp; Next/Prev (shortcuts: <code>jjk</code>, <code>aot</code>, <code>csm</code>, <code>op</code>, <code>sl</code>).\n"
            "• <code>/character &lt;name&gt;</code> (<code>/char</code>) — Character stats, Height, Bust/3-Sizes (when listed), JP voice actor, series &amp; intro with Prev/Next.\n"
            "• <code>/staff &lt;name&gt;</code> (<code>/seiyuu</code>) — Voice actor / staff profile &amp; top works.\n"
            "• <code>/studio &lt;name&gt;</code> — Anime studio stats &amp; top productions (e.g. <code>/studio MAPPA</code>).\n"
            "• <code>/topanime</code> / <code>/topmanga</code> — Trending &amp; Top Rated charts (switch in-place).\n"
            "• <code>/season [season] [year]</code> — Seasonal anime browser (e.g. <code>/season spring 2026</code>).\n"
            "• <code>/airing &lt;name&gt;</code> / <code>/schedule</code> — Next episode countdown or full 24h airing schedule.\n"
            "• <code>/randomanime</code> / <code>/quote</code> — Rolls a random high-rated anime card or live anime quote with Next button.\n\n"
            "<b>AniList Account Sync:</b>\n"
            "• <code>/setanilist [username]</code> — One-tap AniList OAuth auto-sync (or manual username link).\n"
            "• <code>/myanilist [user]</code> (<code>/anilist</code>) — Profile stats + Favorite Anime/Chars tabs.\n"
            "• <code>/watching [user]</code> / <code>/nextep [user]</code> — Current watchlist &amp; sorted upcoming episodes.\n"
            "• <code>/compare [user1] [user2]</code> — Side-by-side anime stats comparison."
        ),
        "help_ai": (
            "🤖 <b>Neuro-Linked Ruka AI, Voice &amp; Artwork</b>\n\n"
            "• <code>/ruka &lt;message&gt;</code> (<code>/ai</code>, <code>/ask</code>) — Chat directly with Ruka (she also replies automatically in DM, when mentioned by name in groups, or when you reply to her!).\n"
            "• <code>/ai off</code> / <code>/ai on</code> / <code>/ai status</code> — Turns Ruka's auto-replies OFF or ON for your DM or group (admins only in groups).\n"
            "• <code>/clearai</code> — Clears your personal AI conversation memory.\n"
            "• <code>/imagine &lt;prompt&gt;</code> (<code>/art</code>) — Generates custom FLUX.1 Schnell / SD AI artwork from your prompt.\n"
            "• <code>/transcribe</code> (<code>/stt</code>) — Reply to any voice note, audio, or video note to transcribe it into text!\n"
            "• <code>/roast</code> — Context-aware anime roast of you or the replied user.\n"
            "• <code>/compliment</code> — Gives a sweet anime compliment to you or the replied user.\n"
            "• <code>/emojify &lt;text&gt;</code> — Rewrites text with matching expressive emojis.\n"
            "• <code>/summarize &lt;text&gt;</code> — Summarizes long messages/articles into 3 crisp bullet points.\n"
            "• <code>/translate &lt;lang&gt; [text]</code> — Translates replied text or inline text into any language.\n"
            "• <code>/animeidea</code> — Creates a custom anime plot starring you and Ruka."
        ),
        "help_misc": (
            "⚙️ <b>Connections, Stylers &amp; Fun Utilities</b>\n\n"
            "<b>Group Connections &amp; Info:</b>\n"
            "• <code>/connect [chat_id]</code> — Connects a group so you can manage settings, locks, rules, notes &amp; bans from PM.\n"
            "• <code>/disconnect</code> / <code>/reconnect</code> / <code>/connection</code> — Disconnects, reconnects, or shows your active group.\n"
            "• <code>/groupstats</code> — Displays group member count &amp; active locks.\n"
            "• <code>/id</code> — Shows Chat ID, Topic ID, Your ID, Replied User ID, and Media File ID.\n"
            "• <code>/ping</code> — Checks Telegram API &amp; PostgreSQL database latency.\n"
            "• <code>/afk [reason]</code> — Marks you AFK and notifies anyone who replies to you (with exact duration).\n"
            "• <code>/privacy</code> — Shows Ruka's data &amp; privacy policy.\n\n"
            "<b>Polls, Choices &amp; Text Stylers:</b>\n"
            "• <code>/poll Question | Opt1 | Opt2</code> — Creates a native Telegram group poll.\n"
            "• <code>/choose A | B | C</code> — Picks a random option for you.\n"
            "• <code>/decide</code> / <code>/toss</code> / <code>/hugall</code> / <code>/insult</code> — Magic 8-ball, coin flip, group hug &amp; witty comebacks.\n"
            "• <code>/spoiler [text]</code> — Hides text behind a spoiler tag, OR reply to a photo/video/GIF to blur it with a Telegram media spoiler!\n"
            "• <code>/mock</code> / <code>/reverse</code> / <code>/vapor</code> / <code>/clap</code> / <code>/tiny</code> — Fun text transformers.\n"
            "• <code>/morse &lt;text|morse&gt;</code> — Encodes text to Morse code AND auto-decodes Morse back to English.\n"
            "• <code>/count &lt;text&gt;</code> — Counts words, characters &amp; lines.\n"
            "• <code>/define &lt;word&gt;</code> / <code>/fact</code> / <code>/joke</code> / <code>/cat</code> / <code>/dog</code> — Dictionary &amp; live fun feeds with reroll buttons."
        ),
    }

    if data in pages:
        try:
            await query.message.edit_text(pages[data], reply_markup=back_btn, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramBadRequest:
            pass
    await query.answer()