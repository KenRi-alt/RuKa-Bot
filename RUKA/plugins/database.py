import gzip
import html
import json
import time
import asyncio
from io import BytesIO
from datetime import datetime, timezone

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    Message,
    CallbackQuery,
    BufferedInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from RUKA import CONFIG
import RUKA.utils.db as db_mod

router = Router()

_PENDING_RESTORES: dict[str, dict] = {}
_KEEPALIVE_TASK: asyncio.Task | None = None
_AUTOBACKUP_TASK: asyncio.Task | None = None


def _is_owner(uid: int | None) -> bool:
    return bool(uid and uid in (CONFIG.OWNER_LIST or []))


def _cmd(message: Message) -> str:
    return (message.text or "").split()[0].lstrip("/!").split("@")[0].lower()


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024**2:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024**2):.2f} MB"


async def _acquire_awake(status_msg: Message | None = None, attempts: int = 3):
    """Wakes a sleeping free-tier PostgreSQL instance cleanly with retries."""
    last_err = None
    for i in range(1, attempts + 1):
        try:
            pool = await db_mod.get_pool()
            async with pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
            return pool
        except Exception as e:
            last_err = e
            if db_mod._POOL is not None:
                try:
                    await db_mod._POOL.close()
                except Exception:
                    pass
                db_mod._POOL = None
            if status_msg and i < attempts:
                try:
                    await status_msg.edit_text(
                        f"🌙 <i>Database is waking up from sleep... (attempt {i + 1}/{attempts})</i>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            await asyncio.sleep(2.0 * i)
    raise last_err


async def _keepalive_loop():
    while True:
        await asyncio.sleep(240)
        try:
            pool = await db_mod.get_pool()
            async with pool.acquire() as c:
                await c.fetchval("SELECT 1")
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def _autobackup_loop(bot, interval_sec: int):
    while True:
        await asyncio.sleep(interval_sec)
        if not CONFIG.LOGS_CHANNEL:
            continue
        try:
            raw, fname, t_cnt, rows_tot, elapsed = await _export_json(force_gz=True)
            cap = (
                f"🤖 <b>Scheduled Auto-Backup</b>\n"
                f"• <b>Tables:</b> <code>{t_cnt}</code> • <b>Rows:</b> <code>{rows_tot:,}</code>\n"
                f"• <b>Size:</b> <code>{_fmt_bytes(len(raw))}</code> • <b>Time:</b> <code>{elapsed}s</code>"
            )
            await bot.send_document(
                CONFIG.LOGS_CHANNEL,
                document=BufferedInputFile(raw, filename=fname),
                caption=cap,
                parse_mode="HTML",
            )
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def _export_json(only_table: str = None, force_gz: bool = False, status_msg: Message = None) -> tuple[bytes, str, int, int, float]:
    t0 = time.time()
    pool = await _acquire_awake(status_msg)
    backup_data: dict = {}
    total_rows = 0

    async with pool.acquire() as conn:
        tables = [
            t["tablename"]
            for t in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        ]
        if only_table:
            if only_table not in tables:
                raise ValueError(f"Table '{only_table}' not found")
            tables = [only_table]

        for tname in tables:
            rows = await conn.fetch(f'SELECT * FROM "{tname}"')
            clean_rows = []
            for r in rows:
                item = {}
                for k, v in dict(r).items():
                    if isinstance(v, (int, float, bool, str, type(None))):
                        item[k] = v
                    elif isinstance(v, datetime):
                        item[k] = v.isoformat()
                    else:
                        item[k] = str(v)
                clean_rows.append(item)
            backup_data[tname] = clean_rows
            total_rows += len(clean_rows)

    raw = json.dumps(backup_data, indent=2, ensure_ascii=False).encode("utf-8")
    tag = f"_{only_table}" if only_table else ""
    fname = f"ruka_backup{tag}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}.json"
    if force_gz or len(raw) > 45 * 1024 * 1024:
        raw = gzip.compress(raw)
        fname += ".gz"

    return raw, fname, len(tables), total_rows, round(time.time() - t0, 2)


# ==============================================================================
# 1. /backup (Sends File ONLY to LOGS_CHANNEL, Confirms Here)
# ==============================================================================
async def _run_backup(message: Message, actor=None, only_table: str = None, force_gz: bool = False):
    if not CONFIG.LOGS_CHANNEL:
        return await message.reply("❌ <code>LOGS_CHANNEL</code> is not configured in your environment variables!", parse_mode="HTML")

    who = actor or message.from_user
    msg = await message.reply("⏳ <i>Waking database &amp; exporting backup...</i>", parse_mode="HTML")
    try:
        raw, fname, t_cnt, total_rows, elapsed = await _export_json(only_table=only_table, force_gz=force_gz, status_msg=msg)
        size_str = _fmt_bytes(len(raw))
        cap = (
            f"📦 <b>Ruka Database Backup</b>\n"
            f"• <b>Tables:</b> <code>{t_cnt}</code> • <b>Rows:</b> <code>{total_rows:,}</code>\n"
            f"• <b>Size:</b> <code>{size_str}</code> • <b>Time:</b> <code>{elapsed}s</code>\n"
            f"• <b>Triggered by:</b> {html.escape(who.full_name)}"
        )

        await message.bot.send_document(
            CONFIG.LOGS_CHANNEL,
            document=BufferedInputFile(raw, filename=fname),
            caption=cap,
            parse_mode="HTML",
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📊 DB Info", callback_data="db_info", style="primary"),
            InlineKeyboardButton(text="🔄 Backup Again", callback_data="db_rebackup", style="success"),
        ]])
        await msg.edit_text(
            f"✅ <b>Backup Complete!</b>\n"
            f"• <b>Delivered To:</b> Log Channel (<code>{CONFIG.LOGS_CHANNEL}</code>)\n"
            f"• <b>File:</b> <code>{fname}</code> (<code>{size_str}</code>)\n"
            f"• <b>Exported:</b> <code>{t_cnt}</code> tables, <code>{total_rows:,}</code> rows in <code>{elapsed}s</code>",
            reply_markup=kb,
            parse_mode="HTML",
        )
    except Exception as e:
        await msg.edit_text(f"❌ <b>Backup failed:</b>\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")


