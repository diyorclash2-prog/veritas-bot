import io
import re
import subprocess
from functools import lru_cache

from scenes import scene_for, draw_scene
import zipfile
from pathlib import PurePosixPath

import fitz
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = 32_000_000
STYLES = {
    "📄 Oq": (1, 1, 1),
    "📜 Tarixiy": (0.98, 0.95, 0.87),
    "🎨 Bolalar": (0.91, 0.97, 1),
    "🔬 Ilmiy": (0.94, 0.97, 0.96),
    "📚 Klassik": (0.96, 0.92, 0.87),
    "🌿 Tabiat": (0.91, 0.96, 0.88),
}
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}


def suggest(topic):
    words = topic.casefold()
    families = (("📜 Tarixiy", ("tarix", "qadim")), ("🎨 Bolalar", ("ertak", "bola")),
                ("🔬 Ilmiy", ("fizik", "matemat", "ilm", "darslik", "kimyo")),
                ("🌿 Tabiat", ("tabiat", "hayvon", "o‘simlik", "simlik")))
    matches = [theme for theme, terms in families if any(term in words for term in terms)]
    return list(dict.fromkeys(matches + ["📚 Klassik", "📄 Oq", "🔬 Ilmiy", *STYLES]))


def straighten(im):
    try:
        import cv2
        import numpy as np
    except ImportError:
        return im
    sample = im.copy()
    sample.thumbnail((1050, 1050))
    gray = cv2.cvtColor(np.asarray(sample), cv2.COLOR_RGB2GRAY)
    contours, _ = cv2.findContours(cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 45, 135),
                                  cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
        if cv2.contourArea(contour) < gray.size * .60:
            break
        quad = cv2.approxPolyDP(contour, .02 * cv2.arcLength(contour, True), True)
        if len(quad) != 4 or not cv2.isContourConvex(quad):
            continue
        points = quad.reshape(4, 2).astype("float32")
        sums, diffs = points.sum(axis=1), points[:, 1] - points[:, 0]
        indices = [sums.argmin(), diffs.argmin(), sums.argmax(), diffs.argmax()]
        if len(set(indices)) != 4:
            continue
        corners = points[indices] * np.array([im.width/sample.width, im.height/sample.height], dtype='float32')
        a,b,c,d = corners
        w = int(max(np.linalg.norm(b-a), np.linalg.norm(c-d)))
        h = int(max(np.linalg.norm(d-a), np.linalg.norm(c-b)))
        if min(w,h) < 250:
            continue
        target = np.float32([[0,0],[w-1,0],[w-1,h-1],[0,h-1]])
        matrix = cv2.getPerspectiveTransform(corners, target)
        return Image.fromarray(cv2.warpPerspective(np.asarray(im), matrix, (w,h)))
    return im


def scan(raw):
    with Image.open(io.BytesIO(raw)) as source:
        im = ImageOps.exif_transpose(source).convert("RGB")
    im.thumbnail((2300, 2800))
    im = straighten(im)
    # Preserve color and the placement of illustrations.
    im = ImageEnhance.Contrast(im).enhance(1.10)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.3, percent=95, threshold=4))
    output = io.BytesIO()
    im.save(output, "JPEG", quality=85, optimize=True)
    return output.getvalue()


def uploads(raw, name, remaining):
    if not name.lower().endswith(".zip"):
        if not remaining:
            raise ValueError("1 000 sahifalik limitga yetdingiz.")
        return [scan(raw)]
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = [item for item in archive.infolist() if not item.is_dir() and
                   PurePosixPath(item.filename).suffix.lower() in EXTS and
                   "__MACOSX" not in PurePosixPath(item.filename).parts]
        if not entries or len(entries) > remaining or sum(i.file_size for i in entries)>160_000_000:
            raise ValueError("ZIP ichidagi rasmlar soni yoki ochilgandagi hajmi chegaradan oshgan.")
        entries.sort(key=lambda item: tuple((0,int(x)) if x.isdigit() else (1,x.casefold())
                                           for x in re.split(r"(\d+)", item.filename)))
        return [scan(archive.read(item)) for item in entries]


