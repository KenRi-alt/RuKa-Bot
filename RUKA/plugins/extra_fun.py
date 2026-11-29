import html, random, aiohttp
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message

router = Router()


async def _fetch_json(url: str):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=10) as r:
                if r.status == 200: return await r.json()
    except Exception: pass
    return None


def _get_text(message: Message) -> str | None:
    if message.reply_to_message and message.reply_to_message.text:
        return message.reply_to_message.text
    p = message.text.split(None, 1)
    return p[1] if len(p) > 1 else None


# 1–6: Fun Meters
@router.message(Command("simprate", "iq", "waifurate", "luck", "power", "love", prefix="/!"))
async def meter_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    t = message.reply_to_message.from_user if message.reply_to_message and message.reply_to_message.from_user else message.from_user
    if cmd == "simprate": return await message.reply(f"🥺 {t.full_name} is {random.randint(0, 100)}% simp!", parse_mode=None)
    if cmd == "iq": return await message.reply(f"🧠 {t.full_name}'s IQ is {random.randint(40, 200)}!", parse_mode=None)
    if cmd == "waifurate": return await message.reply(f"🌸 {t.full_name} is {random.randint(1, 100)}/100 waifu material!", parse_mode=None)
    if cmd == "luck": return await message.reply(f"🍀 Your luck today is **{random.randint(1, 100)}%**!")
    if cmd == "power": return await message.reply(f"⚡ {t.full_name}'s Power Level is {random.randint(1000, 99999)}!", parse_mode=None)
    p = message.text.split(None, 2)
    if len(p) < 3: return await message.reply("Usage: `/love <name1> <name2>`")
    await message.reply(f"💘 **{p[1]}** + **{p[2]}** = **{random.randint(1, 100)}%** Love!")


# 7–15: Text Stylers (Fixed /spoiler with HTML <tg-spoiler>!)
@router.message(Command("spoiler", "mock", "reverse", "vapor", "morse", "tiny", "clap", "count", prefix="/!"))
async def text_stylers(message: Message):
    cmd, text = message.text.split()[0].lstrip("/!").lower(), _get_text(message)
    if not text: return await message.reply(f"Give me text or reply to a message for `/{cmd}`!")
    if cmd == "spoiler":
        return await message.reply(f"<tg-spoiler>{html.escape(text)}</tg-spoiler>", parse_mode="HTML")
    if cmd == "mock": return await message.reply("".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(text)), parse_mode=None)
    if cmd == "reverse": return await message.reply(text[::-1], parse_mode=None)
    if cmd == "vapor": return await message.reply(" ".join(text), parse_mode=None)
    if cmd == "clap": return await message.reply(" 👏 ".join(text.split()), parse_mode=None)
    if cmd == "count": return await message.reply(f"🔢 **Words:** `{len(text.split())}` | **Characters:** `{len(text)}`")
    if cmd == "tiny":
        trans = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘqʀꜱᴛᴜᴠᴡxʏᴢ")
        return await message.reply(text.lower().translate(trans), parse_mode=None)
    MORSE = {"A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-", "Y": "-.--", "Z": "--..", " ": "/"}
    await message.reply(" ".join(MORSE.get(c.upper(), c) for c in text), parse_mode=None)


# 16–22: Polls, Decisions, Dictionary & Live APIs
@router.message(Command("poll", prefix="/!"), F.chat.type.in_({"group", "supergroup"}))
async def create_poll(message: Message):
    p = message.text.split(None, 1)
    if len(p) < 2 or "|" not in p[1]: return await message.reply("Usage: `/poll Best girl? | Ruka | Chizuru`")
    opts = [x.strip() for x in p[1].split("|") if x.strip()]
    if len(opts) < 3: return await message.reply("Give a question + at least 2 options separated by `|`!")
    await message.bot.send_poll(message.chat.id, question=opts[0], options=opts[1:11])


@router.message(Command("choose", "decide", "toss", "hugall", "insult", prefix="/!"))
async def quick_fun(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "choose":
        p = message.text.split(None, 1)
        if len(p) < 2 or "|" not in p[1]: return await message.reply("Usage: `/choose Pizza | Ramen | Sushi`")
        return await message.reply(f"💓 **Ruka chooses:** **{random.choice([x.strip() for x in p[1].split('|') if x.strip()])}**!")
    if cmd == "decide": return await message.reply(f"🤔 **Ruka's decision:** **{random.choice(['Yes! 💓', 'No! 💢', 'Maybe~ 🌸'])}**")
    if cmd == "toss": return await message.reply(f"🪙 **{random.choice(['Heads', 'Tails'])}**!")
    if cmd == "hugall": return await message.reply("🤗 *Ruka gives everyone in the group a giant warm hug!* 💓")
    insults = ["You're like a cloud—when you disappear, it's a beautiful day!", "I'd agree with you, but then we'd both be wrong~", "Even an NPC has better dialogue than you, baka!"]
    await message.reply(f"🔥 {random.choice(insults)}")


@router.message(Command("define", prefix="/!"))
async def define_word(message: Message):
    p = message.text.split()
    if len(p) < 2: return await message.reply("Usage: `/define <word>`")
    d = await _fetch_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{p[1]}")
    if not isinstance(d, list): return await message.reply("❌ Word not found in dictionary!")
    meaning = d[0]["meanings"][0]
    defn = meaning["definitions"][0]["definition"]
    await message.reply(f"📖 <b>{html.escape(d[0]['word'])}</b> (<i>{meaning['partOfSpeech']}</i>)\n\n• {html.escape(defn)}", parse_mode="HTML")


@router.message(Command("fact", "joke", "cat", "dog", prefix="/!"))
async def api_fun_cmds(message: Message):
    cmd = message.text.split()[0].lstrip("/!").lower()
    if cmd == "fact":
        d = await _fetch_json("https://uselessfacts.jsph.pl/api/v2/facts/random")
        return await message.reply(f"💡 **Fun Fact:**\n{d['text']}" if d and "text" in d else "❌ Couldn't fetch a fact!")
    if cmd == "joke":
        d = await _fetch_json("https://official-joke-api.appspot.com/random_joke")
        if d and "setup" in d: return await message.reply(f"😂 {html.escape(d['setup'])}\n\n<tg-spoiler>{html.escape(d['punchline'])}</tg-spoiler>", parse_mode="HTML")
        return await message.reply("❌ Couldn't fetch a joke!")
    if cmd == "cat":
        d = await _fetch_json("https://api.thecatapi.com/v1/images/search")
        return await (message.reply_photo(d[0]["url"], caption="🐱 Meow~") if isinstance(d, list) else message.reply("❌ Couldn't fetch a cat!"))
    d = await _fetch_json("https://dog.ceo/api/breeds/image/random")
    await (message.reply_photo(d["message"], caption="🐶 Woof~") if d and "message" in d else message.reply("❌ Couldn't fetch a dog!"))