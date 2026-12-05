import os
import re
import html
import random
import hashlib
import asyncio

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError

from RUKA import LOGGER, CONFIG

router = Router(name="hexa_farmer")

BU = os.getenv("HEXA_BOT", "@HeXamonbot")

HUNT_MIN, HUNT_MAX = 6.0, 15.0
CLICK_MIN, CLICK_MAX = 1.2, 3.8
REST_MIN, REST_MAX = 90, 240
REST_EVERY = 55
HUNTS_PER_HOUR = 48
DAILY_HUNTS = 320
WATCH_GAP = 45
TELEGRAM_LIMIT = 4096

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

CHART: dict[str, dict[str, float]] = {}
for _p in CHART_RAW.split(";"):
    if not _p:
        continue
    _k, _v = _p.split(":", 1)
    CHART[_k] = {}
    for _x in _v.split(","):
        _m = re.match(r"([A-Za-z]+)([0-9.]+)$", _x)
        if _m:
            CHART[_k][_m.group(1)] = float(_m.group(2))

SKIP = {
    "poke ball", "pokeball", "great ball", "ultra ball", "premier ball",
    "run", "flee", "pokemons", "pokemon", "moves", "skip", "back",
    "menu", "catch", "catch pokemon", "ev yield", "battle",
}

MOVE_LINE = re.compile(r"^([A-Za-z0-9' \-\.]+?)\s*\[([A-Za-z,\s]+)\]\s*$")
POWER_LINE = re.compile(r"Power:\s*(\d+)")

NO_EFFECT = ("doesn't affect", "does not affect", "no effect", "immune")
BATTLE_END = (
    "fainted", "you won", "victory", "defeated", "fled", "got away",
    "caught", "battle ended", "battle over", "you lost", "knocked out",
)


