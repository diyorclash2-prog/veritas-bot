"""Rotate scanned pages for OCR and reject unreliable transcriptions."""
import csv
import io
import os
import re
import subprocess
from collections import OrderedDict
from functools import lru_cache

from PIL import Image, ImageOps


@lru_cache(maxsize=1)
def languages():
    result=subprocess.run(["tesseract","--list-langs"],capture_output=True,text=True,timeout=10)
    available=set(result.stdout.splitlines())
    chosen=[name for name in ("uzb","uzb_cyrl","eng","rus") if name in available]
    return "+".join(chosen) or "eng"


def read_words(image, mode):
    data=io.BytesIO()
    image.save(data,"PNG")
    response=subprocess.run(["tesseract","stdin","stdout","-l",languages(),"--psm",str(mode),"tsv"],
                             input=data.getvalue(),capture_output=True,timeout=30)
    rows=[]
    for row in csv.DictReader(io.StringIO(response.stdout.decode(errors="replace")),delimiter="\t",quoting=csv.QUOTE_NONE):
        try:
            token=row["text"].strip()
            conf=float(row["conf"])
            if not token or conf<0:
                continue
            group=tuple(int(row[key]) for key in ("block_num","par_num","line_num"))
            left,top,width,height=(int(row[key]) for key in ("left","top","width","height"))
            rows.append((token,conf,group,(left,top,left+width,top+height)))
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
    return rows


def score(rows):
    valid=[(word,conf) for word,conf,_,_ in rows if sum(c.isalpha() for c in word)>=3]
    high=[(word,conf) for word,conf in valid if conf>=65]
    if len(high)<3:
        return 0
    return sum(min(len(word),18)*(conf/100)**3 for word,conf in high)


def rotation_score(rows):
    widths=sum(b[2]-b[0] for word,conf,_,b in rows if conf>=65 and len(word)>=3)
    heights=sum(b[3]-b[1] for word,conf,_,b in rows if conf>=65 and len(word)>=3)
    return score(rows)*min(1,widths/max(1,heights))


def trustworthy(rows):
    if score(rows)<8:
        return False
    words=[(word,conf) for word,conf,_,_ in rows if sum(c.isalpha() for c in word)>=3]
    count=sum(c>=64 for _,c in words)
    coverage=sum(len(w) for w,c in words if c>=60)/max(1,sum(len(w) for w,_ in words))
    return count>=3 and coverage>=.68 and count>=len(words)*.56


def transcribe_scan(path):
    with Image.open(path) as image:
        original=ImageOps.exif_transpose(image).convert("RGB")
    sample=ImageOps.autocontrast(ImageOps.grayscale(original),cutoff=1)
    sample.thumbnail((1200,1200))
    try:
        base=read_words(sample,3)
        turns=[(rotation_score(base),0)]
        if not trustworthy(base) or rotation_score(base)<100 or rotation_score(base)<score(base):
            for angle in (90,270,180):
                turns.append((rotation_score(read_words(sample.rotate(angle,expand=True),3)),angle))
        _,angle=max(turns,key=lambda x:x[0])
        upright=original.rotate(angle,expand=True)
        full=ImageOps.autocontrast(ImageOps.grayscale(upright),cutoff=1)
        rows=read_words(full,3)
        if not trustworthy(rows):
            alternative=read_words(full,6)
            if score(alternative)>score(rows):
                rows=alternative
    except (subprocess.TimeoutExpired,OSError):
        upright=original
        rows=[]
    if not trustworthy(rows):
        return upright,[],[]
    groups=OrderedDict()
    boxes=[]
    for text,confidence,key,box in rows:
        groups.setdefault(key,[]).append((text,confidence))
        if confidence>=40:
            boxes.append(box)
    lines=[]
    for key,words in groups.items():
        # Ignore stray specks, while preserving punctuation and short words on a sound line.
        if any(conf>=55 and re.search(r"\w",word) for word,conf in words):
            lines.append((key," ".join(word for word,conf in words if conf>=24 or len(word)<3)))
    paragraphs=OrderedDict()
    for key,line in lines:
        if line.strip():
            paragraphs.setdefault(key[:2],[]).append(line.strip())
    return upright, ["\n".join(lines) for lines in paragraphs.values()],boxes
