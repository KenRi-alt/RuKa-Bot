import os
import asyncio
import random
import re

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError

from RUKA import LOGGER, CONFIG

router = Router(name="hexa_farmer")

# ------------------------------------------------------------------
# Config
# ------------------------------------------------------------------
BU = os.getenv("HEXA_BOT", "@HeXamonbot")

# Human pacing
HUNT_MIN, HUNT_MAX = 6.0, 15.0
CLICK_MIN, CLICK_MAX = 1.2, 3.8
REST_MIN, REST_MAX = 90, 240
REST_EVERY = 55
HUNTS_PER_HOUR = 48
DAILY_HUNTS = 320
WATCH_GAP = 45          # no bot activity for this long -> nudge a hunt
TELEGRAM_LIMIT = 4096

# Type chart: only immunities (0) and super-effective (2) are listed.
# Anything not listed is treated as 1x, which keeps move choice driven
# mostly by raw power.
CHART_RAW = (
    "Normal:Ghost0;"
    "Fighting:Normal2,Ice2,Rock2,Dark2,Steel2,Ghost0;"
    "Ground:Poison2,Rock2,Steel2,Fire2,Flying0;"
    "Poison:Grass2,Fairy2,Steel0;"
    "Fire:Grass2,Ice2,Bug2,Steel2;"
    "Water:Fire2,Ground2,Rock2;"
    "Grass:Water2,Ground2,Rock2;"
    "Electric:Water2,Flying2,Ground0;"
    "Ice:Ground2,Flying2,Dragon2,Grass2;"
    "Flying:Grass2,Fighting2,Bug2;"
    "Psychic:Fighting2,Poison2,Dark0;"
    "Bug:Grass2,Psychic2,Dark2;"
    "Rock:Fire2,Ice2,Flying2,Bug2;"
    "Ghost:Psychic2,Ghost2,Normal0;"
    "Dragon:Dragon2,Fairy0;"
    "Dark:Psychic2,Ghost2,Dark2;"
    "Steel:Ice2,Rock2,Fairy2;"
    "Fairy:Fighting2,Dragon2,Dark2"
)

CHART = {}
for _p in CHART_RAW.split(";"):
    if not _p:
        continue
    _k, _v = _p.split(":", 1)
    CHART[_k] = {}
    for _x in _v.split(","):
        _m = re.match(r"([A-Za-z]+)([0-9.]+)$", _x)
        if _m:
            CHART[_k][_m.group(1)] = float(_m.group(2))

# Buttons that are never moves
SKIP = {
    "poke ball", "pokeball", "great ball", "ultra ball", "premier ball",
    "run", "flee", "pokemons", "pokemon", "moves", "skip", "back",
    "menu", "catch", "catch pokemon", "ev yield", "battle",
}

MOVE_LINE = re.compile(r"^([A-Za-z0-9' \-\.]+?)\s*\[([A-Za-z]+)\]\s*$")
POWER_LINE = re.compile(r"Power:\s*(\d+)")

NO_EFFECT = ("doesn't affect", "does not affect", "no effect", "immune")
BATTLE_END = (
    "fainted", "you won", "victory", "defeated", "fled", "got away",
    "caught", "cannot hunt while battling", "battle ended",
    "battle over", "you lost", "knocked out",
)


