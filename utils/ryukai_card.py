"""Génération locale de la carte de profil RYUKAI, thème dragon céleste."""

import io
import os

from PIL import Image, ImageDraw, ImageFont


WIDTH, HEIGHT = 1200, 675
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT_DIR = os.path.join(_BASE_DIR, "assets", "fonts")
_DRAGON_ASSET = os.path.join(_BASE_DIR, "assets", "ryukai", "celestial-dragon-crest.png")
_FONT_CANDIDATES = [
    os.path.join(_FONT_DIR, "ryukai.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]
_BOLD_FONT_CANDIDATES = [
    os.path.join(_FONT_DIR, "ryukai_bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
]


def _font(candidates: list[str], size: int):
    for path in candidates:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _fitted_font(text: str, max_width: int, start_size: int, bold: bool = False):
    candidates = _BOLD_FONT_CANDIDATES if bold else _FONT_CANDIDATES
    for size in range(start_size, 13, -2):
        font = _font(candidates, size)
        if font.getlength(text) <= max_width:
            return font
    return _font(candidates, 13)


def _avatar(avatar_bytes: bytes, size: int) -> Image.Image:
    avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    avatar.thumbnail((size, size), Image.LANCZOS)
    square = Image.new("RGBA", (size, size), (20, 21, 25, 255))
    square.paste(avatar, ((size - avatar.width) // 2, (size - avatar.height) // 2))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((3, 3, size - 3, size - 3), fill=255)
    result = Image.new("RGBA", (size, size))
    result.paste(square, (0, 0), mask)
    return result


def _paste_dragon(image: Image.Image, position=(684, 62), size=495, opacity=0.4):
    """Pose l'emblème en filigrane, sans empêcher la lecture des données."""
    if not os.path.isfile(_DRAGON_ASSET):
        return
    dragon = Image.open(_DRAGON_ASSET).convert("RGBA")
    dragon.thumbnail((size, size), Image.LANCZOS)
    alpha = dragon.getchannel("A").point(lambda value: int(value * opacity))
    dragon.putalpha(alpha)
    image.paste(dragon, position, dragon)


def _label(draw: ImageDraw.ImageDraw, x: int, y: int, label: str, value: str, width: int):
    label_font = _font(_FONT_CANDIDATES, 17)
    value_font = _fitted_font(value.upper(), width, 27, bold=True)
    draw.rectangle((x, y + 7, x + 4, y + 22), fill=(157, 35, 48))
    draw.text((x + 13, y), label.upper(), font=label_font, fill=(166, 172, 182))
    draw.text((x, y + 29), value.upper(), font=value_font, fill=(238, 239, 241))


def _stat_box(draw: ImageDraw.ImageDraw, x: int, title: str, wins: int, losses: int):
    y, w, h = 492, 314, 137
    draw.rounded_rectangle((x, y, x + w, y + h), radius=10, fill=(18, 20, 26), outline=(75, 30, 37), width=2)
    draw.rectangle((x + 1, y + 1, x + w - 1, y + 5), fill=(145, 31, 42))
    draw.text((x + 20, y + 20), title.upper(), font=_font(_FONT_CANDIDATES, 17), fill=(174, 180, 189))
    draw.text((x + 19, y + 48), str(wins), font=_font(_BOLD_FONT_CANDIDATES, 56), fill=(240, 241, 243))
    draw.text((x + 110, y + 74), "VICTOIRES", font=_font(_FONT_CANDIDATES, 15), fill=(151, 157, 168))
    draw.text((x + 20, y + 109), f"{losses} défaite{'s' if losses != 1 else ''}", font=_font(_FONT_CANDIDATES, 16), fill=(154, 49, 60))


def generate_ryukai_card_sync(avatar_bytes: bytes, display_name: str, profile: dict) -> io.BytesIO:
    """Rend la carte RYUKAI sous la forme d'un dossier de guerre draconique."""
    image = Image.new("RGB", (WIDTH, HEIGHT), (9, 11, 15))
    draw = ImageDraw.Draw(image)

    for y in range(HEIGHT):
        shade = 18 + int(y / HEIGHT * 12)
        draw.line((0, y, WIDTH, y), fill=(shade, shade + 2, shade + 6))
    draw.ellipse((782, 83, 1122, 423), fill=(70, 18, 25), outline=(135, 37, 48), width=2)
    for offset in range(-600, WIDTH, 72):
        draw.line((offset, HEIGHT, offset + 560, 0), fill=(31, 34, 41), width=1)

    _paste_dragon(image)
    draw.rounded_rectangle((18, 18, WIDTH - 18, HEIGHT - 18), radius=16, outline=(116, 34, 45), width=2)
    draw.rounded_rectangle((29, 29, WIDTH - 29, HEIGHT - 29), radius=11, outline=(57, 62, 72), width=1)
    draw.rectangle((54, 56, 60, 132), fill=(157, 35, 48))
    draw.text((78, 52), "RYUKAI", font=_font(_BOLD_FONT_CANDIDATES, 47), fill=(239, 240, 242))
    draw.text((80, 109), "DRAGON DOSSIER  //  WAR ARCHIVE", font=_font(_FONT_CANDIDATES, 16), fill=(177, 181, 188))
    draw.line((78, 143, 590, 143), fill=(104, 33, 43), width=2)

    avatar_size, ax, ay = 150, 78, 183
    draw.ellipse((ax - 12, ay - 12, ax + avatar_size + 12, ay + avatar_size + 12), fill=(86, 22, 31), outline=(190, 193, 200), width=2)
    portrait = _avatar(avatar_bytes, avatar_size)
    image.paste(portrait, (ax, ay), portrait)

    name_font = _fitted_font(display_name.upper(), 420, 44, bold=True)
    draw.text((267, 186), display_name.upper(), font=name_font, fill=(247, 247, 248))
    draw.text((269, 244), "MEMBRE CERTIFIÉ RYUKAI", font=_font(_FONT_CANDIDATES, 16), fill=(174, 54, 66))
    _label(draw, 268, 292, "Team", profile["team"], 135)
    _label(draw, 445, 292, "Rank", profile["rank_name"], 140)
    _label(draw, 620, 292, "Niveau", str(profile.get("level", 0)), 95)
    _label(draw, 78, 383, "Platform", profile["platform"], 226)
    _label(draw, 370, 383, "Region", profile["region"], 170)
    _label(draw, 620, 383, "XP", str(profile.get("xp", 0)), 95)

    draw.text((750, 439), "THE SILVER COIL", font=_font(_BOLD_FONT_CANDIDATES, 19), fill=(211, 214, 219))
    draw.text((752, 466), "RYUKAI WAR INTELLIGENCE", font=_font(_FONT_CANDIDATES, 14), fill=(165, 56, 67))

    _stat_box(draw, 78, "War Wins", profile["war_wins"], profile["war_losses"])
    _stat_box(draw, 443, "Pub War Wins", profile["pub_war_wins"], profile["pub_war_losses"])
    _stat_box(draw, 808, "1v1 Wins", profile["duel_wins"], profile["duel_losses"])

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    buffer.seek(0)
    return buffer

def member_event_card(avatar_bytes: bytes | None, name: str, server: str, count: int | None, joined: bool) -> io.BytesIO:
    """Carte de bienvenue ou d’adieu personnalisée, au format bannière Discord."""
    width, height = WIDTH, 460
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        shade = 14 + 10 * y // height
        draw.line((0, y, width, y), fill=(shade, shade + 2, shade + 6))

    accent = (191, 55, 66) if joined else (151, 158, 171)
    draw.polygon([(865, 0), (width, 0), (width, height), (708, height)], fill=(37, 22, 29))
    for x in range(900, 1460, 42):
        draw.line((x, 0, x - 158, height), fill=(53, 35, 42))
    draw.ellipse((821, 51, 1143, 373), fill=(96, 28, 37), outline=(141, 48, 57), width=2)
    _paste_dragon(image, (787, 17), 392, 0.88)
    draw.rounded_rectangle((14, 14, width - 15, height - 15), radius=13, outline=(106, 49, 59), width=2)
    draw.rectangle((50, 52, 56, 82), fill=accent)
    draw.text((71, 48), "RYUKAI", font=_font(_BOLD_FONT_CANDIDATES, 29), fill=(240, 240, 242))
    draw.line((52, 102, 725, 102), fill=(82, 61, 69))
    draw.text((54, 126), "BIENVENUE" if joined else "AU REVOIR", font=_font(_BOLD_FONT_CANDIDATES, 52),
              fill=(240, 240, 242))
    x, y, size = 56, 219, 108
    draw.ellipse((x - 5, y - 5, x + size + 5, y + size + 5), fill=(44, 44, 53), outline=accent, width=3)
    portrait = None
    if avatar_bytes:
        try:
            portrait = _avatar(avatar_bytes, size)
        except (OSError, ValueError):
            pass
    if portrait is None:
        draw.text((x + size // 2, y + size // 2), name[:1].upper() or "?", anchor="mm",
                  font=_font(_BOLD_FONT_CANDIDATES, 52), fill=(227, 227, 231))
    else:
        image.paste(portrait, (x, y), portrait)

    def fitted_line(x, y, value, room, size, bold, color):
        value = " ".join(value.split())
        font = _fitted_font(value, room, size, bold=bold)
        if font.getlength(value) > room:
            while value and font.getlength(value + "…") > room:
                value = value[:-1]
            value += "…"
        draw.text((x, y), value, font=font, fill=color)

    fitted_line(194, 226, name, 540, 43, True, (244, 244, 246))
    fitted_line(196, 288, server, 540, 26, False, (187, 190, 201))
    draw.line((52, 362, 725, 362), fill=(82, 61, 69))
    if count is not None:
        total = f"{count:,}".replace(",", " ")
        draw.text((54, 389), f"{total} membre{'s' if count != 1 else ''} sur le serveur",
                  font=_font(_FONT_CANDIDATES, 22), fill=(203, 205, 211))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer
