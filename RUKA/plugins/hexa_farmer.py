import os
import asyncio
import random
import refrom aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError

from RUKA import LOGGER, CONFIG

router = Router(name="hexa_farmer")

BU = os.getenv("HEXA_BOT", "@HeXamonbot")

CH = ("Normal:Ghost0;Fighting:Normal2,Ice2,Rock2,Dark2,Steel2,Ghost0;"
      "Ground:Poison2,Rock2,Steel2,Fire2,Flying0;Poison:Grass2,Fairy2,Steel0;"
      "Fire:Grass2,Ice2,Bug2,Steel2;Water:Fire2,Ground2,Rock2;"
      "Grass:Water2,Ground2,Rock2;Electric:Water2,Flying2,Ground0;"
      "Ice:Ground2,Flying2,Dragon2,Grass2;Flying:Grass2,Fighting2,Bug2;"
      "Psychic:Fighting2,Poison2,Dark0;Bug:Grass2,Psychic2,Dark2;"
      "Rock:Fire2,Ice2,Flying2,Bug2;Ghost:Psychic2,Ghost2,Normal0;"
      "Dragon:Dragon2,Fairy0;Dark:Psychic2,Ghost2,Dark2;"
      "Steel:Ice2,Rock2,Fairy2;Fairy:Fighting2,Dragon2,Dark2")

CHART = {}
for _p in CH.split(";"):
    _k, _v = _p.split(":", 1)
    CHART[_k] = {}
    for _x in _v.split(","):
        _m = re.match(r"([A-Za-z]+)([0-9.]+)$", _x)
        if _m:
            CHART[_k][_m.group(1)] = float(_m.group(2))

SK = {"poke ball", "pokeball", "great ball", "ultra ball", "run", "flee",
      "pokemons", "pokemon", "moves", "skip", "back", "menu", "catch",
      "ev yield"}

TR = re.compile(r"^([A-Za-z0-9' \-\.]+?)\s*\[([A-Za-z]+)\]\s*$")
PW = re.compile(r"Power:\s*(\d+)")
NO = ("doesn't affect", "does not affect", "no effect", "immune")
END = ("fainted", "you won", "victory", "defeated", "fled", "got away",
       "caught", "cannot hunt while battling", "battle ended")


def _nz(x):
    return re.sub(r"\s+", " ", (x or "").strip().lower())


def _bs(m):
    return [(b.text or "").strip()
            for r in (m.buttons or []) for b in r if (b.text or "").strip()]


def _act(x):
    k = _nz(x)
    return any(k == a or k.startswith(a + " ") for a in SK)


