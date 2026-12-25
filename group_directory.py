"""Super menu for identifying registered Telegram groups in the bot's private chat."""

import asyncio
import re
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError

PER_PAGE = 8
TASHKENT = timezone(timedelta(hours=5))
GROUPS = """
    SELECT g.chat_id, g.title, g.owner_id, g.created_at,
           (SELECT MAX(h.message_id) FROM group_message_history h
             WHERE h.chat_id=g.chat_id AND h.message_id>0) AS last_mid
    FROM groups g
"""


async def _read(method, cid):
    # A removed bot, deleted group or slow request must not block the whole page.
    try:
        return await asyncio.wait_for(method(cid), timeout=2.0)
    except (TelegramError, TimeoutError):
        return None


async def _chat(bot, cid):
    chat = await _read(bot.get_chat, cid)
    if chat and chat.id == cid and chat.type in ("group", "supergroup"):
        return chat
    return None


def _title(row, chat):
    raw = getattr(chat, "title", None) or row["title"] or ""
    return " ".join(raw.split())[:128] or "Nomsiz guruh"


def _username(chat):
    aliases = getattr(chat, "active_usernames", None) or ()
    for name in (getattr(chat, "username", None), *aliases):
        if name and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", name):
            return name
    return None


def _url(row, chat):
    """Only Telegram-verified usernames or actual message IDs, never invite links."""
    if name := _username(chat):
        return f"https://t.me/{name}"
    cid = row["chat_id"]
    channel = -cid - 10**12
    if channel <= 0 or (chat and chat.type != "supergroup"):
        return None
    pinned = getattr(chat, "pinned_message", None)
    mid = row["last_mid"]
    if pinned and pinned.chat.id == cid and pinned.message_id > 0:
        mid = pinned.message_id
    if mid:
        return f"https://t.me/c/{channel}/{mid}"
    return None


async def _page(bot, one, all_rows, page):
    total = one("SELECT COUNT(*) AS n FROM groups WHERE chat_id<0")["n"]
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages - 1)
    offset = page * PER_PAGE
    rows = all_rows(
        GROUPS
        + """
        WHERE g.chat_id<0 ORDER BY g.created_at DESC, g.chat_id DESC LIMIT ? OFFSET ?
    """,
        (PER_PAGE, offset),
    )
    slots = asyncio.Semaphore(4)

    async def resolve(row):
        async with slots:
            return await _chat(bot, row["chat_id"])

    chats = await asyncio.gather(*(resolve(row) for row in rows))
    keyboard = []
    for number, (row, chat) in enumerate(zip(rows, chats), offset + 1):
        cid = row["chat_id"]
        title = _title(row, chat)
        label = f"{number}. " + (title if len(title) <= 36 else title[:35] + "…")
        data = f"botgroup:{cid}:{page}"
        info = f"ℹ️ ID …{str(-cid)[-4:]}"
        url = _url(row, chat)
        if url:
            keyboard.append([Button(label, url=url), Button(info, callback_data=data)])
        else:
            keyboard.append([Button(f"{label}   {info}", callback_data=data)])

    text = f"🏘 BOT ISHLAYOTGAN GURUHLAR\nJami {total} ta  ·  {page + 1}/{pages}-sahifa"
    if rows:
        text += (
            "\n\nGuruhni ochish uchun nomini bosing.\n"
            "ℹ️ — guruh haqida ma’lumot.\n"
            "Havolasi yo‘q guruhda nomini bossangiz, ma’lumoti chiqadi."
        )
    else:
        text += "\n\nGuruh topilmadi."
    nav = []
    if page:
        nav.append(Button("◀️ Oldingi", callback_data=f"botgroups:{page - 1}"))
    if page + 1 < pages:
        nav.append(Button("Keyingi ▶️", callback_data=f"botgroups:{page + 1}"))
    if nav:
        keyboard.append(nav)
    keyboard.append(
        [
            Button("⬅️ Super Ega", callback_data="super"),
            Button("🏠 Bosh menyu", callback_data="home"),
        ]
    )
    return text, keyboard


async def _detail(bot, one, cid, page):
    row = one(GROUPS + " WHERE g.chat_id=?", (cid,))
    back = [
        Button("⬅️ Guruhlar", callback_data=f"botgroups:{page}"),
        Button("🏠 Bosh menyu", callback_data="home"),
    ]
    if not row:
        return "Guruh ro‘yxatda topilmadi.", [back]
    chat, count = await asyncio.gather(
        _chat(bot, cid), _read(bot.get_chat_member_count, cid)
    )
    name, url = _username(chat), _url(row, chat)
    lines = [f"🏘 {_title(row, chat)}", f"🆔 {cid}"]
    if name:
        lines.append(f"🌐 @{name}")
    if isinstance(count, int):
        lines.append(f"👥 {count:,} a’zo".replace(",", " "))
    if row["owner_id"]:
        lines.append(f"👑 Ega ID {row['owner_id']}")
    if row["created_at"]:
        when = datetime.fromtimestamp(row["created_at"], TASHKENT)
        lines.append(f"📅 Veritas ro‘yxatida {when:%d.%m.%Y} dan beri")
    if chat and chat.description:
        lines.append("\n" + chat.description[:255])
    if not chat:
        lines.append(
            "\nTelegramdan joriy ma’lumot olinmadi. Saqlangan nom ko‘rsatilmoqda."
        )
    keyboard = []
    if url:
        keyboard.append([Button("Guruhni ochish ↗", url=url)])
        if not name:
            lines.append(
                "\nIchki havola faqat guruhga kirish huquqingiz bo‘lsa va xabar saqlangan bo‘lsa ochiladi."
            )
    else:
        lines.append("\nGuruh uchun ochiladigan havola topilmadi.")
    keyboard.append(back)
    return "\n".join(lines), keyboard


async def show_groups(q, bot, one, all_rows):
    if match := re.fullmatch(r"botgroups:([0-9]{1,9})", q.data):
        text, keyboard = await _page(bot, one, all_rows, int(match[1]))
    elif match := re.fullmatch(r"botgroup:(-[1-9][0-9]{0,15}):([0-9]{1,9})", q.data):
        text, keyboard = await _detail(bot, one, int(match[1]), int(match[2]))
    else:
        return
    await bot.edit_message_text(
        chat_id=q.message.chat.id,
        message_id=q.message.message_id,
        text=text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=None,
        disable_web_page_preview=True,
        _skip_i18n=True,
    )