@router.message(Command("backup", prefix="/!"))
async def backup_postgres(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    args = message.text.split()[1:]
    force_gz = any(a.lower() in ("gz", "gzip", "-gz") for a in args)
    only_tbl = next((a for a in args if a.lower() not in ("gz", "gzip", "-gz")), None)
    await _run_backup(message, only_table=only_tbl, force_gz=force_gz)


@router.message(Command("autobackup", prefix="/!"))
async def autobackup_cmd(message: Message):
    global _AUTOBACKUP_TASK
    if not _is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    p = message.text.split()
    arg = p[1].lower() if len(p) > 1 else ""
    if arg in ("daily", "24h", "on", "12h"):
        sec = 43200 if arg == "12h" else 86400
        if _AUTOBACKUP_TASK and not _AUTOBACKUP_TASK.done():
            _AUTOBACKUP_TASK.cancel()
        _AUTOBACKUP_TASK = asyncio.create_task(_autobackup_loop(message.bot, sec))
        await db_mod.set_bot_config("autobackup_sec", str(sec))
        return await message.reply(f"🤖 <b>Auto-Backup ON:</b> Every <code>{sec // 3600}h</code> to Log Channel (<code>.json.gz</code>)!", parse_mode="HTML")
    if arg == "off":
        if _AUTOBACKUP_TASK and not _AUTOBACKUP_TASK.done():
            _AUTOBACKUP_TASK.cancel()
        await db_mod.set_bot_config("autobackup_sec", None)
        return await message.reply("🔕 <b>Auto-Backup OFF</b>.", parse_mode="HTML")
    state = "ON" if (_AUTOBACKUP_TASK and not _AUTOBACKUP_TASK.done()) else "OFF"
    await message.reply(f"🤖 Auto-Backup is <b>{state}</b>. Usage: <code>/autobackup daily | 12h | off</code>", parse_mode="HTML")


# ==============================================================================
# 2. /restore (Reply to .json or .json.gz Backup File)
# ==============================================================================
@router.message(Command("restore", prefix="/!"))
async def restore_postgres(message: Message):
    if not _is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    doc = message.reply_to_message.document if message.reply_to_message else None
    if not doc or not (doc.file_name or "").endswith((".json", ".json.gz")):
        return await message.reply("📦 Reply to a <code>.json</code> or <code>.json.gz</code> backup file with <code>/restore</code>!", parse_mode="HTML")

    msg = await message.reply("⏳ <i>Downloading &amp; validating backup...</i>", parse_mode="HTML")
    try:
        f = await message.bot.get_file(doc.file_id)
        buf = BytesIO()
        await message.bot.download_file(f.file_path, buf)
        raw = buf.getvalue()
        if (doc.file_name or "").endswith(".gz"):
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid backup JSON structure")

        summary, total = [], 0
        for tname, rows in data.items():
            if not tname.startswith("_") and isinstance(rows, list):
                summary.append(f"• <code>{html.escape(tname)}</code>: <code>{len(rows):,}</code> rows")
                total += len(rows)

        rid = str(message.message_id)
        _PENDING_RESTORES[rid] = {"uid": message.from_user.id, "data": data}
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⚠️ Confirm Merge Restore", callback_data=f"db_rest_go_{rid}", style="danger"),
            InlineKeyboardButton(text="❌ Cancel", callback_data=f"db_rest_no_{rid}", style="primary"),
        ]])
        await msg.edit_text(
            f"📦 <b>Backup Preview</b> (<code>{total:,}</code> total rows)\n\n"
            f"<blockquote expandable>{chr(10).join(summary) or 'No tables'}</blockquote>\n\n"
            f"<i>Inserts missing rows safely (<code>ON CONFLICT DO NOTHING</code>).</i>",
            reply_markup=kb,
            parse_mode="HTML",
        )
    except Exception as e:
        await msg.edit_text(f"❌ <b>Invalid backup file:</b> <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 3. /dbinfo, /dbwake, /vacuum, /dbkeepalive
# ==============================================================================
async def _build_db_info() -> str:
    t0 = time.time()
    pool = await _acquire_awake()
    wake_ms = round((time.time() - t0) * 1000, 1)
    async with pool.acquire() as c:
        ver = (await c.fetchval("SELECT version()")).split(",")[0]
        pretty_sz = await c.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
        hit_ratio = await c.fetchval(
            "SELECT COALESCE(ROUND(100.0 * blks_hit / NULLIF(blks_hit + blks_read, 0), 1), 100.0) "
            "FROM pg_stat_database WHERE datname = current_database()"
        )
        dead_tot = await c.fetchval("SELECT COALESCE(SUM(n_dead_tup), 0) FROM pg_stat_user_tables")
        tables = await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        t_lines, total_rows = [], 0
        for t in tables:
            tn = t["tablename"]
            cnt = await c.fetchval(f'SELECT COUNT(*) FROM "{tn}"')
            sz = await c.fetchval(f"SELECT pg_size_pretty(pg_total_relation_size('\"{tn}\"'))")
            total_rows += cnt
            t_lines.append(f"• <code>{tn}</code>: <code>{cnt:,}</code> rows (<i>{sz}</i>)")

    ka_state = "ON 💓 (4m)" if (_KEEPALIVE_TASK and not _KEEPALIVE_TASK.done()) else "OFF 🌙"
    ab_state = "ON 🤖" if (_AUTOBACKUP_TASK and not _AUTOBACKUP_TASK.done()) else "OFF"
    return (
        f"🗄️ <b>PostgreSQL Telemetry</b>\n\n"
        f"• <b>Engine:</b> <code>{html.escape(ver)}</code>\n"
        f"• <b>Ping:</b> <code>{wake_ms}ms</code> • <b>Size:</b> <code>{pretty_sz}</code> • <b>Cache Hit:</b> <code>{hit_ratio}%</code>\n"
        f"• <b>Total Rows:</b> <code>{total_rows:,}</code> across <code>{len(tables)}</code> tables (<i>Dead tuples: {dead_tot:,}</i>)\n"
        f"• <b>Keep-Alive:</b> <code>{ka_state}</code> • <b>Auto-Backup:</b> <code>{ab_state}</code>\n\n"
        f"<blockquote expandable>{chr(10).join(t_lines)}</blockquote>"
    )


@router.message(Command("dbinfo", "tables", "dbwake", "vacuum", "dbkeepalive", prefix="/!"))
async def db_tools(message: Message):
    global _KEEPALIVE_TASK
    if not _is_owner(message.from_user.id):
        return await message.reply("💢 Owner only!", parse_mode="HTML")
    cmd = _cmd(message)

    if cmd == "dbwake":
        msg = await message.reply("🌙 <i>Pinging database...</i>", parse_mode="HTML")
        t0 = time.time()
        try:
            await _acquire_awake(msg)
            return await msg.edit_text(f"✅ <b>Database is Awake!</b> Response: <code>{round((time.time() - t0) * 1000, 1)}ms</code>", parse_mode="HTML")
        except Exception as e:
            return await msg.edit_text(f"❌ <b>DB Wake Failed:</b> <code>{html.escape(str(e))}</code>", parse_mode="HTML")

    if cmd == "dbkeepalive":
        p = message.text.split()
        arg = p[1].lower() if len(p) > 1 else ""
        if arg == "on":
            if _KEEPALIVE_TASK is None or _KEEPALIVE_TASK.done():
                _KEEPALIVE_TASK = asyncio.create_task(_keepalive_loop())
            return await message.reply("💓 <b>DB Keep-Alive ON</b> (4m ping—turn OFF when idle to save free-tier hours!).", parse_mode="HTML")
        if arg == "off":
            if _KEEPALIVE_TASK and not _KEEPALIVE_TASK.done():
                _KEEPALIVE_TASK.cancel()
            return await message.reply("🌙 <b>DB Keep-Alive OFF</b> — DB can sleep when idle.", parse_mode="HTML")
        state = "ON" if (_KEEPALIVE_TASK and not _KEEPALIVE_TASK.done()) else "OFF"
        return await message.reply(f"🗄️ DB Keep-Alive is <b>{state}</b>. Usage: <code>/dbkeepalive on|off</code>", parse_mode="HTML")

    if cmd == "vacuum":
        msg = await message.reply("🧹 <i>Waking DB &amp; running maintenance...</i>", parse_mode="HTML")
        try:
            pool = await _acquire_awake(msg)
            now = time.time()
            async with pool.acquire() as c:
                r1 = await c.execute("DELETE FROM username_cache WHERE updated_at < $1", now - 90 * 86400)
                r2 = await c.execute("DELETE FROM afk_users WHERE since < $1", now - 30 * 86400)
                r3 = await c.execute("DELETE FROM user_stats WHERE user_id <= 0 OR user_id IN (777000,1087968824,136817688)")
                try:
                    await c.execute("VACUUM ANALYZE")
                    v_mode = "VACUUM ANALYZE ✅"
                except Exception:
                    await c.execute("ANALYZE")
                    v_mode = "ANALYZE ✅"
            return await msg.edit_text(
                f"🧹 <b>DB Maintenance Complete!</b>\n"
                f"• Stale usernames: <code>{r1}</code>\n"
                f"• Stale AFKs: <code>{r2}</code> • Fake IDs: <code>{r3}</code>\n"
                f"• Optimizer: <code>{v_mode}</code>",
                parse_mode="HTML",
            )
        except Exception as e:
            return await msg.edit_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode="HTML")

    msg = await message.reply("⏳ <i>Inspecting database...</i>", parse_mode="HTML")
    try:
        txt = await _build_db_info()
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📦 Backup to Logs", callback_data="db_rebackup", style="success"),
            InlineKeyboardButton(text="🔄 Refresh", callback_data="db_info", style="primary"),
        ]])
        await msg.edit_text(txt, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        await msg.edit_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode="HTML")


