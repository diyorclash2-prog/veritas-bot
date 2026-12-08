"""Re-typeset books from source text or OCR, with a consistent editorial layout."""
import io
import re
from functools import lru_cache
from pathlib import Path

import fitz
from PIL import Image, ImageEnhance

from scenes import MOTIFS, scene_for
from ocr_quality import transcribe_scan

FONTS=Path("/usr/share/fonts/truetype/dejavu")
BODY=FONTS/"DejaVuSerif.ttf"
HEAD=FONTS/"DejaVuSerif-Bold.ttf"
INK=(.15,.19,.20)
PAPER=(.996,.982,.946)


def page_art(page, scene):
    accent=MOTIFS.get(scene,((.38,.26,.17),""))[0]
    field=tuple(.66+.33*x for x in accent)
    page.draw_rect(page.rect,color=None,fill=field)
    page.draw_rect((34,32,561,810),color=accent,fill=PAPER,width=1.1)
    page.draw_rect((39,37,556,805),color=accent,width=.45)
    for x, direction in ((51,1),(544,-1)):
        for y in (52,790):
            for step in range(3):
                radius=2+step*2
                page.draw_circle((x+direction*step*10,y),radius,color=accent,width=.55)
    page.draw_line((66,766),(529,766),color=accent,width=.45)
    # Small engraved motifs below the reading area, keyed to the page subject.
    for x in range(95,515,52):
        if scene=="water":
            page.draw_bezier((x,789),(x+9,772),(x+21,806),(x+32,789),color=accent,width=.85,stroke_opacity=.60)
        elif scene in ("mountain","desert"):
            page.draw_polyline([(x,792),(x+12,778),(x+19,787),(x+24,783),(x+37,792)],color=accent,width=.8,stroke_opacity=.60)
        elif scene=="city":
            page.draw_polyline([(x,792),(x,782),(x+9,782),(x+9,776),(x+19,776),(x+19,784),(x+31,784),(x+31,792)],color=accent,width=.75,stroke_opacity=.60)
        elif scene=="forest":
            page.draw_polyline([(x,793),(x+8,778),(x+17,793),(x,793)],color=accent,width=.8,stroke_opacity=.60)
            page.draw_line((x+8,791),(x+8,796),color=accent,width=.6)
        else:
            page.draw_polyline([(x,789),(x+6,783),(x+12,789),(x+6,795),(x,789)],
                               color=accent,width=.6,stroke_opacity=.50)
    return accent


def tidy(text):
    text=text.replace("\u00ad","").replace("\u200b","").replace("\ufeff","")
    lines=[line.strip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def image_bytes(data):
    with Image.open(io.BytesIO(data)) as original:
        im=original.convert("RGB")
    im.thumbnail((1600,1600))
    out=io.BytesIO()
    ImageEnhance.Sharpness(im).enhance(1.12).save(out,"JPEG",quality=89)
    return out.getvalue(),im.size


def scanned_figures(image, text_boxes):
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    original_width,original_height=image.size
    im=image.copy()
    im.thumbnail((850,1100))
    w,h=im.size
    rgb=np.array(im)
    shade=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    chroma=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)[:,:,1]
    mask=np.uint8((shade<180)|(chroma>65))*255
    for box in text_boxes:
        x0,y0,x1,y1=box
        left=max(0,int(x0/original_width*w)-3)
        top=max(0,int(y0/original_height*h)-3)
        right=min(w,int(x1/original_width*w)+4)
        bottom=min(h,int(y1/original_height*h)+4)
        mask[top:bottom,left:right]=0
    mask[:6]=mask[-6:]=0
    mask[:,:6]=mask[:,-6:]=0
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(11,9)))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    result=[]
    for contour in contours:
        x,y,bw,bh=cv2.boundingRect(contour)
        fraction=bw*bh/(w*h)
        if bw<w*.16 or bh<h*.075 or not .014<fraction<.72:
            continue
        if cv2.countNonZero(mask[y:y+bh,x:x+bw])<bw*bh*.18:
            continue
        out=io.BytesIO()
        im.crop((x,y,x+bw,y+bh)).save(out,"JPEG",quality=90)
        result.append((y/h*original_height,"image",out.getvalue(),0))
    return sorted(result)[:10]


