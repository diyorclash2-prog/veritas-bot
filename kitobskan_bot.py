import asyncio
import json
import os
import tempfile
from pathlib import Path

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from scanner import STYLES, pdf, suggest, uploads

DATA = Path(os.getenv("DATA_DIR","data"))
FINISH="📕 Kitob tayyorlash"
STATUS="📋 Sahifalar soni"
PREVIEW="👁 Namuna"
BUILD="✅ PDF yaratish"
OCR="🔎 Qidiriladigan PDF"
ADD="➕ Sahifa qo‘shish"
NEW="🆕 Yangi kitob"
CONFIRM="Ha, yangi kitob"
LIMIT=19_000_000
WORKERS=asyncio.Semaphore(2)
USER_LOCKS={}


def keyboard(*rows):
    return ReplyKeyboardMarkup(rows,resize_keyboard=True)


async def start(update, context):
    await update.message.reply_text("Assalomu alaykum! Kitob sahifalarini rasm yoki ZIP qilib yuboring. "
        "Tugatgach «Kitob tayyorlash»ni bosing.",reply_markup=keyboard([FINISH],[STATUS,NEW]))


def export_parts(paths, style, title, out, ocr):
    results=[]
    def render(first,last):
        path=out/f"{first+1:04d}-{last:04d}.pdf"
        pdf(paths[first:last],style,title,path,ocr,start=first+1,cover=first==0)
        if path.stat().st_size<=LIMIT or last-first==1:
            results.append(path)
        else:
            path.unlink()
            mid=(first+last)//2
            render(first,mid)
            render(mid,last)
    first=0
    estimated=0
    for index,path in enumerate(paths):
        size=path.stat().st_size + (80000 if ocr else 6000)
        if index>first and estimated+size>17_000_000:
            render(first,index)
            first=index
            estimated=0
        estimated+=size
    render(first,len(paths))
    return results


async def receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid=update.effective_user.id
    lock=USER_LOCKS.setdefault(uid,asyncio.Lock())
    async with lock:
        await handle(update,context)


async def handle(update, context):
    m=update.message
    if m.chat.type!="private":
        return
    uid=m.from_user.id
    root=DATA/str(uid)
    root.mkdir(parents=True,exist_ok=True)
    settings=root/"book.json"
    options=json.loads(settings.read_text()) if settings.exists() else {}
    pages=sorted(root.glob("*.jpg"))
    text=(m.text or "").strip()
    if text==NEW:
        return await m.reply_text("Saqlangan sahifalarni tozalab, yangi kitob boshlaysizmi?",reply_markup=keyboard([CONFIRM,ADD]))
    if text==CONFIRM:
        for page in pages:
            page.unlink()
        settings.unlink(missing_ok=True)
        return await start(update,context)
    if text==ADD:
        options.pop("waiting",None)
        settings.write_text(json.dumps(options))
        return await start(update,context)
    if text==STATUS:
        return await m.reply_text(f"{len(pages)} / 1 000 sahifa saqlandi.")
    if text==FINISH:
        if not pages:
            return await m.reply_text("Avval kamida bitta sahifa yuboring.")
        options["waiting"]=True
        settings.write_text(json.dumps(options))
        return await m.reply_text("Kitob nomi yoki mavzusini yozing.")
    if text in STYLES and options.get("title"):
        options["style"]=text
        settings.write_text(json.dumps(options))
        return await m.reply_text(f"Tanlandi · {text}. Namuna ko‘ring yoki PDF oling.",
                                  reply_markup=keyboard([PREVIEW,BUILD],[OCR],[FINISH,ADD]))
    if text in (PREVIEW,BUILD,OCR) and options.get("style") and pages:
        await m.reply_text(f"{min(3,len(pages)) if text==PREVIEW else len(pages)} sahifaga ishlov beryapman.")
        async with WORKERS:
            with tempfile.TemporaryDirectory() as temp:
                out=Path(temp)
                try:
                    if text==PREVIEW:
                        result=out/"Namuna.pdf"
                        await asyncio.to_thread(pdf,pages[:3],options["style"],options["title"],result)
                        files=[result]
                    else:
                        files=await asyncio.to_thread(export_parts,pages,options["style"],options["title"],out,text==OCR)
                    for path in files:
                        with path.open("rb") as data:
                            await m.reply_document(data,filename=path.name,write_timeout=100,read_timeout=100)
                except Exception:
                    return await m.reply_text("PDF tayyorlanmadi. Sahifalaringiz saqlandi. Qayta urinib ko‘ring.")
        return
    if text and options.get("waiting"):
        options.update(title=text[:170],waiting=False)
        options.pop("style",None)
        settings.write_text(json.dumps(options,ensure_ascii=False))
        themes=suggest(text)
        return await m.reply_text("Mavzuga mos uslublar yuqorida. Birini tanlang.",
                                  reply_markup=keyboard(*[themes[i:i+2] for i in range(0,len(themes),2)],[ADD]))
    media=m.document or (m.photo[-1] if m.photo else None)
    if not media:
        return await m.reply_text("Sahifa rasmini yoki rasmlar joylangan ZIP yuboring.")
    if (media.file_size or 0)>20_000_000:
        return await m.reply_text("Bu fayl 20 MB dan katta. Rasmlarni bir nechta kichik ZIPga bo‘lib yuboring.")
    try:
        remote=await media.get_file()
        raw=bytes(await remote.download_as_bytearray())
        async with WORKERS:
            scans=await asyncio.to_thread(uploads,raw,getattr(media,"file_name",None) or "telegram.jpg",1000-len(pages))
        for i,data in enumerate(scans,len(pages)+1):
            path=root/f"{i:04d}.jpg"
            stage=path.with_suffix(".part")
            stage.write_bytes(data)
            stage.replace(path)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Upload rejected: %s",type(exc).__name__)
        return await m.reply_text(str(exc) if type(exc) is ValueError else "Bu rasm yoki ZIPni ochib bo‘lmadi.")
    await m.reply_text(f"{len(pages)+len(scans)} / 1 000 sahifa saqlandi.",reply_markup=keyboard([FINISH],[STATUS,NEW]))


if __name__=="__main__":
    app=Application.builder().token(os.environ["BOT_TOKEN"]).concurrent_updates(32).build()
    app.add_handler(CommandHandler("start",start,filters.ChatType.PRIVATE))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & (filters.PHOTO | filters.Document.ALL | filters.TEXT),receive))
    app.run_polling(allowed_updates=["message"])
