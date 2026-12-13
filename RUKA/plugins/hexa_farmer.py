import os
import re
import html
import time
import random
import hashlib
import asyncio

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

router = Router(name="hexa_farmer")

TARGET_BOT = os.getenv("HEXA_BOT", "@HeXamonbot")
HUNT_GAP = (6.0, 15.0)
CLICK_GAP = (1.2, 3.2)
REST_GAP = (90, 240)
REST_EVERY = 55
HR_LIMIT = 48
DAY_LIMIT = 320
STALL_SEC = 45
BATTLE_STALL_SEC = 22

EFF_2X = {
    "Fighting": {"Normal", "Ice", "Rock", "Dark", "Steel"}, "Ground": {"Poison", "Rock", "Steel", "Fire", "Electric"},
    "Poison": {"Grass", "Fairy"}, "Fire": {"Grass", "Ice", "Bug", "Steel"}, "Water": {"Fire", "Ground", "Rock"},
    "Grass": {"Water", "Ground", "Rock"}, "Electric": {"Water", "Flying"}, "Ice": {"Ground", "Flying", "Dragon", "Grass"},
    "Flying": {"Grass", "Fighting", "Bug"}, "Psychic": {"Fighting", "Poison"}, "Bug": {"Grass", "Psychic", "Dark"},
    "Rock": {"Fire", "Ice", "Flying", "Bug"}, "Ghost": {"Psychic", "Ghost"}, "Dragon": {"Dragon"},
    "Dark": {"Psychic", "Ghost"}, "Steel": {"Ice", "Rock", "Fairy"}, "Fairy": {"Fighting", "Dragon", "Dark"},
}
IMMUNE_0X = {
    "Normal": {"Ghost"}, "Fighting": {"Ghost"}, "Ground": {"Flying"}, "Poison": {"Steel"},
    "Electric": {"Ground"}, "Psychic": {"Dark"}, "Ghost": {"Normal"}, "Dragon": {"Fairy"},
}
NON_MOVES = {
    "poke ball", "pokeball", "great ball", "ultra ball", "premier ball", "repeat ball",
    "master ball", "run", "flee", "pokemons", "pokemon", "moves", "skip", "back",
    "menu", "catch", "catch pokemon", "ev yield", "battle", "bag", "balls",
}
BALL_ORDER = ("master ball", "ultra ball", "great ball", "repeat ball", "premier ball", "poke ball", "pokeball")
RARE_TAGS = ("shiny", "✨", "legendary", "mythical", "ultra beast")
CAPTCHA_TAGS = ("easy puzzle", "captcha", "verify", "human check", "which letter", "solve this")
NO_EFF_TAGS = ("doesn't affect", "does not affect", "no effect", "immune")
END_TAGS = ("fainted", "you won", "victory", "defeated", "fled", "got away", "caught", "battle ended", "battle over", "you lost", "blacked out")
NUDGE_LINES = ("hm... still waiting on that puzzle~", "uff, answer the puzzle so we can resume!", "why disturb me and then leave me waiting? 😅")

RE_MOVE = re.compile(r"^(.+?)\s*\[([A-Za-z,\s]+)\]\s*$")
RE_PWR = re.compile(r"Power:\s*(\d+)")
RE_LV_HP = re.compile(r"Lv\.\s*(\d+).*?HP\s*(\d+)\s*/\s*(\d+)", re.I | re.S)
RE_PD = re.compile(r"(?:💵\s*([\d,]+)|([\d,]+)\s*(?:💵|pokedollars?|pd\b))", re.I)


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _is_owner(uid: int | None) -> bool:
    owners = getattr(CONFIG, "OWNER_LIST", None)
    return bool(uid and isinstance(owners, (list, tuple, set)) and uid in owners)


def _coords(msg) -> list[tuple[int, int, str]]:
    return [(r, c, txt) for r, row in enumerate(msg.buttons or []) for c, b in enumerate(row) if (txt := (b.text or "").strip())]


