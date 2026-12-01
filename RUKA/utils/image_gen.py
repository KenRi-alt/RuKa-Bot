import os
import math
import urllib.request
import unicodedata
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

BG_URL = "https://ganga--link--ghhzdp9sv8hk.code.run/i/cybguwrhbh.jpg"
_BG_CACHE: Image.Image | None = None
_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_USING_CUSTOM_FONT = False

RANKS = [
    (0, "Newbie", 1),
    (100, "Genin", 2),
    (300, "Chunin", 3),
    (600, "Jonin", 4),
    (1000, "Hashira", 5),
    (2000, "Hokage", 6),
    (3500, "Ruka's Favorite", 7),
    (6000, "Mythic Sovereign", 8),
]


def _find_font_path(bold: bool = True) -> str | None:
    global _USING_CUSTOM_FONT
    custom = ["resources/font_bold.ttf", "resources/font.ttf", "resources/NotoSans-Bold.ttf"]
    for p in custom:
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
            # Keep Latin, Extended Latin, Cyrillic & safe symbols (prevents tofu □ boxes)
            if 32 <= o <= 0x024F or 0x0400 <= o <= 0x04FF or ch in "★☆✦•—–•·":
                out.append(ch)
    res = "".join(out).strip()
    if not res:
        asc = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").strip()
        res = asc or fallback
    return res


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start: int, min_s: int = 16, bold: bool = True):
    for sz in range(start, min_s - 1, -2):
        f = _font(sz, bold=bold)
        if draw.textlength(text, font=f) <= max_w:
            return f
    return _font(min_s, bold=bold)


