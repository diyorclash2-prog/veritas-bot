"""Local, fixed Veritas templates. No text, IDs, downloaded assets or network input."""

from io import BytesIO
from math import cos, sin, tau
from random import Random

from PIL import Image, ImageColor, ImageDraw

# Night sky, midtone, jewel, gilding, light.
PALETTES = {
    "falcon": ("#0a1431", "#19386c", "#467ac3", "#eda746", "#fff2b7"),
    "tree": ("#032b29", "#006254", "#33c9a3", "#dbad61", "#fff3d5"),
    "sail": ("#10194f", "#224aa6", "#53c3eb", "#a5d9fa", "#ffffff"),
    "star": ("#350d30", "#902349", "#e05d60", "#ffb13b", "#fff2a7"),
    "steed": ("#032a43", "#006f79", "#38d6cf", "#ed8a4e", "#ffdfb4"),
    "peacock": ("#0f1246", "#24398b", "#1ce6bd", "#eeb66a", "#ffffbd"),
}


def radial(x, y, r, a):
    return x + r * sin(a), y - r * cos(a)


def star(d, x, y, r, c, n=4, ratio=0.29):
    d.polygon(
        [
            radial(x, y, r if i % 2 == 0 else r * ratio, tau * i / (n * 2))
            for i in range(n * 2)
        ],
        c,
    )


def dot(d, x, y, r, c):
    d.ellipse((x - r, y - r, x + r, y + r), c)


def emblem(d, key, x, y, r):
    """Draw an insignia using a 200-unit grid centered on its seal."""
    ink, mid, jewel, gold, ivory = PALETTES[key]
    s = r / 100

    def poly(c, points, sign=1):
        d.polygon([(x + a * s * sign, y + b * s) for a, b in points], c)

    def disk(a, b, size, c):
        dot(d, x + a * s, y + b * s, size * s, c)

    disk(0, 0, 100, gold)
    disk(0, 0, 97, mid)
    disk(0, 0, 92, ivory)
    disk(0, 0, 91, ink)
    for i in range(32):
        dot(d, *radial(x, y, 85 * s, tau * i / 32), 1.35 * s, gold)
    if key == "falcon":
        for sign in (-1, 1):
            poly(
                gold,
                [
                    (0, 21),
                    (22, -30),
                    (68, -39),
                    (73, -23),
                    (38, -11),
                    (67, -13),
                    (55, 3),
                    (33, 7),
                    (47, 9),
                    (26, 26),
                    (10, 31),
                    (22, 65),
                    (0, 52),
                ],
                sign,
            )
            poly(ivory, [(10, 13), (27, -23), (64, -34), (39, -22)], sign)
            poly(mid, [(0, 7), (16, 22), (0, 45)], sign)
        poly(
            ivory,
            [
                (-12, -6),
                (-14, -38),
                (-24, -51),
                (8, -48),
                (15, -39),
                (27, -36),
                (24, -24),
                (18, -30),
                (9, -27),
                (10, 0),
                (0, 18),
            ],
        )
        poly(ink, [(-6, -40), (12, -37), (4, -33)])
    elif key == "tree":
        for a, b, h in [
            (-38, -24, 25),
            (38, -24, 25),
            (-30, -43, 20),
            (30, -43, 20),
            (0, -45, 29),
            (-50, 0, 18),
            (50, 0, 18),
            (0, -12, 36),
        ]:
            disk(a, b, h, mid)
            disk(a, b, h - 3, jewel)
        for sign in (-1, 1):
            poly(
                ink,
                [
                    (0, -59),
                    (6, -8),
                    (34, -36),
                    (20, -9),
                    (57, -8),
                    (20, 1),
                    (9, 10),
                    (12, 38),
                    (47, 56),
                    (24, 55),
                    (31, 63),
                    (0, 51),
                ],
                sign,
            )
            poly(
                ivory,
                [(0, -44), (4, 2), (47, -6), (6, 10), (8, 40), (34, 54), (0, 46)],
                sign,
            )
        for a, b in [(-40, -21), (34, -33), (25, -18), (-22, -48), (9, -55), (-28, 6)]:
            disk(a, b, 4, gold)
    elif key == "sail":
        disk(-36, -32, 17, gold)
        poly(ivory, [(-5, -70), (30, -36), (45, 8), (0, 4)])
        poly(jewel, [(-10, -45), (-52, 12), (-6, 4)])
        poly(ivory, [(-65, 23), (-12, 15), (64, 16), (35, 37), (-45, 34)])
        for i in range(3):
            a = 49 - i * 12
            poly(
                jewel,
                [
                    (-a, 43 + i * 10),
                    (-5, 40 + i * 10),
                    (a, 43 + i * 10),
                    (4, 47 + i * 10),
                ],
            )
    elif key == "star":
        for i in range(8):
            a = i * tau / 8
            p = radial(x, y, s * (79 if i % 2 == 0 else 62), a)
            for sign in (-1, 1):
                q = radial(x, y, s * 26, a + sign * tau / 16)
                d.polygon([(x, y), p, q], gold if sign == 1 else ivory)
        disk(0, 0, 19, ink)
        star(d, x, y, s * 16, ivory)
    elif key == "steed":
        poly(
            ivory,
            [
                (-46, 55),
                (-16, 6),
                (-7, -39),
                (20, -65),
                (20, -42),
                (55, -20),
                (58, 1),
                (44, 6),
                (24, -10),
                (12, -7),
                (8, 24),
                (35, 55),
            ],
        )
        poly(ink, [(20, -30), (35, -24), (23, -22)])
        poly(
            gold,
            [
                (-16, -38),
                (-29, 9),
                (-45, 35),
                (-43, 9),
                (-68, -8),
                (-46, -3),
                (-70, -24),
                (-38, -11),
                (-54, -43),
                (-31, -23),
                (-5, -54),
            ],
        )
        poly(jewel, [(0, 8), (0, 34), (19, 51), (-34, 51)])
    elif key == "peacock":
        for i in range(-4, 5):
            a = i * 0.43
            q = radial(x, y, 58 * s, a)
            d.line([(x, y + 33 * s), q], jewel, max(1, int(s * 7)))
            for radius, c in [(13, jewel), (9, gold), (6, mid)]:
                dot(d, *q, s * radius, c)
        disk(0, 31, 25, ink)
        disk(0, 31, 19, gold)
        poly(ivory, [(-12, 41), (-5, -23), (8, -23), (8, 12), (18, 31), (0, 68)])
        disk(3, -22, 10, ivory)
        disk(6, -22, 2, ink)
        poly(gold, [(12, -24), (24, -19), (10, -18)])