def _nz(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _button_coords(message) -> list[tuple[int, int, str]]:
    out = []
    for r_idx, row in enumerate(message.buttons or []):
        for c_idx, b in enumerate(row):
            lbl = (b.text or "").strip()
            if lbl:
                out.append((r_idx, c_idx, lbl))
    return out


def _is_action(label: str) -> bool:
    key = _nz(label)
    return any(key == a or key.startswith(a + " ") for a in SKIP)


def _is_owner(user_id: int | None) -> bool:
    if not user_id:
        return False
    for group in ("OWNER_LIST", "DEV_LIST", "SUDO_LIST"):
        vals = getattr(CONFIG, group, None)
        if isinstance(vals, (list, tuple, set)) and user_id in vals:
            return True
    return False


class HexaFarmer:
    """Auto-battle farmer for @HeXamonbot using a Telethon user session."""

    def __init__(self, bot=None):
        self.bot = bot
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client: TelegramClient | None = None
        self.target = BU
        self.cb = None
        self.watch_task: asyncio.Task | None = None
        self.run_task: asyncio.Task | None = None
        self._timers: set[asyncio.TimerHandle] = set()
        self.st = {
            "hunts": 0, "daily": 0, "rest": 0, "ht": 0.0, "dt": 0.0,
            "busy": False, "stop": True, "in_battle": False,
            "sig": "", "mv": "", "bad": set(), "err": "", "last": 0.0,
            "wins": 0, "losses": 0,
        }

    def _client(self) -> TelegramClient:
        if self.client is not None:
            return self.client

        session = os.getenv("TELETHON_SESSION", "").strip()
        api_id = int(os.getenv("API_ID") or os.getenv("TG_API_ID") or getattr(CONFIG, "API_ID", 0) or 0)
        api_hash = (os.getenv("API_HASH") or os.getenv("TG_API_HASH") or getattr(CONFIG, "API_HASH", "") or "").strip()

        if not api_id or not api_hash or not session:
            raise RuntimeError("Missing API_ID / API_HASH / TELETHON_SESSION in environment")

        self.client = TelegramClient(StringSession(session), api_id, api_hash)
        return self.client

    def later(self, delay: float, fn):
        if self.st["stop"] or self.loop is None:
            return
        handle_box = []

        def _fire():
            if handle_box:
                self._timers.discard(handle_box[0])
            if not self.st["stop"]:
                asyncio.create_task(fn())

        h = self.loop.call_later(delay, _fire)
        handle_box.append(h)
        self._timers.add(h)

    def _cancel_timers(self):
        for h in list(self._timers):
            h.cancel()
        self._timers.clear()

    async def _click_btn(self, message, r_idx: int, c_idx: int):
        try:
            await message.click(r_idx, c_idx)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            self.st["err"] = repr(e)
            LOGGER.warning(f"[HEXA] click failed: {e!r}")

    async def snd(self, text: str):
        text = str(text)
        client = self.client
        if len(text) <= TELEGRAM_LIMIT:
            return await client.send_message(self.target, text)
        first = None
        for i in range(0, len(text), TELEGRAM_LIMIT):
            msg = await client.send_message(self.target, text[i:i + TELEGRAM_LIMIT])
            if first is None:
                first = msg
            await asyncio.sleep(0.8)
        return first

    def pick(self, message) -> tuple[int, int, str] | None:
        raw = getattr(message, "raw_text", None) or message.text or ""
        low = raw.lower()
        btns = _button_coords(message)

        enemy_types: list[str] = []
        moves: dict[str, tuple[str, int]] = {}
        lines = raw.splitlines()
        seen_turn = False

        for i, line in enumerate(lines):
            s_line = line.strip()
            if "current turn:" in s_line.lower():
                seen_turn = True
                continue

            match = MOVE_LINE.match(s_line)
            if not match:
                continue

            name = match.group(1).strip()
            types = [t.strip() for t in match.group(2).split(",") if t.strip()]
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            power = POWER_LINE.search(nxt)

            if power:
                moves[_nz(name)] = (types[0], int(power.group(1)))
            elif not seen_turn and not enemy_types:
                enemy_types = types

        if any(w in low for w in NO_EFFECT):
            return None

        candidates = []
        for r_idx, c_idx, label in btns:
            key = _nz(label)
            if _is_action(label) or key in self.st["bad"]:
                continue

            data = moves.get(key) or next(
                (v for mk, v in moves.items() if key.startswith(mk) or mk.startswith(key)),
                None,
            )
            if not data:
                continue

            mtype, power = data
            mult = 1.0
            for et in enemy_types:
                mult *= CHART.get(mtype, {}).get(et, 1.0)
            if mult == 0:
                continue
            candidates.append((power * mult, r_idx, c_idx, label))

        if not candidates:
            return None

        candidates.sort(reverse=True)
        chosen = candidates[1] if (len(candidates) > 1 and random.random() < 0.12) else candidates[0]
        return chosen[1], chosen[2], chosen[3]

    async def start(self) -> dict:
        self.loop = asyncio.get_running_loop()
        await self.stop()

        client = self._client()
        if not client.is_connected():
            await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("TELETHON_SESSION is invalid or expired!")

        self.target = await client.get_entity(BU)

        for handler, event in list(client.list_event_handlers()):
            client.remove_event_handler(handler, event)

        self.st.update({
            "stop": False, "in_battle": False, "busy": False,
            "sig": "", "mv": "", "err": "", "last": self.loop.time(),
        })
        self.st["bad"].clear()

        self.cb = lambda ev: asyncio.create_task(self.on_message(ev))
        client.add_event_handler(self.cb, events.NewMessage(chats=self.target, incoming=True))
        client.add_event_handler(self.cb, events.MessageEdited(chats=self.target))

        self.run_task = asyncio.create_task(client.run_until_disconnected())
        await self.snd("/start")

        self.later(3.0, self.hunt)
        self.watch_task = asyncio.create_task(self.watch())

        LOGGER.info(f"[HEXA] farmer started -> {BU}")
        return {"started": True, "connected": client.is_connected()}

    async def stop(self) -> dict:
        self.st["stop"] = True
        self.st["in_battle"] = False
        self.st["busy"] = False
        self._cancel_timers()

        for task in (self.watch_task, self.run_task):
            if task and not task.done():
                task.cancel()
        self.watch_task = None
        self.run_task = None

        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass

        LOGGER.info("[HEXA] farmer stopped")
        return {"stopped": True}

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
        delay = random.uniform(REST_MIN, REST_MAX) if self.st["rest"] >= REST_EVERY else random.uniform(HUNT_MIN, HUNT_MAX)
        if self.st["rest"] >= REST_EVERY:
            self.st["rest"] = 0
        self.later(delay, self.hunt)

    async def watch(self):
        while not self.st["stop"]:
            await asyncio.sleep(20)
            if self.st["stop"]:
                break
            if not self.st["in_battle"] and not self.st["busy"]:
                if self.loop.time() - self.st["last"] > WATCH_GAP:
                    self.st["last"] = self.loop.time()
                    self.later(1, self.hunt)

    async def on_message(self, event):
        message = event.message
        st = self.st
        if not message or st["stop"]:
            return

        raw = getattr(message, "raw_text", None) or message.text or ""
        text = raw.lower()
        btns = _button_coords(message)
        st["last"] = self.loop.time()

        if any(w in text for w in NO_EFFECT) and st["mv"]:
            st["bad"].add(st["mv"])

        if "cannot hunt while battling" in text:
            st["in_battle"] = True
            return

        if any(k in text for k in BATTLE_END):
            if any(k in text for k in ("you won", "victory", "defeated")):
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

        battle_btn = next(((r, c, l) for r, c, l in btns if _nz(l) == "battle"), None)
        if battle_btn and "has appeared" in text:
            st["busy"] = True
            st["in_battle"] = True
            try:
                await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))
                await self._click_btn(message, battle_btn[0], battle_btn[1])
            finally:
                st["busy"] = False
            return

        if btns and ("current turn:" in text or "power:" in text):
            st["in_battle"] = True
            sig = f"{message.id}:{hashlib.md5(raw.encode()).hexdigest()[:12]}"
            if sig == st["sig"]:
                return

            st["busy"] = True
            st["sig"] = sig
            try:
                await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))
                chosen = self.pick(message)
                if chosen:
                    r_idx, c_idx, move = chosen
                    st["mv"] = _nz(move)
                    await self._click_btn(message, r_idx, c_idx)
                else:
                    fallback = [(r, c, l) for r, c, l in btns if not _is_action(l)]
                    if fallback:
                        r_idx, c_idx, choice = random.choice(fallback)
                        st["mv"] = _nz(choice)
                        await self._click_btn(message, r_idx, c_idx)
                await asyncio.sleep(random.uniform(CLICK_MIN, CLICK_MAX))
            finally:
                st["busy"] = False