def _mult(atk_type: str, def_types: list[str]) -> float:
    m = 1.0
    for dt in def_types:
        if dt in IMMUNE_0X.get(atk_type, ()): return 0.0
        if dt in EFF_2X.get(atk_type, ()): m *= 2.0
    return m


class HexaFarmer:
    def __init__(self, bot):
        self.bot = bot
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client: TelegramClient | None = None
        self.entity = TARGET_BOT
        self.peer_id: int | None = None
        self.owner_chat: int | None = None
        self.watch_task = self.run_task = self.nudge_task = None
        self.timers: set[asyncio.TimerHandle] = set()
        self.st = {
            "running": False, "in_battle": False, "busy": False, "rare_mode": False, "rare_hits": 0,
            "pause_rare": False, "hunts": 0, "daily": 0, "rest": 0,
            "hr_ts": 0.0, "day_ts": 0.0, "started_at": 0.0, "last_act": 0.0, "last_hunt_ts": 0.0,
            "wins": 0, "losses": 0, "rares": 0, "caught": 0, "pd": 0, "sig": "", "mv": "",
            "bad": set(), "mode": "Idle", "err": "", "last_msg": "",
        }

    def _get_client(self) -> TelegramClient:
        lf = getattr(self.bot, "legends_farmer", None)
        if lf and lf.client and lf.client.is_connected():
            self.client = lf.client
            return self.client
        if self.client is None:
            sess = os.getenv("TELETHON_SESSION", "").strip()
            aid = int(os.getenv("API_ID") or os.getenv("TG_API_ID") or getattr(CONFIG, "API_ID", 0) or 0)
            ah = (os.getenv("API_HASH") or os.getenv("TG_API_HASH") or getattr(CONFIG, "API_HASH", "") or "").strip()
            if not aid or not ah or not sess: raise RuntimeError("Missing API_ID, API_HASH, or TELETHON_SESSION")
            self.client = TelegramClient(StringSession(sess), aid, ah)
        return self.client

    async def _resolve_target(self, cl: TelegramClient):
        cached = await get_bot_config("hexa_peer")
        if cached and ":" in cached:
            u_s, a_s = cached.split(":", 1)
            if u_s.isdigit() and a_s.lstrip("-").isdigit():
                return InputPeerUser(int(u_s), int(a_s)), int(u_s)
        want = TARGET_BOT.lstrip("@").lower()
        async for dlg in cl.iter_dialogs(limit=250):
            ent = dlg.entity
            if isinstance(ent, User) and getattr(ent, "bot", False) and (getattr(ent, "username", None) or "").lower() == want:
                if getattr(ent, "access_hash", None):
                    await set_bot_config("hexa_peer", f"{ent.id}:{ent.access_hash}")
                    return InputPeerUser(ent.id, ent.access_hash), ent.id
                return ent, ent.id
        ent = await cl.get_entity(TARGET_BOT)
        if getattr(ent, "access_hash", None): await set_bot_config("hexa_peer", f"{ent.id}:{ent.access_hash}")
        return ent, ent.id

    def _schedule(self, delay: float, coro_fn, unique: bool = True):
        if not self.st["running"] or not self.loop: return
        if unique: self._clear_timers()
        box = []
        def _go():
            if box: self.timers.discard(box[0])
            if self.st["running"]: asyncio.create_task(coro_fn())
        h = self.loop.call_later(delay, _go)
        box.append(h); self.timers.add(h)

    def _clear_timers(self):
        for h in list(self.timers): h.cancel()
        self.timers.clear()

    async def _notify_owner(self, text_html: str, kb: InlineKeyboardMarkup = None):
        cid = self.owner_chat or next(iter(CONFIG.OWNER_LIST or []), None)
        if cid:
            try: await self.bot.send_message(cid, text_html, reply_markup=kb, parse_mode="HTML")
            except Exception: pass

    async def _delayed_nudge(self):
        try:
            await asyncio.sleep(25)
            if not self.st["running"] and "CAPTCHA" in self.st["mode"]:
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="▶️ Resume", callback_data="hx_start", style="success")]])
                await self._notify_owner(f"🌸 <i>{random.choice(NUDGE_LINES)}</i>", kb=kb)
        except asyncio.CancelledError: pass

    async def _send_cmd(self, text: str):
        await self.client.send_message(self.entity, text)

    async def _click(self, msg, r: int, c: int):
        try: await asyncio.wait_for(msg.click(r, c), timeout=6.0)
        except asyncio.TimeoutError: pass
        except FloodWaitError as e: await asyncio.sleep(e.seconds + 2)
        except Exception as e: self.st["err"] = str(e)[:120]

    def _parse_battle(self, raw: str, btns):
        enemy_types, moves, lines, after_turn = [], {}, raw.splitlines(), False
        for i, ln in enumerate(lines):
            s = ln.strip()
            if "current turn:" in s.lower(): after_turn = True; continue
            if m := RE_MOVE.match(s):
                tlist = [t.strip() for t in m.group(2).split(",") if t.strip()]
                pwr = RE_PWR.search(lines[i + 1].strip() if i + 1 < len(lines) else "")
                if pwr: moves[_norm(m.group(1))] = (tlist[0], int(pwr.group(1)))
                elif not after_turn and not enemy_types: enemy_types = tlist

        parts = re.split(r"current turn:", raw, flags=re.I)
        wild_sec = parts[0]
        your_sec = parts[1] if len(parts) > 1 else ""
        wm = RE_LV_HP.search(wild_sec)
        ym = RE_LV_HP.search(your_sec)
        wild_lvl = int(wm.group(1)) if wm else 50
        wild_hp_pct = (int(wm.group(2)) / max(1, int(wm.group(3)))) if wm else 1.0
        your_lvl = int(ym.group(1)) if ym else 50

        scored = []
        for r, c, lbl in btns:
            key = _norm(lbl)
            if key in self.st["bad"] or any(key == x or key.startswith(x + " ") for x in NON_MOVES): continue
            info = moves.get(key) or next((v for k, v in moves.items() if key.startswith(k) or k.startswith(key)), None)
            if info and (mult := _mult(info[0], enemy_types)) > 0:
                scored.append((info[1] * mult, r, c, lbl))
        scored.sort(reverse=True)
        return scored, wild_lvl, wild_hp_pct, your_lvl

    async def start(self, owner_id: int | None = None):
        self.loop = asyncio.get_running_loop()
        await self.stop()
        if owner_id: self.owner_chat = owner_id
        cl = self._get_client()
        if not cl.is_connected(): await cl.connect()
        if not await cl.is_user_authorized(): raise RuntimeError("TELETHON_SESSION is invalid or expired")
        self.entity, self.peer_id = await self._resolve_target(cl)
        for h, ev in list(cl.list_event_handlers()):
            if getattr(ev, "chats", None) == self.peer_id: cl.remove_event_handler(h, ev)
        now = time.time()
        self.st.update({"running": True, "in_battle": False, "busy": False, "rare_mode": False, "rare_hits": 0, "started_at": now, "last_act": now, "mode": "Starting", "sig": "", "mv": "", "err": ""})
        self.st["bad"].clear()
        cb = lambda ev: asyncio.create_task(self.on_msg(ev))
        cl.add_event_handler(cb, events.NewMessage(chats=self.peer_id, incoming=True))
        cl.add_event_handler(cb, events.MessageEdited(chats=self.peer_id))
        self.run_task = asyncio.create_task(cl.run_until_disconnected())
        await self._send_cmd("/start")
        self._schedule(3.0, self.hunt_loop)
        self.watch_task = asyncio.create_task(self.watchdog())

    async def stop(self, mode_label: str = "Stopped"):
        self.st["running"] = self.st["in_battle"] = self.st["busy"] = False
        self.st["mode"] = mode_label
        self._clear_timers()
        for t in (self.watch_task, self.run_task, self.nudge_task):
            if t and not t.done(): t.cancel()
        self.watch_task = self.run_task = self.nudge_task = None
        lf = getattr(self.bot, "legends_farmer", None)
        if self.client and not (lf and lf.st.get("running")):
            try: await self.client.disconnect()
            except Exception: pass

    async def hunt_loop(self):
        if not self.st["running"]: return
        now = time.time()
        if self.st["hr_ts"] == 0: self.st["hr_ts"] = self.st["day_ts"] = now
        if now - self.st["hr_ts"] >= 3600: self.st["hr_ts"], self.st["hunts"] = now, 0
        if now - self.st["day_ts"] >= 86400: self.st["day_ts"], self.st["daily"] = now, 0
        if self.st["in_battle"] or self.st["busy"]:
            self._schedule(random.uniform(*HUNT_GAP), self.hunt_loop); return
        if now - self.st["last_hunt_ts"] < HUNT_GAP[0]:
            self._schedule(HUNT_GAP[0], self.hunt_loop); return
        if self.st["hunts"] >= HR_LIMIT or self.st["daily"] >= DAY_LIMIT:
            rem = max(1, int((3600 - (now - self.st["hr_ts"])) // 60)) if self.st["hunts"] >= HR_LIMIT else 60
            self.st["mode"] = f"Cap Wait ({rem}m)"; self._schedule(60.0, self.hunt_loop); return
        self.st["last_hunt_ts"] = now; self.st["hunts"] += 1; self.st["daily"] += 1; self.st["rest"] += 1; self.st["mode"] = "Hunting"
        try: await self._send_cmd("/hunt")
        except FloodWaitError as e: await asyncio.sleep(e.seconds + 2)
        except Exception as e: self.st["err"] = str(e)[:120]
        self.st["last_act"] = time.time()
        if self.st["rest"] >= REST_EVERY:
            self.st["rest"] = 0; delay = random.uniform(*REST_GAP); self.st["mode"] = f"Resting ({int(delay)}s)"
        else: delay = random.uniform(*HUNT_GAP)
        self._schedule(delay, self.hunt_loop)

    async def watchdog(self):
        while self.st["running"]:
            await asyncio.sleep(15)
            if not self.st["running"] or self.st["busy"]: continue
            idle = time.time() - self.st["last_act"]
            if self.st["in_battle"] and idle > BATTLE_STALL_SEC:
                try:
                    for m in await self.client.get_messages(self.entity, limit=2):
                        if not m.out: self.st["sig"] = ""; await self._handle_message(m); break
                except Exception as e: self.st["err"] = str(e)[:120]
            elif not self.st["in_battle"] and idle > STALL_SEC:
                self.st["last_act"] = time.time(); self._schedule(1.0, self.hunt_loop)

    async def on_msg(self, event):
        if event and event.message: await self._handle_message(event.message)

    async def _handle_message(self, msg):
        st = self.st
        if not msg or not st["running"] or not getattr(msg, "is_private", True): return
        raw = getattr(msg, "raw_text", None) or msg.text or ""
        low = raw.lower()
        btns = _coords(msg)
        st["last_act"] = time.time()
        st["last_msg"] = " ".join(raw.split())[:100]

        if any(k in low for k in CAPTCHA_TAGS):
            await self.stop(mode_label="Paused (CAPTCHA!)")
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="▶️ Resume", callback_data="hx_start", style="success")]])
            await self._notify_owner(f"🧩 <b>HeXa Verification!</b>\nSolve in @HeXamonbot then tap Resume:\n<blockquote>{html.escape(raw[:400])}</blockquote>", kb=kb)
            self.nudge_task = asyncio.create_task(self._delayed_nudge())
            return

        if any(w in low for w in NO_EFF_TAGS) and st["mv"]: st["bad"].add(st["mv"])
        if "cannot hunt while battling" in low: st["in_battle"] = True; st["mode"] = "In Battle"; return

        if any(k in low for k in END_TAGS):
            if "caught" in low: st["caught"] += 1; await self._notify_owner(f"🎉 <b>HeXa Rare Caught!</b>\n<blockquote>{html.escape(raw[:300])}</blockquote>")
            is_loss = any(k in low for k in ("you lost", "blacked out", "knocked out", "all your pokemon fainted", "no more pokemon")) or bool(re.search(r"\byour\b.*\bfainted\b", low))
            if is_loss: st["losses"] += 1
            else:
                st["wins"] += 1
                if m_pd := RE_PD.search(raw):
                    amt_s = (m_pd.group(1) or m_pd.group(2) or "0").replace(",", "")
                    if amt_s.isdigit(): st["pd"] += int(amt_s)
            st["in_battle"] = st["rare_mode"] = False; st["rare_hits"] = 0; st["sig"] = st["mv"] = ""; st["bad"].clear(); st["mode"] = "Hunting"
            self._schedule(random.uniform(4.5, 9.5), self.hunt_loop)
            return

        if st["busy"]: return

        b_btn = next(((r, c, l) for r, c, l in btns if _norm(l) == "battle"), None)
        if b_btn and "has appeared" in low:
            is_rare = any(k in low for k in RARE_TAGS)
            if is_rare:
                st["rares"] += 1
                if st["pause_rare"]:
                    await self.stop(mode_label="Paused (Rare!)")
                    await self._notify_owner(f"✨ <b>Rare Spawn!</b>\n<blockquote>{html.escape(raw[:300])}</blockquote>")
                    return
                st["rare_mode"] = True; st["rare_hits"] = 0
                await self._notify_owner(f"✨ <b>Rare Spawn! Weakening &amp; Capturing:</b>\n<blockquote>{html.escape(raw[:300])}</blockquote>")
            st["busy"] = st["in_battle"] = True; st["mode"] = "Capturing Rare!" if st["rare_mode"] else "In Battle"
            try: await asyncio.sleep(random.uniform(*CLICK_GAP)); await self._click(msg, b_btn[0], b_btn[1])
            finally: st["busy"] = False
            return

        # Ball selection menu when capturing a rare
        ball_btn = None
        for bname in BALL_ORDER:
            ball_btn = next(((r, c, l) for r, c, l in btns if bname in _norm(l)), None)
            if ball_btn: break

        if st["rare_mode"] and ball_btn and "power:" not in low:
            st["busy"] = True
            try: await asyncio.sleep(random.uniform(*CLICK_GAP)); await self._click(msg, ball_btn[0], ball_btn[1])
            finally: st["busy"] = False
            return

        if btns and ("current turn:" in low or "power:" in low):
            st["in_battle"] = True; st["mode"] = "Capturing Rare!" if st["rare_mode"] else "In Battle"
            sig = f"{msg.id}:{hashlib.md5(raw.encode()).hexdigest()[:12]}"
            if sig == st["sig"]: return
            st["busy"] = True; st["sig"] = sig
            try:
                await asyncio.sleep(random.uniform(*CLICK_GAP))
                scored, w_lv, w_hp, y_lv = self._parse_battle(raw, btns)

                # If capturing Rare: throw ball if HP <= 40%, huge level gap, or already hit twice; else weaken with lightest move!
                if st["rare_mode"]:
                    if ball_btn and (w_hp <= 0.40 or (y_lv - w_lv) >= 25 or st["rare_hits"] >= 2):
                        await self._click(msg, ball_btn[0], ball_btn[1])
                        return
                    if scored:
                        _, r, c, lbl = scored[-1]  # lightest safe move
                        st["mv"] = _norm(lbl); st["rare_hits"] += 1
                        await self._click(msg, r, c)
                        return
                    if ball_btn:
                        await self._click(msg, ball_btn[0], ball_btn[1])
                        return

                if scored:
                    pick = scored[1] if (len(scored) > 1 and random.random() < 0.12) else scored[0]
                    st["mv"] = _norm(pick[3]); await self._click(msg, pick[1], pick[2])
                else:
                    fb = [(r, c, l) for r, c, l in btns if not any(_norm(l) == x or _norm(l).startswith(x + " ") for x in NON_MOVES)]
                    if fb: r, c, lbl = random.choice(fb); st["mv"] = _norm(lbl); await self._click(msg, r, c)
            finally:
                st["busy"] = False