def crest(d, key):
    ink, mid, jewel, gold, ivory = PALETTES[key]
    # A pair of laurel branches following the curve of the shield.
    for s in (-1, 1):

        def wreath(a, r, sign=s):
            return 600 + sign * r * sin(a), 558 - r * 1.12 * cos(a)

        d.line(
            [wreath((0.405 + i * 0.006) * tau / 2, 460) for i in range(100)], gold, 8
        )
        for i in range(14):
            a = (0.45 + i * 0.0395) * tau / 2
            for outside in (1, -1):
                start = wreath(a, 460)
                tip = wreath(a - 0.12, 460 + outside * 90)
                d.polygon(
                    [
                        start,
                        wreath(a - 0.1, 460 + outside * 26),
                        tip,
                        wreath(a - 0.024, 460 + outside * 61),
                    ],
                    gold if outside == 1 else ivory,
                )
                d.line([start, tip], ivory if outside == 1 else gold, 3)
    shield = [
        (-349, 250),
        (-180, 211),
        (0, 124),
        (180, 211),
        (349, 250),
        (332, 630),
        (260, 797),
        (149, 915),
        (0, 1005),
        (-149, 915),
        (-260, 797),
        (-332, 630),
    ]
    for k, c in [(1, ivory), (0.984, gold), (0.94, ink), (0.9, jewel), (0.886, mid)]:
        d.polygon([(600 + x * k, 560 + (y - 560) * k) for x, y in shield], c)
    d.polygon(
        [
            (600, 194),
            (750, 276),
            (900, 294),
            (888, 616),
            (830, 764),
            (726, 872),
            (600, 949),
        ],
        ink,
    )
    emblem(d, key, 600, 505, 254)
    for x in (-1, 0, 1):
        star(d, 600 + x * 79, 800 + 35 * (1 - abs(x)), 41 - 16 * abs(x), ivory)
    star(d, 600, 86, 49, gold)
    star(d, 600, 1098, 41, ivory)
    d.line((378, 1098, 532, 1098), gold, 4)
    d.line((668, 1098, 822, 1098), gold, 4)


