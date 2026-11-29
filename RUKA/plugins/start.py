from io import BytesIO
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from RUKA import CONFIG
from RUKA.utils.image_gen import generate_4k_welcome
from RUKA.utils.db import get_chat_settings, get_bot_config, get_all_staff

router = Router()
RUKA_PIC = "https://ganga--link--ghhzdp9sv8hk.code.run/i/s0s0y8txhk.jpg"
PHOTO_CACHE: dict[str, str] = {}


async def _is_staff(uid: int) -> bool:
    if uid in (CONFIG.OWNER_LIST or []) or uid in (CONFIG.DEV_LIST or []) or uid in (CONFIG.SUDO_LIST or []):
        return True
    return uid in (await get_all_staff())


def get_pm_start_buttons(bot_username: str) -> InlineKeyboardMarkup:
    updates_url = CONFIG.UPDATES_CHANNEL or "https://t.me/sup_ruka_bot"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Ruka to Your Group", url=f"https://t.me/{bot_username}?startgroup=true", style="primary")],
        [InlineKeyboardButton(text="📢 Updates Channel", url=updates_url, style="success"),
         InlineKeyboardButton(text="💬 Support Group", url="https://t.me/sup_ruka_bot", style="success")],
        [InlineKeyboardButton(text="💓 About Ruka", callback_data="about_ruka", style="danger")],
    ])


def get_help_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔴 Moderation", callback_data="help_admin", style="danger"),
         InlineKeyboardButton(text="🟠 Warnings & Flood", callback_data="help_warns", style="primary")],
        [InlineKeyboardButton(text="🟡 Locks & Filters", callback_data="help_locks", style="primary"),
         InlineKeyboardButton(text="🔵 Security & Feds", callback_data="help_feds", style="primary")],
        [InlineKeyboardButton(text="🟣 Notes & Rules", callback_data="help_notes", style="primary"),
         InlineKeyboardButton(text="🟢 Gems & Shop", callback_data="help_econ", style="success")],
        [InlineKeyboardButton(text="⚔️ Duel, Boss & Combat", callback_data="help_games", style="danger"),
         InlineKeyboardButton(text="🌸 Marriage & Family", callback_data="help_family", style="success")],
        [InlineKeyboardButton(text="🎭 Social & Reactions", callback_data="help_social", style="primary"),
         InlineKeyboardButton(text="🎬 Anime & Ruka AI", callback_data="help_ai", style="primary")],
        [InlineKeyboardButton(text="⚙️ Connections & Misc", callback_data="help_misc", style="primary"),
         InlineKeyboardButton(text="❌ Close", callback_data="help_close", style="danger")],
    ])


# --- /start Command ---
@router.message(CommandStart())
async def start_cmd(message: Message):
    user = message.from_user
    if not user: return
    me = await message.bot.get_me()

    if message.chat.type in ("group", "supergroup"):
        btns = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📚 Open Help in PM", url=f"https://t.me/{me.username}?start=help", style="primary"),
            InlineKeyboardButton(text="💬 Support", url="https://t.me/sup_ruka_bot", style="success"),
        ]])
        return await message.reply(
            f"💓 **Kon'nichiwa, {user.first_name}!**\n\n"
            f"I'm **Ruka Sarashina**, active and protecting **{message.chat.title}**! 🌸\n"
            f"Tap below to view my full command guide in private.",
            reply_markup=btns, parse_mode=None
        )

    if len(message.text.split()) > 1 and message.text.split()[1].lower() == "help":
        return await help_cmd(message)

    photo = PHOTO_CACHE.get("ruka_main", RUKA_PIC)
    sent = await message.reply_photo(
        photo=photo,
        caption=(
            f"💓 **Kon'nichiwa, {user.full_name}!**\n\n"
            f"My heart skips a beat every time I meet someone new—I'm **Ruka Sarashina**, "
            f"your devoted guardian and anime companion for Telegram groups! 🌸\n\n"
            f"Whether you need strict protection against spammers and raids, warm welcomes for new members, "
            f"or turn-based duels, family trees, gems, and smart conversations—I'll give your community my all!\n\n"
            f"📖 Use **`/help`** anytime to explore all of my commands and detailed examples."
        ),
        reply_markup=get_pm_start_buttons(me.username),
    )
    if "ruka_main" not in PHOTO_CACHE and sent.photo:
        PHOTO_CACHE["ruka_main"] = sent.photo[-1].file_id


