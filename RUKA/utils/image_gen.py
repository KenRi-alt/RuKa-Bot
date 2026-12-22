import os
import math
import urllib.request
import unicodedata
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

BG_URL = "https://ganga--link--ghhzdp9sv8hk.code.run/i/cybguwrhbh.jpg"
FONT_URLS = [
    "https://cdn.jsdelivr.net/npm/@vintproykt/dejavu-fonts-ttf/ttf/DejaVuSans-Bold.ttf",
    "https://unpkg.com/@icraft/engine/public/fonts/NotoSans/Bold.ttf",
]
TMP_FONT = "/tmp/ruka_bold.ttf"
W, H = 1080, 760

_BG_CACHE: Image.Image | None = None
_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_USING_CUSTOM_FONT = False
_FONT_FETCH_DONE = False

# Synced copyright-free ranks + signature neon theme per tier!
RANKS = [
    (0, "Newcomer", 1, (80, 225, 255), (160, 195, 255)),
    (500, "Apprentice", 2, (95, 240, 175), (80, 225, 255)),
    (1500, "Vanguard", 3, (90, 165, 255), (120, 240, 255)),
    (3500, "Phantom", 4, (190, 105, 255), (255, 95, 185)),
    (7500, "Archon", 5, (255, 90, 115), (255, 185, 90)),
    (15000, "Grandmaster", 6, (255, 210, 82), (255, 125, 175)),
    (30000, "Ruka's Favorite", 7, (255, 79, 163), (255, 210, 87)),
    (60000, "Mythic Sovereign", 8, (255, 79, 163), (76, 230, 255)),
]


def _find_font_path(bold: bool = True) -> str | None:
    global _USING_CUSTOM_FONT, _FONT_FETCH_DONE
    for p in ("resources/font_bold.ttf", "resources/font.ttf", "resources/NotoSans-Bold.ttf"):
        if os.path.isfile(p):
            _USING_CUSTOM_FONT = True
            return p
    sys_bold = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "C:/Windows/Fonts/seguisb.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    sys_reg = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for p in (sys_bold if bold else sys_reg) + sys_bold:
        if os.path.isfile(p):
            return p

    if os.path.isfile(TMP_FONT) and os.path.getsize(TMP_FONT) > 50_000:
        return TMP_FONT
    if not _FONT_FETCH_DONE:
        _FONT_FETCH_DONE = True
        for url in FONT_URLS:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=4) as r:
                    data = r.read()
                if len(data) > 50_000:
                    with open(TMP_FONT, "wb") as f:
                        f.write(data)
                    return TMP_FONT
            except Exception:
                continue
    return None


def _font(size: int, bold: bool = True):
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    path = _find_font_path(bold)
    if path:
        try:
            f = ImageFont.truetype(path, size)
            _FONT_CACHE[key] = f
            return f
        except Exception:
            pass
    f = ImageFont.load_default(size=size)
    _FONT_CACHE[key] = f
    return f


def _clean(text: str, fallback: str = "User") -> str:
    raw = unicodedata.normalize("NFKC", str(text or ""))
    out = []
    for ch in raw:
        o = ord(ch)
        if _USING_CUSTOM_FONT:
            if 32 <= o <= 0xFFFF and ch not in "\ufe0e\ufe0f":
                out.append(ch)
        else:
            if 32 <= o <= 0x024F or 0x0400 <= o <= 0x04FF or ch in "★☆✦•—–·":
                out.append(ch)
    res = "".join(out).strip()
    if not res:
        asc = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").strip()
        res = asc or fallback
    return res


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start: int, min_s: int = 18, bold: bool = True):
    for sz in range(start, min_s - 1, -2):
        f = _font(sz, bold=bold)
        if draw.textlength(text, font=f) <= max_w:
            return f
    return _font(min_s, bold=bold)


def _text(d: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font, fill, anchor: str = "lm", shadow: bool = True):
    if shadow:
        d.text((xy[0] + 2, xy[1] + 2), text, font=font, fill=(0, 0, 0, 180), anchor=anchor)
    d.text(xy, text, font=font, fill=fill, anchor=anchor)