@lru_cache(maxsize=48)
def extract(path,stamp):
    source=Path(path).with_suffix(".pdf")
    elements=[]
    if source.exists():
        with fitz.open(source) as doc:
            for block in doc[0].get_text("dict",sort=True)["blocks"]:
                y=block["bbox"][1]
                if block["type"]==1 and block.get("width",0)>=90 and block.get("height",0)>=65:
                    if block["width"]*block["height"]<35_000_000:
                        elements.append((y,"image",block["image"],0))
                elif block["type"]==0:
                    lines=["".join(span["text"] for span in line["spans"]) for line in block["lines"]]
                    text=tidy("\n".join(lines))
                    size=max((span["size"] for line in block["lines"] for span in line["spans"]),default=0)
                    if text:
                        elements.append((y,"text",text,size))
    text="\n".join(item[2] for item in elements if item[1]=="text")
    if len(text.strip())>=12:
        return sorted(elements,key=lambda item:item[0])
    upright,paragraphs,boxes=transcribe_scan(path)
    if paragraphs:
        # OCR reading order supplies paragraphs. Keep illustrations below the corresponding text.
        results=[(i,"text",p,0) for i,p in enumerate(paragraphs)]
        figures=[item for item in elements if item[1]=="image"]
        if not figures:
            figures=scanned_figures(upright,boxes)
        return results+figures
    original=io.BytesIO()
    upright.save(original,"JPEG",quality=88)
    return [(0,"unreadable",original.getvalue(),0)]


def wrap(text,font,size,width):
    lines=[]
    for paragraph in text.split("\n"):
        current=""
        for word in paragraph.split():
            while font.text_length(word,fontsize=size)>width:
                if current:
                    lines.append(current)
                    current=""
                mark=1
                while mark<len(word) and font.text_length(word[:mark+1],fontsize=size)<=width:
                    mark+=1
                lines.append(word[:mark])
                word=word[mark:]
            candidate=f"{current} {word}".strip()
            if current and font.text_length(candidate,fontsize=size)>width:
                lines.append(current)
                current=word
            else:
                current=candidate
        if current:
            lines.append(current)
    return lines


def render_book(paths,title,target,start=1,cover=True):
    body=fitz.Font(fontfile=str(BODY))
    headline=fitz.Font(fontfile=str(HEAD))
    with fitz.open() as doc:
        if cover:
            page=doc.new_page(width=595,height=842)
            hue=page_art(page,scene_for(title))
            page.insert_text((74,103),"KITOBSKAN",fontname="helv",fontsize=11,color=hue)
            page.draw_line((75,244),(513,244),color=hue,width=1.4)
            font_size=31
            for i,line in enumerate(wrap(title,headline,font_size,445)):
                page.insert_text((74,300+i*43),line,fontname="BookHead",fontfile=str(HEAD),fontsize=font_size,color=INK)
        for number,path in enumerate(paths,start):
            elements=extract(str(path),Path(path).stat().st_mtime_ns)
            content=" ".join(row[2] for row in elements if row[1]=="text")
            scene=scene_for(content or title)
            section=next((r[2] for r in elements if r[1]=="text"),"")
            heading=section.split("\n",1)[0]
            short_heading= bool(heading and len(heading)<=75 and len(heading.split())<=11 and
                               (not heading.endswith((".",",",";",":"))))
            # Continuations keep the same art and original page references.
            def fresh():
                new=doc.new_page(width=595,height=842)
                accent=page_art(new,scene)
                new.insert_text((66,799),f"{number:03d}",fontname="helv",fontsize=9,color=accent)
                return new,accent,78
            page,accent,y=fresh()
            for idx,(_,kind,value,size) in enumerate(elements):
                if kind in ("image","unreadable"):
                    data,(w,h)=image_bytes(value)
                    if kind=="unreadable":
                        page.insert_text((66,y),"Bu sahifaning matni ishonchli o‘qilmadi.",fontname="BookBody",fontfile=str(BODY),fontsize=11,color=INK)
                        y+=21
                    iw=min(452,((665 if kind=="unreadable" else 315)*w/h))
                    ih=iw*h/w
                    if y+ih>757:
                        page,accent,y=fresh()
                    left=(595-iw)/2
                    page.insert_image((left,y,left+iw,y+ih),stream=data)
                    y+=ih+20
                    continue
                if short_heading and value==section:
                    for line in wrap(heading,headline,25,463):
                        page.insert_text((66,y+15),line,fontname="BookHead",fontfile=str(HEAD),fontsize=25,color=INK)
                        y+=33
                    page.draw_line((66,y+6),(529,y+6),color=accent,width=.8)
                    y+=27
                    value=value.partition("\n")[2]
                    short_heading=False
                joined=re.sub(r"(?<=\w)-\n(?=\w)","",value)
                for line in wrap(" ".join(joined.split()),body,13,463):
                    if y>751:
                        page,accent,y=fresh()
                    page.insert_text((66,y),line,fontname="BookBody",fontfile=str(BODY),fontsize=13,color=INK)
                    y+=20
                y+=13
        doc.save(target,garbage=3,deflate=True)