# --- /help Command (4096-char detailed guide) ---
@router.message(Command("help", prefix="/!"))
async def help_cmd(message: Message):
    await message.reply(
        "📚 **Ruka's Complete Command Guide**\n\n"
        "All commands work with both `/` and `!` (for example: `/ban` or `!ban`).\n"
        "Select any category below for full explanations and usage examples:",
        reply_markup=get_help_buttons(),
    )


# --- /dev Command (Owner / Dev / Sudo Only) ---
@router.message(Command("dev", prefix="/!"))
async def dev_help_cmd(message: Message):
    if not message.from_user or not await _is_staff(message.from_user.id):
        return await message.reply("❌ You are not allowed to use this command.")
    await message.reply(
        "👑 **Staff Hierarchy & Developer Guide**\n\n"
        "**1. Role Differences:**\n"
        "• **👑 Owner:** Unlimited God-Mode access—can run SQL, Eval, Shell, spawn/airdrop Gems, promote/demote Devs & Sudos, broadcast, toggle Maintenance/ForceSub, edit Bot Name/Bio, and restart/backup.\n"
        "• **🛠️ Dev:** Server & API diagnostics—can open `/ownerpanel`, check Render container RAM/disk (`/sysinfo`), test DB/API latency (`/testdb`, `/apihealth`), inspect groups (`/chatinfo`), and manage `/` menu (`/setbotcmds`).\n"
        "• **⚡ Sudo:** Global moderation & stats—can `/gban`, `/ungban`, `/botban`, `/botunban`, and view `/stats`, `/dbstats`, `/toprich`.\n\n"
        "**2. Full Staff Commands:**\n"
        "• `/ownerpanel` — Interactive control dashboard.\n"
        "• `/sysinfo` | `/apihealth` | `/testdb` | `/dbstats` | `/pipcheck` | `/env`\n"
        "• `/broadcast <users|groups|all>` — Reply to any message to broadcast.\n"
        "• `/announce <text>` — Send an official announcement to all groups.\n"
        "• `/forcesub <@channel|off>` — Require channel join to use Ruka.\n"
        "• `/maintenance <on|off> [reason]` — Lock bot for non-staff.\n"
        "• `/send <chat_id> [text]` — Send text or copy replied media to any chat.\n"
        "• `/addgems` | `/rmgems` | `/addxp` | `/giveallgems` | `/giveallxp` | `/resetuser`\n"
        "• `/addsudo` | `/rmsudo` | `/adddev` | `/rmdev` | `/sudolist`\n"
        "• `/gban` | `/ungban` | `/gbanlist` | `/botban` | `/botunban`\n"
        "• `/sql <query>` | `/wipechat [id]` | `/backup` | `/eval` | `/sh` | `/restart`"
    )


