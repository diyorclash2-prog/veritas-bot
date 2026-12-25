"""Offline Qitmir templates. Input text is never executed or sent to a provider."""

import re
import zlib
from functools import lru_cache
from io import BytesIO
from math import cos, pi, sin

from PIL import Image, ImageDraw, ImageFilter, ImageFont

INK, GOLD, PAPER = "#17172D", "#FFCA49", "#FFF8EB"
PALETTES = (
    ("#FFBB38", "#FFDB63", "#FF745A"),
    ("#50D1C0", "#92F1D7", "#A496F6"),
    ("#A695FC", "#CAB9FF", "#FFBB48"),
    ("#FF887A", "#FFB79C", "#61DDCC"),
)
# Each entry is setup, middle beat, payoff and a short standalone reaction.
BITS = (
    (
        r"kitob|o[‘’ʻʼ']?qi|roman|sahifa|bob|mutolaa|китоб",
        (
            (
                "Faqat bir bob o‘qiyman.",
                "Qushlar sayrayapti…",
                "Xatcho‘pni ertalabki nonga qo‘yibman.",
                "Yana bir bob!",
            ),
            (
                "Kitobni yopdim.",
                "Qahramon nima bo‘ldi?",
                "Ko‘zimni yumsam, davomi boshlanyapti.",
                "Davomi qani?",
            ),
        ),
    ),
    (
        r"uyqu|uxla|budil|tong|ertalab|besh daqiqa\b|uyg[o‘’]|dushanba|уйқу",
        (
            (
                "Ertaga vaqtli turaman.",
                "Beshta budilnik qo‘ydim.",
                "Birinchisi qolgan to‘rttasini uyg‘otdi.",
                "Yana besh daqiqa!",
            ),
            (
                "Besh daqiqa mizg‘iyman.",
                "Ko‘zimni yumdim…",
                "O‘sha besh daqiqada fasl almashibdi.",
                "Tong otdimi?",
            ),
        ),
    ),
    (
        r"choy|qahva|kofe|coffee|чай|чой",
        (
            (
                "Bir piyola choyga kiring.",
                "Choy uch marta yangilandi.",
                "Choy tugadi. Endi asosiy gapga o‘tamiz.",
                "Choy bormi?",
            ),
            ("Bir piyola ichaman.", "Piyolani qaytarib berdim.", "Bo‘sh qaytarishmas ekan.", "Yana quy!"),
        ),
    ),
    (
        r"ovqat|osh\b|somsa|palov|parhez|dieta|shirin|qorin|taom|ош\b",
        (
            ("Bugun parhezdaman.", "Osh dam yebdi.", "Men ham parhezdan bir kun dam oldim.", "Bitta tatib!"),
            (
                "Faqat bitta somsa.",
                "Jufti yolg‘iz qoldi…",
                "Men bunaqa ayriliqqa chiday olmayman.",
                "Juft bo‘lsin!",
            ),
        ),
    ),
    (
        r"yol|yo‘l|yo’l|kelyap|yetib|chiqdim|kechik|daqiqada|manzil|kutib|yoʻl",
        (
            ("Yo‘ldaman!", "Manzilni so‘rashyapti.", "Hozircha yotoqdan eshikkacha yetdim.", "Yetib qoldim!"),
            ("Besh daqiqada boraman.", "Bir soat o‘tdi.", "Endi o‘sha besh daqiqa boshlandi.", "Sal qoldi!"),
        ),
    ),
    (
        r"imtihon|dars|maktab|talaba|test|vazifa|ustoz|baho|дарс",
        (
            (
                "Hammasini yodladim.",
                "Savolni o‘qidim…",
                "Miyam javob o‘rniga bet raqamini aytdi.",
                "Oson ekan-ku!",
            ),
            (
                "Darsga tayyorman.",
                "Daftarni ochdim.",
                "Kecha chizgan uyimga yana bir qavat qo‘shdim.",
                "Tanaffusmi?",
            ),
        ),
    ),
    (
        r"futbol|stadion|gol\b|hakam|penalti|jamoa|футбол",
        (
            ("Hujumga o‘tamiz!", "Murabbiy eshitmadi.", "Televizorga yaqinroq o‘tirdim.", "Pas ber!"),
            ("Bizda taktika zo‘r.", "Maydonga kim tushadi?", "Hamma murabbiy ekan.", "Gol bo‘ldi!"),
        ),
    ),
    (
        r"dastur|kod\b|bug\b|python|kompyuter|server|deploy|bot\b",
        (
            ("Bitta joyini tuzatdim.", "Xato yo‘qoldi.", "Dastur ham.", "Tegma, ishlayapti!"),
            ("Nega ishlamayapti?", "Qayta yoqdim…", "Endi nega ishlayapti?", "Sir saqlaymiz!"),
        ),
    ),
    (
        r"ertaga|keyin|boshlay|reja|va[’‘'ʻ]?da|sport|yugur|ish\b|эртага",
        (
            ("Ertadan boshlayman.", "Taqvimga qaradim.", "Unda faqat bugun chiqyapti.", "Ertadan!"),
            (
                "Rejani yozib chiqdim.",
                "Birinchi bandni bajardim.",
                "Birinchi band «reja tuzish» edi.",
                "Reja tayyor!",
            ),
        ),
    ),
    (
        r"chat|guruh|xabar|telegram|yozish|gruh|jim\b|гуруҳ",
        (
            ("Guruhni bir zumga yopdim.", "Qaytib kirsam…", "Bosh qahramon men ekanman.", "Men yo‘g‘imda?!"),
            ("Hech kim yozmayapti.", "Telefonni qo‘ydim.", "Hamma shuni kutgan ekan.", "Kim bor?"),
        ),
    ),
    (
        r".*",
        (
            ("Bir gap bor…", "Qulog‘imni tutdim.", "Ikkinchisini ham tutaymi?", "Quloq sizda!"),
            (
                "Buni hech kimga aytmaymiz.",
                "Qitmir eshitib qoldi.",
                "Endi ikki quloq ortiqcha biladi.",
                "Men eshitmadim!",
            ),
            ("Bu gapni yozib qo‘ying.", "Qalam topdim.", "Endi kim nimani aytgandi?", "Yozib oldim!"),
            (
                "Bugun jiddiy bo‘laman.",
                "Kulmayman dedim-u…",
                "Quloqlarim meni sotib qo‘ydi.",
                "Jiddiy aytyapsizmi?",
            ),
        ),
    ),
)


def _script(text, seed, quote):
    cleaned = " ".join(re.findall(r"[\w‘’ʻʼ'«».,!?:;…()\-]+", text[:1200]))
    key = next(
        (
            lines
            for pattern, lines in BITS[:-1]
            if re.search(r"\b(?:" + pattern + ")", cleaned, re.IGNORECASE)
        ),
        BITS[-1][1],
    )
    index = zlib.crc32(cleaned.encode()) + zlib.crc32(str(seed).encode())
    setup, beat, payoff, reaction = key[index % len(key)]
    if quote and len(cleaned.split()) >= 2:
        setup = cleaned if len(cleaned) <= 76 else cleaned[:75].rstrip() + "…"
    return (setup, beat, payoff, reaction), index


@lru_cache(maxsize=1)
def _fallback():
    # PyMuPDF (already used for books) bundles a Cyrillic-capable bold typeface.
    import fitz

    return fitz.Font(fontname="hebo").buffer


def _font(size):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except OSError:
        try:
            return ImageFont.truetype(BytesIO(_fallback()), size)
        except (ImportError, RuntimeError, OSError):
            return ImageFont.load_default(size=size)


def _layout(text, width, height, size):
    """Wrap without splitting words and fall back to an ellipsis on long tokens."""
    while True:
        font = _font(size)
        lines = []
        for word in text.split():
            if lines and font.getlength(lines[-1] + " " + word) <= width:
                lines[-1] += " " + word
            else:
                lines.append(word)
        stride = round(size * 1.19)
        if len(lines) * stride <= height and all(font.getlength(s) <= width for s in lines):
            break
        if size <= 30:
            limit = max(1, height // stride)
            if len(lines) > limit:
                lines = lines[:limit]
                lines[-1] += "…"
            for i, line in enumerate(lines):
                while font.getlength(line) > width and len(line) > 1:
                    line = line.rstrip("…")[:-1] + "…"
                lines[i] = line
            break
        size = max(30, size - 3)
    return font, lines, stride


def _label(draw, text, box, size, fill=INK):
    x, y, w, h = box
    font, lines, stride = _layout(text, w, h, size)
    center = y + (h - stride * (len(lines) - 1)) / 2
    for i, line in enumerate(lines):
        l, t, r, b = font.getbbox(line)
        draw.text(
            (round(x + (w - r - l) / 2), round(center + i * stride - (b + t) / 2)), line, font=font, fill=fill
        )


def _star(d, x, y, s, fill):
    d.polygon(
        [
            (x + dx * s, y + dy * s)
            for dx, dy in (
                (0, -1),
                (0.24, -0.25),
                (0.82, 0),
                (0.24, 0.25),
                (0, 1),
                (-0.24, 0.25),
                (-0.82, 0),
                (-0.24, -0.25),
            )
        ],
        fill,
    )


def _rabbit(mood):
    """A 640-unit illustration, with independent eye, brow, ear and smile poses."""
    img = Image.new("RGBA", (640, 640))
    d = ImageDraw.Draw(img)
    white, shade, pink = "#FFFDF6", "#C8C4EC", "#FF8E91"
    navy, trim = "#303358", "#515480"

    def oval(box, ink, border=None, width=7):
        d.ellipse(box, ink, outline=border, width=width)

    def path(pts, color=INK, w=8):
        d.line(pts, color, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            a = w // 2
            oval((x - a, y - a, x + a, y + a), color)

    # Rounded, visibly tilted ears. Rotating the drawn components also rotates highlights.
    for side in [-1, 1]:
        ear = Image.new("RGBA", (150, 324))
        brush = ImageDraw.Draw(ear)
        brush.ellipse((4, 3, 146, 320), shade, outline=INK, width=10)
        brush.ellipse((17, 12, 127, 296), white)
        brush.ellipse((36, 47, 114, 293), pink)
        brush.ellipse((50, 55, 83, 112), "#FFC5B6")
        tilt = {"grin": 17, "gasp": 6, "wink": 29, "laugh": 19}[mood] + (7 if side == 1 else 0)
        ear = ear.rotate(-side * tilt, Image.Resampling.BICUBIC, expand=True)
        center = 320 + side * (92 + tilt)
        img.alpha_composite(ear, (center - ear.width // 2, 170 - ear.height // 2))
    # Hoodie, piping and stitched shoulders.
    oval((109, 149, 531, 534), navy, INK, 11)
    oval((124, 161, 516, 504), GOLD)
    oval((131, 169, 509, 501), INK)
    d.rounded_rectangle((120, 428, 520, 625), 93, navy, outline=INK, width=11)
    d.rounded_rectangle((178, 478, 463, 618), 48, "#20223E")
    d.rounded_rectangle((125, 423, 514, 539), 54, trim, outline=INK, width=8)
    path([(170, 474), (243, 507), (320, 545), (412, 499), (482, 472)], INK, 24)
    path([(170, 474), (243, 507), (320, 545), (412, 499), (482, 472)], GOLD, 9)
    for x in (242, 398):
        path([(x, 526), (x, 582)], GOLD, 6)
        oval((x - 6, 568, x + 6, 587), GOLD)
    d.polygon([(290, 559), (309, 559), (320, 582), (331, 559), (350, 559), (320, 608)], GOLD)
    # Soft cheeks and white muzzle.
    oval((101, 187, 539, 512), shade, INK, 11)
    oval((116, 198, 524, 484), white)
    for x in (169, 471):
        oval((x - 31, 374, x + 31, 404), "#FFB6A7")
        for xx in (x - 10, x, x + 10):
            path([(xx + 3, 383), (xx - 2, 393)], pink, 4)
    for i, x in enumerate((235, 405)):
        brow = 260 + (15 if (i == 0 and mood in ("wink", "grin")) else 0)
        if mood == "laugh" or (mood == "wink" and i):
            path([(x - 40, 353), (x - 7, 322), (x + 37, 350)], INK, 13)
            if mood == "laugh":
                oval((x + 28 if i else x - 62, 350, x + 62 if i else x - 28, 381), "#71DEFA", INK, 4)
        else:
            oval((x - 53, 276, x + 53, 384), "#FFFFFF", INK, 7)
            shift = 0 if mood == "gasp" else 12
            center = x + shift
            r = 27 if mood == "gasp" else 35
            oval((center - r, 324 - r, center + r, 324 + r + 9), INK)
            oval((center - 16, 303, center - 1, 319), white)
            oval((center + 7, 330, center + 15, 338), GOLD)
            if mood == "grin":
                y1, y2 = (294, 316) if i == 0 else (307, 276)
                d.polygon([(x - 56, 266), (x + 56, 266), (x + 56, y2), (x - 56, y1)], white)
                path([(x - 51, y1), (x + 51, y2)], INK, 9)
        if mood in ("gasp", "laugh"):
            d.arc((x - 35, 237, x + 35, 286), 196, 344, INK, 9)
        else:
            path([(x - 36, brow + (0 if i == 0 else 7)), (x + 20, brow + (-9 if i else 8))], INK, 10)
    # Nose, teeth and punchline.
    d.rounded_rectangle((303, 369, 337, 386), 8, INK)
    d.polygon([(305, 381), (335, 381), (320, 395)], INK)
    if mood == "gasp":
        oval((291, 403, 349, 474), INK)
        oval((301, 445, 337, 466), pink)
    elif mood == "laugh":
        d.chord((241, 336, 399, 470), 0, 180, INK)
        oval((277, 433, 363, 461), pink)
        d.rounded_rectangle((299, 403, 341, 425), 4, white)
        path([(320, 404), (320, 420)], shade, 3)
    else:
        d.rounded_rectangle((305, 416, 343, 451), 7, white, INK, 5)
        path([(324, 424), (324, 445)], INK, 3)
        d.arc((250, 349, 396, 431), 22, 145, INK, 9)
        path([(382, 385), (398, 402)], INK, 7)
    # Paws.
    for x in (148, 492):
        oval((x - 47, 518, x + 47, 607), shade, INK, 9)
        oval((x - 37, 526, x + 37, 585), white)
        for dx in (-10, 10):
            path([(x + dx, 532), (x + dx, 546)], INK, 4)
    return img


def _rays(d, x, y, palette):
    for n in range(15):
        a = n * 2 * pi / 15
        d.polygon(
            [
                (x, y),
                (x + 1600 * cos(a), y + 1600 * sin(a)),
                (x + 1600 * cos(a + 0.22), y + 1600 * sin(a + 0.22)),
            ],
            palette[1],
        )
    for xx, yy in ((50, 50), (910, 910), (910, 50), (50, 910)):
        for i in range(7):
            for j in range(7 - i):
                cx = xx + (1 if xx < 480 else -1) * 25 * i
                cy = yy + (1 if yy < 480 else -1) * 25 * j
                r = 8 - i - j
                d.ellipse((cx - r, cy - r, cx + r, cy + r), palette[2])


def _put(img, mood, x, y, size):
    img.alpha_composite(_rabbit(mood).resize((size, size), Image.Resampling.LANCZOS), (x, y))


def _meme(words, palette, mood):
    img = Image.new("RGBA", (960, 960), palette[0])
    d = ImageDraw.Draw(img)
    _rays(d, 480, 473, palette)
    for x, y, s in ((144, 358, 48), (807, 515, 53), (743, 302, 28), (183, 619, 31)):
        _star(d, x + 4, y + 5, s + 6, INK)
        _star(d, x, y, s, PAPER)
    d.rounded_rectangle((31, 33, 929, 228), 48, PAPER, INK, 8)
    _label(d, words[0], (64, 52, 832, 158), 66)
    _put(img, mood, 184, 221, 592)
    d.rounded_rectangle((31, 753, 929, 930), 47, INK)
    _label(d, words[2], (66, 767, 828, 146), 65, PAPER)
    return img


def _sticker(words, palette, mood):
    img = Image.new("RGBA", (960, 960))
    d = ImageDraw.Draw(img)
    _put(img, mood, 88, 30, 784)
    for x, y, s in ((142, 303, 44), (100, 492, 33), (824, 230, 63), (856, 592, 35)):
        _star(d, x, y, s + 11, INK)
        _star(d, x, y, s, GOLD)
    d.rounded_rectangle((51, 719, 909, 895), 74, INK)
    d.rounded_rectangle((62, 730, 898, 882), 65, palette[1])
    _label(d, words[3], (89, 734, 782, 145), 92)
    # A continuous white die-cut edge remains readable in dark and light chats.
    mask = img.getchannel("A").resize((240, 240)).filter(ImageFilter.MaxFilter(11))
    edge = Image.new("RGBA", img.size, "white")
    edge.putalpha(mask.resize(img.size, Image.Resampling.BICUBIC))
    edge.alpha_composite(img)
    return edge


def _comic(words, palette, mood):
    img = Image.new("RGBA", (960, 960), INK)
    for i, (x, y, w, h) in enumerate(((14, 14, 932, 431), (14, 459, 459, 487), (487, 459, 459, 487))):
        panel = Image.new("RGBA", (w, h), palette[i])
        d = ImageDraw.Draw(panel)
        if i == 0:
            d.rounded_rectangle((24, 52, 487, 376), 45, PAPER, INK, 6)
            d.polygon([(480, 242), (532, 298), (472, 291)], PAPER)
            _label(d, words[i], (45, 69, 421, 288), 50)
            _put(panel, "grin", 464, 9, 438)
            _star(d, 856, 93, 45, PAPER)
        else:
            if i == 2:
                _rays(d, 235, 348, (palette[2], palette[1], palette[0]))
            d.rounded_rectangle((12, 13, 445, 187), 32, PAPER, INK, 6)
            _label(d, words[i], (25, 26, 407, 147), 41)
            _put(panel, "gasp" if i == 1 else mood, 59, 186, 341)
            _star(d, 55, 333, 26, PAPER)
            _star(d, 374, 270, 30, INK)
        img.alpha_composite(panel, (x, y))
    return img


def humor_card(kind, text, *, seed=0, quote=True):
    """Return square PNG bytes. Set quote=False for any unapproved chat excerpt."""
    templates = {"meme": _meme, "comic": _comic, "sticker": _sticker}
    if kind not in templates:
        raise ValueError("Unsupported card kind")
    words, variant = _script(text, seed, quote)
    palette = PALETTES[(variant // 3) % len(PALETTES)]
    mood = ("laugh", "wink", "grin", "laugh", "wink", "gasp")[variant % 6]
    if kind == "comic" and mood in {"grin", "gasp"}:
        mood = "laugh"
    image = templates[kind](words, palette, mood)
    buf = BytesIO()
    image.save(buf, "PNG", compress_level=3)
    return buf.getvalue()