def _nz(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _buttons(message):
    return [
        (b.text or "").strip()
        for row in (message.buttons or [])
        for b in row
        if (b.text or "").strip()
    ]


def _is_action(label):
    key = _nz(label)
    return any(key == a or key.startswith(a + " ") for a in SKIP)


def _is_owner(user_id):
    for group in ("OWNER_LIST", "DEV_LIST", "SUDO_LIST"):
        if user_id in (getattr(CONFIG, group, None) or []):
            return True
    return False


class HexaFarmer:
    """Auto-battle farmer for @HeXamonbot using a Telethon user session."""

    def __init__(self, bot=None):
        self.bot = bot
        self.loop = getattr(bot, "loop", None) or asyncio.get_event_loop()
        self.client = None
        self.cb = None
        self.st = {
            "hunts": 0, "daily": 0, "rest": 0, "ht": 0.0, "dt": 0.0,
            "busy": False, "stop": False, "in_battle": False,
            "sig": "", "mv": "", "bad": set(), "err": "", "last": 0.0,
            "wins": 0, "losses": 0,
        }

    # ---------------------------------------------------------------
    # Telethon client
    # ---------------------------------------------------------------
    def _client(self):
        if self.client is not None:
            return self.client

        session = os.getenv("TELETHON_SESSION", "").strip()
        api_id = int(os.getenv("API_ID") or os.getenv("TG_API_ID") or 0)
        api_hash = (os.getenv("API_HASH") or os.getenv("TG_API_HASH") or "").strip()

        if not api_id or not api_hash or not session:
            raise RuntimeError(
                "Missing API_ID / API_HASH / TELETHON_SESSION in environment"
            )

        self.client = TelegramClient(
            StringSession(session), api_id, api_hash
        )
        return self.client

    def later(self, delay, fn):
        """Schedule fn on the bot's loop without relying on a long task."""
        self.loop.call_later(delay, lambda: asyncio.ensure_future(fn()))

    async def snd(self, text):
        """Send text, splitting at Telegram's 4096 character limit."""
        text = str(text)
        client = self.client

        if len(text) <= TELEGRAM_LIMIT:
            return await client.send_message(BU, text)

        first = None
        for i in range(0, len(text), TELEGRAM_LIMIT):
            msg = await client.send_message(BU, text[i:i + TELEGRAM_LIMIT])
            if first is None:
                first = msg
            await asyncio.sleep(0.8)
        return first

    # ---------------------------------------------------------------
    # Move selection
    # ---------------------------------------------------------------
    def pick(self, message):
        """Best move = power * type multiplier, skipping immunities."""
        text = message.text or ""
        low = text.lower()
        labels = _buttons(message)

        target_type = None
        moves = {}
        lines = text.splitlines()

        for i, line in enumerate(lines):
            match = MOVE_LINE.match(line.strip())
            if not match:
                continue

            name = match.group(1).strip()
            mtype = match.group(2).strip()

            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            power = POWER_LINE.search(nxt)

            if power:
                moves[_nz(name)] = (mtype, int(power.group(1)))
            elif target_type is None:
                target_type = mtype

        # The game told us the last move had no effect -> skip it
        if any(w in low for w in NO_EFFECT):
            return None

        candidates = []
        for label in labels:
            key = _nz(label)

            if _is_action(label):
                continue
            if key in self.st["bad"]:
                continue

            data = moves.get(key)
            if data is None:
                data = next(
                    (v for mk, v in moves.items()
                     if key.startswith(mk) or mk.startswith(key)),
                    None,
                )
            if not data:
                continue

            mtype, power = data
            multiplier = CHART.get(mtype, {}).get(target_type, 1.0)
            if multiplier == 0:
                continue

            candidates.append((power * multiplier, label))

        if not candidates:
            return None

        candidates.sort(reverse=True)

        # Occasionally use the runner-up so the pattern looks less robotic
        if len(candidates) > 1 and random.random() < 0.12:
            return candidates[1][1]
        return candidates[0][1]

    # ---------------------------------------------------------------
    # Lifecycle
    # ---------------------------------------------------------------
    async def start(self):
        client = self._client()

        if not client.is_connected():
            await client.connect()

        for handler, event in list(client.list_event_handlers()):
            client.remove_event_handler(handler, event)

        self.st["stop"] = False
        self.st["in_battle"] = False
        self.st["busy"] = False

        self.cb = lambda ev: asyncio.ensure_future(self.on_message(ev))
        client.add_event_handler(
            self.cb, events.NewMessage(chats=BU, incoming=True)
        )
        client.add_event_handler(self.cb, events.MessageEdited(chats=BU))

        await self.snd("/start")

        self.st["last"] = self.loop.time()
        self.later(3, self.hunt)
        self.loop.create_task(self.watch())

        LOGGER.info(f"[HEXA] farmer started -> {BU}")
        return {"started": True, "connected": client.is_connected()}

    async def stop(self):
        self.st["stop"] = True
        self.st["in_battle"] = False
        self.st["busy"] = False

        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass

        LOGGER.info("[HEXA] farmer stopped")
        return {"stopped": True}

    # ---------------------------------------------------------------
    # Hunt chain (self-rescheduling, no long-lived task)
    # ---------------------------------------------------------------
    async def hunt(self):
        if self.st["stop"]:
            return

        now = self.loop.time()

        if self.st["ht"] == 0:
            self.st["ht"] = self.st["dt"] = now

        if now - self.st["ht"] >= 3600:
            self.st["ht"], self.st["hunts"] = now, 0
        if now - self.st["dt"] >= 86400:
            self.st["dt"], self.st["daily"] = now, 0

        if self.st["in_battle"] or self.st["busy"]:
            self.later(random.uniform(HUNT_MIN, HUNT_MAX), self.hunt)
            return

        if self.st["hunts"] >= HUNTS_PER_HOUR or self.st["daily"] >= DAILY_HUNTS:
            self.later(60, self.hunt)
            return

        self.st["hunts"] += 1
        self.st["daily"] += 1
        self.st["rest"] += 1

        try:
            await self.snd("/hunt")
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            self.st["err"] = repr(e)
            LOGGER.warning(f"[HEXA] hunt error: {e!r}")

        self.st["last"] = self.loop.time()

        if self.st["rest"] >= REST_EVERY:
            self.st["rest"] = 0
            self.later(random.uniform(REST_MIN, REST_MAX), self.hunt)
        else:
            self.later(random.uniform(HUNT_MIN, HUNT_MAX), self.hunt)

    async def watch(self):
        """Safety net: if the bot went quiet, kick off another hunt."""
        while not self.st["stop"]:
            await asyncio.sleep(20)
            if self.st["stop"]:
                break
            if not self.st["in_battle"] and not self.st["busy"]:
                if self.loop.time() - self.st["last"] > WATCH_GAP:
                    self.st["last"] = self.loop.time()
                    self.later(1, self.hunt)

    # ---------------------------------------------------------------
    # Message handling
    # ---------------------------------------------------------------
    async def on_message(self, event):
        message = event.message
        st = self.st

        if not message or st["stop"]:
            return

        text = (message.text or "").lower()
        labels = _buttons(message)

        st["last"] = self.loop.time()

        # The game says the move had no effect -> blacklist it
        if any(w in text for w in NO_EFFECT) and st["mv"]:
            st["bad"].add(st["mv"])

        # Battle finished        if any(k in text for k in BATTLE_END):
            if any(k in text for k in ("you won", "victory", "defeated your")):
                st["wins"] += 1
            elif any(k in text for k in ("you lost", "knocked out", "fainted")):
                st["losses"] += 1

            st["in_battle"] = False
            st["sig"] = ""
            st["mv"] = ""
            st["bad"].clear()

            self.later(random.uniform(4, 9), self.hunt)
            return

        if st["busy"]:
            return

        # Spawn screen -> press Battle
        if any(_nz(l) == "battle" for l in labels) and "has appeared" in text:
            st["busy"] = True
            st["in_battle"] = True

            await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))

            try:
                await message.click(text="Battle")
            except FloodWaitError as e:
                await asyncio.sleep(e.seconds + 2)
            except Exception as e:
                st["err"] = repr(e)
                LOGGER.warning(f"[HEXA] Battle click failed: {e!r}")

            st["busy"] = False
            return

        # Battle screen -> pick and press a move
        if "current turn:" in text or ("power:" in text and labels):
            st["in_battle"] = True

            signature = f"{message.id}:{len(text)}"
            if signature == st["sig"]:
                return

            st["busy"] = True
            st["sig"] = signature

            await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))

            move = self.pick(message)
            if move:
                st["mv"] = _nz(move)
                try:
                    await message.click(text=move)
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 2)
                except Exception as e:
                    st["err"] = repr(e)
                    LOGGER.warning(f"[HEXA] move click failed: {e!r}")
            else:
                # Last resort: any button that is not an action button
                fallback = [l for l in labels if not _is_action(l)]
                if fallback:
                    choice = random.choice(fallback)
                    st["mv"] = _nz(choice)
                    try:
                        await message.click(text=choice)
                    except Exception as e:
                        st["err"] = repr(e)

            await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))
            st["busy"] = False