# --- Auto-Welcome New Group Members ---
@router.message(F.new_chat_members)
async def welcome_new_member(message: Message):
    try:
        s = await get_chat_settings(message.chat.id)
        if not s.get("welcome", True) or s.get("antiraid", False): return
    except Exception: pass

    custom_txt = await get_bot_config(f"welcome_{message.chat.id}")
    for user in message.new_chat_members:
        if user.is_bot: continue
        pfp_bytes = None
        try:
            photos = await message.bot.get_user_profile_photos(user.id, limit=1)
            if photos.total_count > 0:
                file = await message.bot.get_file(photos.photos[0][-1].file_id)
                pfp_bytes = BytesIO(); await message.bot.download_file(file.file_path, pfp_bytes); pfp_bytes.seek(0)
        except Exception: pass

        img = generate_4k_welcome(user.first_name, message.chat.title or "Group", pfp_bytes)
        photo_file = BufferedInputFile(img.getvalue(), filename="welcome.jpg")
        buttons = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📜 Group Rules", callback_data="rules_btn", style="primary"),
            InlineKeyboardButton(text="💬 Support", url="https://t.me/sup_ruka_bot", style="success"),
        ]])
        cap = (custom_txt.replace("{mention}", user.full_name).replace("{name}", user.first_name).replace("{chat}", message.chat.title or "Group")) if custom_txt else (
            f"🌸 Welcome to {message.chat.title}, {user.full_name}!\n\nWe're so happy to have you here! Check the rules and enjoy your stay. 💓"
        )
        await message.reply_photo(photo=photo_file, caption=cap, reply_markup=buttons, parse_mode=None)


