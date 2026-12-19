import time
import asyncio
import urllib.parse
from collections import OrderedDict
import asyncpg
from RUKA import CONFIG

_POOL = None
_POOL_LOCK = asyncio.Lock()
_CACHE: OrderedDict[str, tuple[float, object]] = OrderedDict()
_CACHE_TTL = 600.0

SYSTEM_FAKE_IDS = {777000, 1087968824, 136817688}

_CHAT_COLS = {
    "captcha", "welcome", "antilink", "nightmode", "antiraid", "cleanservice",
    "cleancommand", "warn_limit", "flood_limit", "warn_mode", "flood_mode",
    "bl_mode", "reports_on", "captcha_mode", "auto_approve", "flood_timer",
    "clear_flood", "warn_time", "captcha_time", "captcha_kick", "goodbye",
    "clean_welcome", "last_welcome_id", "private_rules", "lock_warns",
    "bl_delete", "antichannel", "antiscam", "auto_raid_thresh", "raid_until",
    "disable_del", "log_cats", "welcome_media", "goodbye_text", "goodbye_media",
}


def _cget(key: str):
    item = _CACHE.get(key)
    if item and (time.time() - item[0]) < _CACHE_TTL:
        _CACHE.move_to_end(key)
        val = item[1]
        return True, (val.copy() if isinstance(val, (dict, set, list)) else val)
    return False, None


def _cset(key: str, val):
    stored = val.copy() if isinstance(val, (dict, set, list)) else val
    _CACHE[key] = (time.time(), stored)
    _CACHE.move_to_end(key)
    while len(_CACHE) > 2000:
        _CACHE.popitem(last=False)
    return val.copy() if isinstance(val, (dict, set, list)) else val


def _cdel(*keys: str):
    for k in keys:
        _CACHE.pop(k, None)


def is_real_user_id(uid: int | None) -> bool:
    return bool(uid and uid > 0 and uid not in SYSTEM_FAKE_IDS)


def is_real_user(user) -> bool:
    return bool(user and not getattr(user, "is_bot", False) and is_real_user_id(getattr(user, "id", None)))


def _clean_db_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("postgres", "postgresql"):
        raise ValueError("DB_URL must use postgres:// or postgresql://")
    qs = urllib.parse.parse_qs(parsed.query)
    valid_ssl = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
    if "sslmode" in qs and qs["sslmode"][0] not in valid_ssl:
        qs["sslmode"] = ["require"]
    return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True)))