def _get_bg_base() -> Image.Image:
    global _BG_CACHE
    if _BG_CACHE is not None:
        return _BG_CACHE.copy()
    try:
        req = urllib.request.Request(BG_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
        img = Image.open(BytesIO(raw)).convert("RGBA")
        img = ImageOps.fit(img, (1280, 720), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
        img = img.filter(ImageFilter.GaussianBlur(radius=2.2))
        _BG_CACHE = img
        return img.copy()
    except Exception:
        # Procedural midnight-sakura gradient fallback
        grad = Image.new("RGBA", (1280, 720), (14, 14, 30, 255))
        d = ImageDraw.Draw(grad)
        for y in range(720):
            t = y / 719
            r = int(16 + 22 * math.sin(t * math.pi))
            g = int(14 + 10 * t)
            b = int(34 + 30 * (1 - t))
            d.line((0, y, 1280, y), fill=(r, g, b, 255))
        return grad


def _add_glow_orb(canvas: Image.Image, cx: int, cy: int, radius: int, color: tuple[int, int, int], alpha: int = 110):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(radius=max(12, radius // 2)))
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
           fill=(14, 17, 34, 195), border=(255, 255, 255, 55), width: int = 2,
           glow: tuple[int, int, int] | None = None):
    if glow:
        g_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(g_layer).rounded_rectangle(box, radius=radius, outline=(*glow, 130), width=width + 5)
        g_layer = g_layer.filter(ImageFilter.GaussianBlur(radius=6))
        canvas.alpha_composite(g_layer)
    panel = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle(box, radius=radius, fill=fill, outline=border, width=width)
    canvas.alpha_composite(panel)


def _pill(canvas: Image.Image, box: tuple[int, int, int, int], text: str, font,
          bg=(28, 34, 62, 225), border=(120, 210, 255, 180), text_col=(255, 255, 255, 255), radius: int = 14):
    _glass(canvas, box, radius=radius, fill=bg, border=border, width=2)
    d = ImageDraw.Draw(canvas)
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    d.text((cx, cy), text, font=font, fill=text_col, anchor="mm")


def _exotic_canvas(accent1=(255, 79, 163), accent2=(76, 230, 255), tint=(18, 14, 38, 175)) -> Image.Image:
    bg = _get_bg_base()
    scrim = Image.new("RGBA", (1280, 720), tint)
    bg.alpha_composite(scrim)

    _add_glow_orb(bg, 160, 110, 240, accent1, alpha=85)
    _add_glow_orb(bg, 1120, 610, 260, accent2, alpha=80)
    _add_glow_orb(bg, 1080, 120, 170, accent1, alpha=55)

    # Outer frosted main frame + neon double bevel
    _glass(bg, (24, 24, 1256, 696), radius=28, fill=(10, 12, 26, 155), border=(*accent1, 220), width=3, glow=accent1)
    _glass(bg, (32, 32, 1248, 688), radius=24, fill=(0, 0, 0, 0), border=(*accent2, 135), width=1)

    # Top header glass strip
    _glass(bg, (44, 42, 1236, 116), radius=18, fill=(18, 22, 44, 210), border=(*accent2, 130), width=2)
    # Bottom official ribbon
    _glass(bg, (44, 632, 1236, 676), radius=14, fill=(12, 14, 30, 215), border=(*accent1, 110), width=1)

    d = ImageDraw.Draw(bg)
    # Corner crystal diamond flares (Raiha card touch)
    for cx, cy in ((46, 44), (1234, 44), (46, 674), (1234, 674)):
        _draw_sparkle(d, cx, cy, 11, (*accent2, 235))
    for sx, sy, sr in ((72, 135, 6), (1205, 138, 7), (1185, 595, 6), (78, 602, 5)):
        _draw_sparkle(d, sx, sy, sr, (255, 255, 255, 180))

    d.text(
        (640, 654),
        "RUKA SARASHINA  •  OFFICIAL GUILD EDITION  •  @RuukaChan_bot",
        font=_font(17),
        fill=(195, 210, 245, 210),
        anchor="mm",
    )
    return bg


def _circle_pfp(pfp_bytes: BytesIO | None, size: int = 180,
                ring1=(255, 79, 163), ring2=(76, 230, 255)) -> Image.Image:
    pad = 22
    full = size + pad * 2
    out = Image.new("RGBA", (full, full), (0, 0, 0, 0))

    # Neon aura behind avatar
    aura = Image.new("RGBA", (full, full), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    ad.ellipse((10, 10, full - 10, full - 10), fill=(*ring1, 140))
    aura = aura.filter(ImageFilter.GaussianBlur(radius=9))
    out.alpha_composite(aura)

    # Dual metallic ring
    d = ImageDraw.Draw(out)
    d.ellipse((14, 14, full - 14, full - 14), fill=(*ring1, 255))
    d.ellipse((18, 18, full - 18, full - 18), fill=(*ring2, 255))
    d.ellipse((21, 21, full - 21, full - 21), fill=(18, 22, 42, 255))

    pfp = None
    if pfp_bytes:
        try:
            pfp_bytes.seek(0)
            pfp = Image.open(pfp_bytes).convert("RGBA")
            pfp = ImageOps.fit(pfp, (size, size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        except Exception:
            pfp = None
    if pfp is None:
        pfp = Image.new("RGBA", (size, size), (45, 70, 140, 255))
        pd = ImageDraw.Draw(pfp)
        _draw_sparkle(pd, size // 2, size // 2, size // 3, (*ring2, 220))

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    pfp.putalpha(mask)
    out.paste(pfp, (pad, pad), pfp)

    # Accent sparkles on ring
    d = ImageDraw.Draw(out)
    _draw_sparkle(d, pad + 8, pad + 8, 9, (255, 255, 255, 240))
    _draw_sparkle(d, full - pad - 8, full - pad - 8, 8, (*ring2, 245))
    return out


def _draw_stat_badge(d: ImageDraw.ImageDraw, cx: int, cy: int, kind: str, col: tuple[int, int, int]):
    d.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=(*col, 45), outline=(*col, 220), width=2)
    if kind == "xp":
        _draw_sparkle(d, cx, cy, 12, (*col, 255))
    elif kind == "gems":
        d.polygon([(cx, cy - 12), (cx + 11, cy), (cx, cy + 12), (cx - 11, cy)], fill=(*col, 255))
    elif kind == "rep":
        _draw_star5(d, cx, cy, 12, 5, (*col, 255))
    else:
        d.line((cx - 10, cy + 10, cx + 10, cy - 10), fill=(*col, 255), width=3)
        d.line((cx - 10, cy - 10, cx + 10, cy + 10), fill=(255, 255, 255, 230), width=3)


def _rank_meta(xp: int, rank_name: str) -> tuple[int, int, int, int, str]:
    cur_req, _, stars = RANKS[0]
    nxt_req, nxt_name = None, "MAX"
    for i, (req, nm, st) in enumerate(RANKS):
        if xp >= req or nm.lower() == rank_name.lower():
            cur_req, stars = req, st
            if i + 1 < len(RANKS):
                nxt_req, nxt_name = RANKS[i + 1][0], RANKS[i + 1][1]
            else:
                nxt_req, nxt_name = None, "MAX"
    if nxt_req is None:
        return stars, xp, xp, 100, "MAX"
    span = max(1, nxt_req - cur_req)
    prog = max(0, xp - cur_req)
    pct = min(100, max(3, int((prog / span) * 100)))
    return stars, prog, span, pct, nxt_name


def _export(img: Image.Image, name: str) -> BytesIO:
    out = BytesIO()
    out.name = name
    img.convert("RGB").save(out, format="JPEG", quality=93, optimize=True)
    out.seek(0)
    return out


# ==============================================================================
# 1. ELITE TRAINER & RANK CARD (Raiha-Inspired Double-Frame + Stat Grid)
# ==============================================================================
def generate_4k_profile(
    user_name: str, user_id: int, rank: str = "Newbie", xp: int = 0,
    gems: int = 100, rep: int = 0, wins: int = 0, losses: int = 0,
    gender: str = "Not Set", spouse: str = "Single", pfp_bytes: BytesIO = None
) -> BytesIO:
    pink = (255, 79, 163)
    cyan = (76, 230, 255)
    gold = (255, 210, 87)
    bg = _exotic_canvas(accent1=pink, accent2=cyan, tint=(16, 13, 36, 180))
    d = ImageDraw.Draw(bg)

    stars, prog, span, pct, nxt_name = _rank_meta(xp, rank)

    # Top Header Crest & Star Rating
    _draw_sparkle(d, 74, 79, 16, (*pink, 255))
    d.text((104, 70), "RUKA ELITE CARD", font=_font(30), fill=(255, 255, 255, 255), anchor="lm")
    d.text((104, 98), "OFFICIAL SHINOBI & GUILD DOSSIER", font=_font(13), fill=(160, 215, 255, 210), anchor="lm")

    # Star Rating Pips (like Raiha card!)
    sx_start = 890 - stars * 24
    for i in range(stars):
        _draw_star5(d, sx_start + i * 24, 79, 9, 4, (*gold, 255))
    _pill(
        bg, (915, 56, 1218, 102), _clean(rank, "NEWBIE").upper()[:18],
        _fit_font(d, _clean(rank, "NEWBIE").upper()[:18], 270, 22, 14),
        bg=(45, 28, 68, 235), border=(*gold, 230), text_col=(*gold, 255), radius=14,
    )

    # Left Nameplate Card
    _glass(bg, (52, 134, 772, 224), radius=18, fill=(20, 24, 48, 205), border=(*cyan, 160), width=2)
    d = ImageDraw.Draw(bg)
    uname = _clean(user_name, "Adventurer")[:22]
    d.text((74, 166), uname, font=_fit_font(d, uname, 450, 36, 20), fill=(255, 205, 230, 255), anchor="lm")
    d.text((74, 202), f"Gender: {_clean(gender, 'Not Set')}   •   Partner: {_clean(spouse, 'Single')[:18]}",
           font=_font(18), fill=(175, 205, 240, 230), anchor="lm")

    # 2x2 Frosted Stat Grid (Raiha Skill/Stat Tiles)
    tot_d = wins + losses
    wr = f"{round((wins / tot_d) * 100)}%" if tot_d else "0%"
    tiles = [
        (52, 240, 402, 348, "xp", cyan, "EXPERIENCE", f"{xp:,} XP"),
        (420, 240, 772, 348, "gems", gold, "RUKA GEMS", f"{gems:,}"),
        (52, 364, 402, 472, "rep", pink, "REPUTATION", f"{rep:,} REP"),
        (420, 364, 772, 472, "duel", (255, 110, 110), "DUEL RECORD", f"{wins}W - {losses}L ({wr})"),
    ]
    for x1, y1, x2, y2, kind, col, lbl, val in tiles:
        _glass(bg, (x1, y1, x2, y2), radius=16, fill=(18, 22, 44, 210), border=(*col, 175), width=2)
        d = ImageDraw.Draw(bg)
        _draw_stat_badge(d, x1 + 42, (y1 + y2) // 2, kind, col)
        d.text((x1 + 80, y1 + 32), lbl, font=_font(15), fill=(*col, 240), anchor="lm")
        d.text((x1 + 80, y1 + 70), val, font=_fit_font(d, val, (x2 - x1) - 100, 28, 16), fill=(255, 255, 255, 255), anchor="lm")

    # True Rank Progress Panel
    _glass(bg, (52, 488, 772, 610), radius=18, fill=(18, 22, 44, 210), border=(*pink, 165), width=2)
    d = ImageDraw.Draw(bg)
    d.text((74, 518), f"NEXT RANK: {_clean(nxt_name).upper()}", font=_font(19), fill=(255, 195, 225, 255), anchor="lm")
    d.text((750, 518), f"{prog:,} / {span:,} XP ({pct}%)", font=_font(19), fill=(*cyan, 255), anchor="rm")
    d.rounded_rectangle((74, 548, 750, 580), radius=16, fill=(32, 36, 66, 255), outline=(100, 120, 170, 140), width=1)
    fill_w = max(28, int(676 * (pct / 100)))
    d.rounded_rectangle((74, 548, 74 + fill_w, 580), radius=16, fill=(*pink, 255))
    d.rounded_rectangle((78, 552, 70 + fill_w, 560), radius=6, fill=(255, 190, 230, 130))

    # Right Raiha-Style Showcase Frame
    _glass(bg, (794, 134, 1228, 610), radius=24, fill=(20, 22, 46, 210), border=(*pink, 220), width=3, glow=pink)
    _pill(bg, (824, 154, 1198, 196), f"IDNo.  {user_id}", _font(20), bg=(30, 36, 68, 235), border=(*cyan, 190), text_col=(215, 240, 255, 255))

    pfp = _circle_pfp(pfp_bytes, size=244, ring1=pink, ring2=cyan)
    bg.paste(pfp, (1011 - pfp.width // 2, 344 - pfp.height // 2), pfp)

    power = max(1000, xp * 10 + gems + wins * 250 + rep * 50)
    _glass(bg, (824, 504, 1198, 590), radius=16, fill=(36, 18, 48, 235), border=(*gold, 215), width=2)
    d = ImageDraw.Draw(bg)
    d.text((1011, 526), "— COMBAT POWER —", font=_font(15), fill=(*gold, 235), anchor="mm")
    d.text((1011, 562), f"{power:,}", font=_font(34), fill=(255, 255, 255, 255), anchor="mm")

    return _export(bg, "profile.jpg")


# ==============================================================================
# 2. GRAND ARRIVAL WELCOME CARD
# ==============================================================================
def generate_4k_welcome(user_name: str, group_name: str, pfp_bytes: BytesIO = None) -> BytesIO:
    pink = (255, 85, 175)
    cyan = (80, 225, 255)
    bg = _exotic_canvas(accent1=pink, accent2=cyan, tint=(18, 12, 38, 170))
    _add_glow_orb(bg, 640, 320, 260, pink, alpha=95)

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 74, 79, 15, (*pink, 255))
    d.text((104, 79), "NEW MEMBER ARRIVAL", font=_font(30), fill=(255, 220, 240, 255), anchor="lm")
    _pill(bg, (1020, 56, 1218, 102), "WELCOME", _font(22), bg=(28, 45, 76, 235), border=(*cyan, 220), text_col=(*cyan, 255))

    _glass(bg, (96, 136, 1184, 608), radius=26, fill=(14, 17, 36, 195), border=(*cyan, 165), width=2, glow=cyan)
    pfp = _circle_pfp(pfp_bytes, size=228, ring1=pink, ring2=cyan)
    bg.paste(pfp, (640 - pfp.width // 2, 156), pfp)

    d = ImageDraw.Draw(bg)
    w_txt = f"Welcome, {_clean(user_name, 'Friend')[:24]}!"
    d.text((640, 456), w_txt, font=_fit_font(d, w_txt, 980, 46, 24), fill=(255, 255, 255, 255), anchor="mm")

    g_txt = f"TO {_clean(group_name, 'OUR GROUP')[:34].upper()}"
    _pill(
        bg, (240, 504, 1040, 558), g_txt, _fit_font(d, g_txt, 740, 24, 15),
        bg=(32, 24, 58, 230), border=(*pink, 200), text_col=(200, 235, 255, 255), radius=18,
    )
    d = ImageDraw.Draw(bg)
    d.text((640, 584), "Check the group rules and enjoy your stay with Ruka!", font=_font(19), fill=(255, 195, 225, 230), anchor="mm")
    return _export(bg, "welcome.jpg")


# ==============================================================================
# 3. ANIME ENCYCLOPEDIA CARD
# ==============================================================================
def generate_4k_anime_card(title: str, score: str, genres: str, status: str, cover_bytes: BytesIO = None) -> BytesIO:
    gold = (255, 205, 85)
    pink = (255, 85, 170)
    bg = _exotic_canvas(accent1=gold, accent2=pink, tint=(18, 14, 34, 180))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 74, 79, 15, (*gold, 255))
    d.text((104, 79), "RUKA ANIME ENCYCLOPEDIA", font=_font(30), fill=(*gold, 255), anchor="lm")
    st_clean = _clean(status, "UNKNOWN").upper()[:16]
    _pill(bg, (940, 56, 1218, 102), st_clean, _fit_font(d, st_clean, 240, 20, 13), bg=(45, 22, 54, 235), border=(*pink, 220), text_col=(255, 200, 230, 255))

    _glass(bg, (64, 144, 388, 598), radius=20, fill=(20, 22, 44, 220), border=(*gold, 220), width=3, glow=gold)
    if cover_bytes:
        try:
            cover_bytes.seek(0)
            cover = Image.open(cover_bytes).convert("RGBA")
            cover = ImageOps.fit(cover, (304, 434), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", (304, 434), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 304, 434), radius=14, fill=255)
            cover.putalpha(mask)
            bg.paste(cover, (74, 154), cover)
        except Exception:
            pass

    _glass(bg, (414, 144, 1216, 598), radius=22, fill=(16, 19, 40, 205), border=(*pink, 175), width=2)
    d = ImageDraw.Draw(bg)
    t_clean = _clean(title, "Unknown Title")[:34]
    d.text((448, 210), t_clean, font=_fit_font(d, t_clean, 730, 42, 22), fill=(255, 255, 255, 255), anchor="lm")
    d.line((448, 256, 1180, 256), fill=(*pink, 170), width=2)

    _pill(bg, (448, 290, 740, 348), f"RATING: {_clean(score, 'N/A')}", _font(24), bg=(48, 36, 22, 230), border=(*gold, 220), text_col=(*gold, 255))
    d = ImageDraw.Draw(bg)
    g_clean = _clean(genres, "Anime")[:42]
    d.text((448, 404), "GENRES", font=_font(16), fill=(150, 210, 255, 230), anchor="lm")
    d.text((448, 442), g_clean, font=_fit_font(d, g_clean, 730, 26, 16), fill=(220, 235, 255, 255), anchor="lm")
    _pill(bg, (448, 504, 820, 560), f"STATUS: {st_clean}", _font(22), bg=(36, 22, 56, 230), border=(*pink, 200), text_col=(255, 190, 225, 255))
    return _export(bg, "anime.jpg")


# ==============================================================================
# 4. NAKAMA LINEAGE FAMILY TREE
# ==============================================================================
def generate_family_tree(
    user_name: str, user_pfp: BytesIO | None,
    spouse_name: str = None, spouse_pfp: BytesIO | None = None,
    members: list[tuple[str, str, BytesIO | None]] = None, married_dur: str = ""
) -> BytesIO:
    mint = (95, 240, 175)
    pink = (255, 95, 180)
    cyan = (80, 215, 255)
    gold = (255, 210, 90)
    bg = _exotic_canvas(accent1=mint, accent2=pink, tint=(12, 20, 34, 180))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 74, 79, 15, (*mint, 255))
    title = f"{_clean(user_name, 'USER').upper()[:16]}'S FAMILY TREE"
    d.text((104, 79), title, font=_fit_font(d, title, 760, 30, 18), fill=(*mint, 255), anchor="lm")
    _pill(bg, (960, 56, 1218, 102), "NAKAMA LINEAGE", _font(20), bg=(20, 42, 40, 235), border=(*mint, 220), text_col=(200, 255, 225, 255))

    _glass(bg, (52, 134, 1228, 612), radius=24, fill=(14, 18, 36, 195), border=(*mint, 140), width=2)
    d = ImageDraw.Draw(bg)

    if spouse_name:
        ux, sx = 430, 850
        d.line((ux, 242, sx, 242), fill=(*pink, 255), width=6)
        m_lbl = f"MARRIED {_clean(married_dur, '')}".strip()
        _pill(bg, (540, 166, 740, 204), m_lbl, _font(17), bg=(55, 20, 48, 240), border=(*pink, 230), text_col=(255, 195, 230, 255), radius=12)
        sp = _circle_pfp(spouse_pfp, size=136, ring1=pink, ring2=gold)
        bg.paste(sp, (sx - sp.width // 2, 242 - sp.height // 2), sp)
        _pill(bg, (sx - 125, 328, sx + 125, 366), f"{_clean(spouse_name)[:14]} (Spouse)", _font(18), bg=(32, 22, 48, 230), border=(*pink, 200), radius=12)
    else:
        ux = 640

    up = _circle_pfp(user_pfp, size=144, ring1=cyan, ring2=mint)
    bg.paste(up, (ux - up.width // 2, 242 - up.height // 2), up)
    _pill(bg, (ux - 120, 328, ux + 120, 366), f"{_clean(user_name)[:14]} (You)", _font(19), bg=(20, 34, 58, 230), border=(*cyan, 210), radius=12)

    members = (members or [])[:4]
    d = ImageDraw.Draw(bg)
    if members:
        d.line((640, 366, 640, 412), fill=(*mint, 235), width=5)
        xs = [640] if len(members) == 1 else ([430, 850] if len(members) == 2 else ([300, 640, 980] if len(members) == 3 else [215, 500, 780, 1065]))
        if len(xs) > 1:
            d.line((xs[0], 412, xs[-1], 412), fill=(*mint, 235), width=5)
        rel_cols = {"Mom": gold, "Dad": gold, "Parent": gold, "Child": cyan, "Sibling": (190, 120, 255), "Pet": pink}
        for x, (m_name, rel, m_pfp) in zip(xs, members):
            col = rel_cols.get(rel, mint)
            d = ImageDraw.Draw(bg)
            d.line((x, 412, x, 444), fill=(*col, 235), width=5)
            mp = _circle_pfp(m_pfp, size=110, ring1=col, ring2=mint)
            bg.paste(mp, (x - mp.width // 2, 500 - mp.height // 2), mp)
            lbl = f"{_clean(m_name)[:11]} ({_clean(rel)[:7]})"
            _pill(bg, (x - 116, 566, x + 116, 600), lbl, _fit_font(d, lbl, 212, 17, 13), bg=(18, 24, 46, 235), border=(*col, 200), radius=11)
    else:
        d.text((640, 490), "No family members yet — use /adopt, /sibling, /makemom, or /makedad!", font=_font(22), fill=(195, 225, 245, 225), anchor="mm")

    return _export(bg, "tree.jpg")


# ==============================================================================
# 5. 15H BLACK-MARKET GEAR SHOP BANNER
# ==============================================================================
def generate_shop_banner(gems: int, items: list[dict], rem_str: str, ruka_bytes: BytesIO = None) -> BytesIO:
    gold = (255, 208, 82)
    violet = (185, 95, 255)
    pink = (255, 85, 170)
    cyan = (80, 225, 255)
    bg = _exotic_canvas(accent1=gold, accent2=violet, tint=(18, 12, 36, 182))

    d = ImageDraw.Draw(bg)
    _draw_sparkle(d, 74, 79, 15, (*gold, 255))
    d.text((104, 79), "RUKA'S 15H GEAR SHOP", font=_font(30), fill=(*gold, 255), anchor="lm")
    _pill(bg, (740, 56, 976, 102), f"RESETS {rem_str}", _font(19), bg=(26, 36, 66, 235), border=(*cyan, 210), text_col=(*cyan, 255))
    _pill(bg, (992, 56, 1218, 102), f"{gems:,} GEMS", _font(20), bg=(48, 36, 18, 235), border=(*gold, 230), text_col=(*gold, 255))

    # Right Shopkeeper Showcase
    _glass(bg, (848, 136, 1228, 610), radius=24, fill=(22, 18, 46, 210), border=(*pink, 200), width=2, glow=pink)
    rp = _circle_pfp(ruka_bytes, size=220, ring1=pink, ring2=gold)
    bg.paste(rp, (1038 - rp.width // 2, 286 - rp.height // 2), rp)
    d = ImageDraw.Draw(bg)
    d.text((1038, 444), "SHOPKEEPER RUKA", font=_font(24), fill=(255, 200, 230, 255), anchor="mm")
    _pill(bg, (886, 474, 1190, 518), "FLASH DEALS: -20% OFF", _font(18), bg=(54, 22, 48, 235), border=(*gold, 210), text_col=(*gold, 255))
    d = ImageDraw.Draw(bg)
    d.text((1038, 558), "Rotation switches every 15h", font=_font(17), fill=(185, 210, 245, 225), anchor="mm")

    # Left 4 Frosted Item Cards
    rarity_cols = [gold, pink, cyan, violet]
    y = 140
    for idx, it in enumerate(items[:4]):
        col = rarity_cols[idx % len(rarity_cols)]
        _glass(bg, (52, y, 822, y + 104), radius=16, fill=(18, 22, 44, 215), border=(*col, 180), width=2)
        d = ImageDraw.Draw(bg)
        # Left rarity accent bar
        d.rounded_rectangle((62, y + 14, 72, y + 90), radius=5, fill=(*col, 255))
        nm = _clean(it.get("name", "Item"), "Item")[:28]
        ds = _clean(it.get("desc", ""), "")[:48]
        d.text((92, y + 34), nm, font=_fit_font(d, nm, 490, 26, 17), fill=(255, 255, 255, 255), anchor="lm")
        d.text((92, y + 72), ds, font=_fit_font(d, ds, 510, 18, 13), fill=(180, 205, 240, 235), anchor="lm")
        _pill(bg, (630, y + 26, 804, y + 78), f"{it['price']:,} G", _font(22), bg=(46, 36, 16, 240), border=(*gold, 230), text_col=(*gold, 255), radius=12)
        y += 118

    return _export(bg, "shop.jpg")