# --- Help & About Callbacks ---
@router.callback_query(F.data.startswith(("help_", "about_ruka", "rules_btn")))
async def help_callbacks(query: CallbackQuery):
    data = query.data
    back_btn = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Back to Menu", callback_data="help_main", style="primary")]])

    if data == "about_ruka":
        return await query.answer("💓 Ruka Sarashina\nYour anime guardian & group companion.\n\n👨‍💻 Creator: @Nocis_creed\n🛠️ Co-Creator: @dont_try_to_copy_mee", show_alert=True)
    if data == "rules_btn":
        return await query.answer("📜 Be respectful, avoid spam, and listen to the group admins!", show_alert=True)
    if data == "help_close":
        return await query.message.delete()
    if data == "help_main":
        await query.message.edit_text("📚 **Ruka's Complete Command Guide**\n\nAll commands work with both `/` and `!`.\nSelect a category below:", reply_markup=get_help_buttons())
        return await query.answer()

    pages = {
        "help_admin": (
            "🔴 **Moderation Commands** *(Group Admins Only)*\n\n"
            "• `/adminpanel` — Opens an interactive button menu for quick admin actions.\n\n"
            "**Bans & Kicks:**\n"
            "• `/ban` — Permanently ban a user (reply to their message or pass their User ID).\n"
            "• `/unban` — Unban a previously banned user.\n"
            "• `/tban <time>` — Temporarily ban a user. Examples: `/tban 30m`, `/tban 2h`, `/tban 3d`.\n"
            "• `/dban` — Reply to a spam message to delete it AND ban the sender.\n"
            "• `/sban` — Silently ban a user and delete your command message.\n"
            "• `/kick` | `/dkick` | `/skick` — Remove a user (they can rejoin via invite link).\n"
            "• `/kickme` — Any member can use this to kick themselves from the group.\n\n"
            "**Mutes & Cleaning:**\n"
            "• `/mute` | `/unmute` — Stop or allow a user to send messages.\n"
            "• `/tmute <time>` — Temporarily mute a user (e.g. `/tmute 1h`).\n"
            "• `/dmute` | `/smute` — Delete replied message & mute, or silent mute.\n"
            "• `/purge` | `/spurge` — Reply to an older message to delete everything from that message down to yours.\n"
            "• `/del` — Delete the replied message.\n\n"
            "**Pins, Admins & Group Settings:**\n"
            "• `/pin` | `/unpin` | `/unpinall` — Pin or unpin messages.\n"
            "• `/promote` | `/fullpromote` | `/demote` — Promote/demote admins.\n"
            "• `/settitle <title>` — Set a custom admin badge (max 16 chars).\n"
            "• `/slowmode <seconds>` — Set slowmode delay (`0` to turn off).\n"
            "• `/invitelink` | `/revokeinvite` | `/setgtitle` | `/setgdesc` | `/delgpic` | `/admins`"
        ),
        "help_warns": (
            "🟠 **Warnings & Anti-Flood** *(Group Admins Only)*\n\n"
            "**Warning System:**\n"
            "• `/warn <reason>` — Reply to a member to give them 1 warning.\n"
            "• `/dwarn <reason>` — Delete their message AND warn them.\n"
            "• `/swarn <reason>` — Silently warn them and delete your command.\n"
            "• `/rmwarn` (`/unwarn`) — Remove 1 warning from the replied user.\n"
            "• `/resetwarn` — Reset a user's warnings back to 0.\n"
            "• `/warns` — Check how many warnings a user currently has.\n"
            "• `/warnlimit <num>` — Set max warnings before punishment (default: `3`).\n"
            "• `/warnmode <ban|mute|kick>` — Choose what happens when a user hits the warn limit.\n\n"
            "**Anti-Flood:**\n"
            "• `/setflood <num|off>` — Auto-punish anyone sending more than `<num>` messages in 4 seconds (e.g. `/setflood 5` or `/setflood off`).\n"
            "• `/floodmode <ban|mute|kick>` — Choose punishment for flooders.\n"
            "• `/flood` — View current anti-flood settings."
        ),
        "help_locks": (
            "🟡 **Locks, Blocklists & Auto-Filters** *(Group Admins Only)*\n\n"
            "**Content Locks:**\n"
            "• `/lock <type>` | `/unlock <type>` — Automatically delete specific message types from non-admins.\n"
            "• `/locks` — List currently active locks in this chat.\n"
            "• `/locktypes` — View all 18 lockable types: `links`, `url`, `invitelink`, `botlink`, `stickers`, `gif`, `photo`, `video`, `voice`, `document`, `forwards`, `media`, `spoiler`, `email`, `phone`, `cjk`, `cyrillic`, `all`.\n"
            "• `/nightmode on|off` — Quickly lock `media`, `stickers`, `gif`, and `links` at night.\n\n"
            "**Word Blocklists:**\n"
            "• `/addblocklist <word>` — Block a word or phrase (supports `*` wildcards, e.g. `free*nitro`).\n"
            "• `/rmblocklist <word>` — Remove a word from the blocklist.\n"
            "• `/blocklist` — View all blocklisted words.\n"
            "• `/blocklistmode <del|ban|mute|kick>` — Choose punishment for blocked words.\n\n"
            "**Auto-Filters:**\n"
            "• `/filter <word> <reply>` — Ruka automatically replies whenever someone says `<word>`.\n"
            "• `/stop <word>` | `/stopall` | `/filters` — Manage or list group filters."
        ),
        "help_feds": (
            "🔵 **Security, Topics, Approvals & Federations**\n\n"
            "**Security & Welcomes:**\n"
            "• `/settings` — Interactive panel to toggle CAPTCHA, Anti-Raid, Anti-Link, Night Mode, Clean Service, Clean Commands & Welcome.\n"
            "• `/setwelcome <text>` — Set a custom welcome message (supports `{mention}`, `{name}`, `{chat}`).\n"
            "• `/resetwelcome` — Reset welcome message to default.\n"
            "• `/captcha` | `/captchamode <button|math>` — Require new members to verify within 2 minutes or be kicked.\n"
            "• `/antiraid` | `/cleanservice` | `/cleancommand` | `/autoapprove` (auto-accept join requests).\n\n"
            "**Forum Topics:**\n"
            "• `/newtopic <name>` | `/closetopic` | `/reopentopic` — Manage Forum Topics.\n\n"
            "**Approvals, Reports & Logs:**\n"
            "• `/approve` | `/unapprove` | `/approval` | `/approved` | `/unapproveall` — Approved members bypass locks, blocklists & antiflood.\n"
            "• `/report` or `@admin` — Reply to a rule-breaker to alert admins with Ban/Mute/Delete buttons (`/reports on|off`).\n"
            "• `/setlog <channel_id>` | `/unsetlog` | `/logchannel` — Send admin action logs to a channel.\n\n"
            "**Federations (Cross-Group Bans):**\n"
            "• `/newfed <name>` | `/joinfed <fed_id>` | `/leavefed` | `/fban` | `/funban`"
        ),
        "help_notes": (
            "🟣 **Rules, Notes & Command Disabling**\n\n"
            "**Group Rules:**\n"
            "• `/setrules <text>` — Set the official rules for your group.\n"
            "• `/rules` — Display the group's rules.\n"
            "• `/resetrules` — Clear the saved rules.\n\n"
            "**Reusable Notes:**\n"
            "• `/save <name> <text>` — Save a note (e.g. `/save discord Join our server!`).\n"
            "• `/get <name>` — Retrieve a saved note.\n"
            "• `/notes` — List all saved notes in the chat.\n"
            "• `/clear <name>` — Delete a note.\n\n"
            "**Command Disabling:**\n"
            "• `/disable <cmd>` — Stop non-admins from using a command (e.g. `/disable dice`).\n"
            "• `/enable <cmd>` | `/disabled` — Re-enable or list disabled commands."
        ),
        "help_econ": (
            "🟢 **Gems Economy, Rank & 15h Gear Shop**\n\n"
            "**Profile & Ranking:**\n"
            "• `/info` (`/mybio`, `/profile`) — View your complete **Ruka Trainer & Social Card** (Rank, XP, Gems, Rep, Duel W/L, Gender, Bio, Partner, Family & Gear).\n"
            "• `/rank` (`/level`) — Check your XP progress bar and current rank.\n"
            "• `/leaderboard` (`/lb`) — View Top XP, Richest Gems, Top Rep & Top Duelists.\n\n"
            "**Gems & 15-Hour Shop:**\n"
            "• `/daily` — Claim `200–350 💎 Gems` + `25 XP` once every 24 hours.\n"
            "• `/bal` — Check your or a replied user's Gems, XP & Rep.\n"
            "• `/gift <amount>` (or `/gift gems 500`) — Send Gems to someone by reply (5% tax, or **0% tax** for your Spouse/Family!).\n"
            "• `/shop` — Browse Ruka's **15-hour rotating Gear Shop** (Katana, Demon Blade, Heavy Armor, Stealth Cloak, Smoke Bomb, Revive Potion, Gold Ring, Energy Drink).\n"
            "• `/inv` (`/inventory`) — View all items and gear you own."
        ),
        "help_games": (
            "⚔️ **Turn-Based Duel, Boss Raids & Combat**\n\n"
            "• `/duel [bet_gems]` — Challenge a friend in a group! Accept/Decline buttons lead into **turn-based combat** (Strike, Special, Guard) boosted by your Katana, Demon Blade & Armor.\n"
            "• `/boss` — Spawn an Anime Raid Boss (Madara, Gojo, Sukuna, Titan) with **real Domain & Shield abilities**! Attack together to win Final Blow & MVP Gem rewards.\n\n"
            "**Stealing & Eliminations (With Anime GIFs!):**\n"
            "• `/rob` — Reply to steal Gems! Boosted by **Stealth Cloak**, blocked by **Heavy Armor**, and **Smoke Bomb** saves you from fines.\n"
            "• `/kill` — Reply to attack & loot `15%` of their Gems! Boosted by **Katana/Demon Blade**, countered by **Revive Potion**—and triggers **Heir Inheritance**!\n\n"
            "**Casino & Mini-Games:**\n"
            "• `/bet <amount> <h|t>` — Flip a coin on Heads or Tails to double your Gems (e.g. `/bet 500 h`).\n"
            "• `/slot <amount>` — Spin the slot machine for up to **4x Jackpot**!\n"
            "• `/rps` | `/trivia` | `/guess` | `/dart` | `/basket` | `/bowl`"
        ),
        "help_family": (
            "🌸 **Marriage, Family Lineage & Inheritance**\n\n"
            "**Marriage & Dating:**\n"
            "• `/marry` — Reply to propose marriage with Accept/Reject buttons.\n"
            "• `/divorce` — End your marriage (asks for confirmation first).\n"
            "• `/partner` | `/marriagestatus` — Check your partner and exact days/hours together.\n"
            "• `/date` — Go on a daily romantic date with your spouse for **💎 Bonus Gems** (boosted by Gold Ring!).\n\n"
            "**Family Tree & Inheritance:**\n"
            "• `/adopt` | `/sibling` | `/makemom` | `/makedad` | `/cousin` | `/pet` — Reply to build your family with consent buttons.\n"
            "• `/disown` — Reply to remove someone from your family.\n"
            "• `/runaway` — Leave your current family.\n"
            "• `/familyinfo` — Text overview of your family.\n"
            "• `/tree` — Generate a **Visual Family Tree** with everyone's profile pictures!\n"
            "• `/setheir` — Reply to your Spouse or Family Member to make them your **Heir** (receives legacy Gems if you get `/kill`ed)."
        ),
        "help_social": (
            "🎭 **Reputation, Identity & Anime GIF Reactions**\n\n"
            "**Reputation & Profile:**\n"
            "• `/rep` — Reply to someone helpful to give them `+1 Rep` (1-hour cooldown).\n"
            "• `/toprep` — View the most respected members.\n"
            "• `/gender <male|female>` — Set your gender on your Trainer Card.\n"
            "• `/bio <text>` — Set your custom profile bio (view with `/info`).\n"
            "• `/lovecalc` | `/simprate` | `/iq` | `/waifurate` | `/luck` | `/power` | `/love <n1> <n2>`\n\n"
            "**Anime GIF Reactions** *(Reply to someone or send solo)*:\n"
            "`/hug`, `/kiss`, `/slap`, `/pat`, `/cuddle`, `/poke`, `/wink`, `/cringe`, `/bonk`, `/blush`, `/dance`, `/yeet`, `/bite`, `/cry`, `/smile`, `/wave`, `/highfive`, `/handhold`, `/tickle`, `/happy`, `/smug`, `/glare`, `/sleep`"
        ),
        "help_ai": (
            "🎬 **Anime Encyclopedia & Ruka AI**\n\n"
            "**Neuro-Linked Ruka AI:**\n"
            "• `/ruka <msg>` (`/ai`, `/ask`) — Talk with Ruka (or just mention `Ruka` or reply to her messages/images in a group!).\n"
            "• `/imagine <prompt>` — Generate custom AI anime artwork.\n"
            "• `/roast` | `/compliment` — Context-aware roasts & compliments based on recent chat.\n"
            "• `/emojify` | `/summarize` | `/translate <lang>` | `/animeidea` | `/clearai`\n\n"
            "**AniList Encyclopedia:**\n"
            "• `/anime <name>` | `/manga <name>` — Search anime/manga with cover cards, scores & episode counts.\n"
            "• `/character <name>` (`/char`) — Detailed character profile & shows.\n"
            "• `/studio <name>` — Search an anime studio (e.g. `/studio MAPPA`).\n"
            "• `/topanime` | `/topmanga` | `/airing <name>` | `/schedule` | `/randomanime` | `/quote`"
        ),
        "help_misc": (
            "⚙️ **Connections, Polls & Text Utilities**\n\n"
            "**Connections & Group Info:**\n"
            "• `/connect <chat_id>` | `/disconnect` | `/reconnect` | `/connection` — Link a group to manage it from PM.\n"
            "• `/groupstats` | `/id` | `/ping` | `/afk <reason>` | `/privacy`\n\n"
            "**Polls, Text Stylers & Fun APIs:**\n"
            "• `/poll Question | Option 1 | Option 2` — Create a native group poll.\n"
            "• `/choose A | B | C` | `/decide` | `/toss` | `/hugall` | `/insult`\n"
            "• `/spoiler <text>` | `/mock` | `/reverse` | `/vapor` | `/clap` | `/morse` | `/tiny` | `/count`\n"
            "• `/define <word>` | `/fact` | `/joke` | `/cat` | `/dog`"
        ),
    }

    if data in pages:
        await query.message.edit_text(pages[data], reply_markup=back_btn)
    await query.answer()