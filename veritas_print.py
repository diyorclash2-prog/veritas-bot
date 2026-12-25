"""Local typesetting for announcements and playable Uzbek letter puzzles."""
from __future__ import annotations

import io
import math
import re
import unicodedata
from functools import lru_cache
from random import Random

from PIL import Image, ImageDraw, ImageFont


@lru_cache(maxsize=60)
def _font(size, bold=True):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
    except OSError:
        # Railway's slim base image may not have system fonts.
        import fitz
        return ImageFont.truetype(io.BytesIO(fitz.Font(fontname="hebo" if bold else "helv").buffer), size)


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


PALETTES = {
    "gold": ("#151421", "#ffc972", "#fcf0da"),
    "books": ("#f5e4bf", "#ae421e", "#372128"),
    "islam": ("#003f40", "#e3c77d", "#f8f4de"),
    "school": ("#172b72", "#85eee8", "#fcfcff"),
}


def _flow(draw, text, font, width):
    lines = []
    for row in text.splitlines():
        current = ""
        for word in row.split():
            if current and draw.textlength(current + " " + word, font=font) > width:
                lines.append(current)
                current = ""
            while draw.textlength(word, font=font) > width:
                cut = max(1, int(len(word) * width / draw.textlength(word, font=font)))
                while cut > 1 and draw.textlength(word[:cut], font=font) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = (current + " " + word).strip()
        if current:
            lines.append(current)
    return lines


def _clean(text):
    return "".join(c for c in text if c == "\n" or (
        unicodedata.category(c)[0] not in "CM" and ord(c) < 0x10000
    )).strip()


def poster(text, style):
    text = _clean(text[:4000])
    if style == "auto":
        style = next((k for k, rx in (("books","kitob|kutubxona"),("islam","ramazon|hayit|iftor"),
                                      ("school","dars|talaba|maktab")) if re.search(rx, text, re.I)), "gold")
    bg, gold, ink = PALETTES[style]
    im = Image.new("RGB", (1080, 1350), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((40, 40, 1040, 1310), 34, outline=gold, width=3)
    for i in range(12):
        a = math.pi*i/12
        d.polygon([(540 + 89*math.cos(a+k*math.pi/2), 186 + 89*math.sin(a+k*math.pi/2))
                   for k in range(4)], outline=gold, width=2)
    d.text((540,186),"V",font=_font(58),fill=gold,anchor="mm")
    d.text((540,319),"V E R I T A S    /    E ’ L O N",font=_font(25),fill=gold,anchor="mm")
    title, _, body = text.partition("\n")
    if len(title) > 86:
        title, body = "Guruh e’loni", text
    for size in (84,74,64,55,46):
        lines = _flow(d, title, _font(size), 875)
        if len(lines) <= 3:
            break
    y = 409 if body.strip() else 680 - len(lines)*size*.58
    for line in lines:
        d.text((540,y), line, font=_font(size), fill=ink, anchor="mm")
        y += size*1.22
    y += 24
    d.line((461,y,619,y), fill=gold, width=5)
    y += 78
    for size in (49,43,37,33,30):
        bodylines = _flow(d, body[:1800], _font(size,False), 850)
        limit = int((1195-y)/(size*1.42))
        if len(bodylines) <= limit:
            break
    for i, line in enumerate(bodylines[:limit]):
        if i == limit-1 and len(bodylines)>limit:
            line = line[:-3].rstrip() + "..."
        d.text((540,y),line,font=_font(size,False),fill=ink,anchor="mm")
        y += size*1.42
    d.text((540,1240),"To‘liq matn e’londa" if body.strip() else "V E R I T A S",fill=gold,
           font=_font(24),anchor="mm")
    return _png(im)


# Each tile offers one letter from an unrelated word. The index is one-based.
_WORDS = ("KAMALAK YULDUZ ZANJIR SHAMOL TULKI TELEFON UZUM QUYOSH QALAM TABASSUM QORBOBO"
          " DARAXT ATIRGUL BULUT UYQU HAVAS OVOZ QOVUN MAKTAB DENGIZ PAXTA YOMON"
          " CHELAK VARRAK ESHAK WEB YAPROQ QARSAK FAVVORA QUSH SOAT NON NUR OY SUV").split()


def clues(answer):
    """Return a sequence of (clue, index) pairs for short phrases, or reversible chunks."""
    text = " ".join(answer.strip().split())
    if not 1 <= len(text) <= 120 or not any(c.isalnum() for c in text):
        raise ValueError("Javob 1–120 belgidan iborat so‘z yoki ibora bo‘lsin.")
    rng = Random(text.casefold())
    if len(text) <= 16:
        units = []
        for letter in text.upper():
            options = [w for w in _WORDS if letter in w and (len(text) == 1 or text.upper() not in w)]
            if options:
                word = rng.choice(options)
                units.append((word, word.index(letter)+1))
            else:
                units.append((letter, 1))
        if any(len(w)>1 for w,_ in units):
            hint = "Raqam har bir kartadagi so‘zdan nechanchi harfni olishni bildiradi. Chapdan o‘ngga o‘qing."
            if " " in text:
                hint += " Nuqta bo‘sh joyni bildiradi."
            return text, units, hint
    # For long answers or another alphabet, use a rearrangement puzzle.
    parts = [text[i:i+5] for i in range(0,len(text),5)]
    units = [(part[::-1], i+1) for i,part in enumerate(parts)]
    rng.shuffle(units)
    return text, units, "Kartalarni raqam tartibida joylang. Har biridagi yozuvni teskari o‘qing. Nuqta bo‘sh joyni bildiradi."


def rebus(answer):
    text, parts, hint = clues(answer)
    cols = min(4, len(parts))
    rows = math.ceil(len(parts)/cols)
    gap, w, h = 24, 256, 172
    width, height = max(cols*(w+gap)+88, 800), 332+rows*(h+gap)
    im = Image.new("RGB",(width, height),"#14233e")
    d = ImageDraw.Draw(im)
    d.text((width/2,68),"V E R I T A S    /    R E B U S",font=_font(25),fill="#f7c252",anchor="mm")
    d.text((width/2,146),"Yashirin so‘zni toping" if " " not in text else "Yashirin iborani toping",
           font=_font(50),fill="white",anchor="mm")
    for i,(word,num) in enumerate(parts):
        row,col=divmod(i,cols)
        count = min(cols, len(parts)-row*cols)
        x = (width-count*(w+gap)+gap)//2 + col*(w+gap)
        y = 225+row*(h+gap)
        d.rounded_rectangle((x,y,x+w,y+h),24,fill="#fff6df")
        d.rounded_rectangle((x+94,y+15,x+162,y+70),19,fill="#f6bc4a")
        d.text((x+128,y+42),str(num),font=_font(32),fill="#122345",anchor="mm")
        label=word.replace(" ","·")
        for size in range(40,13,-2):
            if d.textlength(label, font=_font(size))<230:
                break
        d.text((x+128,y+117),label,font=_font(size),fill="#122345",anchor="mm")
    d.text((width/2,height-58),"Javobni guruhga yozing",font=_font(29),fill="#95ebe8",anchor="mm")
    return text, hint, _png(im)
