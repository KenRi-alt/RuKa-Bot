import os
import re
import json
import html
import time
import random
import hashlib
import asyncio
from datetime import datetime, timezone

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError
from telethon.tl.types import InputPeerUser, User

from RUKA import LOGGER, CONFIG
from RUKA.utils.db import get_bot_config, set_bot_config

router = Router(name="legends_auto")

LEGENDS_BOT = os.getenv("LEGENDS_BOT", "@AnimeLegendsBot").strip() or "@AnimeLegendsBot"
PEER_CFG_KEY = "legends_bot_peer_v2"

HUNT_GAP = (2.8, 5.2)
CLICK_GAP = (0.7, 1.8)
REST_GAP = (18, 35)
REST_EVERY = 120
HR_LIMIT = 1500
DAY_LIMIT = 1500
STALL_SEC = 30
BATTLE_STALL_SEC = 18

SKIP_BTNS = {
    "fight", "info", "flee", "run", "swap", "back", "menu",
    "1x spin", "10x spin", "spin all", "cancel",
}
NO_EFF_TAGS = ("no effect", "doesn't affect", "does not affect", "immune")
COOLDOWN_TAGS = ("please wait", "cooldown", "slow down", "try again in")

RE_MOVE = re.compile(r"^(?:[^\wA-Za-z]+\s*)?(.+?)\s*\[([A-Za-z,\s/]+)\]\s*$")
RE_STAT = re.compile(r"Power:\s*(\d+)\s*,\s*Accuracy:\s*(\d+)", re.I)
RE_GOLD = re.compile(r"\+(\d[\d,]*)(?!\s*-)\s*GOLD\b", re.I)
RE_EXP = re.compile(r"\+(\d[\d,]*)\s*EXP\b", re.I)
RE_KEYS = re.compile(r"(?:\+(\d[\d,]*)\s*(?:Skeleton\s*Keys?|🗝️|🔑)|(?:🗝️|🔑)\s*\+(\d[\d,]*))", re.I)
RE_TICKETS = re.compile(r"(?:\+(\d[\d,]*)\s*(?:Raid\s*Tickets?|Tickets?|🎟️|🎫)|(?:🎟️|🎫)\s*\+(\d[\d,]*))", re.I)
RE_LOLLIPOPS = re.compile(r"(?:\+(\d[\d,]*)\s*(?:Lollipops?|🍭)|🍭\s*\+(\d[\d,]*))", re.I)
RE_GEMS = re.compile(r"(?:\+(\d[\d,]*)\s*(?:Gems?|💎)|💎\s*\+(\d[\d,]*))", re.I)
RE_USED = re.compile(r"Used\s+(\d+)\s*/\s*1500", re.I)
RE_LIMIT_HIT = re.compile(r"(?:daily limit|limit reached|no hunts left|\bleft\s*:?\s*0\b|\b0\s*(?:hunts?\s*)?left\b|used\s+1500\s*/\s*1500)", re.I)
RE_RARE_PET = re.compile(r"rarity\s*:\s*(?:epic|legendary|mythic)", re.I)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _is_owner(uid: int | None) -> bool:
    owners = getattr(CONFIG, "OWNER_LIST", None)
    return bool(uid and isinstance(owners, (list, tuple, set)) and uid in owners)


def _coords(msg) -> list[tuple[int, int, str]]:
    return [(r, c, txt) for r, row in enumerate(msg.buttons or []) for c, b in enumerate(row) if (txt := (b.text or "").strip())]


def _is_skip(lbl: str) -> bool:
    k = _norm(lbl)
    return any(k == s or k.startswith(s + " ") or k.startswith(s + "(") for s in SKIP_BTNS)


def _sum_regex(pat: re.Pattern, text: str) -> int:
    total = 0
    for m in pat.finditer(text):
        for g in m.groups():
            if g:
                total += int(g.replace(",", ""))
    return total