def _get_farmer(bot) -> HexaFarmer:
    if not getattr(bot, "hexa_farmer", None): bot.hexa_farmer = HexaFarmer(bot)
    return bot.hexa_farmer


def _ui(f: HexaFarmer) -> tuple[str, InlineKeyboardMarkup]:
    s = f.st
    tot = s["wins"] + s["losses"]
    wr = f"{round(s['wins'] / tot * 100)}%" if tot else "N/A"
    up_s = int(time.time() - s["started_at"]) if s["running"] and s["started_at"] else 0
    up_str = f"{up_s // 3600}h {(up_s % 3600) // 60}m" if s["running"] else "0m"
    ago = f"{int(time.time() - s['last_act'])}s ago" if s["last_act"] else "—"
    badge = "🟢 RUNNING" if s["running"] else "🔴 STOPPED"

    txt = (
        f"🎮 <b>HeXa Auto-Farmer</b> • <b>{badge}</b>\n\n"
        f"• <b>State:</b> <code>{html.escape(s['mode'])}</code> • <b>Uptime:</b> <code>{up_str}</code>\n"
        f"• <b>Hunts:</b> <code>{s['hunts']}/{HR_LIMIT} hr</code> • <code>{s['daily']}/{DAY_LIMIT} day</code>\n"
        f"• <b>Record:</b> <code>{s['wins']}W - {s['losses']}L</code> (<i>WR: {wr}</i>) • 💵 <b>PD:</b> <code>{s['pd']:,}</code>\n"
        f"• ✨ <b>Rares:</b> <code>{s['rares']}</code> (<i>Caught: {s['caught']}</i>) • <b>Auto-Catch:</b> <code>{'OFF' if s['pause_rare'] else 'ON'}</code>\n"
        f"• <b>Last Ping:</b> <code>{ago}</code>"
    )
    if s["last_msg"]: txt += f"\n\n<blockquote>{html.escape(s['last_msg'])}</blockquote>"
    if s["err"]: txt += f"\n⚠️ <code>{html.escape(s['err'])}</code>"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛑 Stop" if s["running"] else "▶️ Start", callback_data="hx_stop" if s["running"] else "hx_start", style="danger" if s["running"] else "success"),
         InlineKeyboardButton(text="🔄 Refresh", callback_data="hx_stat", style="primary")],
        [InlineKeyboardButton(text=f"✨ Rare: {'Pause' if s['pause_rare'] else 'Auto-Catch'}", callback_data="hx_rare", style="primary"),
         InlineKeyboardButton(text="🧹 Reset Stats", callback_data="hx_reset", style="danger")],
    ])
    return txt, kb