def flag(d, key):
    ink, _mid, jewel, gold, ivory = PALETTES[key]
    for y in (0, 718):
        d.rectangle((0, y, 1200, y + 82), jewel)
        for i in range(30):
            star(d, 20 + i * 40, y + 41, 18, ink)
        d.line((0, y + 41, 1200, y + 41), ink, 3)
    for w, c in [(536, ivory), (513, gold), (473, ink)]:
        d.polygon([(0, -70), (w, 400), (0, 870)], c)
    for y in [100, 700]:
        d.line((0, y, 1200, y), ivory, 4)
    for x in (406, 1066):
        star(d, x, 400, 42, ivory)
    emblem(d, key, 736, 400, 251)


def city(d, key):
    ink, mid, jewel, gold, ivory = PALETTES[key]
    rng = Random(key)
    # Hills, skyline and a sunlit avenue between tiled domes.
    for i in range(3):
        d.polygon(
            [(0, 840)]
            + [(x, rng.randint(350, 580) + i * 96) for x in range(-50, 1360, 136)]
            + [(1200, 840)],
            (jewel, mid, ink)[i],
        )
    for x in range(0, 1200, 60):
        h = rng.randint(545, 756)
        d.rectangle((x, h, x + 60, 815), ink)
        for y in range(h + 18, 788, 41):
            d.rectangle((x + 16, y, x + 26, y + 18), gold)
    d.rectangle((0, 800, 1200, 1200), mid)
    d.polygon([(510, 780), (690, 780), (1046, 1200), (154, 1200)], gold)
    d.polygon([(546, 780), (654, 780), (941, 1200), (259, 1200)], ivory)
    for y in (854, 891, 947, 1028, 1141):
        d.line((0, y, 1200, y), mid, 8)
        star(d, 600, y, (y - 750) * 0.12, gold)

    def arch(x, y, w, h, c):
        d.rectangle((x - w, y - h, x + w, y), c)
        d.polygon(
            [
                (x - w, y - h),
                (x - w * 0.75, y - h - w * 0.53),
                (x, y - h - w * 1.23),
                (x + w * 0.75, y - h - w * 0.53),
                (x + w, y - h),
            ],
            c,
        )

    def dome(x, y, w, h):
        d.rectangle((x - w, y - h, x + w, y), mid, outline=ink, width=6)
        d.rectangle((x, y - h, x + w, y - 5), ink)
        d.line((x, y - h - w * 1.48, x, y - h), gold, 6)
        star(d, x, y - h - w * 1.48, w * 0.13, ivory)
        for f, c in [(1, ink), (0.95, jewel), (0.75, mid), (0.51, jewel), (0.18, mid)]:
            arch(x, y - h, w * f, 0, c)
        for i in range(-3, 4):
            star(d, x + w * i * 0.28, y - h + w * 0.13, w * 0.1, gold, 8, 0.54)
        d.rectangle((x - w, y - h, x + w, y - h + 12), gold)
        arch(x, y, w * 0.56, h * 0.48, gold)
        arch(x, y, w * 0.5, h * 0.46, ink)
        arch(x, y, w * 0.32, h * 0.4, mid)
        d.line((x - w, y, x + w, y), gold, 9)

    for x in (157, 1043, 370, 830):
        h = 380 if x in (157, 1043) else 428
        d.polygon([(x - 48, 820), (x - 28, h), (x + 28, h), (x + 48, 820)], ivory)
        for y in range(h + 40, 800, 72):
            d.line((x - 31, y, x + 31, y), gold, 11)
            star(d, x, y + 36, 21, mid, 8, 0.66)
        dome(x, h, 52, 72)
    dome(600, 829, 170, 264)
    for x in (300, 900):
        dome(x, 915, 133, 215)
    for x in (60, 1140):
        dome(x, 1140, 181, 330)
    for x in (304, 896):
        d.line((x, 996, x, 1200), ink, 20)
        d.ellipse((x - 78, 808, x + 78, 1116), ink)
        d.pieslice((x - 67, 830, x + 67, 1104), 90, 270, mid)
        for y in range(876, 1045, 40):
            star(d, x - 17, y, 13, gold)
    emblem(d, key, 600, 170, 96)