# ------------------------------------------------------------------
# Owner commands
# ------------------------------------------------------------------
def _farmer(message: Message) -> HexaFarmer:
    farmer = getattr(message.bot, "hexa_farmer", None)
    if farmer is None:
        farmer = HexaFarmer(message.bot)
        message.bot.hexa_farmer = farmer
    return farmer


@router.message(Command("hexa"))
async def hexa_start(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.")

    try:
        result = await _farmer(message).start()
    except Exception as e:
        LOGGER.error(f"[HEXA] start failed: {e}")
        return await message.reply(f"Failed to start: {e}")

    await message.reply(
        "HEXA farmer started.\n"
        f"<code>{result}</code>\n"
        f"Use /hexastop to stop, /hexastat for status."
    )


@router.message(Command("hexastop"))
async def hexa_stop(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.")

    await _farmer(message).stop()
    await message.reply("HEXA farmer stopped.")


@router.message(Command("hexastat"))
async def hexa_stat(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.")

    farmer = getattr(message.bot, "hexa_farmer", None)
    if farmer is None:
        return await message.reply("Farmer not initialised.")

    st = {k: v for k, v in farmer.st.items() if k != "bad"}
    st["bad_moves"] = len(farmer.st["bad"])
    st["running"] = not farmer.st["stop"]

    await message.reply(f"<code>{st}</code>")