@router.message(Command("hexa", "hexastop", "hexastat", prefix="/!"))
async def hexa_cmds(message: Message):
    if not _is_owner(message.from_user.id): return await message.reply("💢 Owner ID only!", parse_mode="HTML")
    cmd = message.text.split()[0].lstrip("/!").split("@")[0].lower()
    f = _get_farmer(message.bot)
    if cmd == "hexa":
        try: await f.start(owner_id=message.from_user.id)
        except Exception as e: return await message.reply(f"❌ Failed: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    elif cmd == "hexastop": await f.stop()
    txt, kb = _ui(f)
    await message.reply(txt, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("hx_"))
async def hexa_cb(query: CallbackQuery):
    if not _is_owner(query.from_user.id): return await query.answer("❌ Owner ID only!", show_alert=True)
    act, f = query.data.split("_", 1)[1], _get_farmer(query.bot)
    if act == "start":
        try: await f.start(owner_id=query.from_user.id)
        except Exception as e: return await query.answer(str(e)[:180], show_alert=True)
    elif act == "stop": await f.stop()
    elif act == "rare": f.st["pause_rare"] = not f.st["pause_rare"]
    elif act == "reset": f.st.update({"wins": 0, "losses": 0, "hunts": 0, "daily": 0, "rares": 0, "caught": 0, "pd": 0, "err": ""})
    txt, kb = _ui(f)
    try: await query.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest: pass
    await query.answer()