class HexaFarmer:
    def __init__(self, bot=None):
        self.bot = bot
        self.loop = getattr(bot, "loop", None) or asyncio.get_event_loop()
        self.client = None
        self.cb = None
        self.st = {"hunts": 0, "daily": 0, "rest": 0, "ht": 0.0, "dt": 0.0,
                   "busy": False, "stop": False, "in_battle": False,
                   "sig": "", "mv": "", "bad": set(), "err": "", "last": 0.0}

    # ---------- telethon ----------
    def _client(self):
        if self.client:
            return self.client
        sid = os.getenv("TELETHON_SESSION", "").strip()
        api_id = int((os.getenv("API_ID") or os.getenv("TG_API_ID") or 0))
        api_hash = (os.getenv("API_HASH") or os.getenv("TG_API_HASH") or "").strip()
        if not api_id or not api_hash or not sid:
            raise RuntimeError("API_ID / API_HASH / TELETHON_SESSION not set")
        self.client = TelegramClient(StringSession(sid), api_id, api_hash)
        return self.client

    def later(self, delay, fn):
        self.loop.call_later(delay, lambda: asyncio.ensure_future(fn()))

    async def snd(self, text):
        text = str(text)
        c = self.client
        if len(text) <= 4096:
            return await c.send_message(BU, text)
        first = None
        for i in range(0, len(text), 4096):
            m = await c.send_message(BU, text[i:i + 4096])
            if first is None:
                first = m
            await asyncio.sleep(0.8)
        return first

    # ---------- move picking ----------
    def pick(self, m):
        txt = m.text or ""
        low = txt.lower()
        L = _bs(m)
        tgt = None
        info = {}
        ls = txt.splitlines()
        for i, line in enumerate(ls):
            g = TR.match(line.strip())
            if not g:
                continue
            nxt = ls[i + 1].strip() if i + 1 < len(ls) else ""
            pw = PW.search(nxt)
            if pw:
                info[_nz(g.group(1))] = (g.group(2), int(pw.group(1)))
            elif tgt is None:
                tgt = g.group(2)
        if any(w in low for w in NO):
            return None
        cands = []
        for l in L:
            k = _nz(l)
            if _act(l) or k == "battle" or k in self.st["bad"]:
                continue
            d = info.get(k)
            if d is None:
                d = next((v for kk, v in info.items()
                          if k.startswith(kk) or kk.startswith(k)), None)
            if not d:
                continue
            e = CHART.get(d[0], {}).get(tgt, 1.0)
            if e == 0:
                continue
            cands.append((d[1] * e, l))
        if not cands:
            return None
        cands.sort(reverse=True)
        if len(cands) > 1 and random.random() < 0.12:
            return cands[1][1]
        return cands[0][1]

    # ---------- lifecycle ----------
    async def start(self):
        c = self._client()
        if not c.is_connected():
            await c.connect()
        for h, e in list(c.list_event_handlers()):
            c.remove_event_handler(h, e)
        self.st["stop"] = False
        self.cb = lambda ev: asyncio.ensure_future(self.on_m(ev))
        c.add_event_handler(self.cb, events.NewMessage(chats=BU, incoming=True))
        c.add_event_handler(self.cb, events.MessageEdited(chats=BU))
        await self.snd("/start")
        self.st["last"] = self.loop.time()
        self.later(3, self.hunt)
        self.loop.create_task(self.watch())
        LOGGER.info(f"[HEXA] farmer started on {BU}")
        return {"started": True, "conn": c.is_connected()}

    async def stop(self):
        self.st["stop"] = True
        self.st["in_battle"] = False
        self.st["busy"] = False
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        LOGGER.info("[HEXA] farmer stopped")
        return {"stopped": True}

    # ---------- hunt chain ----------
    async def hunt(self):
        if self.st["stop"]:
            return
        n = self.loop.time()
        if self.st["ht"] == 0:
            self.st["ht"] = self.st["dt"] = n
        if n - self.st["ht"] >= 3600:
            self.st["ht"], self.st["hunts"] = n, 0
        if n - self.st["dt"] >= 86400:
            self.st["dt"], self.st["daily"] = n, 0
        if self.st["in_battle"] or self.st["busy"]:
            self.later(random.uniform(6, 15), self.hunt)
            return
        if self.st["hunts"] >= 48 or self.st["daily"] >= 320:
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
        self.st["last"] = self.loop.time()
        if self.st["rest"] >= 55:
            self.st["rest"] = 0
            self.later(random.uniform(90, 240), self.hunt)
        else:
            self.later(random.uniform(6, 15), self.hunt)

    async def watch(self):
        while not self.st["stop"]:
            await asyncio.sleep(20)
            if self.st["stop"]:
                break
            if not self.st["in_battle"] and not self.st["busy"]:
                if self.loop.time() - self.st["last"] > 45:
                    self.st["last"] = self.loop.time()
                    self.later(1, self.hunt)

    # ---------- message handling ----------
    async def on_m(self, ev):
        m = ev.message
        st = self.st
        if not m or st["stop"]:
            return
        txt = (m.text or "").lower()
        L = _bs(m)
        st["last"] = self.loop.time()
        if any(w in txt for w in NO) and st["mv"]:
            st["bad"].add(st["mv"])
        if any(k in txt for k in END):
            st["in_battle"] = False
            st["sig"] = ""
            st["mv"] = ""
            st["bad"].clear()
            self.later(random.uniform(4, 9), self.hunt)
            return
        if st["busy"]:
            return
        if any(_nz(l) == "battle" for l in L) and "has appeared" in txt:
            st["busy"] = True
            st["in_battle"] = True
            await asyncio.sleep(random.uniform(1.2, 3.5))
            try:
                await m.click(text="Battle")
            except FloodWaitError as e:
                await asyncio.sleep(e.seconds + 2)
            except Exception as e:
                st["err"] = repr(e)
            st["busy"] = False
            return
        if "current turn:" in txt or ("power:" in txt and L):
            st["in_battle"] = True
            sig = f"{m.id}:{len(txt)}"
            if sig == st["sig"]:
                return
            st["busy"] = True
            st["sig"] = sig
            await asyncio.sleep(random.uniform(1.2, 3.8))
            v = self.pick(m)
            if v:
                st["mv"] = _nz(v)
                try:
                    await m.click(text=v)
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 2)
                except Exception as e:
                    st["err"] = repr(e)
            await asyncio.sleep(random.uniform(1.2, 3.8))
            st["busy"] = False


# ------------------------------------------------------------------
# Owner-only commands
# ------------------------------------------------------------------
def _is_owner(user_id: int) -> bool:
    if user_id in (CONFIG.OWNER_LIST or []):
        return True
    if user_id in (CONFIG.DEV_LIST or []):
        return True
    return user_id in (CONFIG.SUDO_LIST or [])


def _farmer(message: Message):
    f = getattr(message.bot, "hexa_farmer", None)
    if f is None:
        f = HexaFarmer(message.bot)
        message.bot.hexa_farmer = f
    return f


@router.message(Command("hexa"))
async def hexa_start(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("Owner only.")
    try:
        res = await _farmer(message).start()
    except Exception as e:
        return await message.reply(f"Failed: {e}")
    await message.reply(f"HEXA farmer started.\n<code>{res}</code>")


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
    f = getattr(message.bot, "hexa_farmer", None)
    if not f:
        return await message.reply("Not running.")
    st = {k: v for k, v in f.st.items() if k != "bad"}
    st["bad_moves"] = len(f.st["bad"])
    await message.reply(f"<code>{st}</code>")