class LegendsFarmer:
    def __init__(self, bot):
        self.bot = bot
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client: TelegramClient | None = None
        self.owns_client = False
        self.entity = None
        self.peer_id: int | None = None
        self.owner_chat: int | None = None
        self.watch_task: asyncio.Task | None = None
        self.run_task: asyncio.Task | None = None
        self.timers: set[asyncio.TimerHandle] = set()
        self.cb = None
        self._loaded = False
        self.st = {
            "running": False, "in_battle": False, "busy": False,
            "hunts": 0, "daily": 0, "day_key": _today(), "rest": 0,
            "hr_ts": 0.0, "started_at": 0.0, "last_act": 0.0, "last_hunt_ts": 0.0,
            "wins": 0, "losses": 0, "gold": 0, "exp": 0,
            "keys": 0, "tickets": 0, "lollipops": 0, "gems": 0, "pets": 0,
            "sig": "", "mv": "", "bad": set(), "mode": "Idle", "err": "", "last_msg": "",
        }

    async def load_db(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            raw = await get_bot_config("legends_stats")
            if raw:
                saved = json.loads(raw)
                for k in ("wins", "losses", "gold", "exp", "keys", "tickets", "lollipops", "gems", "pets", "daily", "day_key"):
                    if k in saved:
                        self.st[k] = saved[k]
                if self.st["day_key"] != _today():
                    self.st["day_key"] = _today()
                    self.st["daily"] = 0
        except Exception:
            pass

    async def save_db(self):
        try:
            data = {k: self.st[k] for k in ("wins", "losses", "gold", "exp", "keys", "tickets", "lollipops", "gems", "pets", "daily", "day_key")}
            await set_bot_config("legends_stats", json.dumps(data))
        except Exception:
            pass

    async def _notify_owner(self, text_html: str, kb: InlineKeyboardMarkup = None):
        cid = self.owner_chat or next(iter(CONFIG.OWNER_LIST or []), None)
        if cid:
            try:
                await self.bot.send_message(cid, text_html, reply_markup=kb, parse_mode="HTML")
            except Exception:
                pass

    def _acquire_client(self) -> tuple[TelegramClient, bool]:
        hf = getattr(self.bot, "hexa_farmer", None)
        if hf and hf.client and hf.client.is_connected():
            return hf.client, False
        sess = os.getenv("TELETHON_SESSION", "").strip()
        aid = int(os.getenv("API_ID") or os.getenv("TG_API_ID") or getattr(CONFIG, "API_ID", 0) or 0)
        ah = (os.getenv("API_HASH") or os.getenv("TG_API_HASH") or getattr(CONFIG, "API_HASH", "") or "").strip()
        if not aid or not ah or not sess:
            raise RuntimeError("Missing API_ID, API_HASH, or TELETHON_SESSION")
        return TelegramClient(StringSession(sess), aid, ah), True

    async def _resolve_target(self, cl: TelegramClient):
        cached = await get_bot_config(PEER_CFG_KEY)
        if cached and ":" in cached:
            u_s, a_s = cached.split(":", 1)
            if u_s.isdigit() and a_s.lstrip("-").isdigit():
                uid = int(u_s)
                return InputPeerUser(uid, int(a_s)), uid

        want_u = LEGENDS_BOT.lstrip("@").lower()
        async for dlg in cl.iter_dialogs(limit=250):
            ent = dlg.entity
            if not isinstance(ent, User) or not getattr(ent, "bot", False):
                continue
            uname = (getattr(ent, "username", None) or "").lower()
            if uname == want_u:
                if getattr(ent, "access_hash", None):
                    await set_bot_config(PEER_CFG_KEY, f"{ent.id}:{ent.access_hash}")
                    return InputPeerUser(ent.id, ent.access_hash), ent.id
                return ent, ent.id

        ent = await cl.get_entity(LEGENDS_BOT)
        if not isinstance(ent, User) or not getattr(ent, "bot", False):
            raise RuntimeError(f"{LEGENDS_BOT} is not a bot account")
        if getattr(ent, "access_hash", None):
            await set_bot_config(PEER_CFG_KEY, f"{ent.id}:{ent.access_hash}")
        return ent, ent.id

    def _schedule(self, delay: float, fn, unique: bool = True):
        if not self.st["running"] or not self.loop:
            return
        if unique:
            self._clear_timers()
        box = []

        def _go():
            if box:
                self.timers.discard(box[0])
            if self.st["running"]:
                asyncio.create_task(fn())

        h = self.loop.call_later(delay, _go)
        box.append(h)
        self.timers.add(h)

    def _clear_timers(self):
        for h in list(self.timers):
            h.cancel()
        self.timers.clear()

    async def _ensure_connected(self):
        if not self.client or not self.client.is_connected():
            cl, owns = self._acquire_client()
            self.client, self.owns_client = cl, owns
            if not cl.is_connected():
                await cl.connect()
            if self.cb:
                try:
                    cl.remove_event_handler(self.cb)
                except Exception:
                    pass
                cl.add_event_handler(self.cb, events.NewMessage(chats=self.peer_id, incoming=True))
                cl.add_event_handler(self.cb, events.MessageEdited(chats=self.peer_id))
            if owns and (not self.run_task or self.run_task.done()):
                self.run_task = asyncio.create_task(cl.run_until_disconnected())

    async def _send(self, text: str):
        await self._ensure_connected()
        await self.client.send_message(self.entity, text)

    async def _click(self, msg, r: int, c: int):
        try:
            await msg.click(r, c)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            self.st["err"] = str(e)[:120]

    def _pick_move(self, msg) -> tuple[int, int, str] | None:
        raw = getattr(msg, "raw_text", None) or msg.text or ""
        moves: dict[str, float] = {}
        lines = raw.splitlines()
        for i, ln in enumerate(lines):
            m = RE_MOVE.match(ln.strip())
            if not m:
                continue
            name = _norm(m.group(1))
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if st := RE_STAT.search(nxt):
                moves[name] = int(st.group(1)) * (int(st.group(2)) / 100.0)

        scored = []
        for r, c, lbl in _coords(msg):
            key = _norm(lbl)
            if _is_skip(lbl) or key in self.st["bad"]:
                continue
            score = moves.get(key)
            if score is None:
                score = next((v for mk, v in moves.items() if key.startswith(mk) or mk.startswith(key)), None)
            if score is not None:
                scored.append((score, r, c, lbl))

        if not scored:
            return None
        scored.sort(reverse=True)
        pick = scored[1] if (len(scored) > 1 and random.random() < 0.10) else scored[0]
        return pick[1], pick[2], pick[3]

    async def start(self, owner_id: int | None = None):
        self.loop = asyncio.get_running_loop()
        await self.load_db()
        await self.stop()
        if owner_id:
            self.owner_chat = owner_id

        cl, owns = self._acquire_client()
        self.client, self.owns_client = cl, owns
        if not cl.is_connected():
            await cl.connect()
        if not await cl.is_user_authorized():
            raise RuntimeError("TELETHON_SESSION is invalid or expired")

        self.entity, self.peer_id = await self._resolve_target(cl)
        now = time.time()
        self.st.update({
            "running": True, "in_battle": False, "busy": False,
            "started_at": now, "last_act": now, "mode": "Starting",
            "sig": "", "mv": "", "err": "",
        })
        self.st["bad"].clear()

        self.cb = lambda ev: asyncio.create_task(self.on_msg(ev))
        cl.add_event_handler(self.cb, events.NewMessage(chats=self.peer_id, incoming=True))
        cl.add_event_handler(self.cb, events.MessageEdited(chats=self.peer_id))

        if owns:
            self.run_task = asyncio.create_task(cl.run_until_disconnected())

        self._schedule(1.2, self.hunt_loop)
        self.watch_task = asyncio.create_task(self.watchdog())
        LOGGER.info(f"[LEGENDS] Started -> {LEGENDS_BOT} ({self.peer_id})")

    async def stop(self, mode_label: str = "Stopped"):
        self.st["running"] = False
        self.st["in_battle"] = False
        self.st["busy"] = False
        self.st["mode"] = mode_label
        self._clear_timers()
        await self.save_db()

        for t in (self.watch_task, self.run_task):
            if t and not t.done():
                t.cancel()
        self.watch_task = self.run_task = None

        if self.client and self.cb:
            try:
                self.client.remove_event_handler(self.cb)
            except Exception:
                pass
            self.cb = None

        hf = getattr(self.bot, "hexa_farmer", None)
        if self.client and self.owns_client and not (hf and hf.st.get("running")):
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None

    async def hunt_loop(self, force: bool = False):
        if not self.st["running"]:
            return
        now, today = time.time(), _today()
        if self.st["hr_ts"] == 0:
            self.st["hr_ts"] = now
        if now - self.st["hr_ts"] >= 3600:
            self.st["hr_ts"], self.st["hunts"] = now, 0
        if self.st["day_key"] != today:
            self.st["day_key"], self.st["daily"] = today, 0

        if (self.st["in_battle"] or self.st["busy"]) and not force:
            self._schedule(random.uniform(*HUNT_GAP), self.hunt_loop)
            return
        if not force and now - self.st["last_hunt_ts"] < HUNT_GAP[0]:
            self._schedule(HUNT_GAP[0], self.hunt_loop)
            return
        if self.st["daily"] >= DAY_LIMIT:
            await self.stop(mode_label="Daily Limit (1500/1500)")
            return

        self.st["last_hunt_ts"] = now
        self.st["hunts"] += 1
        self.st["daily"] += 1
        self.st["rest"] += 1
        self.st["mode"] = "Hunting"
        try:
            await self._send("/hunt")
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 2)
        except Exception as e:
            self.st["err"] = str(e)[:120]
        self.st["last_act"] = time.time()

        if self.st["rest"] >= REST_EVERY:
            self.st["rest"] = 0
            delay = random.uniform(*REST_GAP)
            self.st["mode"] = f"Resting ({int(delay)}s)"
        else:
            delay = random.uniform(*HUNT_GAP)
        self._schedule(delay, self.hunt_loop)

    async def watchdog(self):
        while self.st["running"]:
            await asyncio.sleep(12)
            if not self.st["running"] or self.st["busy"]:
                continue
            try:
                await self._ensure_connected()
            except Exception as e:
                self.st["err"] = str(e)[:120]
                continue
            idle = time.time() - self.st["last_act"]
            if self.st["in_battle"] and idle > BATTLE_STALL_SEC:
                try:
                    msgs = await self.client.get_messages(self.entity, limit=2)
                    handled = False
                    for m in msgs:
                        if not m.out:
                            self.st["sig"] = ""
                            await self._handle_message(m)
                            handled = True
                            break
                    if not handled:
                        self.st["in_battle"] = False
                        self._schedule(1.5, self.hunt_loop)
                except Exception as e:
                    self.st["err"] = str(e)[:120]
            elif not self.st["in_battle"] and idle > STALL_SEC:
                self.st["last_act"] = time.time()
                self._schedule(1.0, self.hunt_loop)

    async def on_msg(self, event):
        if event and event.message:
            await self._handle_message(event.message)

    async def _handle_message(self, msg):
        st = self.st
        if not msg or not st["running"] or not getattr(msg, "is_private", True):
            return

        raw = getattr(msg, "raw_text", None) or msg.text or ""
        low = raw.lower()
        btns = _coords(msg)
        st["last_act"] = time.time()
        st["last_msg"] = " ".join(raw.split())[:100]

        if m_used := RE_USED.search(raw):
            st["daily"] = int(m_used.group(1))
            st["day_key"] = _today()

        if RE_LIMIT_HIT.search(raw):
            await self.stop(mode_label="Daily Limit (1500/1500)")
            return

        # Wild Pet: STOP ONLY for Epic / Legendary / Mythic; skip Common/Uncommon/Rare!
        if "wild pet" in low:
            st["in_battle"] = False
            st["sig"] = st["mv"] = ""
            if RE_RARE_PET.search(raw):
                st["pets"] += 1
                await self.stop(mode_label="Paused (Epic/Legendary Pet!)")
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="▶️ Resume Grinding", callback_data="lgd_start", style="success")]])
                await self._notify_owner(
                    f"🐾 <b>EPIC / LEGENDARY WILD PET!</b>\nCatch it in @AnimeLegendsBot, then tap Resume:\n\n<blockquote>{html.escape(raw[:400])}</blockquote>",
                    kb=kb,
                )
                return
            skip_btn = next(((r, c, l) for r, c, l in btns if _norm(l) in ("run", "flee", "skip", "ignore")), None)
            if skip_btn:
                await asyncio.sleep(random.uniform(*CLICK_GAP))
                await self._click(msg, skip_btn[0], skip_btn[1])
            st["mode"] = "Hunting (Skipped Pet)"
            self._schedule(random.uniform(2.5, 4.5), self.hunt_loop)
            return

        if any(w in low for w in NO_EFF_TAGS) and st["mv"]:
            st["bad"].add(st["mv"])

        if any(k in low for k in COOLDOWN_TAGS) and not btns:
            st["in_battle"] = False
            self._schedule(3.5, self.hunt_loop)
            return

        # 1. Battle Over
        if "the hunt is over" in low or "was defeated" in low or "you lost" in low or "you were defeated" in low:
            is_loss = ("you lost" in low or "you were defeated" in low or "all your" in low) and "was defeated" not in low
            if is_loss:
                st["losses"] += 1
            else:
                st["wins"] += 1
                st["gold"] += _sum_regex(RE_GOLD, raw)
                st["exp"] += _sum_regex(RE_EXP, raw)
                st["keys"] += _sum_regex(RE_KEYS, raw)
                st["tickets"] += _sum_regex(RE_TICKETS, raw)
                st["lollipops"] += _sum_regex(RE_LOLLIPOPS, raw)
                st["gems"] += _sum_regex(RE_GEMS, raw)
            st["in_battle"] = False
            st["sig"] = st["mv"] = ""
            st["bad"].clear()
            st["mode"] = "Hunting"
            asyncio.create_task(self.save_db())
            self._schedule(random.uniform(2.5, 5.0), self.hunt_loop)
            return

        # 2. Spawn card -> Fight button
        fight_btn = next(((r, c, l) for r, c, l in btns if "fight" in _norm(l) and "flee" not in _norm(l)), None)
        if fight_btn:
            st["busy"] = st["in_battle"] = True
            st["mode"] = "In Battle"
            try:
                await asyncio.sleep(random.uniform(*CLICK_GAP))
                await self._click(msg, fight_btn[0], fight_btn[1])
            finally:
                st["busy"] = False
            return

        # 3. Active battle screen
        if btns and ("let the battle decide" in low or "power:" in low or "accuracy:" in low or any(_norm(l) == "flee" for _, _, l in btns)):
            st["in_battle"] = True
            st["mode"] = "In Battle"
            sig = f"{msg.id}:{hashlib.md5(raw.encode()).hexdigest()[:12]}"
            if sig == st["sig"]:
                return
            st["busy"] = True
            st["sig"] = sig
            try:
                await asyncio.sleep(random.uniform(*CLICK_GAP))
                pick = self._pick_move(msg)
                if pick:
                    r, c, lbl = pick
                    st["mv"] = _norm(lbl)
                    await self._click(msg, r, c)
                else:
                    fb = [(r, c, l) for r, c, l in btns if not _is_skip(l)]
                    if not fb:
                        fb = [(r, c, l) for r, c, l in btns if _norm(l).startswith("swap")]
                    if fb:
                        r, c, lbl = fb[0]
                        st["mv"] = _norm(lbl)
                        await self._click(msg, r, c)
            finally:
                st["busy"] = False
            return

        # 4. Character swap selection screen
        if btns and ("choose" in low or "select" in low or "switch" in low) and st["in_battle"]:
            fb = [(r, c, l) for r, c, l in btns if not _is_skip(l)]
            if fb:
                st["busy"] = True
                try:
                    await asyncio.sleep(random.uniform(*CLICK_GAP))
                    await self._click(msg, fb[0][0], fb[0][1])
                finally:
                    st["busy"] = False
            return

        # 5. Any other non-battle message -> keep hunting cleanly
        if not btns and st["in_battle"]:
            st["in_battle"] = False
            self._schedule(3.0, self.hunt_loop)