# ==============================================================================
# 4. DATABASE CALLBACKS
# ==============================================================================
@router.callback_query(F.data.startswith("db_"))
async def db_callbacks(query: CallbackQuery):
    if not _is_owner(query.from_user.id):
        return await query.answer("❌ Owner only!", show_alert=True)
    d = query.data

    if d == "db_info":
        try:
            txt = await _build_db_info()
            await query.message.edit_text(txt, reply_markup=query.message.reply_markup, parse_mode="HTML")
        except TelegramBadRequest:
            pass
        except Exception as e:
            return await query.answer(str(e)[:180], show_alert=True)
        return await query.answer("🔄 Refreshed!")

    if d == "db_rebackup":
        await query.answer("📦 Exporting to Log Channel...")
        return await _run_backup(query.message, actor=query.from_user)

    if d.startswith("db_rest_"):
        _, _, act, rid = d.split("_", 3)
        job = _PENDING_RESTORES.pop(rid, None)
        if not job:
            return await query.answer("⌛ Restore request expired!", show_alert=True)
        if act == "no":
            await query.message.edit_text("❌ Restore cancelled.", parse_mode="HTML")
            return await query.answer()

        await query.message.edit_text("⏳ <i>Restoring records into PostgreSQL...</i>", parse_mode="HTML")
        try:
            pool = await _acquire_awake(query.message)
            inserted = 0
            async with pool.acquire() as conn:
                valid_tables = {
                    r["tablename"]
                    for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                }
                for tname, rows in job["data"].items():
                    if tname not in valid_tables or not isinstance(rows, list) or not rows:
                        continue
                    col_rows = await conn.fetch(
                        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='public' AND table_name=$1",
                        tname,
                    )
                    col_types = {r["column_name"]: r["data_type"] for r in col_rows}
                    for row in rows:
                        cols = [k for k in row.keys() if k in col_types]
                        if not cols:
                            continue
                        vals = []
                        for k in cols:
                            v = row[k]
                            if "timestamp" in col_types[k] and isinstance(v, str):
                                try:
                                    v = datetime.fromisoformat(v)
                                except Exception:
                                    pass
                            vals.append(v)
                        col_sql = ", ".join(f'"{c}"' for c in cols)
                        ph_sql = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
                        res = await conn.execute(
                            f'INSERT INTO "{tname}" ({col_sql}) VALUES ({ph_sql}) ON CONFLICT DO NOTHING',
                            *vals,
                        )
                        if res.endswith("1"):
                            inserted += 1
            await query.message.edit_text(
                f"✅ <b>Restore Complete!</b>\n• Newly inserted rows: <code>{inserted:,}</code>",
                parse_mode="HTML",
            )
        except Exception as e:
            await query.message.edit_text(f"❌ <b>Restore failed:</b> <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        return await query.answer()