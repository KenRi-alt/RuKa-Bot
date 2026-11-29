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


@router.message(CommandStart())
async def start_cmd(message: Message):
    user = message.from_user
    if not user: return
    me = await message.bot.get_me()

    # In Groups: Don't show "Add me to group"!
    if message.chat.type in ("group", "supergroup"):
        btns = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📚 Open Help in PM", url=f"https://t.me/{me.username}?start=help", style="primary"),
            InlineKeyboardButton(text="💬 Support", url="https://t.me/sup_ruka_bot", style="success"),
        ]])
        return await message.reply(
            f"💓 **Kon'nichiwa, {user.first_name}!**\nI'm **Ruka Sarashina**, active and protecting **{message.chat.title}**! 🌸\nUse `/help` in PM for my full command guide.",
            reply_markup=btns, parse_mode=None
        )

    # Deep link /start help -> open Help Menu directly
    if len(message.text.split()) > 1 and message.text.split()[1].lower() == "help":
        return await help_cmd(message)

    photo = PHOTO_CACHE.get("ruka_main", RUKA_PIC)
    sent = await message.reply_photo(
        photo=photo,
        caption=(
            f"💓 **Kon'nichiwa, {user.full_name}!**\n\n"
            f"My heart skips a beat every time I meet someone new—I'm **Ruka Sarashina**, "
            f"your devoted guardian and anime companion for Telegram groups! 🌸\n\n"
            f"Whether you need strict protection against spammers, warm welcomes for new members, "
            f"or RPG duels, family trees, gems, and smart conversations—I'll give your community my all!\n\n"
            f"📖 Use **`/help`** anytime to explore all of my commands and features."
        ),
        reply_markup=get_pm_start_buttons(me.username),
    )
    if "ruka_main" not in PHOTO_CACHE and sent.photo:
        PHOTO_CACHE["ruka_main"] = sent.photo[-1].file_id


@router.message(Command("help", prefix="/!"))
async def help_cmd(message: Message):
    photo = PHOTO_CACHE.get("ruka_main", RUKA_PIC)
    sent = await message.reply_photo(
        photo=photo,
        caption="📚 **Ruka's Command Guide**\n\nAll commands work with both `/` and `!`.\nSelect a category below for detailed usage and examples:",
        reply_markup=get_help_buttons(),
    )
    if "ruka_main" not in PHOTO_CACHE and sent.photo:
        PHOTO_CACHE["ruka_main"] = sent.photo[-1].file_id