def _get_legends(bot) -> LegendsFarmer:
    f = getattr(bot, "legends_farmer", None)
    if f is None:
        f = LegendsFarmer(bot)
        bot.legends_farmer = f
    return f


def _ui(f: LegendsFarmer) -> tuple[str, InlineKeyboardMarkup]:
    s = f.st
    tot = s["wins"] + s["losses"]
    wr = f"{round(s['wins'] / tot * 100)}%" if tot else "N/A"
    up_s = int(time.time() - s["started_at"]) if s["running"] and s["started_at"] else 0
    up_str = f"{up_s // 3600}h {(up_s % 3600) // 60}m" if s["running"] else "0m"
    ago = f"{int(time.time() - s['last_act'])}s ago" if s["last_act"] else "—"
    badge = "🟢 RUNNING" if s["running"] else "🔴 STOPPED"

    txt = (
        f"⚔️ <b>Anime Legends Auto</b> • <b>{badge}</b>\n\n"
        f"• <b>State:</b> <code>{html.escape(s['mode'])}</code> • <b>Uptime:</b> <code>{up_str}</code>\n"
        f"• <b>Hunts:</b> <code>{s['daily']}/{DAY_LIMIT} day</code> • 🐾 <b>Rare Pets:</b> <code>{s['pets']}</code>\n"
        f"• <b>Record:</b> <code>{s['wins']}W - {s['losses']}L</code> (<i>WR: {wr}</i>) • ⭐ <b>EXP:</b> <code>{s['exp']:,}</code>\n"
        f"• <b>Loot:</b> 🪙 <code>{s['gold']:,}</code> • 💎 <code>{s['gems']:,}</code> • 🗝️ <code>{s['keys']:,}</code> • 🎟️ <code>{s['tickets']:,}</code> • 🍭 <code>{s['lollipops']:,}</code>\n"
        f"• <b>Last Ping:</b> <code>{ago}</code>"
    )
    if s["last_msg"]:
        txt += f"\n\n<blockquote>{html.escape(s['last_msg'])}</blockquote>"
    if s["err"]:
        txt += f"\n⚠️ <code>{html.escape(s['err'])}</code>"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🛑 Stop" if s["running"] else "▶️ Start", callback_data="lgd_stop" if s["running"] else "lgd_start", style="danger" if s["running"] else "success"),
            InlineKeyboardButton(text="🔄 Refresh", callback_data="lgd_stat", style="primary"),
        ],
        [
            InlineKeyboardButton(text="⚡ Hunt Now", callback_data="lgd_hunt", style="primary"),
            InlineKeyboardButton(text="🧹 Reset Stats", callback_data="lgd_reset", style="danger"),
        ],
    ])
    return txt, kb


