"""Author-approved group quotations and previously saved Telegram stickers."""

import json
import re
import secrets
from dataclasses import dataclass

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Markup
from telegram import ReplyParameters

from studio_media import IMAGE_OFF
from veritas_social import clean_line, topic_of, unsafe

LIFETIME = 90 * 86400
HELP = (
    "😏 Kulgili gapga javoban /hazil yozing yoki o‘z gapingizni kiriting.\n"
    "/hazil Bir bob o‘qiyman deb tong ottirdim\n"
    "/lugat — shu suhbatning iboralari"
)
SAFE_TOPIC = "Qisqa, shaxsiy ma’lumotsiz va yengil mavzu tanlang."


@dataclass
class Panel:
    cid: int
    topic: int
    author: int
    mid: int
    expires: int
    body: str


def actions(token):
    def btn(label, action):
        return Button(label, callback_data=f"vc:{action}:{token}")

    return Markup(
        [
            [btn("📖 Tarixga yoz", "save"), btn("🗑 Unut", "drop")],
        ]
    )


class Comic:
    def __init__(self, life):
        self.life, self.social, self.ns = life, life.social, life.ns
        self.one, self.all, self.sql = (self.ns[k] for k in ("one", "all_", "execute"))
        self.panels = {}
        self.sql("""CREATE TABLE IF NOT EXISTS comic_album(
            token TEXT PRIMARY KEY, cid INTEGER, topic INTEGER, author INTEGER,
            body TEXT, sticker TEXT, stamp INTEGER, UNIQUE(cid,topic,author,body))""")
        self.sql("CREATE INDEX IF NOT EXISTS comic_recent ON comic_album(cid,topic,stamp)")

    def purge(self):
        now = self.social.now()
        self.panels = {k: p for k, p in self.panels.items() if p.expires > now}
        self.sql("DELETE FROM comic_album WHERE stamp<=?", (now - LIFETIME,))

    def reset(self, cid):
        self.panels = {k: p for k, p in self.panels.items() if p.cid != cid}
        self.sql("DELETE FROM comic_album WHERE cid=?", (cid,))

    def forget(self, cid, topic, uid):
        self.panels = {
            k: p for k, p in self.panels.items() if (p.cid, p.topic, p.author) != (cid, topic, uid)
        }
        self.sql("DELETE FROM comic_album WHERE cid=? AND topic=? AND author=?", (cid, topic, uid))

    def entries(self, cid, topic):
        if not self.ns["v11_setting"](cid)["memory_on"]:
            return []
        rows = self.all(
            """SELECT * FROM comic_album WHERE cid=? AND topic=? AND stamp>?
                       ORDER BY stamp DESC,rowid DESC LIMIT 30""",
            (cid, topic, self.social.now() - LIFETIME),
        )
        return [r for r in rows if self.life.consented(cid, topic, r["author"])]

    def quotes(self, cid, topic):
        return [r["body"] for r in self.entries(cid, topic)]

    async def dictionary(self, msg, uid, arg, bot):
        rows = self.entries(msg.chat.id, topic_of(msg))
        if not rows:
            return await msg.reply_text(
                "📖 Lug‘at bo‘sh. /xotira on dan keyin /hazil orqali "
                "o‘z gapingizni tanlab, «Tarixga yoz»ni bosing."
            )
        page = min(int(arg) - 1, (len(rows) - 1) // 6) if re.fullmatch("[1-9]", arg) else 0
        lines, keys = ["📖 Guruh lug‘ati"], []
        for i, row in enumerate(rows[page * 6 : page * 6 + 6], page * 6 + 1):
            lines.append(f"{i}. {row['body']}")
            buttons = []
            if row["sticker"]:
                buttons.append(Button(f"😂 {i} · Stiker", callback_data=f"vc:show:{row['token']}"))
            if row["author"] == uid:
                buttons.append(Button(f"🗑 {i} · O‘chirish", callback_data=f"vc:drop:{row['token']}"))
            if buttons:
                keys.append(buttons)
        if len(rows) > 6:
            lines.append(
                f"📚 {page + 1}/{(len(rows) + 5) // 6} · /lugat {page + 2 if (page + 1) * 6 < len(rows) else 1}"
            )
        # Never send quotations to the translation service or retain them in its cache.
        return await bot.send_message(
            chat_id=msg.chat.id,
            message_thread_id=topic_of(msg) or None,
            text="\n\n".join(lines),
            parse_mode=None,
            disable_web_page_preview=True,
            _skip_i18n=True,
            reply_markup=Markup(keys) if keys else None,
        )

    @staticmethod
    def original(msg):
        concealed = {"spoiler", "text_link", "text_mention", "url", "mention", "email", "phone_number"}
        return (
            msg
            and msg.chat.type in ("group", "supergroup")
            and not msg.sender_chat
            and not any(
                e.type in concealed
                for e in (getattr(msg, "entities", ()) or ()) + (getattr(msg, "caption_entities", ()) or ())
            )
            and msg.from_user
            and not msg.from_user.is_bot
            and not msg.forward_origin
            and not msg.is_automatic_forward
            and not msg.has_protected_content
            and not getattr(msg.chat, "has_protected_content", False)
        )

    def suitable(self, cid, body):
        return (
            3 <= len(body) <= 180
            and not body.startswith(("/", "#", "*"))
            and not unsafe(body)
            and not any(
                r["word"] in body.casefold()
                for r in self.all("SELECT word FROM blacklist WHERE chat_id=?", (cid,))
            )
        )

    async def handle(self, msg, uid, kind, arg, ctx):
        if kind in ("comic", "sticker", "meme"):
            return await msg.reply_text(IMAGE_OFF)
        if not self.original(msg) or msg.from_user.id != uid or not self.ns["ai_group_active"](msg.chat.id):
            return
        if kind == "dictionary":
            return await self.dictionary(msg, uid, arg.strip(), ctx.bot)
        source, body = msg, " ".join(arg.split())
        if not body and msg.reply_to_message:
            source = msg.reply_to_message
            if (
                not self.original(source)
                or source.chat.id != msg.chat.id
                or topic_of(source) != topic_of(msg)
            ):
                return await msg.reply_text(SAFE_TOPIC)
            body = clean_line(source)
        if not self.suitable(msg.chat.id, body):
            return await msg.reply_text(SAFE_TOPIC if body else HELP)
        await self.open(source, body, ctx.bot, third_party=source.from_user.id != uid)

    async def open(self, source, body, bot, *, third_party=False):
        cid, topic, uid = source.chat.id, topic_of(source), source.from_user.id
        profile = self.social.profile(source, uid) if third_party else None
        if profile and not profile["enabled"]:
            return
        if not self.ns["ai_rate_ok"](("comic_panel", cid), uid, 8):
            return
        if len(self.panels) >= 512:
            self.panels.pop(next(iter(self.panels)))
        token = secrets.token_urlsafe(10)
        # Another person's words stay on Telegram until they choose an action.
        panel = Panel(
            cid, topic, uid, source.message_id, self.social.now() + 600, "" if third_party else body
        )
        self.panels[token] = panel
        await bot.send_message(
            chat_id=cid,
            message_thread_id=topic or None,
            text="🎭 Guruh hazillari\nFaqat gap muallifi tanlaydi. Tugmalar 10 daqiqa ishlaydi. "
            "«Tarixga yoz» iborani shu suhbat uchun 90 kungacha saqlaydi. /lugat",
            reply_parameters=ReplyParameters(message_id=panel.mid),
            reply_markup=actions(token),
        )

    async def callback(self, q, ctx):
        match = re.fullmatch(r"vc:(save|drop|show):([a-zA-Z0-9_-]{14})", q.data or "")
        msg = q.message
        if (
            not match
            or not msg
            or not getattr(msg, "is_accessible", True)
            or msg.chat.type not in ("group", "supergroup")
            or q.from_user.is_bot
        ):
            return
        action, token = match.groups()
        cid, topic, uid = msg.chat.id, topic_of(msg), q.from_user.id
        p = self.panels.get(token)
        if action == "drop":
            if p and (p.cid, p.topic, p.author) == (cid, topic, uid):
                self.panels.pop(token)
            elif not self.one(
                "SELECT 1 FROM comic_album WHERE token=? AND cid=? AND topic=? AND author=?",
                (token, cid, topic, uid),
            ):
                return
            self.sql(
                "DELETE FROM comic_album WHERE token=? AND cid=? AND topic=? AND author=?",
                (token, cid, topic, uid),
            )
            return await msg.reply_text("Bu yozuvni unutdim. Avval yuborilgan xabarlar chatda qoladi.")
        if (
            not self.ns["ai_group_active"](cid)
            or getattr(msg.chat, "has_protected_content", False)
            or getattr(msg, "has_protected_content", False)
        ):
            return
        if action == "show":
            row = next((r for r in self.entries(cid, topic) if r["token"] == token), None)
            if (
                row
                and row["sticker"]
                and self.stickers_allowed(cid)
                and self.ns["ai_rate_ok"]("album", cid, 5)
            ):
                return await ctx.bot.send_sticker(
                    chat_id=cid, message_thread_id=topic or None, sticker=row["sticker"]
                )
            return
        if not p or p.expires <= self.social.now():
            if self.ns["ai_rate_ok"]("comic_expired", cid, 30):
                return await msg.reply_text("Bu tanlov muddati tugadi. /hazil orqali yangisini oching.")
            return
        if (p.cid, p.topic, p.author) != (cid, topic, uid):
            return
        if not p.body:
            original = msg.reply_to_message
            if not (
                self.original(original)
                and original.chat.id == cid
                and topic_of(original) == topic
                and original.message_id == p.mid
                and original.from_user.id == uid
            ):
                return await msg.reply_text("Asl gapni topolmadim. O‘z gapingizga javoban /hazil yozing.")
            p.body = clean_line(original)
        if not self.suitable(cid, p.body):
            return await msg.reply_text(SAFE_TOPIC)
        if not self.ns["v11_setting"](cid)["memory_on"] or not self.life.consented(cid, topic, uid):
            return await msg.reply_text(
                "Saqlash uchun guruh xotirasi yoqilgan bo‘lsin. "
                "/xotira on deb yozib, «Tarixga yoz»ni yana bosing."
            )
        if not self.ns["ai_rate_ok"](("comic_save", cid), uid, 3):
            return
        with self.ns["db"]() as db:
            db.execute(
                """INSERT INTO comic_album VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(cid,topic,author,body) DO UPDATE SET token=excluded.token,
                       stamp=excluded.stamp""",
                (token, cid, topic, uid, p.body, "", self.social.now()),
            )
            db.execute(
                """DELETE FROM comic_album WHERE rowid IN (SELECT rowid FROM comic_album
                       WHERE cid=? AND topic=? ORDER BY stamp DESC,rowid DESC LIMIT -1 OFFSET 30)""",
                (cid, topic),
            )
        await msg.reply_text(
            "📖 Lug‘atga yozdim. /lugat orqali so‘nggi 30 ta iborani 90 kungacha ko‘rishingiz mumkin."
        )

    def stickers_allowed(self, cid):
        row = self.one("SELECT locks FROM groups WHERE chat_id=?", (cid,))
        return (
            self.ns["ai_group_active"](cid)
            and not self.ns["rose_row"](cid)["lock_sticker"]
            and not (row and json.loads(row["locks"] or "{}").get("sticker"))
        )