@router.message(Command("dev", prefix="/!"))
async def dev_help_cmd(message: Message):
    if not message.from_user or not await _is_staff(message.from_user.id):
        return await message.reply("❌ You are not allowed to use this command.")
    await message.reply(
        "👑 **Staff Hierarchy & Commands**\n\n"
        "**Role Differences:**\n"
        "• **👑 Owner:** Full system control (`sql`, `eval`, `sh`, `addgems`, `adddev`, `addsudo`, `broadcast`, `forcesub`, `maintenance`, `restart`, `backup`).\n"
        "• **🛠️ Dev:** Server & API diagnostics (`ownerpanel`, `sysinfo`, `apihealth`, `testdb`, `pipcheck`, `chatinfo`, `setbotcmds`).\n"
        "• **⚡ Sudo:** Global moderation & stats (`gban`, `ungban`, `gbanlist`, `botban`, `stats`, `dbstats`, `toprich`).\n\n"
        "**Quick Commands:**\n"
        "• `/ownerpanel` | `/sysinfo` | `/dbstats` | `/apihealth`\n"
        "• `/broadcast <users|groups|all>` | `/announce <text>`\n"
        "• `/forcesub <@ch|off>` | `/maintenance <on|off>`\n"
        "• `/send <id> <text>` | `/addgems` | `/giveallgems` | `/sql` | `/backup`"
    )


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
        await query.message.edit_caption(caption="📚 **Ruka's Command Guide**\n\nAll commands work with both `/` and `!`.\nSelect a category below:", reply_markup=get_help_buttons())
        return await query.answer()

    pages = {
        "help_admin": "🔴 **Moderation Commands** *(Group Admins)*\n\n• `/adminpanel` — Interactive admin menu\n• `/ban` | `/unban` | `/tban <1h/2d>` | `/dban` | `/sban`\n• `/kick` | `/dkick` | `/skick` | `/kickme`\n• `/mute` | `/unmute` | `/tmute <30m>` | `/dmute` | `/smute`\n• `/purge` | `/spurge` | `/del` | `/pin` | `/unpin` | `/unpinall`\n• `/promote` | `/fullpromote` | `/demote` | `/settitle`\n• `/slowmode <sec>` | `/invitelink` | `/revokeinvite` | `/admins`",
        "help_warns": "🟠 **Warnings & Anti-Flood** *(Group Admins)*\n\n• `/warn` | `/dwarn` | `/swarn` | `/rmwarn` | `/resetwarn` | `/warns`\n• `/warnlimit <num>` | `/warnmode <ban|mute|kick>`\n• `/setflood <num|off>` | `/floodmode <ban|mute|kick>` | `/flood`",
        "help_locks": "🟡 **Locks, Blocklists & Filters** *(Group Admins)*\n\n• `/lock <type>` | `/unlock <type>` | `/locks` | `/locktypes`\n  ↳ `links`, `url`, `invitelink`, `botlink`, `stickers`, `gif`, `photo`, `video`, `voice`, `document`, `forwards`, `media`, `spoiler`, `email`, `phone`, `cjk`, `cyrillic`, `all`\n• `/nightmode on|off`\n• `/addblocklist <word>` | `/rmblocklist <word>` | `/blocklist` | `/blocklistmode <del|ban|mute|kick>`\n• `/filter <word> <reply>` | `/stop <word>` | `/stopall` | `/filters`",
        "help_feds": "🔵 **Security, Topics, Approvals & Feds**\n\n• `/settings` | `/setwelcome <text>` | `/resetwelcome`\n• `/captcha` | `/captchamode <button|math>` | `/antiraid` | `/cleanservice` | `/cleancommand` | `/autoapprove`\n• `/newtopic <name>` | `/closetopic` | `/reopentopic`\n• `/approve` | `/unapprove` | `/approval` | `/approved` | `/unapproveall`\n• `/report` (`@admin`) | `/setlog <id>` | `/newfed` | `/joinfed` | `/fban` | `/funban`",
        "help_notes": "🟣 **Rules, Notes & Disabling**\n\n• `/setrules <text>` | `/rules` | `/resetrules`\n• `/save <name> <text>` | `/get <name>` | `/notes` | `/clear <name>`\n• `/disable <cmd>` | `/enable <cmd>` | `/disabled`",
        "help_econ": "🟢 **Gems, Rank & 15h Gear Shop**\n\n• `/info` (`/mybio`) — Full Trainer & Social Card\n• `/rank` (`/level`) | `/leaderboard` (`/lb`)\n• `/daily` (24h) | `/bal` | `/gift <amount>` *(0% tax for family!)*\n• `/shop` (15h Rotating Gear!) | `/inv`",
        "help_games": "⚔️ **Turn-Based Duel, Bosses & Combat**\n\n• `/duel [bet_gems]` — Turn-based PvP with Strike, Special & Guard!\n• `/boss` — Group Boss Raid with Domain abilities & MVP rewards\n• `/rob` (GIF) — Steal Gems *(Stealth Cloak / Smoke Bomb / Heavy Armor)*\n• `/kill` (GIF) — Attack & loot *(Katana / Demon Blade / Revive Potion / Heir)*\n• `/bet <amt> <h|t>` | `/slot <amt>` | `/rps` | `/trivia` | `/guess` | `/dart` | `/basket` | `/bowl`",
        "help_family": "🌸 **Marriage, Family & Inheritance**\n\n• `/marry` | `/divorce` | `/partner` | `/marriagestatus` | `/date` *(24h couple Gems!)*\n• `/adopt` | `/sibling` | `/makemom` | `/makedad` | `/cousin` | `/pet`\n• `/disown` | `/runaway` | `/familyinfo` | `/tree` *(Visual Family Tree!)*\n• `/setheir` — Set your Heir for `/kill` inheritance!",
        "help_social": "🎭 **Reputation, Profile & GIF Reactions**\n\n• `/rep` (reply, 1h cooldown) | `/toprep` — Community Karma\n• `/gender <male|female>` | `/bio <text>` | `/lovecalc` | `/simprate` | `/iq` | `/luck` | `/power`\n• **GIFs:** `/hug`, `/kiss`, `/slap`, `/pat`, `/cuddle`, `/poke`, `/wink`, `/cringe`, `/bonk`, `/blush`, `/dance`, `/yeet`, `/bite`, `/cry`, `/smug`, `/glare`, `/sleep`",
        "help_ai": "🎬 **Anime Encyclopedia & Ruka AI**\n\n• `/ruka <msg>` (`/ai`, `/ask`) — Chat with Ruka (or say `Ruka`!)\n• `/imagine <prompt>` | `/roast` | `/compliment` | `/emojify` | `/summarize` | `/translate <lang>` | `/animeidea` | `/clearai`\n• `/anime <name>` | `/manga <name>` | `/animechar <name>` | `/topanime` | `/airing <name>` | `/randomanime` | `/quote`",
        "help_misc": "⚙️ **Connections & Utilities**\n\n• `/connect <id>` | `/disconnect` | `/reconnect` | `/connection` | `/groupstats`\n• `/id` | `/ping` | `/afk <reason>` | `/privacy`\n• `/poll Q | A | B` | `/choose A | B` | `/decide` | `/toss` | `/mock` | `/reverse` | `/spoiler` | `/vapor` | `/morse` | `/tiny` | `/count` | `/fact` | `/joke` | `/cat` | `/dog`",
    }
    if data in pages:
        await query.message.edit_caption(caption=pages[data], reply_markup=back_btn)
    await query.answer()