@router.message(Command("lega", "legastop", "legastat", "legends", "legendsstop", "legendsstat", prefix="/!"))
async def legends_cmds(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("💢 Owner ID only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    f = _get_legends(message.bot)
    await f.load_db()

    if cmd in ("lega", "legends"):
        try:
            await f.start(owner_id=message.from_user.id)
        except Exception as e:
            return await message.reply(f"❌ Failed: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    elif cmd in ("legastop", "legendsstop"):
        await f.stop()

    txt, kb = _ui(f)
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("lgd_"))
async def legends_cb(query: CallbackQuery):
    if not _is_owner(query.from_user.id):
        return await query.answer("❌ Owner ID only!", show_alert=True)
    act = query.data.split("_", 1)[1]
    f = _get_legends(query.bot)
    await f.load_db()

    if act == "start":
        try:
            await f.start(owner_id=query.from_user.id)
        except Exception as e:
            return await query.answer(str(e)[:180], show_alert=True)
    elif act == "stop":
        await f.stop()
    elif act == "hunt":
        if not f.st["running"]:
            return await query.answer("▶️ Start /lega first!", show_alert=True)
        asyncio.create_task(f.hunt_loop(force=True))
    elif act == "reset":
        f.st.update({"wins": 0, "losses": 0, "hunts": 0, "daily": 0, "gold": 0, "exp": 0, "keys": 0, "tickets": 0, "lollipops": 0, "gems": 0, "pets": 0, "err": ""})
        await f.save_db()

    txt, kb = _ui(f)
    try:
        await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await query.answer()