def avatar(d, key, role):
    ink, mid, jewel, gold, ivory = PALETTES[key]
    fur = "#fff6e5"
    black = "#101326"
    for r, c in [(562, gold), (551, ink), (527, ivory), (520, mid)]:
        dot(d, 600, 600, r, c)
    for i in range(16):
        star(d, *radial(600, 600, 462, i * tau / 16), 22, ivory)
    for sign in (-1, 1):
        x = 600 + sign * 129
        d.ellipse((x - 89, 140, x + 89, 606), fur, outline=black, width=16)
        d.ellipse((x - 46, 206, x + 46, 522), "#f79784")
    d.ellipse((285, 731, 915, 1125), black, outline=gold, width=14)
    for sign in (-1, 1):
        d.line([(600 + sign * 42, 846), (600 + sign * 125, 969)], gold, 16)
    d.ellipse((277, 387, 923, 903), fur, outline=black, width=16)
    for x in (391, 809):
        d.ellipse((x - 45, 697, x + 45, 728), "#fcab88")
    for sign in (-1, 1):
        x = 600 + sign * 128
        d.line([(x - sign * 56, 560), (x + sign * 44, 523)], black, 21)
        if role == "smiles":
            d.arc((x - 64, 581, x + 63, 681), 193, 346, black, 18)
        else:
            d.ellipse((x - 36, 590, x + 36, 691), black)
            dot(d, x - 11, 617, 11, "white")
    d.polygon([(555, 696), (645, 696), (600, 736)], black)
    if role == "smiles":
        d.pieslice((493, 700, 707, 841), 0, 180, black)
        d.pieslice((529, 771, 671, 827), 0, 180, "#f79784")
    else:
        d.arc((535, 664, 745, 790), 15, 133, black, 14)
    emblem(d, key, 600, 994, 77)
    if role == "questions":
        d.line((826, 713, 969, 922), black, 66)
        d.line((826, 713, 969, 922), gold, 42)
        d.ellipse((589, 507, 868, 786), outline=black, width=40)
        d.ellipse((589, 507, 868, 786), outline=gold, width=21)
        d.arc((628, 548, 830, 751), 196, 249, ivory, 15)
    elif role == "replies":
        d.polygon([(715, 827), (1067, 652), (936, 959), (877, 887), (796, 932)], ivory)
        d.polygon([(796, 932), (804, 863), (1067, 652), (877, 887)], jewel)
        d.polygon([(796, 932), (841, 863), (877, 887)], mid)
    elif role == "messages":
        d.polygon(
            [
                (798, 936),
                (797, 759),
                (910, 608),
                (997, 566),
                (963, 733),
                (888, 785),
                (942, 773),
                (865, 866),
            ],
            gold,
        )
        d.line((766, 973, 968, 623), ivory, 13)
    else:
        for x, y in [(854, 782), (912, 694), (952, 758)]:
            star(d, x, y, 43, gold, 5, 0.48)


def render(kind, key, role="messages"):
    """Return one original template as a JPEG. Only enum-like values are accepted."""
    ink, mid, _jewel, _gold, ivory = PALETTES[key]
    height = 800 if kind == "flag" else 1200
    canvas = Image.new("RGB", (1200, height), ink)
    d = ImageDraw.Draw(canvas)
    a, b = ImageColor.getrgb(ink), ImageColor.getrgb(mid)
    for y in range(height):
        t = 1 - abs(y / height - 0.5) * 2
        d.line((0, y, 1200, y), tuple(round(u + t * (v - u)) for u, v in zip(a, b)))
    if kind != "flag":
        rng = Random(key)
        for i in range(125):
            star(
                d,
                rng.randrange(1200),
                rng.randrange(height),
                rng.choice([2, 3, 4, 6, 10]),
                ivory,
            )
    if kind == "avatar":
        avatar(d, key, role)
    else:
        {"flag": flag, "crest": crest, "portrait": city}[kind](d, key)
    out = BytesIO()
    canvas.resize((900, 900 if height == 1200 else 600), Image.Resampling.LANCZOS).save(
        out, "JPEG", quality=92
    )
    return out.getvalue()