def _farmer(message: Message) -> HexaFarmer:
    farmer = getattr(message.bot, "hexa_farmer", None)
    if farmer is None:
        farmer = HexaFarmer(message.bot)
        message.bot.hexa_farmer = farmer
    return farmer


@router.message(Command("hexa", prefix="/!"))
async def hexa_start(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.", parse_mode="HTML")
    try:
        result = await _farmer(message).start()
    except Exception as e:
        LOGGER.error(f"[HEXA] start failed: {e}")
        return await message.reply(f"❌ Failed to start: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    await message.reply(
        f"✅ <b>HEXA farmer started.</b>\n<code>{html.escape(str(result))}</code>\nUse <code>/hexastop</code> or <code>/hexastat</code>.",
        parse_mode="HTML",
    )


@router.message(Command("hexastop", prefix="/!"))
async def hexa_stop(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.", parse_mode="HTML")
    await _farmer(message).stop()
    await message.reply("🛑 HEXA farmer stopped.", parse_mode="HTML")


@router.message(Command("hexastat", prefix="/!"))
async def hexa_stat(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.", parse_mode="HTML")
    farmer = getattr(message.bot, "hexa_farmer", None)
    if farmer is None:
        return await message.reply("Farmer not initialised.", parse_mode="HTML")
    st = {k: v for k, v in farmer.st.items() if k != "bad"}
    st["bad_moves"] = len(farmer.st["bad"])
    st["running"] = not farmer.st["stop"]
    await message.reply(f"<code>{html.escape(str(st))}</code>", parse_mode="HTML")