def _get_bg_base() -> Image.Image:
    global _BG_CACHE
    if _BG_CACHE is not None:
        return _BG_CACHE.copy()
    try:
        req = urllib.request.Request(BG_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
        img = Image.open(BytesIO(raw)).convert("RGBA")
        img = ImageOps.fit(img, (W, H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
        img = img.filter(ImageFilter.GaussianBlur(radius=2.0))
        _BG_CACHE = img
        return img.copy()
    except Exception:
        grad = Image.new("RGBA", (W, H), (14, 14, 30, 255))
        d = ImageDraw.Draw(grad)
        for y in range(H):
            t = y / (H - 1)
            r = int(16 + 24 * math.sin(t * math.pi))
            g = int(14 + 12 * t)
            b = int(34 + 32 * (1 - t))
            d.line((0, y, W, y), fill=(r, g, b, 255))
        return grad


def _add_glow_orb(canvas: Image.Image, cx: int, cy: int, radius: int, color: tuple[int, int, int], alpha: int = 110):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(radius=max(14, radius // 2)))
    canvas.alpha_composite(layer)


def _draw_sparkle(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int, color: tuple[int, int, int, int]):
    pts = [
        (cx, cy - r), (cx + r // 4, cy - r // 4),
        (cx + r, cy), (cx + r // 4, cy + r // 4),
        (cx, cy + r), (cx - r // 4, cy + r // 4),
        (cx - r, cy), (cx - r // 4, cy - r // 4),
    ]
    d.polygon(pts, fill=color)


def _draw_star5(d: ImageDraw.ImageDraw, cx: int, cy: int, r_out: int, r_in: int, fill):
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d.polygon(pts, fill=fill)


def _glass(canvas: Image.Image, box: tuple[int, int, int, int], radius: int = 18,
           fill=(14, 17, 34, 200), border=(255, 255, 255, 65), width: int = 2,
           glow: tuple[int, int, int] | None = None, sheen: bool = False):
    if glow:
        g_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(g_layer).rounded_rectangle(box, radius=radius, outline=(*glow, 145), width=width + 6)
        g_layer = g_layer.filter(ImageFilter.GaussianBlur(radius=6))
        canvas.alpha_composite(g_layer)
    panel = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle(box, radius=radius, fill=fill, outline=border, width=width)
    if sheen and (box[2] - box[0]) > 40:
        pd.line((box[0] + radius, box[1] + 2, box[2] - radius, box[1] + 2), fill=(255, 255, 255, 70), width=2)
    canvas.alpha_composite(panel)


def _pill(canvas: Image.Image, box: tuple[int, int, int, int], text: str, font,
          bg=(28, 34, 62, 235), border=(120, 210, 255, 200), text_col=(255, 255, 255, 255), radius: int = 14):
    _glass(canvas, box, radius=radius, fill=bg, border=border, width=2, sheen=True)
    d = ImageDraw.Draw(canvas)
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    _text(d, (cx, cy), text, font=font, fill=text_col, anchor="mm")


def _exotic_canvas(accent1=(255, 79, 163), accent2=(76, 230, 255), tint=(16, 12, 36, 172)) -> Image.Image:
    bg = _get_bg_base()
    bg.alpha_composite(Image.new("RGBA", (W, H), tint))

    _add_glow_orb(bg, 140, 100, 220, accent1, alpha=95)
    _add_glow_orb(bg, W - 140, H - 100, 240, accent2, alpha=90)
    _add_glow_orb(bg, W - 160, 110, 160, accent1, alpha=60)

    _glass(bg, (14, 14, W - 14, H - 14), radius=24, fill=(10, 12, 26, 150), border=(*accent1, 230), width=3, glow=accent1)
    _glass(bg, (21, 21, W - 21, H - 21), radius=20, fill=(0, 0, 0, 0), border=(*accent2, 150), width=1)
    _glass(bg, (30, 28, W - 30, 96), radius=16, fill=(18, 22, 44, 215), border=(*accent2, 150), width=2, sheen=True)
    _glass(bg, (30, H - 64, W - 30, H - 26), radius=12, fill=(12, 14, 30, 220), border=(*accent1, 125), width=1)

    d = ImageDraw.Draw(bg)
    for cx, cy in ((32, 30), (W - 32, 30), (32, H - 28), (W - 32, H - 28)):
        _draw_sparkle(d, cx, cy, 11, (*accent2, 240))
    for sx, sy, sr in ((54, 114, 6), (W - 54, 114, 7), (W - 56, H - 82, 6), (56, H - 82, 6)):
        _draw_sparkle(d, sx, sy, sr, (255, 255, 255, 195))

    _text(
        d, (W // 2, H - 45),
        "RUKA SARASHINA  •  OFFICIAL GUILD EDITION  •  @RuukaChan_bot",
        font=_font(18), fill=(210, 222, 250, 225), anchor="mm",
    )
    return bg


def _circle_pfp(pfp_bytes: BytesIO | None, size: int = 200,
                ring1=(255, 79, 163), ring2=(76, 230, 255), initial: str = "") -> Image.Image:
    pad = 22
    full = size + pad * 2
    out = Image.new("RGBA", (full, full), (0, 0, 0, 0))

    aura = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    ImageDraw.Draw(aura).ellipse((8, 8, full - 8, full - 8), fill=(*ring1, 155))
    aura = aura.filter(ImageFilter.GaussianBlur(radius=9))
    out.alpha_composite(aura)

    # 2x supersampled crisp metallic rings
    s2 = full * 2
    rings = Image.new("RGBA", (s2, s2), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    rd.ellipse((26, 26, s2 - 26, s2 - 26), fill=(*ring1, 255))
    rd.ellipse((34, 34, s2 - 34, s2 - 34), fill=(*ring2, 255))
    rd.ellipse((42, 42, s2 - 42, s2 - 42), fill=(18, 22, 42, 255))
    out.alpha_composite(rings.resize((full, full), Image.Resampling.LANCZOS))

    pfp = None
    if pfp_bytes:
        try:
            pfp_bytes.seek(0)
            pfp = Image.open(pfp_bytes).convert("RGBA")
            pfp = ImageOps.fit(pfp, (size, size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        except Exception:
            pfp = None
    if pfp is None:
        pfp = Image.new("RGBA", (size, size), (36, 52, 108, 255))
        pd = ImageDraw.Draw(pfp)
        pd.ellipse((8, 8, size - 8, size - 8), fill=(52, 72, 145, 255))
        ch = (initial or "").strip()[:1].upper()
        if ch:
            _text(pd, (size // 2, size // 2), ch, font=_font(max(32, int(size * 0.48))), fill=(255, 255, 255, 245), anchor="mm")
        else:
            _draw_sparkle(pd, size // 2, size // 2, size // 3, (*ring2, 225))

    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 2, size * 2), fill=255)
    pfp.putalpha(mask.resize((size, size), Image.Resampling.LANCZOS))
    out.paste(pfp, (pad, pad), pfp)

    d = ImageDraw.Draw(out)
    _draw_sparkle(d, pad + 8, pad + 8, 10, (255, 255, 255, 245))
    _draw_sparkle(d, full - pad - 8, full - pad - 8, 9, (*ring2, 250))
    return out


def _draw_stat_badge(d: ImageDraw.ImageDraw, cx: int, cy: int, kind: str, col: tuple[int, int, int]):
    d.ellipse((cx - 25, cy - 25, cx + 25, cy + 25), fill=(*col, 50), outline=(*col, 235), width=2)
    if kind == "xp":
        _draw_sparkle(d, cx, cy, 14, (*col, 255))
    elif kind == "gems":
        d.polygon([(cx, cy - 14), (cx + 13, cy), (cx, cy + 14), (cx - 13, cy)], fill=(*col, 255))
    elif kind == "rep":
        _draw_star5(d, cx, cy, 14, 6, (*col, 255))
    else:
        d.line((cx - 12, cy + 12, cx + 12, cy - 12), fill=(*col, 255), width=4)
        d.line((cx - 12, cy - 12, cx + 12, cy + 12), fill=(255, 255, 255, 240), width=4)


def _rank_meta(xp: int, rank_name: str):
    cur_req, _, stars, c1, c2 = RANKS[0]
    nxt_req, nxt_name = None, "MAX"
    for i, (req, nm, st, r_c1, r_c2) in enumerate(RANKS):
        if xp >= req or nm.lower() == rank_name.lower():
            cur_req, stars, c1, c2 = req, st, r_c1, r_c2
            if i + 1 < len(RANKS):
                nxt_req, nxt_name = RANKS[i + 1][0], RANKS[i + 1][1]
            else:
                nxt_req, nxt_name = None, "MAX"
    if nxt_req is None:
        return stars, xp, xp, 100, "MAX", c1, c2
    span = max(1, nxt_req - cur_req)
    prog = max(0, xp - cur_req)
    pct = min(100, max(4, int((prog / span) * 100)))
    return stars, prog, span, pct, nxt_name, c1, c2


def _export(img: Image.Image, name: str) -> BytesIO:
    out = BytesIO()
    out.name = name
    # subsampling=0 (4:4:4) keeps neon pink/cyan text and borders razor-sharp
    img.convert("RGB").save(out, format="JPEG", quality=95, subsampling=0, optimize=True)
    out.seek(0)
    return out


# ==============================================================================
# 1. ELITE TRAINER & RANK CARD (Dynamic Rank-Tier Colors!)
# ==============================================================================
def generate_4k_profile(
    user_name: str, user_id: int, rank: str = "Newcomer", xp: int = 0,
    gems: int = 100, rep: int = 0, wins: int = 0, losses: int = 0,
    gender: str = "Not Set", spouse: str = "Single", pfp_bytes: BytesIO = None
) -> BytesIO:
    gold = (255, 210, 87)
    stars, prog, span, pct, nxt_name, c1, c2 = _rank_meta(xp, rank)
    bg = _exotic_canvas(accent1=c1, accent2=c2, tint=(15, 12, 34, 178))
    d = ImageDraw.Draw(bg)

    _draw_sparkle(d, 58, 62, 16, (*c1, 255))
    _text(d, (84, 51), "RUKA ELITE CARD", font=_font(31), fill=(255, 255, 255, 255))
    _text(d, (84, 80), "OFFICIAL GUILD DOSSIER", font=_font(14), fill=(170, 220, 255, 225), shadow=False)

    for i in range(stars):
        _draw_star5(d, 782 - i * 24, 62, 10, 4, (*gold, 255))
    rk_txt = _clean(rank, "NEWCOMER").upper()[:18]
    _pill(bg, (808, 39, 1038, 85), rk_txt, _fit_font(d, rk_txt, 210, 23, 15), bg=(48, 26, 70, 240), border=(*gold, 235), text_col=(*gold, 255), radius=14)

    _glass(bg, (32, 110, 674, 212), radius=18, fill=(20, 24, 48, 212), border=(*c2, 185), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    uname = _clean(user_name, "Adventurer")[:20]
    _text(d, (52, 144), uname, font=_fit_font(d, uname, 590, 44, 24), fill=(255, 215, 238, 255))
    _text(d, (52, 188), f"Gender: {_clean(gender, 'Not Set')}   •   Partner: {_clean(spouse, 'Single')[:16]}", font=_font(22), fill=(185, 215, 248, 240))

    tot_d = wins + losses
    wr = f"{round((wins / tot_d) * 100)}%" if tot_d else "0%"
    tiles = [
        (32, 226, 345, 354, "xp", c2, "EXPERIENCE", f"{xp:,} XP"),
        (361, 226, 674, 354, "gems", gold, "RUKA GEMS", f"{gems:,}"),
        (32, 370, 345, 498, "rep", c1, "REPUTATION", f"{rep:,} REP"),
        (361, 370, 674, 498, "duel", (255, 110, 110), "DUEL RECORD", f"{wins}W - {losses}L ({wr})"),
    ]
    for x1, y1, x2, y2, kind, col, lbl, val in tiles:
        _glass(bg, (x1, y1, x2, y2), radius=16, fill=(18, 22, 44, 218), border=(*col, 195), width=2, sheen=True)
        d = ImageDraw.Draw(bg)
        _draw_stat_badge(d, x1 + 42, (y1 + y2) // 2, kind, col)
        _text(d, (x1 + 80, y1 + 38), lbl, font=_font(18), fill=(*col, 245))
        _text(d, (x1 + 80, y1 + 86), val, font=_fit_font(d, val, (x2 - x1) - 96, 36, 20), fill=(255, 255, 255, 255))

    _glass(bg, (32, 514, 674, 682), radius=18, fill=(18, 22, 44, 218), border=(*c1, 185), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    _text(d, (52, 550), f"NEXT: {_clean(nxt_name).upper()}", font=_font(23), fill=(255, 205, 232, 255))
    _text(d, (654, 550), f"{prog:,} / {span:,} XP ({pct}%)", font=_font(22), fill=(*c2, 255), anchor="rm")
    d.rounded_rectangle((52, 584, 654, 622), radius=18, fill=(32, 36, 66, 255), outline=(110, 135, 190, 160), width=2)
    fill_w = max(36, int(602 * (pct / 100)))
    d.rounded_rectangle((52, 584, 52 + fill_w, 622), radius=18, fill=(*c1, 255))
    d.rounded_rectangle((58, 588, 46 + fill_w, 599), radius=6, fill=(255, 255, 255, 115))
    _text(d, (52, 654), f"Rank Perks: +{stars * 3}% Duel/Boss DMG  •  +{stars * 20} Daily Gems", font=_font(18), fill=(195, 220, 250, 235))

    _glass(bg, (690, 110, 1048, 682), radius=22, fill=(20, 22, 46, 218), border=(*c1, 230), width=3, glow=c1, sheen=True)
    _pill(bg, (714, 128, 1024, 174), f"IDNo.  {user_id}", _font(23), bg=(30, 36, 68, 240), border=(*c2, 205), text_col=(220, 244, 255, 255))

    pfp = _circle_pfp(pfp_bytes, size=256, ring1=c1, ring2=c2, initial=uname[:1])
    bg.paste(pfp, (869 - pfp.width // 2, 336 - pfp.height // 2), pfp)

    power = max(1000, xp * 10 + gems + wins * 250 + rep * 50)
    _glass(bg, (714, 514, 1024, 660), radius=18, fill=(38, 18, 50, 240), border=(*gold, 225), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    _text(d, (869, 548), "— COMBAT POWER —", font=_font(19), fill=(*gold, 245), anchor="mm")
    pow_str = f"{power:,}"
    _text(d, (869, 608), pow_str, font=_fit_font(d, pow_str, 280, 46, 28), fill=(255, 255, 255, 255), anchor="mm")

    return _export(bg, "profile.jpg")


# ==============================================================================
# 2. GRAND ARRIVAL WELCOME CARD
# ==============================================================================
def generate_4k_welcome(user_name: str, group_name: str, pfp_bytes: BytesIO = None) -> BytesIO:
    pink, cyan = (255, 85, 175), (80, 225, 255)
    bg = _exotic_canvas(accent1=pink, accent2=cyan, tint=(18, 12, 38, 168))
    _add_glow_orb(bg, W // 2, 290, 260, pink, alpha=105)

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 58, 62, 16, (*pink, 255))
    _text(d, (86, 62), "NEW MEMBER ARRIVAL", font=_font(31), fill=(255, 225, 242, 255))
    _pill(bg, (846, 39, 1038, 85), "WELCOME", _font(24), bg=(28, 45, 76, 240), border=(*cyan, 230), text_col=(*cyan, 255))

    _glass(bg, (38, 112, W - 38, 680), radius=24, fill=(14, 17, 36, 198), border=(*cyan, 180), width=2, glow=cyan, sheen=True)
    clean_u = _clean(user_name, "Friend")
    pfp = _circle_pfp(pfp_bytes, size=270, ring1=pink, ring2=cyan, initial=clean_u[:1])
    bg.paste(pfp, (W // 2 - pfp.width // 2, 278 - pfp.height // 2), pfp)

    d = ImageDraw.Draw(bg)
    w_txt = f"Welcome, {clean_u[:22]}!"
    _text(d, (W // 2, 480), w_txt, font=_fit_font(d, w_txt, 930, 58, 28), fill=(255, 255, 255, 255), anchor="mm")

    g_txt = f"TO {_clean(group_name, 'OUR GROUP')[:30].upper()}"
    _pill(bg, (110, 534, W - 110, 606), g_txt, _fit_font(d, g_txt, 800, 32, 18), bg=(36, 22, 62, 238), border=(*pink, 215), text_col=(205, 238, 255, 255), radius=18)
    d = ImageDraw.Draw(bg)
    _text(d, (W // 2, 646), "Check the group rules and enjoy your stay with Ruka!", font=_font(25), fill=(255, 200, 230, 240), anchor="mm")
    return _export(bg, "welcome.jpg")


# ==============================================================================
# 3. ANIME ENCYCLOPEDIA CARD
# ==============================================================================
def generate_4k_anime_card(title: str, score: str, genres: str, status: str, cover_bytes: BytesIO = None) -> BytesIO:
    gold, pink = (255, 205, 85), (255, 85, 170)
    bg = _exotic_canvas(accent1=gold, accent2=pink, tint=(18, 14, 34, 178))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 58, 62, 16, (*gold, 255))
    _text(d, (86, 62), "RUKA ANIME ENCYCLOPEDIA", font=_font(30), fill=(*gold, 255))
    st_clean = _clean(status, "UNKNOWN").upper()[:16]
    _pill(bg, (760, 39, 1038, 85), st_clean, _fit_font(d, st_clean, 240, 22, 15), bg=(45, 22, 54, 240), border=(*pink, 230), text_col=(255, 205, 235, 255))

    _glass(bg, (36, 114, 384, 678), radius=20, fill=(20, 22, 44, 225), border=(*gold, 230), width=3, glow=gold)
    if cover_bytes:
        try:
            cover_bytes.seek(0)
            cover = Image.open(cover_bytes).convert("RGBA")
            cover = ImageOps.fit(cover, (328, 544), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", (656, 1088), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 656, 1088), radius=28, fill=255)
            cover.putalpha(mask.resize((328, 544), Image.Resampling.LANCZOS))
            bg.paste(cover, (46, 124), cover)
        except Exception:
            pass

    _glass(bg, (404, 114, 1044, 678), radius=22, fill=(16, 19, 40, 212), border=(*pink, 185), width=2, sheen=True)
    d = ImageDraw.Draw(bg)
    t_clean = _clean(title, "Unknown Title")[:30]
    _text(d, (434, 184), t_clean, font=_fit_font(d, t_clean, 580, 48, 24), fill=(255, 255, 255, 255))
    d.line((434, 234, 1012, 234), fill=(*pink, 185), width=3)

    _pill(bg, (434, 268, 764, 336), f"RATING: {_clean(score, 'N/A')}", _font(28), bg=(48, 36, 22, 238), border=(*gold, 230), text_col=(*gold, 255))
    d = ImageDraw.Draw(bg)
    g_clean = _clean(genres, "Anime")[:34]
    _text(d, (434, 390), "GENRES", font=_font(20), fill=(160, 215, 255, 235))
    _text(d, (434, 434), g_clean, font=_fit_font(d, g_clean, 580, 30, 18), fill=(230, 242, 255, 255))
    _pill(bg, (434, 514, 864, 582), f"STATUS: {st_clean}", _font(26), bg=(36, 22, 56, 238), border=(*pink, 215), text_col=(255, 195, 228, 255))
    return _export(bg, "anime.jpg")


# ==============================================================================
# 4. NAKAMA LINEAGE FAMILY TREE
# ==============================================================================
def generate_family_tree(
    user_name: str, user_pfp: BytesIO | None,
    spouse_name: str = None, spouse_pfp: BytesIO | None = None,
    members: list[tuple[str, str, BytesIO | None]] = None, married_dur: str = ""
) -> BytesIO:
    mint, pink, cyan, gold = (95, 240, 175), (255, 95, 180), (80, 215, 255), (255, 210, 90)
    bg = _exotic_canvas(accent1=mint, accent2=pink, tint=(12, 20, 34, 178))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 58, 62, 16, (*mint, 255))
    clean_u = _clean(user_name, "User")
    title = f"{clean_u.upper()[:14]}'S FAMILY TREE"
    _text(d, (86, 62), title, font=_fit_font(d, title, 660, 30, 19), fill=(*mint, 255))
    _pill(bg, (780, 39, 1038, 85), "NAKAMA LINEAGE", _font(21), bg=(20, 42, 40, 240), border=(*mint, 230), text_col=(205, 255, 228, 255))

    _glass(bg, (32, 112, 1048, 680), radius=22, fill=(14, 18, 36, 198), border=(*mint, 155), width=2, sheen=True)
    d = ImageDraw.Draw(bg)

    if spouse_name:
        ux, sx = 330, 750
        clean_sp = _clean(spouse_name, "Spouse")
        d.line((ux, 244, sx, 244), fill=(*pink, 255), width=6)
        m_lbl = f"MARRIED {_clean(married_dur, '')}".strip()
        _pill(bg, (440, 162, 640, 204), m_lbl, _font(19), bg=(55, 20, 48, 242), border=(*pink, 235), text_col=(255, 200, 232, 255), radius=12)
        sp = _circle_pfp(spouse_pfp, size=148, ring1=pink, ring2=gold, initial=clean_sp[:1])
        bg.paste(sp, (sx - sp.width // 2, 244 - sp.height // 2), sp)
        _pill(bg, (sx - 135, 344, sx + 135, 388), f"{clean_sp[:13]} (Spouse)", _font(21), bg=(32, 22, 48, 238), border=(*pink, 215), radius=12)
        up = _circle_pfp(user_pfp, size=154, ring1=cyan, ring2=mint, initial=clean_u[:1])
    else:
        ux = 540
        up = _circle_pfp(user_pfp, size=168, ring1=cyan, ring2=mint, initial=clean_u[:1])

    bg.paste(up, (ux - up.width // 2, 244 - up.height // 2), up)
    _pill(bg, (ux - 135, 344, ux + 135, 388), f"{clean_u[:13]} (You)", _font(21), bg=(20, 34, 58, 238), border=(*cyan, 220), radius=12)

    members = (members or [])[:4]
    d = ImageDraw.Draw(bg)
    if members:
        d.line((540, 388, 540, 428), fill=(*mint, 240), width=5)
        xs = [540] if len(members) == 1 else ([330, 750] if len(members) == 2 else ([230, 540, 850] if len(members) == 3 else [165, 415, 665, 915]))
        if len(xs) > 1:
            d.line((xs[0], 428, xs[-1], 428), fill=(*mint, 240), width=5)
        rel_cols = {"Mom": gold, "Dad": gold, "Parent": gold, "Child": cyan, "Sibling": (190, 120, 255), "Brother": (120, 195, 255), "Sister": pink, "Pet": pink}
        for x, (m_name, rel, m_pfp) in zip(xs, members):
            col = rel_cols.get(rel, mint)
            d = ImageDraw.Draw(bg)
            d.line((x, 428, x, 456), fill=(*col, 240), width=5)
            clean_m = _clean(m_name, "User")
            mp = _circle_pfp(m_pfp, size=120, ring1=col, ring2=mint, initial=clean_m[:1])
            bg.paste(mp, (x - mp.width // 2, 532 - mp.height // 2), mp)
            lbl = f"{clean_m[:10]} ({_clean(rel)[:7]})"
            _pill(bg, (x - 114, 616, x + 114, 660), lbl, _fit_font(d, lbl, 208, 20, 14), bg=(18, 24, 46, 240), border=(*col, 215), radius=12)
    else:
        _text(d, (540, 525), "No family members yet — try /adopt, /sibling, /makemom, or /makedad!", font=_font(24), fill=(200, 230, 250, 235), anchor="mm")

    return _export(bg, "tree.jpg")


# ==============================================================================
# 5. 15H BLACK-MARKET GEAR SHOP BANNER
# ==============================================================================
def generate_shop_banner(gems: int, items: list[dict], rem_str: str, ruka_bytes: BytesIO = None) -> BytesIO:
    gold, violet, pink, cyan = (255, 208, 82), (185, 95, 255), (255, 85, 170), (80, 225, 255)
    bg = _exotic_canvas(accent1=gold, accent2=violet, tint=(18, 12, 36, 180))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 58, 62, 16, (*gold, 255))
    _text(d, (84, 62), "RUKA'S 15H GEAR SHOP", font=_font(29), fill=(*gold, 255))
    _pill(bg, (556, 39, 796, 85), f"RESETS {rem_str}", _font(20), bg=(26, 36, 66, 240), border=(*cyan, 220), text_col=(*cyan, 255))
    _pill(bg, (810, 39, 1038, 85), f"{gems:,} GEMS", _font(22), bg=(48, 36, 18, 240), border=(*gold, 235), text_col=(*gold, 255))

    _glass(bg, (712, 112, 1048, 680), radius=22, fill=(22, 18, 46, 218), border=(*pink, 215), width=2, glow=pink, sheen=True)
    rp = _circle_pfp(ruka_bytes, size=236, ring1=pink, ring2=gold, initial="R")
    bg.paste(rp, (880 - rp.width // 2, 278 - rp.height // 2), rp)
    d = ImageDraw.Draw(bg)
    _text(d, (880, 448), "SHOPKEEPER RUKA", font=_font(27), fill=(255, 205, 232, 255), anchor="mm")
    _pill(bg, (734, 486, 1026, 542), "FLASH DEALS: -20%", _font(22), bg=(54, 22, 48, 240), border=(*gold, 225), text_col=(*gold, 255))
    d = ImageDraw.Draw(bg)
    _text(d, (880, 590), "Rotates every 15 hours", font=_font(22), fill=(195, 220, 250, 235), anchor="mm")
    _text(d, (880, 628), "Use /inv to activate boosts", font=_font(19), fill=(255, 195, 225, 225), anchor="mm")

    rarity_cols = [gold, pink, cyan, violet]
    y = 112
    for idx, it in enumerate(items[:4]):
        col = rarity_cols[idx % len(rarity_cols)]
        _glass(bg, (32, y, 696, y + 132), radius=16, fill=(18, 22, 44, 222), border=(*col, 195), width=2, sheen=True)
        d = ImageDraw.Draw(bg)
        d.rounded_rectangle((42, y + 16, 52, y + 116), radius=5, fill=(*col, 255))
        nm = _clean(it.get("name", "Item"), "Item")[:26]
        ds = _clean(it.get("desc", ""), "")[:42]
        _text(d, (72, y + 42), nm, font=_fit_font(d, nm, 415, 31, 20), fill=(255, 255, 255, 255))
        _text(d, (72, y + 90), ds, font=_fit_font(d, ds, 420, 22, 15), fill=(190, 215, 248, 240))
        _pill(bg, (502, y + 34, 678, y + 98), f"{it['price']:,} G", _font(26), bg=(46, 36, 16, 242), border=(*gold, 235), text_col=(*gold, 255), radius=13)
        y += 144

    return _export(bg, "shop.jpg")


# ==============================================================================
# 6. WIDE RECTANGULAR /start BANNER (1080x500)
# ==============================================================================
def generate_start_banner(ruka_bytes: BytesIO | None = None) -> BytesIO:
    bw, bh = 1080, 500
    pink, cyan = (255, 79, 163), (76, 230, 255)
    bg = _get_bg_base().resize((bw, bh), Image.Resampling.LANCZOS)
    bg.alpha_composite(Image.new("RGBA", (bw, bh), (14, 12, 32, 175)))
    _add_glow_orb(bg, 220, 250, 220, pink, alpha=95)
    _add_glow_orb(bg, 860, 250, 220, cyan, alpha=85)

    _glass(bg, (16, 16, bw - 16, bh - 16), radius=24, fill=(12, 14, 30, 165), border=(*pink, 220), width=3, glow=pink, sheen=True)

    rp = _circle_pfp(ruka_bytes, size=290, ring1=pink, ring2=cyan, initial="R")
    bg.paste(rp, (215 - rp.width // 2, (bh // 2) - rp.height // 2), rp)

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 420, 130, 14, (*pink, 255))
    _text(d, (448, 130), "RUKA SARASHINA", font=_font(50), fill=(255, 255, 255, 255))
    _text(d, (448, 192), "Group Defense  •  Anime RPG  •  AI Companion", font=_font(24), fill=(195, 225, 255, 240))
    _pill(bg, (448, 242, 745, 294), "ENTERPRISE v2.5", _font(22), bg=(46, 22, 58, 240), border=(*pink, 225), text_col=(255, 205, 232, 255))
    _pill(bg, (765, 242, 1020, 294), "LIVE ONLINE", _font(22), bg=(20, 44, 58, 240), border=(*cyan, 225), text_col=(*cyan, 255))
    d = ImageDraw.Draw(bg)
    _text(d, (448, 355), "Tap Command Guide below or type /help to begin!", font=_font(22), fill=(255, 210, 235, 230))

    return _export(bg, "start_banner.jpg")