@lru_cache(maxsize=256)
def recognize(path,mtime):
    result=subprocess.run(["tesseract",str(path),"stdout","-l","uzb+eng+rus"],capture_output=True,timeout=25)
    if result.returncode:
        return ""
    return result.stdout.decode("utf-8",errors="replace")[:16000]


def title_from_text(text):
    for line in text.splitlines():
        title = " ".join(line.split()).strip("—–-: ")
        if 4 <= len(title) <= 95 and sum(c.isalpha() for c in title) >= 4 and len(title.split()) <= 13:
            if title.casefold() not in {"muqova", "mundarija", "kirish", "contents"}:
                return title
    return ""


def unpack_pdf(raw, remaining):
    with fitz.open(stream=raw,filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("PDF parol bilan himoyalangan.")
        if not 0 < doc.page_count <= remaining:
            raise ValueError("Bu PDF bilan sahifalar soni 1 000 dan oshadi.")
        name = (doc.metadata or {}).get("title") or ""
        if not title_from_text(name):
            name = title_from_text(doc[0].get_text()) or ""
        pages = []
        originals = []
        for page in doc:
            scale=min(2.5,2250/max(page.rect.width,page.rect.height))
            picture=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False)
            pages.append(picture.tobytes("jpeg",jpg_quality=85))
            with fitz.open() as single:
                single.insert_pdf(doc,from_page=page.number,to_page=page.number,links=False,annots=False)
                originals.append(single.tobytes(garbage=3,deflate=True))
        return pages, title_from_text(name), originals


def infer_title(paths, embedded=""):
    if embedded:
        return embedded
    from ocr_quality import transcribe_scan
    for path in paths[:3]:
        try:
            _,paragraphs,_=transcribe_scan(path)
            title=title_from_text("\n".join(paragraphs))
        except (OSError,subprocess.TimeoutExpired):
            continue
        if title:
            return title
    return "Rasmlardan tayyorlangan kitob"


def preferred_style(scene, original):
    return {"water":"🌿 Tabiat","forest":"🌿 Tabiat","city":"📜 Tarixiy","desert":"📜 Tarixiy",
            "mountain":"🌿 Tabiat","night":"📚 Klassik","school":"🔬 Ilmiy"}.get(scene,original)


def pdf(pages, style, title, target, ocr=False, start=1, cover=True):
    automatic=style=="auto"
    if automatic:style=suggest(title)[0]
    with fitz.open() as doc:
        if cover:
            page = doc.new_page(width=595,height=842)
            page.draw_rect(page.rect, color=None, fill=STYLES[style])
            # Embedded DejaVu handles Uzbek apostrophes and Cyrillic.
            font_path="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
            from pathlib import Path
            font = {"fontname":"BookTitle","fontfile":font_path} if Path(font_path).exists() else {"fontname":"helv"}
            page.insert_textbox(fitz.Rect(60,270,535,680),title[:170],fontsize=30,align=1,**font)
        for number,path in enumerate(pages,start):
            page=doc.new_page(width=595,height=842)
            region=fitz.Rect(28,27,567,796)
            if ocr:
                pix=fitz.Pixmap(str(path))
                with fitz.open("pdf",pix.pdfocr_tobytes(language="uzb+eng+rus")) as original:
                    scene=scene_for(original[0].get_text() or title)
                    draw_scene(page,STYLES[preferred_style(scene,style) if automatic else style],scene)
                    page.show_pdf_page(region,original,0)
            else:
                try:
                    text=recognize(path,path.stat().st_mtime_ns)
                except (OSError,subprocess.TimeoutExpired):
                    text=""
                scene=scene_for(text or title)
                draw_scene(page,STYLES[preferred_style(scene,style) if automatic else style],scene)
                page.insert_image(region,filename=str(path),keep_proportion=True)
            page.insert_text((291,822),str(number),fontsize=10)
        doc.save(target,garbage=3,deflate=True)