async def _init_schema(conn):
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_config (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS bot_staff (user_id BIGINT PRIMARY KEY, role TEXT);
        CREATE TABLE IF NOT EXISTS global_bans (user_id BIGINT PRIMARY KEY, reason TEXT DEFAULT 'Global Ban');
        CREATE TABLE IF NOT EXISTS bot_bans (user_id BIGINT PRIMARY KEY, reason TEXT DEFAULT 'Banned from bot');

        CREATE TABLE IF NOT EXISTS username_cache (
            username TEXT PRIMARY KEY, user_id BIGINT, full_name TEXT, updated_at DOUBLE PRECISION
        );
        CREATE TABLE IF NOT EXISTS user_directory (
            user_id BIGINT PRIMARY KEY, username TEXT, full_name TEXT,
            first_name TEXT, last_seen DOUBLE PRECISION
        );
        CREATE TABLE IF NOT EXISTS chat_directory (
            chat_id BIGINT PRIMARY KEY, title TEXT, chat_type TEXT,
            member_count INTEGER DEFAULT 0, updated_at DOUBLE PRECISION
        );
        CREATE TABLE IF NOT EXISTS chat_activity (
            chat_id BIGINT, user_id BIGINT, msg_count INTEGER DEFAULT 0,
            day_count INTEGER DEFAULT 0, day_key TEXT DEFAULT '',
            updated_at DOUBLE PRECISION, PRIMARY KEY (chat_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS reminders (
            id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT,
            text TEXT, fire_at DOUBLE PRECISION, repeat_sec INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS chat_settings (
            chat_id BIGINT PRIMARY KEY,
            captcha BOOLEAN DEFAULT FALSE, welcome BOOLEAN DEFAULT TRUE,
            antilink BOOLEAN DEFAULT FALSE, nightmode BOOLEAN DEFAULT FALSE,
            antiraid BOOLEAN DEFAULT FALSE, cleanservice BOOLEAN DEFAULT FALSE,
            cleancommand BOOLEAN DEFAULT FALSE, warn_limit INTEGER DEFAULT 3,
            flood_limit INTEGER DEFAULT 0, warn_mode TEXT DEFAULT 'ban',
            flood_mode TEXT DEFAULT 'mute', bl_mode TEXT DEFAULT 'del',
            reports_on BOOLEAN DEFAULT TRUE, captcha_mode TEXT DEFAULT 'button',
            auto_approve BOOLEAN DEFAULT FALSE, flood_timer INTEGER DEFAULT 5,
            clear_flood BOOLEAN DEFAULT TRUE, warn_time INTEGER DEFAULT 0,
            captcha_time INTEGER DEFAULT 120, captcha_kick BOOLEAN DEFAULT TRUE,
            goodbye BOOLEAN DEFAULT FALSE, clean_welcome BOOLEAN DEFAULT TRUE,
            last_welcome_id BIGINT DEFAULT NULL, private_rules BOOLEAN DEFAULT FALSE,
            lock_warns BOOLEAN DEFAULT FALSE, bl_delete BOOLEAN DEFAULT TRUE,
            antichannel BOOLEAN DEFAULT FALSE, antiscam BOOLEAN DEFAULT FALSE,
            auto_raid_thresh INTEGER DEFAULT 0, raid_until DOUBLE PRECISION DEFAULT 0,
            disable_del BOOLEAN DEFAULT FALSE, log_cats TEXT DEFAULT 'all',
            welcome_media TEXT DEFAULT NULL, goodbye_text TEXT DEFAULT NULL,
            goodbye_media TEXT DEFAULT NULL
        );
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS antiraid BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS cleanservice BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS cleancommand BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS warn_limit INTEGER DEFAULT 3;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS flood_limit INTEGER DEFAULT 0;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS warn_mode TEXT DEFAULT 'ban';
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS flood_mode TEXT DEFAULT 'mute';
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS bl_mode TEXT DEFAULT 'del';
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS reports_on BOOLEAN DEFAULT TRUE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS captcha_mode TEXT DEFAULT 'button';
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS auto_approve BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS flood_timer INTEGER DEFAULT 5;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS clear_flood BOOLEAN DEFAULT TRUE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS warn_time INTEGER DEFAULT 0;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS captcha_time INTEGER DEFAULT 120;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS captcha_kick BOOLEAN DEFAULT TRUE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS goodbye BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS clean_welcome BOOLEAN DEFAULT TRUE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS last_welcome_id BIGINT DEFAULT NULL;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS private_rules BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS lock_warns BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS bl_delete BOOLEAN DEFAULT TRUE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS antichannel BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS antiscam BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS auto_raid_thresh INTEGER DEFAULT 0;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS raid_until DOUBLE PRECISION DEFAULT 0;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS disable_del BOOLEAN DEFAULT FALSE;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS log_cats TEXT DEFAULT 'all';
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS welcome_media TEXT DEFAULT NULL;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS goodbye_text TEXT DEFAULT NULL;
        ALTER TABLE chat_settings ADD COLUMN IF NOT EXISTS goodbye_media TEXT DEFAULT NULL;

        CREATE TABLE IF NOT EXISTS chat_filters (
            chat_id BIGINT, keyword TEXT, reply TEXT,
            media_type TEXT DEFAULT NULL, file_id TEXT DEFAULT NULL,
            PRIMARY KEY (chat_id, keyword)
        );
        ALTER TABLE chat_filters ADD COLUMN IF NOT EXISTS media_type TEXT DEFAULT NULL;
        ALTER TABLE chat_filters ADD COLUMN IF NOT EXISTS file_id TEXT DEFAULT NULL;

        CREATE TABLE IF NOT EXISTS chat_locks (chat_id BIGINT, lock_type TEXT, PRIMARY KEY (chat_id, lock_type));
        CREATE TABLE IF NOT EXISTS chat_allowlist (chat_id BIGINT, item TEXT, PRIMARY KEY (chat_id, item));
        CREATE TABLE IF NOT EXISTS chat_blacklists (chat_id BIGINT, word TEXT, reason TEXT DEFAULT NULL, PRIMARY KEY (chat_id, word));
        ALTER TABLE chat_blacklists ADD COLUMN IF NOT EXISTS reason TEXT DEFAULT NULL;

        CREATE TABLE IF NOT EXISTS chat_warns (chat_id BIGINT, user_id BIGINT, count INTEGER DEFAULT 0, PRIMARY KEY (chat_id, user_id));
        CREATE TABLE IF NOT EXISTS warn_logs (
            id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT,
            admin_id BIGINT, reason TEXT, created_at DOUBLE PRECISION
        );
        CREATE TABLE IF NOT EXISTS chat_rules (chat_id BIGINT PRIMARY KEY, rules TEXT);
        CREATE TABLE IF NOT EXISTS chat_notes (
            chat_id BIGINT, note_name TEXT, content TEXT,
            media_type TEXT DEFAULT NULL, file_id TEXT DEFAULT NULL,
            PRIMARY KEY (chat_id, note_name)
        );
        ALTER TABLE chat_notes ADD COLUMN IF NOT EXISTS media_type TEXT DEFAULT NULL;
        ALTER TABLE chat_notes ADD COLUMN IF NOT EXISTS file_id TEXT DEFAULT NULL;

        CREATE TABLE IF NOT EXISTS approved_users (chat_id BIGINT, user_id BIGINT, PRIMARY KEY (chat_id, user_id));
        CREATE TABLE IF NOT EXISTS disabled_cmds (chat_id BIGINT, cmd TEXT, PRIMARY KEY (chat_id, cmd));
        CREATE TABLE IF NOT EXISTS log_channels (chat_id BIGINT PRIMARY KEY, log_id BIGINT);
        CREATE TABLE IF NOT EXISTS user_connections (user_id BIGINT PRIMARY KEY, chat_id BIGINT, last_chat_id BIGINT);
        CREATE TABLE IF NOT EXISTS afk_users (user_id BIGINT PRIMARY KEY, since DOUBLE PRECISION, reason TEXT);
        CREATE TABLE IF NOT EXISTS federations (
            fed_id TEXT PRIMARY KEY, fed_name TEXT, owner_id BIGINT,
            log_id BIGINT DEFAULT NULL, quiet BOOLEAN DEFAULT FALSE
        );
        ALTER TABLE federations ADD COLUMN IF NOT EXISTS log_id BIGINT DEFAULT NULL;
        ALTER TABLE federations ADD COLUMN IF NOT EXISTS quiet BOOLEAN DEFAULT FALSE;
        CREATE TABLE IF NOT EXISTS fed_admins (fed_id TEXT, user_id BIGINT, PRIMARY KEY (fed_id, user_id));
        CREATE TABLE IF NOT EXISTS fed_subs (fed_id TEXT, sub_fed_id TEXT, PRIMARY KEY (fed_id, sub_fed_id));
        CREATE TABLE IF NOT EXISTS fed_chats (chat_id BIGINT PRIMARY KEY, fed_id TEXT);
        CREATE TABLE IF NOT EXISTS fed_bans (fed_id TEXT, user_id BIGINT, reason TEXT, PRIMARY KEY (fed_id, user_id));

        CREATE TABLE IF NOT EXISTS marriage_data (user_id BIGINT PRIMARY KEY, partner_id BIGINT, marriage_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS family_data (user_id BIGINT, relative_id BIGINT, relation_type TEXT, PRIMARY KEY (user_id, relative_id));
        CREATE TABLE IF NOT EXISTS user_profile (user_id BIGINT PRIMARY KEY, gender TEXT DEFAULT 'Not Set', bio TEXT DEFAULT 'No bio set.');
        CREATE TABLE IF NOT EXISTS user_stats (
            user_id BIGINT PRIMARY KEY, gems INTEGER DEFAULT 100, xp INTEGER DEFAULT 0,
            last_daily DOUBLE PRECISION DEFAULT 0, last_date DOUBLE PRECISION DEFAULT 0,
            rep INTEGER DEFAULT 0, last_rep DOUBLE PRECISION DEFAULT 0,
            wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0,
            heir_id BIGINT DEFAULT NULL, ko_until DOUBLE PRECISION DEFAULT 0
        );
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS gems INTEGER DEFAULT 100;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS last_daily DOUBLE PRECISION DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS last_date DOUBLE PRECISION DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS rep INTEGER DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS last_rep DOUBLE PRECISION DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS wins INTEGER DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS losses INTEGER DEFAULT 0;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS heir_id BIGINT DEFAULT NULL;
        ALTER TABLE user_stats ADD COLUMN IF NOT EXISTS ko_until DOUBLE PRECISION DEFAULT 0;
        CREATE TABLE IF NOT EXISTS user_inventory (user_id BIGINT, item_key TEXT, qty INTEGER DEFAULT 1, PRIMARY KEY (user_id, item_key));

        CREATE INDEX IF NOT EXISTS idx_warn_logs_cu ON warn_logs(chat_id, user_id);
        CREATE INDEX IF NOT EXISTS idx_marriage_partner ON marriage_data(partner_id);
        CREATE INDEX IF NOT EXISTS idx_family_rel ON family_data(relative_id);
        CREATE INDEX IF NOT EXISTS idx_fed_bans_uid ON fed_bans(user_id);
        CREATE INDEX IF NOT EXISTS idx_chat_act_cu ON chat_activity(chat_id, user_id);
        CREATE INDEX IF NOT EXISTS idx_reminders_fire ON reminders(fire_at);
    """)

    if not await conn.fetchval("SELECT value FROM bot_config WHERE key='schema_clean_v2'"):
        await conn.execute("""
            DELETE FROM user_stats WHERE user_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM user_profile WHERE user_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM user_inventory WHERE user_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM marriage_data WHERE user_id <= 0 OR partner_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM family_data WHERE user_id <= 0 OR relative_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM afk_users WHERE user_id <= 0 OR user_id IN (777000, 1087968824, 136817688);
            DELETE FROM chat_settings WHERE chat_id >= 0;
            INSERT INTO bot_config VALUES ('schema_clean_v2', '1') ON CONFLICT (key) DO UPDATE SET value='1';
        """)


async def get_pool():
    global _POOL
    if _POOL is not None:
        return _POOL
    async with _POOL_LOCK:
        if _POOL is None:
            pool = await asyncpg.create_pool(
                _clean_db_url(CONFIG.DB_URL),
                min_size=1,
                max_size=8,
                timeout=30,
                command_timeout=30,
                statement_cache_size=0,  # Required for PgBouncer / Layerbase / Neon poolers
                max_inactive_connection_lifetime=120,
            )
            async with pool.acquire() as conn:
                await _init_schema(conn)
            _POOL = pool
    return _POOL


async def _run(fn):
    global _POOL
    for attempt in range(2):
        try:
            pool = await get_pool()
            async with pool.acquire() as conn:
                return await fn(conn)
        except (asyncpg.ConnectionDoesNotExistError, asyncpg.InterfaceError, OSError):
            if attempt == 0:
                async with _POOL_LOCK:
                    if _POOL is not None:
                        try: await _POOL.close()
                        except Exception: pass
                        _POOL = None
                continue
            raise


# --- User & Chat Directories ---
async def cache_user(user):
    if not is_real_user(user): return
    now = time.time()
    uname = user.username.lower() if getattr(user, "username", None) else None
    fname = user.full_name or user.first_name or str(user.id)
    first = user.first_name or fname
    async def _op(c):
        async with c.transaction():
            await c.execute(
                "INSERT INTO user_directory VALUES ($1,$2,$3,$4,$5) ON CONFLICT (user_id) "
                "DO UPDATE SET username=COALESCE($2, user_directory.username), full_name=$3, first_name=$4, last_seen=$5",
                user.id, uname, fname, first, now,
            )
            if uname:
                await c.execute(
                    "INSERT INTO username_cache VALUES ($1,$2,$3,$4) ON CONFLICT (username) DO UPDATE SET user_id=$2, full_name=$3, updated_at=$4",
                    uname, user.id, fname, now,
                )
    await _run(_op)
    _cset(f"uname:{user.id}", fname)

async def get_user_display_name(uid: int) -> str | None:
    if not is_real_user_id(uid): return None
    hit, val = _cget(f"uname:{uid}")
    if hit: return val
    v = await _run(lambda c: c.fetchval("SELECT full_name FROM user_directory WHERE user_id=$1", uid))
    return _cset(f"uname:{uid}", v) if v else None

async def cache_chat(chat, member_count: int = 0):
    if not chat or chat.id >= 0 or getattr(chat, "type", "") not in ("group", "supergroup"): return
    await _run(lambda c: c.execute(
        "INSERT INTO chat_directory VALUES ($1,$2,$3,$4,$5) ON CONFLICT (chat_id) "
        "DO UPDATE SET title=$2, chat_type=$3, member_count=GREATEST($4, chat_directory.member_count), updated_at=$5",
        chat.id, chat.title or str(chat.id), chat.type, member_count, time.time(),
    ))

async def resolve_username(username: str) -> tuple[int, str] | None:
    key = username.lstrip("@").lower()
    async def _op(c):
        r = await c.fetchrow("SELECT user_id, full_name FROM username_cache WHERE username=$1", key)
        if not r: r = await c.fetchrow("SELECT user_id, full_name FROM user_directory WHERE username=$1", key)
        return (r["user_id"], r["full_name"]) if r else None
    return await _run(_op)


# --- Bot Config / Staff / Bans ---
async def set_bot_config(key: str, value: str | None):
    async def _op(c):
        if value is None: await c.execute("DELETE FROM bot_config WHERE key=$1", key)
        else: await c.execute("INSERT INTO bot_config VALUES ($1,$2) ON CONFLICT (key) DO UPDATE SET value=$2", key, value)
    await _run(_op)
    _cset(f"cfg:{key}", value)

async def get_bot_config(key: str, default: str = None) -> str | None:
    hit, val = _cget(f"cfg:{key}")
    if hit: return val if val is not None else default
    v = await _run(lambda c: c.fetchval("SELECT value FROM bot_config WHERE key=$1", key))
    _cset(f"cfg:{key}", v)
    return v if v is not None else default

async def set_staff(uid: int, role: str | None):
    async def _op(c):
        if role is None: await c.execute("DELETE FROM bot_staff WHERE user_id=$1", uid)
        else: await c.execute("INSERT INTO bot_staff VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET role=$2", uid, role)
    await _run(_op); _cdel("staff")

async def get_all_staff() -> dict[int, str]:
    hit, val = _cget("staff")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT user_id, role FROM bot_staff"))
    return _cset("staff", {r["user_id"]: r["role"] for r in rows})

async def set_gban(uid: int, reason: str | None):
    async def _op(c):
        if reason is None: await c.execute("DELETE FROM global_bans WHERE user_id=$1", uid)
        else: await c.execute("INSERT INTO global_bans VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET reason=$2", uid, reason)
    await _run(_op); _cdel("gbans")

async def is_gbanned(uid: int) -> str | None:
    hit, val = _cget("gbans")
    if not hit:
        rows = await _run(lambda c: c.fetch("SELECT user_id, reason FROM global_bans"))
        val = _cset("gbans", {r["user_id"]: r["reason"] for r in rows})
    return val.get(uid)

async def get_all_gbans() -> list[dict]:
    return [dict(r) for r in await _run(lambda c: c.fetch("SELECT user_id, reason FROM global_bans"))]

async def set_botban(uid: int, reason: str | None):
    async def _op(c):
        if reason is None: await c.execute("DELETE FROM bot_bans WHERE user_id=$1", uid)
        else: await c.execute("INSERT INTO bot_bans VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET reason=$2", uid, reason)
    await _run(_op); _cdel("bbans")

async def is_botbanned(uid: int) -> str | None:
    hit, val = _cget("bbans")
    if not hit:
        rows = await _run(lambda c: c.fetch("SELECT user_id, reason FROM bot_bans"))
        val = _cset("bbans", {r["user_id"]: r["reason"] for r in rows})
    return val.get(uid)


# --- Chat Settings ---
async def get_chat_settings(chat_id: int) -> dict:
    hit, val = _cget(f"cset:{chat_id}")
    if hit: return val
    async def _op(c):
        row = await c.fetchrow("SELECT * FROM chat_settings WHERE chat_id=$1", chat_id)
        if not row and chat_id < 0:
            await c.execute("INSERT INTO chat_settings (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", chat_id)
            row = await c.fetchrow("SELECT * FROM chat_settings WHERE chat_id=$1", chat_id)
        return dict(row) if row else {}
    res = await _run(_op)
    return _cset(f"cset:{chat_id}", res) if res else {}

async def toggle_setting(chat_id: int, key: str) -> bool:
    if key not in _CHAT_COLS: raise ValueError(f"Invalid setting: {key}")
    await get_chat_settings(chat_id)
    val = await _run(lambda c: c.fetchval(f"UPDATE chat_settings SET {key} = NOT COALESCE({key}, FALSE) WHERE chat_id=$1 RETURNING {key}", chat_id))
    _cdel(f"cset:{chat_id}")
    return bool(val)

async def set_chat_field(chat_id: int, key: str, val):
    if key not in _CHAT_COLS: raise ValueError(f"Invalid setting: {key}")
    await get_chat_settings(chat_id)
    await _run(lambda c: c.execute(f"UPDATE chat_settings SET {key}=$1 WHERE chat_id=$2", val, chat_id))
    _cdel(f"cset:{chat_id}")

async def set_chat_num(chat_id: int, key: str, val: int): await set_chat_field(chat_id, key, val)


# --- Connections & AFK ---
async def set_connection(uid: int, cid: int | None):
    async def _op(c):
        if cid is None: await c.execute("UPDATE user_connections SET last_chat_id=chat_id, chat_id=NULL WHERE user_id=$1", uid)
        else:
            await c.execute(
                "INSERT INTO user_connections (user_id, chat_id, last_chat_id) VALUES ($1,$2,$2) "
                "ON CONFLICT (user_id) DO UPDATE SET last_chat_id=COALESCE(user_connections.chat_id, user_connections.last_chat_id), chat_id=$2",
                uid, cid,
            )
    await _run(_op)

async def get_connection(uid: int) -> dict:
    row = await _run(lambda c: c.fetchrow("SELECT chat_id, last_chat_id FROM user_connections WHERE user_id=$1", uid))
    return dict(row) if row else {"chat_id": None, "last_chat_id": None}

async def set_afk(uid: int, since: float | None, reason: str = ""):
    async def _op(c):
        if since is None: await c.execute("DELETE FROM afk_users WHERE user_id=$1", uid)
        else: await c.execute("INSERT INTO afk_users VALUES ($1,$2,$3) ON CONFLICT (user_id) DO UPDATE SET since=$2, reason=$3", uid, since, reason)
    await _run(_op); _cdel("afk_all")

async def get_afk_info(uid: int) -> tuple[float, str] | None:
    hit, val = _cget("afk_all")
    if not hit:
        rows = await _run(lambda c: c.fetch("SELECT user_id, since, reason FROM afk_users"))
        val = _cset("afk_all", {r["user_id"]: (r["since"], r["reason"]) for r in rows})
    return val.get(uid)

async def get_afk(uid: int) -> str | None:
    info = await get_afk_info(uid)
    return info[1] if info else None


# --- Filters, Locks, Allowlist, Blacklists ---
async def add_filter(chat_id: int, kw: str, reply: str, media_type: str = None, file_id: str = None):
    await _run(lambda c: c.execute(
        "INSERT INTO chat_filters VALUES ($1,$2,$3,$4,$5) ON CONFLICT (chat_id,keyword) DO UPDATE SET reply=$3, media_type=$4, file_id=$5",
        chat_id, kw.lower(), reply, media_type, file_id
    )); _cdel(f"filt:{chat_id}")

async def remove_filter(chat_id: int, kw: str):
    await _run(lambda c: c.execute("DELETE FROM chat_filters WHERE chat_id=$1 AND keyword=$2", chat_id, kw.lower()))
    _cdel(f"filt:{chat_id}")

async def get_filters_full(chat_id: int) -> dict[str, dict]:
    hit, val = _cget(f"filt:{chat_id}")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT keyword, reply, media_type, file_id FROM chat_filters WHERE chat_id=$1", chat_id))
    return _cset(f"filt:{chat_id}", {r["keyword"]: {"reply": r["reply"], "media_type": r["media_type"], "file_id": r["file_id"]} for r in rows})

async def get_filters(chat_id: int) -> dict[str, str]:
    return {k: v["reply"] for k, v in (await get_filters_full(chat_id)).items()}

async def set_lock(chat_id: int, lt: str, active: bool):
    async def _op(c):
        if active: await c.execute("INSERT INTO chat_locks VALUES ($1,$2) ON CONFLICT DO NOTHING", chat_id, lt.lower())
        else: await c.execute("DELETE FROM chat_locks WHERE chat_id=$1 AND lock_type=$2", chat_id, lt.lower())
    await _run(_op); _cdel(f"locks:{chat_id}")

async def get_locks(chat_id: int) -> set[str]:
    hit, val = _cget(f"locks:{chat_id}")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT lock_type FROM chat_locks WHERE chat_id=$1", chat_id))
    return _cset(f"locks:{chat_id}", {r["lock_type"] for r in rows})

async def set_allowlist(chat_id: int, item: str, active: bool):
    async def _op(c):
        if active: await c.execute("INSERT INTO chat_allowlist VALUES ($1,$2) ON CONFLICT DO NOTHING", chat_id, item.lower())
        else: await c.execute("DELETE FROM chat_allowlist WHERE chat_id=$1 AND item=$2", chat_id, item.lower())
    await _run(_op); _cdel(f"allow:{chat_id}")

async def get_allowlist(chat_id: int) -> set[str]:
    hit, val = _cget(f"allow:{chat_id}")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT item FROM chat_allowlist WHERE chat_id=$1", chat_id))
    return _cset(f"allow:{chat_id}", {r["item"] for r in rows})

async def set_blacklist(chat_id: int, word: str, active: bool, reason: str = None):
    async def _op(c):
        if active: await c.execute("INSERT INTO chat_blacklists VALUES ($1,$2,$3) ON CONFLICT (chat_id,word) DO UPDATE SET reason=$3", chat_id, word.lower(), reason)
        else: await c.execute("DELETE FROM chat_blacklists WHERE chat_id=$1 AND word=$2", chat_id, word.lower())
    await _run(_op); _cdel(f"bl:{chat_id}")

async def get_blacklists_full(chat_id: int) -> dict[str, str | None]:
    hit, val = _cget(f"bl:{chat_id}")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT word, reason FROM chat_blacklists WHERE chat_id=$1", chat_id))
    return _cset(f"bl:{chat_id}", {r["word"]: r["reason"] for r in rows})

async def get_blacklists(chat_id: int) -> set[str]:
    return set((await get_blacklists_full(chat_id)).keys())


# --- Warns (Transactional) ---
async def add_warn_log(chat_id: int, user_id: int, admin_id: int, reason: str = "No reason") -> int:
    async def _op(c):
        async with c.transaction():
            await c.execute("INSERT INTO warn_logs (chat_id, user_id, admin_id, reason, created_at) VALUES ($1,$2,$3,$4,$5)", chat_id, user_id, admin_id, reason, time.time())
            cnt = await c.fetchval("SELECT COUNT(*) FROM warn_logs WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            await c.execute("INSERT INTO chat_warns VALUES ($1,$2,$3) ON CONFLICT (chat_id,user_id) DO UPDATE SET count=$3", chat_id, user_id, cnt)
            return cnt
    return await _run(_op)

async def get_warn_logs(chat_id: int, user_id: int, warn_time: int = 0) -> list[dict]:
    async def _op(c):
        async with c.transaction():
            if warn_time and warn_time > 0:
                await c.execute("DELETE FROM warn_logs WHERE chat_id=$1 AND user_id=$2 AND created_at < $3", chat_id, user_id, time.time() - warn_time)
            rows = await c.fetch("SELECT id, admin_id, reason, created_at FROM warn_logs WHERE chat_id=$1 AND user_id=$2 ORDER BY id ASC", chat_id, user_id)
            await c.execute("INSERT INTO chat_warns VALUES ($1,$2,$3) ON CONFLICT (chat_id,user_id) DO UPDATE SET count=$3", chat_id, user_id, len(rows))
            return [dict(r) for r in rows]
    return await _run(_op)

async def remove_warn_by_id(chat_id: int, user_id: int, warn_id: int = None) -> int:
    async def _op(c):
        async with c.transaction():
            if warn_id: await c.execute("DELETE FROM warn_logs WHERE id=$1 AND chat_id=$2 AND user_id=$3", warn_id, chat_id, user_id)
            else: await c.execute("DELETE FROM warn_logs WHERE id=(SELECT id FROM warn_logs WHERE chat_id=$1 AND user_id=$2 ORDER BY id DESC LIMIT 1)", chat_id, user_id)
            cnt = await c.fetchval("SELECT COUNT(*) FROM warn_logs WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            await c.execute("INSERT INTO chat_warns VALUES ($1,$2,$3) ON CONFLICT (chat_id,user_id) DO UPDATE SET count=$3", chat_id, user_id, cnt)
            return cnt
    return await _run(_op)

async def clear_user_warns(chat_id: int, user_id: int):
    async def _op(c):
        async with c.transaction():
            await c.execute("DELETE FROM warn_logs WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            await c.execute("DELETE FROM chat_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
    await _run(_op)

async def update_warn(chat_id: int, user_id: int, delta: int = 1, reset: bool = False) -> int:
    if reset: await clear_user_warns(chat_id, user_id); return 0
    if delta > 0: return await add_warn_log(chat_id, user_id, 0, "Warned")
    return await remove_warn_by_id(chat_id, user_id)

async def get_warns(chat_id: int, user_id: int) -> int:
    s = await get_chat_settings(chat_id)
    return len(await get_warn_logs(chat_id, user_id, s.get("warn_time", 0)))


# --- Rules, Notes, Approvals, Disabled, Logs ---
async def set_rules(chat_id: int, rules: str):
    await _run(lambda c: c.execute("INSERT INTO chat_rules VALUES ($1,$2) ON CONFLICT (chat_id) DO UPDATE SET rules=$2", chat_id, rules))

async def get_rules(chat_id: int) -> str | None:
    return await _run(lambda c: c.fetchval("SELECT rules FROM chat_rules WHERE chat_id=$1", chat_id))

async def save_note(chat_id: int, name: str, content: str, media_type: str = None, file_id: str = None):
    await _run(lambda c: c.execute(
        "INSERT INTO chat_notes VALUES ($1,$2,$3,$4,$5) ON CONFLICT (chat_id,note_name) DO UPDATE SET content=$3, media_type=$4, file_id=$5",
        chat_id, name.lower(), content, media_type, file_id
    ))

async def get_note_full(chat_id: int, name: str) -> dict | None:
    r = await _run(lambda c: c.fetchrow("SELECT content, media_type, file_id FROM chat_notes WHERE chat_id=$1 AND note_name=$2", chat_id, name.lower()))
    return dict(r) if r else None

async def get_note(chat_id: int, name: str) -> str | None:
    n = await get_note_full(chat_id, name)
    return n["content"] if n else None

async def get_notes(chat_id: int) -> list[str]:
    return [r["note_name"] for r in await _run(lambda c: c.fetch("SELECT note_name FROM chat_notes WHERE chat_id=$1 ORDER BY note_name", chat_id))]

async def delete_note(chat_id: int, name: str):
    await _run(lambda c: c.execute("DELETE FROM chat_notes WHERE chat_id=$1 AND note_name=$2", chat_id, name.lower()))

async def approve_user(chat_id: int, user_id: int):
    await _run(lambda c: c.execute("INSERT INTO approved_users VALUES ($1,$2) ON CONFLICT DO NOTHING", chat_id, user_id)); _cdel(f"appr:{chat_id}")

async def unapprove_user(chat_id: int, user_id: int):
    await _run(lambda c: c.execute("DELETE FROM approved_users WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)); _cdel(f"appr:{chat_id}")

async def is_approved(chat_id: int, user_id: int) -> bool:
    hit, val = _cget(f"appr:{chat_id}")
    if not hit: val = _cset(f"appr:{chat_id}", set(await get_approved(chat_id)))
    return user_id in val

async def get_approved(chat_id: int) -> list[int]:
    return [r["user_id"] for r in await _run(lambda c: c.fetch("SELECT user_id FROM approved_users WHERE chat_id=$1", chat_id))]

async def disable_cmd(chat_id: int, cmd: str):
    await _run(lambda c: c.execute("INSERT INTO disabled_cmds VALUES ($1,$2) ON CONFLICT DO NOTHING", chat_id, cmd.lower())); _cdel(f"dis:{chat_id}")

async def enable_cmd(chat_id: int, cmd: str):
    await _run(lambda c: c.execute("DELETE FROM disabled_cmds WHERE chat_id=$1 AND cmd=$2", chat_id, cmd.lower())); _cdel(f"dis:{chat_id}")

async def get_disabled_cmds(chat_id: int) -> list[str]:
    hit, val = _cget(f"dis:{chat_id}")
    if hit: return val
    rows = await _run(lambda c: c.fetch("SELECT cmd FROM disabled_cmds WHERE chat_id=$1 ORDER BY cmd", chat_id))
    return _cset(f"dis:{chat_id}", [r["cmd"] for r in rows])

async def set_log_channel(chat_id: int, log_id: int):
    await _run(lambda c: c.execute("INSERT INTO log_channels VALUES ($1,$2) ON CONFLICT (chat_id) DO UPDATE SET log_id=$2", chat_id, log_id))

async def unset_log_channel(chat_id: int):
    await _run(lambda c: c.execute("DELETE FROM log_channels WHERE chat_id=$1", chat_id))

async def get_log_channel(chat_id: int) -> int | None:
    return await _run(lambda c: c.fetchval("SELECT log_id FROM log_channels WHERE chat_id=$1", chat_id))


# --- Federations (Transactional Delete) ---
async def create_fed(fed_id: str, fed_name: str, owner_id: int):
    await _run(lambda c: c.execute("INSERT INTO federations (fed_id, fed_name, owner_id) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING", fed_id, fed_name, owner_id))

async def get_fed(fed_id: str) -> dict | None:
    r = await _run(lambda c: c.fetchrow("SELECT * FROM federations WHERE fed_id=$1", fed_id))
    return dict(r) if r else None

async def delete_fed(fed_id: str):
    async def _op(c):
        async with c.transaction():
            for tbl in ("federations", "fed_admins", "fed_chats", "fed_bans", "fed_subs"):
                await c.execute(f"DELETE FROM {tbl} WHERE fed_id=$1", fed_id)
    await _run(_op)

async def join_fed(chat_id: int, fed_id: str):
    await _run(lambda c: c.execute("INSERT INTO fed_chats VALUES ($1,$2) ON CONFLICT (chat_id) DO UPDATE SET fed_id=$2", chat_id, fed_id))

async def get_chat_fed(chat_id: int) -> str | None:
    return await _run(lambda c: c.fetchval("SELECT fed_id FROM fed_chats WHERE chat_id=$1", chat_id))

async def get_fed_chats(fed_id: str) -> list[int]:
    return [r["chat_id"] for r in await _run(lambda c: c.fetch("SELECT chat_id FROM fed_chats WHERE fed_id=$1", fed_id))]

async def set_fed_admin(fed_id: str, user_id: int, add: bool):
    async def _op(c):
        if add: await c.execute("INSERT INTO fed_admins VALUES ($1,$2) ON CONFLICT DO NOTHING", fed_id, user_id)
        else: await c.execute("DELETE FROM fed_admins WHERE fed_id=$1 AND user_id=$2", fed_id, user_id)
    await _run(_op)

async def is_fed_admin(fed_id: str, user_id: int) -> bool:
    fed = await get_fed(fed_id)
    if not fed: return False
    if fed["owner_id"] == user_id: return True
    return bool(await _run(lambda c: c.fetchval("SELECT 1 FROM fed_admins WHERE fed_id=$1 AND user_id=$2", fed_id, user_id)))

async def get_fed_admins(fed_id: str) -> list[int]:
    return [r["user_id"] for r in await _run(lambda c: c.fetch("SELECT user_id FROM fed_admins WHERE fed_id=$1", fed_id))]

async def fban_user(fed_id: str, user_id: int, reason: str = "Fed Banned"):
    await _run(lambda c: c.execute("INSERT INTO fed_bans VALUES ($1,$2,$3) ON CONFLICT (fed_id,user_id) DO UPDATE SET reason=$3", fed_id, user_id, reason))

async def funban_user(fed_id: str, user_id: int):
    await _run(lambda c: c.execute("DELETE FROM fed_bans WHERE fed_id=$1 AND user_id=$2", fed_id, user_id))

async def is_fbanned(fed_id: str, user_id: int) -> str | None:
    async def _op(c):
        r = await c.fetchval("SELECT reason FROM fed_bans WHERE fed_id=$1 AND user_id=$2", fed_id, user_id)
        if r is not None: return r
        subs = [x["sub_fed_id"] for x in await c.fetch("SELECT sub_fed_id FROM fed_subs WHERE fed_id=$1", fed_id)]
        for sf in subs:
            sr = await c.fetchval("SELECT reason FROM fed_bans WHERE fed_id=$1 AND user_id=$2", sf, user_id)
            if sr is not None: return f"{sr} (SubFed: {sf})"
        return None
    return await _run(_op)


# --- Marriage, Family, Profile, Atomic Economy & Inventory ---
async def set_marriage(u1: int, u2: int):
    async def _op(c):
        async with c.transaction():
            await c.execute("INSERT INTO marriage_data (user_id, partner_id) VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET partner_id=$2, marriage_date=CURRENT_TIMESTAMP", u1, u2)
            await c.execute("INSERT INTO marriage_data (user_id, partner_id) VALUES ($1,$2) ON CONFLICT (user_id) DO UPDATE SET partner_id=$2, marriage_date=CURRENT_TIMESTAMP", u2, u1)
    await _run(_op)

async def get_marriage_info(uid: int) -> dict | None:
    r = await _run(lambda c: c.fetchrow("SELECT partner_id, marriage_date FROM marriage_data WHERE user_id=$1", uid))
    return dict(r) if r else None

async def get_partner(uid: int) -> int | None:
    info = await get_marriage_info(uid)
    return info["partner_id"] if info else None

async def remove_marriage(uid: int):
    await _run(lambda c: c.execute("DELETE FROM marriage_data WHERE user_id=$1 OR partner_id=$1", uid))

async def add_relation(uid: int, rel_id: int, rel_type: str):
    await _run(lambda c: c.execute("INSERT INTO family_data VALUES ($1,$2,$3) ON CONFLICT (user_id, relative_id) DO UPDATE SET relation_type=$3", uid, rel_id, rel_type))

async def remove_relation(uid: int, rel_id: int):
    await _run(lambda c: c.execute("DELETE FROM family_data WHERE (user_id=$1 AND relative_id=$2) OR (user_id=$2 AND relative_id=$1)", uid, rel_id))

async def runaway_family(uid: int):
    await _run(lambda c: c.execute("DELETE FROM family_data WHERE relative_id=$1 OR user_id=$1", uid))

async def get_family(uid: int) -> list[dict]:
    return [dict(r) for r in await _run(lambda c: c.fetch("SELECT relative_id, relation_type FROM family_data WHERE user_id=$1", uid))]

async def set_profile(uid: int, gender: str = None, bio: str = None):
    async def _op(c):
        async with c.transaction():
            await c.execute("INSERT INTO user_profile (user_id) VALUES ($1) ON CONFLICT DO NOTHING", uid)
            if gender:
                await c.execute("UPDATE user_profile SET gender=$1 WHERE user_id=$2", gender, uid)
                new_sib = "Brother" if gender.lower() == "male" else ("Sister" if gender.lower() == "female" else "Sibling")
                await c.execute("UPDATE family_data SET relation_type=$1 WHERE relative_id=$2 AND relation_type IN ('Sibling','Brother','Sister')", new_sib, uid)
            if bio: await c.execute("UPDATE user_profile SET bio=$1 WHERE user_id=$2", bio, uid)
    await _run(_op)

async def get_profile(uid: int) -> dict:
    row = await _run(lambda c: c.fetchrow("SELECT gender, bio FROM user_profile WHERE user_id=$1", uid))
    return dict(row) if row else {"gender": "Not Set", "bio": "No bio set."}

async def get_user_stats(uid: int) -> dict:
    if not is_real_user_id(uid):
        return {"user_id": uid, "gems": 0, "xp": 0, "last_daily": 0, "last_date": 0, "rep": 0, "last_rep": 0, "wins": 0, "losses": 0, "heir_id": None, "ko_until": 0}
    async def _op(c):
        row = await c.fetchrow("SELECT * FROM user_stats WHERE user_id=$1", uid)
        if not row:
            await c.execute("INSERT INTO user_stats (user_id) VALUES ($1) ON CONFLICT DO NOTHING", uid)
            row = await c.fetchrow("SELECT * FROM user_stats WHERE user_id=$1", uid)
        return dict(row)
    return await _run(_op)

async def spend_gems(uid: int, amount: int) -> bool:
    """Atomic conditional deduction—returns True only if balance >= amount."""
    if amount <= 0 or not is_real_user_id(uid): return False
    await get_user_stats(uid)
    row = await _run(lambda c: c.fetchrow("UPDATE user_stats SET gems = gems - $1 WHERE user_id=$2 AND gems >= $1 RETURNING gems", amount, uid))
    return row is not None

async def update_user_stats(uid: int, gems: int = None, xp: int = None, daily_ts: float = None, date_ts: float = None, rep: int = None, rep_ts: float = None, wins: int = None, losses: int = None, heir_id: int = None, ko_until: float = None):
    if not is_real_user_id(uid): return
    await get_user_stats(uid)
    async def _op(c):
        async with c.transaction():
            if gems is not None: await c.execute("UPDATE user_stats SET gems = GREATEST(0, gems + $1) WHERE user_id=$2", gems, uid)
            if xp is not None: await c.execute("UPDATE user_stats SET xp = GREATEST(0, xp + $1) WHERE user_id=$2", xp, uid)
            if daily_ts is not None: await c.execute("UPDATE user_stats SET last_daily=$1 WHERE user_id=$2", daily_ts, uid)
            if date_ts is not None: await c.execute("UPDATE user_stats SET last_date=$1 WHERE user_id=$2", date_ts, uid)
            if rep is not None: await c.execute("UPDATE user_stats SET rep = rep + $1 WHERE user_id=$2", rep, uid)
            if rep_ts is not None: await c.execute("UPDATE user_stats SET last_rep=$1 WHERE user_id=$2", rep_ts, uid)
            if wins is not None: await c.execute("UPDATE user_stats SET wins = wins + $1 WHERE user_id=$2", wins, uid)
            if losses is not None: await c.execute("UPDATE user_stats SET losses = losses + $1 WHERE user_id=$2", losses, uid)
            if heir_id is not None: await c.execute("UPDATE user_stats SET heir_id=$1 WHERE user_id=$2", heir_id, uid)
            if ko_until is not None: await c.execute("UPDATE user_stats SET ko_until=$1 WHERE user_id=$2", ko_until, uid)
    await _run(_op)

async def add_inventory_item(uid: int, item_key: str, qty: int = 1):
    if not is_real_user_id(uid): return
    async def _op(c):
        async with c.transaction():
            await c.execute("INSERT INTO user_inventory VALUES ($1,$2,$3) ON CONFLICT (user_id,item_key) DO UPDATE SET qty = GREATEST(0, user_inventory.qty + $3)", uid, item_key, qty)
            await c.execute("DELETE FROM user_inventory WHERE user_id=$1 AND item_key=$2 AND qty <= 0", uid, item_key)
    await _run(_op)

async def consume_item(uid: int, item_key: str, qty: int = 1) -> bool:
    """Atomic inventory consume—prevents double-using items on rapid clicks."""
    if qty <= 0 or not is_real_user_id(uid): return False
    async def _op(c):
        async with c.transaction():
            row = await c.fetchrow("UPDATE user_inventory SET qty = qty - $3 WHERE user_id=$1 AND item_key=$2 AND qty >= $3 RETURNING qty", uid, item_key, qty)
            if not row: return False
            if row["qty"] <= 0: await c.execute("DELETE FROM user_inventory WHERE user_id=$1 AND item_key=$2", uid, item_key)
            return True
    return await _run(_op)

async def get_inventory(uid: int) -> dict[str, int]:
    return {r["item_key"]: r["qty"] for r in await _run(lambda c: c.fetch("SELECT item_key, qty FROM user_inventory WHERE user_id=$1 AND qty > 0", uid))}