import asyncio
import json
import os
import tempfile
from pathlib import Path

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from scanner import infer_title, unpack_pdf, uploads
from booklayout import render_book

DATA = Path(os.getenv("DATA_DIR","data"))
FINISH="📕 Kitob tayyorlash"
STATUS="📋 Sahifalar soni"
DONE="✅ Tugatdim"
RENAME="✏️ Nomni o‘zgartirish"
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
    await update.message.reply_text("Assalomu alaykum! «📕 Kitob tayyorlash»ni bosing, so‘ng rasm yoki PDF yuboring. "
        "Kitob nomi va sahifa fonlari avtomatik tanlanadi.",reply_markup=keyboard([FINISH],[STATUS,NEW]))


def export_parts(paths, style, title, out, ocr):
    results=[]
    def render(first,last):
        path=out/f"{first+1:04d}-{last:04d}.pdf"
        render_book(paths[first:last],title,path,start=first+1,cover=first==0)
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


async def finish_book(m, root, pages, options, mode=BUILD):
    if not pages:
        await m.reply_text("Avval rasm yoki PDF yuboring.")
        return
    state=root/"book.json"
    await m.reply_text(f"{len(pages)} sahifaga ishlov beryapman.")
    async with WORKERS:
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)
            try:
                title=options.get("title") or await asyncio.to_thread(infer_title,pages,options.get("embedded",""))
                options.update(title=title,waiting=False)
                state.write_text(json.dumps(options,ensure_ascii=False))
                if mode==PREVIEW:
                    result=out/"Namuna.pdf"
                    await asyncio.to_thread(render_book,pages[:3],title,result)
                    files=[result]
                else:
                    files=await asyncio.to_thread(export_parts,pages,"auto",title,out,mode==OCR)
                for i,path in enumerate(files,1):
                    part=f" — {i}-jild" if len(files)>1 else ""
                    filename="".join(c for c in title if c.isalnum() or c in " -_‘’'").strip() or "Kitob"
                    with path.open("rb") as data:
                        await m.reply_document(data,filename=f"{filename[:85]}{part}.pdf",caption=f"📖 {title}",
                            reply_markup=keyboard([FINISH],[RENAME,OCR],[STATUS,NEW]),write_timeout=100,read_timeout=100)
            except Exception:
                import logging
                logging.exception("PDF generation failed")
                await m.reply_text("PDF tayyorlanmadi. Sahifalar saqlandi. «Tugatdim»ni qayta bosing.",
                                   reply_markup=keyboard([DONE],[STATUS,NEW]))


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
            page.with_suffix(".pdf").unlink(missing_ok=True)
        settings.unlink(missing_ok=True)
        return await start(update,context)
    if text in (ADD, FINISH):
        options.update(waiting=True,renaming=False)
        settings.write_text(json.dumps(options,ensure_ascii=False))
        prompt="Kitob muqovasi va sahifalarini rasm, ZIP yoki PDF qilib yuboring."
        if pages:
            prompt+=f" Saqlangan {len(pages)} sahifaga qo‘shiladi. Alohida kitob uchun «Yangi kitob»ni bosing."
        return await m.reply_text(prompt,reply_markup=keyboard([DONE],[STATUS,NEW]))
    if text==STATUS:
        return await m.reply_text(f"{len(pages)} / 1 000 sahifa saqlandi.")
    if text in (DONE,PREVIEW,BUILD,OCR):
        return await finish_book(m,root,pages,options,text)
    if text==RENAME and pages:
        options["renaming"]=True
        settings.write_text(json.dumps(options,ensure_ascii=False))
        return await m.reply_text("PDF uchun yangi kitob nomini yozing.")
    if text and options.get("renaming"):
        options.update(title=text[:170],renaming=False)
        settings.write_text(json.dumps(options,ensure_ascii=False))
        return await finish_book(m,root,pages,options)
    media=m.document or (m.photo[-1] if m.photo else None)
    if not media:
        return await m.reply_text("Kitob sahifasini rasm, ZIP yoki PDF qilib yuboring.")
    if (media.file_size or 0)>20_000_000:
        return await m.reply_text("Bu fayl 20 MB dan katta. Rasmlarni bir nechta kichik ZIPga bo‘lib yuboring.")
    try:
        remote=await media.get_file()
        raw=bytes(await remote.download_as_bytearray())
        name=getattr(media,"file_name",None) or "telegram.jpg"
        source_pdf=name.casefold().endswith(".pdf") or raw.startswith(b"%PDF-")
        async with WORKERS:
            if source_pdf:
                scans,embedded,originals=await asyncio.to_thread(unpack_pdf,raw,1000-len(pages))
                if embedded and not pages:
                    options.update(embedded=embedded)
            else:
                scans=await asyncio.to_thread(uploads,raw,name,1000-len(pages))
        for i,data in enumerate(scans,len(pages)+1):
            path=root/f"{i:04d}.jpg"
            stage=path.with_suffix(".part")
            stage.write_bytes(data)
            if source_pdf:
                path.with_suffix(".pdf").write_bytes(originals[i-len(pages)-1])
            stage.replace(path)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Upload rejected: %s",type(exc).__name__)
        return await m.reply_text(str(exc) if type(exc) is ValueError else "Bu rasm, ZIP yoki PDFni ochib bo‘lmadi.")
    settings.write_text(json.dumps(options,ensure_ascii=False))
    if source_pdf:
        return await finish_book(m,root,sorted(root.glob("*.jpg")),options)
    await m.reply_text(f"{len(pages)+len(scans)} / 1 000 sahifa saqlandi. Yana rasm yuboring yoki «Tugatdim»ni bosing.",
                       reply_markup=keyboard([DONE],[STATUS,NEW]))


if __name__=="__main__":
    app=Application.builder().token(os.environ["BOT_TOKEN"]).concurrent_updates(32).build()
    app.add_handler(CommandHandler("start",start,filters.ChatType.PRIVATE))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & (filters.PHOTO | filters.Document.ALL | filters.TEXT),receive))
    app.run_polling(allowed_updates=["message"])
