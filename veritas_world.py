"""Topic-local group world, opt-in chat portraits and a quiet evening TV edition."""

import asyncio
import json
import logging
import re
from collections import Counter
from datetime import datetime, timedelta
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from telegram import ReplyParameters
from telegram.error import BadRequest, Forbidden, TelegramError

from ai_spending import BudgetError
from veritas_social import SMILE, TOPICS, TZ, clean_line, topic_of, unsafe

LOG = logging.getLogger(__name__)

# Only these public words can enter a personal word counter. Never retain free text.
WORDS = frozenset(
    (
        "salom rahmat ajoyib qani mayli albatta nega nima qanday qachon "
        "bugun ertaga demak yaxshi rostdan zo‘r haqiqatan ha yo‘q unda "
        "kitob futbol musiqa shaxmat kino sport mantiq choy osh do‘stlar "
        "marhamat tabriklayman xayr kulgi hazil omad birga"
    ).split()
)
INTERESTS = {key: re.compile(r"\b(?:" + pattern + ")", re.I) for key, pattern in TOPICS.items()}
REALMS = (
    (
        "Zarqanot",
        "oltin lochin",
        "a gold falcon",
        "midnight blue and gold",
        "Yuksakdan qaraymiz, yonma-yon uchamiz.",
    ),
    ("Zumradsoy", "zumrad chinor", "an emerald plane tree", "emerald and ivory", "Har fikr bir yangi novda."),
    ("Oyko‘l", "kumush yelkan", "a silver sail", "silver and cobalt", "Bir shamol, ming manzil."),
    (
        "Chiroqqal’a",
        "yo‘lchi yulduz",
        "an eight-pointed guiding star",
        "burgundy and amber",
        "Bitta savol ming chiroq yoqadi.",
    ),
    ("Sahrobon", "qanotli tulpor", "a winged steed", "turquoise and copper", "Orzudan yo‘l ochamiz."),
    ("Moviybog‘", "moviy tovus", "a blue peacock", "sapphire and jade", "Har ovozning o‘z rangi bor."),
)
QUIPS = {
    "kitob": "«Yana bir bob» degan gapdan keyin budilnik ham kitob o‘qishga o‘tibdi.",
    "mantiq": "Savolimga javob izlab kelgandim. Endi ikkita savolim bor.",
    "futbol": "Stadionda o‘n bir kishi o‘ynaydi. Taktikani esa shu yerda tuzamiz.",
    "shaxmat": "Efir tugadi. Endi shohni qayerga qo‘yishni hal qilib olaylik.",
    "dasturlash": "Tanaffusga chiqmoqchi edim, kimdir yana «Bitta kichkina tuzatish» dedi.",
    "kino": "Oxirgi sahnani aytmayman. Hali davomini o‘zingiz yozasiz.",
    "sport": "Bugungi mashqni barmoqlar boshlab berdi. Qolganlar qachon qo‘shiladi?",
    "sayohat": "Chamadonni tayyorladim. Endi kim yo‘lni bilardi?",
    "she’riyat": "Efirning oxiriga qofiya topdim. Lekin misrasi ertangi efirda.",
    "musiqa": "Qarsaklar tayyor. Faqat kim birinchi kuylaydi?",
}
COMMUNITIES = {
    "kitob": "Kitobxonlar",
    "futbol": "Muxlislar",
    "kino": "Kinosevarlar",
    "sport": "Sportchilar",
    "she’riyat": "She’r ixlosmandlari",
    "dasturlash": "Dasturchilar",
    "mantiq": "Mutafakkirlar",
    "shaxmat": "Shaxmatchilar",
    "sayohat": "Sayyohlar",
    "musiqa": "Musiqasevarlar",
}
ART = {
    "flag": ("Bayroq", "Flat 3:2 flag design centered in the square, bold geometric bands, no pole or folds"),
    "crest": ("Gerb", "Elegant enamel heraldic shield with symmetrical filigree and a single central motif"),
    "portrait": (
        "Guruh portreti",
        "Cinematic bird's-eye storybook city, courtyard, winding streets, domes and tiny rabbit townsfolk",
    ),
    "avatar": (
        "Shaxsiy avatar",
        "Circular profile icon, sly adult cartoon rabbit in a black hoodie with gold trim, expressive eyebrows, close up",
    ),
}
ROLES = (
    (
        "questions",
        "Savollar sardori",
        "a magnifying glass",
        "Suhbatga yangi yo‘l ochasiz.",
        "Sizda nuqta ham biroz egilib, savol belgisiga aylanadi.",
    ),
    (
        "smiles",
        "Kulgi elchisi",
        "a laughing theatrical mask",
        "Suhbatga quvnoqlik qo‘shasiz.",
        "Klaviaturangizda kulgi tugmasining bo‘yog‘i o‘chib ketgandir.",
    ),
    (
        "replies",
        "Davradosh",
        "a colorful paper plane",
        "Boshqalarning gapini davom ettirasiz.",
        "Siz bor joyda gapning uchi yerda qolmaydi.",
    ),
    (
        "messages",
        "So‘z ustasi",
        "a golden quill",
        "Muntazam fikr bildirasiz.",
        "Sizga mikrofon berish shart emas, klaviatura yetarli.",
    ),
)


def role_for(stats):
    best = max(ROLES[:3], key=lambda role: stats[role[0]])
    return best if stats[best[0]] >= 2 else ROLES[-1]


def realm(cid, topic):
    return REALMS[(abs(cid) * 17 + topic) % len(REALMS)]


def public_name(user):
    if not user.first_name or unsafe(user.first_name):
        return "Davradosh"
    return re.sub(r"[^\w ‘ʻ’'ʼ-]", "", user.first_name).strip()[:24] or "Davradosh"


def card(day, stats):
    """Render an exact 24-hour histogram locally. There are no paid background calls."""
    bg, ink, mint, lemon = "#101E37", "#F2F7FA", "#57E4CB", "#FFD26E"
    canvas = Image.new("RGB", (1080, 600), bg)
    draw = ImageDraw.Draw(canvas)

    def label(x, y, text, size, color=ink):
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
        except OSError:
            font = ImageFont.load_default(size=size)
        draw.text((x, y), text, font=font, fill=color)

    draw.polygon([(50, 42), (69, 42), (82, 68), (95, 42), (114, 42), (82, 97)], fill=mint)
    label(132, 43, "VERITAS TV", 40)
    label(802, 50, day.strftime("%d.%m.%Y"), 32, mint)
    draw.line((52, 123, 1028, 123), fill="#354966", width=2)
    total = str(stats["messages"])
    label(50, 161, total, min(100, 536 // len(total)), lemon)
    label(57, 284, "XABAR", 29)
    hours = [stats[f"h{i}"] for i in range(24)]
    peak = max(1, max(hours))
    label(456, 157, "SOATLAR BO‘YICHA  /  TOSHKENT", 23, mint)
    for hour, count in enumerate(hours):
        left = 456 + hour * 24
        height = max(3, round(134 * count / peak))
        draw.rounded_rectangle(
            (left, 336 - height, left + 16, 336),
            radius=3,
            fill=lemon if count == peak else (mint if count else "#344766"),
        )
        if hour % 6 == 0:
            label(left, 348, f"{hour:02d}", 22)
    draw.rounded_rectangle((48, 415, 1032, 556), radius=29, fill="#203654")
    for i, (key, title) in enumerate(
        (("questions", "SAVOL BELGILI"), ("replies", "JAVOB"), ("smiles", "KULGI BELGILI"))
    ):
        label(86 + 322 * i, 430, str(stats[key]), 48, mint)
        label(89 + 322 * i, 495, title, 23)
    out = BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


class World:
    def __init__(self, life):
        self.life, self.studio, self.social, self.ns = life, life.studio, life.social, life.ns
        self.one, self.all, self.sql = (self.ns[k] for k in ("one", "all_", "execute"))
        self.render_slots = asyncio.Semaphore(2)
        with self.ns["db"]() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS world_room(
                    cid INTEGER PRIMARY KEY, tv INTEGER DEFAULT 1, minute INTEGER DEFAULT 1200,
                    tv_day TEXT DEFAULT '', manual INTEGER DEFAULT 0, art INTEGER DEFAULT 0,
                    revision INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS world_day(
                    cid INTEGER, topic INTEGER, day TEXT, uid INTEGER, name TEXT, mid INTEGER,
                    stats TEXT, PRIMARY KEY(cid, topic, day, uid));
                CREATE INDEX IF NOT EXISTS world_expiry ON world_day(day,uid);
                CREATE TABLE IF NOT EXISTS world_history(
                    cid INTEGER, topic INTEGER, first_day TEXT, total INTEGER DEFAULT 1,
                    hundred TEXT, thousand TEXT, first_tv TEXT, tv_count INTEGER,
                    PRIMARY KEY(cid,topic));
            """)

    def room(self, cid):
        self.sql("INSERT OR IGNORE INTO world_room(cid) VALUES(?)", (cid,))
        return self.one("SELECT * FROM world_room WHERE cid=?", (cid,))

    def reset(self, cid):
        with self.ns["db"]() as db:
            db.execute("DELETE FROM world_day WHERE cid=?", (cid,))
            db.execute("DELETE FROM world_history WHERE cid=?", (cid,))
            db.execute("UPDATE world_room SET revision=revision+1 WHERE cid=?", (cid,))

    def forget(self, cid, topic, uid):
        with self.ns["db"]() as db:
            db.execute("DELETE FROM world_day WHERE cid=? AND topic=? AND uid=?", (cid, topic, uid))
            db.execute("UPDATE world_room SET revision=revision+1 WHERE cid=?", (cid,))

    def today(self):
        return datetime.fromtimestamp(self.social.now(), TZ).date()

    def observe(self, msg, uid):
        cid, topic = msg.chat.id, topic_of(msg)
        if (
            msg.chat.type not in ("group", "supergroup")
            or uid <= 0
            or msg.sender_chat
            or not msg.from_user
            or msg.from_user.is_bot
            or msg.from_user.id != uid
            or not self.ns["v11_setting"](cid)["memory_on"]
        ):
            return
        line = clean_line(msg)
        when = msg.date.astimezone(TZ)
        if not line or when.date() != self.today() or when.timestamp() < self.social.now() - 180:
            return
        profile = self.social.profile(msg, uid)
        if profile and not profile["enabled"]:
            return
        day = when.date().isoformat()
        counts = Counter(
            messages=1,
            questions=int("?" in line),
            replies=int(bool(msg.reply_to_message)),
            smiles=int(bool(SMILE.search(line))),
        )
        counts.update("i:" + k for k, pattern in INTERESTS.items() if pattern.search(line))
        personal = self.life.consented(cid, topic, uid)
        with self.ns["db"]() as db:
            db.execute("INSERT OR IGNORE INTO world_room(cid) VALUES(?)", (cid,))

            def add(who, name, delta):
                key = (cid, topic, day, who)
                row = db.execute(
                    "SELECT mid,stats FROM world_day WHERE cid=? AND topic=? AND day=? AND uid=?", key
                ).fetchone()
                if row and row["mid"] >= msg.message_id:
                    return False
                stats = Counter(json.loads(row["stats"])) if row else Counter()
                stats.update(delta)
                db.execute(
                    "INSERT OR REPLACE INTO world_day VALUES(?,?,?,?,?,?,?)",
                    (*key, name, msg.message_id, json.dumps(stats, ensure_ascii=False)),
                )
                return True

            # uid=0 contains only anonymous, topic-wide totals. No message bodies, names or IDs of speakers.
            if not add(0, "", {**counts, f"h{when.hour}": 1}):
                return
            # One small anonymous timeline survives expiry of the daily counters.
            db.execute(
                """INSERT INTO world_history(cid,topic,first_day) VALUES(?,?,?)
                       ON CONFLICT(cid,topic) DO UPDATE SET total=total+1,
                       hundred=CASE WHEN total=99 THEN excluded.first_day ELSE hundred END,
                       thousand=CASE WHEN total=999 THEN excluded.first_day ELSE thousand END""",
                (cid, topic, day),
            )
            if personal:
                normalized = re.sub("[’ʻʼ']", "‘", line.casefold())
                counts.update("w:" + w for w in re.findall(r"[a-z‘]+", normalized) if w in WORDS)
                add(uid, public_name(msg.from_user), counts)

    def totals(self, cid, topic, start, uid=0):
        stats = Counter()
        for row in self.all(
            "SELECT stats FROM world_day WHERE cid=? AND topic=? AND day>=? AND uid=?",
            (cid, topic, start.isoformat(), uid),
        ):
            stats.update(json.loads(row["stats"]))
        return stats

    def members(self, cid, topic, start):
        # Limit the public leaderboard and verify each participant's current consent.
        rows = self.all(
            """WITH top AS (
                           SELECT uid,SUM(json_extract(stats,'$.messages')) AS n
                           FROM world_day WHERE cid=? AND topic=? AND day>=? AND uid>0
                           GROUP BY uid ORDER BY n DESC,uid LIMIT 48)
                         SELECT d.uid,d.name,d.stats FROM world_day d JOIN top ON d.uid=top.uid
                         WHERE d.cid=? AND d.topic=? AND d.day>=?
                         ORDER BY top.n DESC,d.uid,d.day DESC""",
            (cid, topic, start.isoformat()) * 2,
        )
        people = {}
        for row in rows:
            _, stats = people.setdefault(row["uid"], (row["name"], Counter()))
            stats.update(json.loads(row["stats"]))
        for uid, (name, stats) in people.items():
            if self.life.consented(cid, topic, uid):
                yield uid, name, stats

    def heroes(self, cid, topic, start):
        people = list(self.members(cid, topic, start))
        lines = []
        for key, title, *_ in (ROLES[-1], *ROLES[:3]):
            if not people:
                break
            hero = max(people, key=lambda p: p[2][key])
            if hero[2][key]:
                lines.append(f"{title} — {hero[1]} · {hero[2][key]}")
                people.remove(hero)
        return lines

    def quote(self, cid, topic):
        quotes = [" ".join(q.split())[:130] for q in self.life.quotes(cid, topic) if q and not unsafe(q)]
        return quotes[self.today().toordinal() % len(quotes)] if quotes else ""

    def history(self, cid, topic, stats):
        row = self.one("SELECT * FROM world_history WHERE cid=? AND topic=?", (cid, topic))
        if not row:
            return ["Yilnoma ilk suhbatdan boshlanadi."]
        interest = max(INTERESTS, key=lambda k: stats["i:" + k])
        crowd = COMMUNITIES[interest] if stats["i:" + interest] >= 2 else "Davradoshlar"
        roles = (
            ("questions", "savol", "Bu yerda har bir «nega» yangi eshik ochadi."),
            ("smiles", "kulgi", "Bu yerda kulgi darvozani taqillatmay kiradi."),
            ("replies", "suhbat", "Bu yerda bir og‘iz gapga javob topiladi."),
        )
        key, style, detail = max(roles, key=lambda item: stats[item[0]])
        if not stats[key]:
            style, detail = "so‘z", "Bu yerda har bir xabar yilnomaga bir qadam qo‘shadi."
        lines = [
            f"📜 {crowd} yurti · {style} poytaxti",
            detail,
            f"Jami {row['total']} ta xabar hisobga olingan.",
        ]
        events = [
            (row["first_day"], "Yilnoma boshlandi"),
            (row["first_tv"], f"Ilk TV efiri · {row['tv_count']} ta xabar"),
            (row["hundred"], "100-xabar"),
            (row["thousand"], "1 000-xabar"),
        ]
        for day, event in sorted((e for e in events if e[0]), key=lambda e: e[0]):
            lines.append(f"{datetime.fromisoformat(day):%d.%m.%Y} · {event}")
        return lines

    def world(self, cid, topic, legends):
        day = self.today()
        start = day - timedelta(days=day.weekday())
        stats = self.totals(cid, topic, start)
        name, symbol, _, _, motto = realm(cid, topic)
        text = [
            f"🏰 {name} davlati",
            f"Ramzimiz — {symbol}. «{motto}»",
            f"Shu hafta {stats['messages']} ta xabar, {stats['questions']} ta savolli xabar.",
            "",
            "🏅 Hafta qahramonlari",
        ]
        text += self.heroes(cid, topic, start) or ["Ishtirok etish uchun /xotira on yozing."]
        quote = self.quote(cid, topic)
        if legends:
            text += [
                "",
                *self.history(cid, topic, stats),
                "",
                "Guruh afsonasi",
                f"Rivoyat qilishlaricha, {name} darvozasini birgina gap ocharkan. "
                + (
                    f"Darvozabon bugun shivirlabdi… «{quote}»"
                    if quote
                    else f"O‘sha gapni topish uchun {symbol} hali ham davrani tinglab o‘tiribdi."
                ),
            ]
        elif quote:
            text += ["", f"📜 Guruhdan bir gap «{quote}»"]
        text += ["", "/gerb · /bayroq · /portret · /afsona · /tahlil"]
        return "\n".join(text)

    def analysis(self, cid, topic, uid, stats):
        _, title, _, strength, habit = role_for(stats)
        word_counts = Counter({k[2:]: n for k, n in stats.items() if k.startswith("w:") and n >= 2})
        words = ", ".join(f"«{w}» ×{n}" for w, n in word_counts.most_common(3))
        interests = {k for k in INTERESTS if stats["i:" + k] >= 2}
        lines = [
            f"🎭 Sizning laqabingiz — {title}",
            f"Oxirgi 7 kunda {stats['messages']} ta xabar, {stats['questions']} ta savolli xabar, "
            f"{stats['replies']} ta javob.",
            f"💪 {strength}",
            f"😏 {habit}",
            "💬 Ko‘p ishlatgan so‘zlaringiz — " + (words or "takrorlar hali kam."),
        ]
        if interests:
            lines.append("📚 Ko‘p tilga olgan mavzularingiz — " + ", ".join(sorted(interests)))
            best = None
            for other, name, counts in self.members(cid, topic, self.today() - timedelta(days=6)):
                common = sorted(k for k in interests if counts["i:" + k] >= 2)
                if uid != other and common and (not best or len(common) > len(best[1])):
                    best = name, common
            if best:
                lines.append(f"🤝 {best[0]} bilan umumiy mavzu — " + ", ".join(best[1]))
        lines.append("\nBu hazilomuz kuzatuv. /avatar orqali ramziy suratingizni chizaman.")
        return "\n".join(lines)

    @staticmethod
    def fm_conflict(room, minute):
        gap = abs(room["minute"] - minute)
        return room["fm"] and min(gap, 1440 - gap) < 30

    async def control(self, msg, uid, arg, ctx):
        cid = msg.chat.id
        if not await self.ns["can_manage"](ctx.bot, cid, uid):
            return "Efir sozlamalarini faqat guruh boshqaruvchisi o‘zgartira oladi."
        room = self.room(cid)
        minute = room["minute"]
        value = arg.casefold()
        if value not in ("on", "off"):
            if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", value):
                return "Masalan, /tv 20:00 yoki /tv on, /tv off. Toshkent vaqti bilan 00:00 dan 23:59 gacha."
            h, m = map(int, value.split(":"))
            minute = h * 60 + m
        if value != "off" and self.fm_conflict(self.social.room(cid), minute):
            return "Veritas FM va TV orasida kamida 30 daqiqa bo‘lsin. Boshqa vaqt tanlang."
        self.sql(
            "UPDATE world_room SET minute=?,tv=?,revision=revision+1 WHERE cid=?",
            (minute, int(value != "off"), cid),
        )
        if value == "off":
            return "📺 Avtomatik TV efiri o‘chirildi. /tv bilan istalgan payt ko‘rishingiz mumkin."
        return (
            f"📺 Veritas TV faol kunlarda soat {minute // 60:02d}:{minute % 60:02d} da "
            "Toshkent vaqti bilan chiqadi. Avtomatik suhbat va xotira yoqilgan bo‘lishi kerak."
        )

    async def handle(self, msg, uid, kind, arg, ctx):
        cid, topic = msg.chat.id, topic_of(msg)
        opts = dict(
            chat_id=cid,
            message_thread_id=topic or None,
            parse_mode=None,
            _skip_i18n=True,
            reply_parameters=ReplyParameters(message_id=msg.message_id, allow_sending_without_reply=True),
        )

        async def reply(text):
            return await ctx.bot.send_message(text=text, **opts)

        if msg.chat.type not in ("group", "supergroup"):
            return await reply("Shu buyruqni guruhning o‘zida yuboring. Har bir mavzu alohida yuritiladi.")
        # A button belongs to the bot's menu message. Life passes the authenticated clicker's ID.
        menu = (
            msg.from_user
            and msg.from_user.is_bot
            and msg.from_user.id == ctx.bot.id
            and kind in ("tv", "analysis", "world")
            and not arg
        )
        if (
            uid <= 0
            or msg.sender_chat
            or not msg.from_user
            or (not menu and (msg.from_user.is_bot or msg.from_user.id != uid))
        ):
            return await reply("Buyruqni o‘z profilingizdan yozing.")
        if kind == "tv" and arg:
            return await reply(await self.control(msg, uid, arg.strip(), ctx))
        if not self.ns["v11_setting"](cid)["memory_on"]:
            return await reply("Bu guruhda xotira o‘chiq. Admin *aixotira on bilan yoqishi mumkin.")
        if kind == "tv":
            if not self.totals(cid, topic, self.today())["messages"]:
                return await reply("Bugun bu mavzuda efir uchun hali oddiy xabarlar yo‘q.")
            self.room(cid)
            now = self.social.now()
            if not self.sql(
                "UPDATE world_room SET manual=? WHERE cid=? AND manual<=?", (now, cid, now - 60)
            ).rowcount:
                return await reply("Bu guruhda keyingi efirga bir daqiqa tanaffus.")
            return await self.broadcast(ctx.bot, cid, topic, opts)
        if kind in ("world", "legends"):
            return await reply(self.world(cid, topic, kind == "legends"))
        stats = Counter()
        if kind in ("analysis", "avatar"):
            if arg or (
                not menu
                and msg.reply_to_message
                and (not msg.reply_to_message.from_user or msg.reply_to_message.from_user.id != uid)
            ):
                return await reply("Faqat o‘zingiz uchun. Buyruqni alohida, ismsiz yuboring.")
            if not self.life.consented(cid, topic, uid):
                return await reply(
                    "Avval /xotira on orqali rozilik bering. Shundan keyingi xabarlar hisobga olinadi."
                )
            stats = self.totals(cid, topic, self.today() - timedelta(days=6), uid)
            if stats["messages"] < 3:
                return await reply("Bu mavzuda tahlil uchun rozilikdan so‘ng kamida 3 ta oddiy xabar kerak.")
            if kind == "analysis":
                return await reply(self.analysis(cid, topic, uid, stats))
        if kind not in ART:
            return
        name, symbol, motif, colors, _ = realm(cid, topic)
        title, design = ART[kind]
        caption = f"🎨 {name} · {title} · {symbol}"
        if kind == "avatar":
            _, role, prop, *_ = role_for(stats)
            caption += " · " + role
            design += ", holding " + prop
        if not self.social.permitted(cid, "meme", False):
            return await reply(caption + "\nGuruhda rasm yuborish cheklangan.")
        if not self.studio.media.key:
            return await reply(caption + "\nHozir AI orqali rasm chizish imkoni yo‘q.")
        room = self.room(cid)
        now = self.social.now()
        if cid in self.social.running or len(self.social.running) >= 2:
            return await reply("Hozir boshqa ijodiy ishni tugatyapman. Biroz kuting.")
        if not self.sql("UPDATE world_room SET art=? WHERE cid=? AND art<=?", (now, cid, now - 60)).rowcount:
            return await reply("Guruh rasmlari orasida bir daqiqa tanaffus qiling.")
        # No names, chat snippets, user input, quotes or raw statistics in paid prompts.
        prompt = (
            f"{design}. The unifying emblem is {motif}. Palette: {colors}. "
            "Original Central Asian fantasy illustration, rich material detail, clear silhouette, "
            "soft dramatic lighting, no text, no real people, no logos or national insignia."
        )

        def current():
            return (
                room["revision"] == self.room(cid)["revision"]
                and self.ns["v11_setting"](cid)["memory_on"]
                and self.social.permitted(cid, "meme", False)
                and (kind != "avatar" or self.life.consented(cid, topic, uid))
            )

        notice = None
        self.social.running.add(cid)
        try:
            notice = await reply("🎨 Qitmir mo‘yqalamini oldi…")
            if not current():
                return
            try:
                photo = await self.studio.media.image(prompt)
            except BudgetError as exc:
                return await reply(exc.user_message)
            except Exception as exc:
                LOG.warning("WORLD art unavailable reason=%s", type(exc).__name__)
                if current():
                    return await reply(
                        caption + "\nRasmni hozir chiza olmadim. Birozdan so‘ng qayta urinib ko‘ring."
                    )
                return
            if current():
                await ctx.bot.send_photo(photo=photo, caption=caption, write_timeout=45, **opts)
        finally:
            self.social.running.discard(cid)
            if notice:
                try:
                    await notice.delete()
                except TelegramError:
                    pass

    def bulletin(self, cid, topic, day, stats):
        peak = max(range(24), key=lambda h: stats[f"h{h}"])
        interests = Counter({key: stats["i:" + key] for key in INTERESTS if stats["i:" + key] >= 2})
        lines = [
            f"📺 Veritas TV · {day:%d.%m.%Y}",
            f"Bugun {stats['messages']} ta xabar. Eng qizg‘in soat — {peak:02d}:00.",
            f"❓ {stats['questions']} ta savolli xabar · 💬 {stats['replies']} ta javob · "
            f"😄 {stats['smiles']} ta kulgi belgili xabar",
        ]
        if interests:
            lines.append(
                "🗞 Ko‘p tilga olingan mavzular — " + ", ".join(k for k, n in interests.most_common(3))
            )
        heroes = self.heroes(cid, topic, day)
        if heroes:
            lines.extend(["", "🏅 Kun qahramonlari", *heroes[:3]])
        quote = self.quote(cid, topic)
        if quote:
            lines.extend(["", f"🎙 Guruh xazinasidan «{quote}»"])
        if interests:
            closing = QUIPS[interests.most_common(1)[0][0]]
        elif stats["questions"] > stats["replies"]:
            closing = "Savollar navbatda turibdi. Kim birinchi bo‘lib mikrofonni oladi?"
        elif stats["smiles"]:
            closing = "Boshlovchi ham kulib yubordi. Efirdan keyin sababini aytasizlar."
        else:
            closing = "Efir tugadi. Endi eng qiziq gapni kim boshlaydi?"
        lines.extend(["", "🐰 " + closing])
        return "\n".join(lines)

    async def broadcast(self, bot, cid, topic, opts=None):
        auto = opts is None
        if auto:
            opts = dict(
                chat_id=cid,
                message_thread_id=topic or None,
                disable_notification=True,
                parse_mode=None,
                _skip_i18n=True,
            )
        room = self.room(cid)
        day = self.today()
        if auto and room["tv_day"] != day.isoformat():
            return
        stats = self.totals(cid, topic, day)
        if not stats["messages"]:
            return
        picture = None
        if self.social.permitted(cid, "meme", False):
            try:
                async with self.render_slots:
                    picture = await asyncio.to_thread(card, day, stats)
            except Exception as exc:
                LOG.warning("WORLD chart unavailable reason=%s", type(exc).__name__)

        def current():
            return (
                self.today() == day
                and self.room(cid)["revision"] == room["revision"]
                and self.ns["v11_setting"](cid)["memory_on"]
                and self.ns["ai_group_active"](cid)
                and (not auto or self.automatic(cid, room))
            )

        if not current():
            return
        text = self.bulletin(cid, topic, day, stats)
        if picture and self.social.permitted(cid, "meme", False):
            try:
                await bot.send_photo(photo=picture, caption=text, write_timeout=25, **opts)
            except (BadRequest, Forbidden):
                # Explicit rejection means no delivery. Never retry an ambiguous network timeout.
                if not current():
                    return
                await bot.send_message(text=text, **opts)
        else:
            await bot.send_message(text=text, **opts)
        if current():
            self.sql(
                """UPDATE world_history SET first_tv=?,tv_count=?
                        WHERE cid=? AND topic=? AND first_tv IS NULL""",
                (day.isoformat(), stats["messages"], cid, topic),
            )

    def automatic(self, cid, room):
        s = self.ns["v11_setting"](cid)
        fm = self.social.room(cid)
        now = self.social.now()
        return (
            room["tv"]
            and room["manual"] <= now - 900
            and s["natural_on"]
            and s["memory_on"]
            and self.ns["ai_group_active"](cid)
            and fm["quiet"] <= now
            and fm["last_fm"] <= now - 900
            and not self.fm_conflict(fm, room["minute"])
        )

    async def tick(self, ctx):
        day, minute, start = self.social.clock()
        now = self.social.now()
        self.sql("DELETE FROM world_day WHERE day<?", ((self.today() - timedelta(days=6)).isoformat(),))
        # Only one topic wins each group edition. Social's existing daily buffer supplies
        # the multi-speaker check, so anonymous counts need no permanent speaker IDs.
        due = self.all(
            """SELECT r.cid,d.topic,json_extract(d.stats,'$.messages') AS n
                         FROM world_room r JOIN world_day d ON r.cid=d.cid
                         JOIN v11_chat_settings s ON s.chat_id=r.cid
                         JOIN ai_group_subscriptions a ON a.chat_id=r.cid
                         WHERE r.tv=1 AND r.tv_day<>? AND r.minute<=? AND r.minute>?
                         AND d.day=? AND d.uid=0 AND json_extract(d.stats,'$.messages')>=8
                         AND s.natural_on=1 AND s.memory_on=1 AND a.paid_until>?
                         AND (SELECT COUNT(DISTINCT l.uid) FROM social_line l
                              WHERE l.cid=d.cid AND l.topic=d.topic AND l.uid>0 AND l.stamp>=?)>=2
                         ORDER BY n DESC,d.topic""",
            (day, minute, minute - 15, day, now, start),
        )
        jobs = []
        seen = set()

        async def publish(cid, topic):
            try:
                await self.broadcast(ctx.bot, cid, topic)
            except Exception as exc:
                LOG.warning("WORLD TV skipped reason=%s", type(exc).__name__)

        for row in due:
            cid = row["cid"]
            if cid in seen or cid in self.social.running:
                continue
            seen.add(cid)
            room = self.room(cid)
            if not self.automatic(cid, room) or self.social.room(cid)["last_auto"] > now - 900:
                continue
            with self.ns["db"]() as db:
                if not db.execute(
                    """UPDATE world_room SET tv_day=? WHERE cid=? AND tv=1
                                   AND tv_day<>? AND revision=?""",
                    (day, cid, day, room["revision"]),
                ).rowcount:
                    continue
                db.execute("UPDATE social_room SET last_auto=? WHERE cid=?", (now, cid))
            jobs.append(publish(cid, row["topic"]))
            if len(jobs) >= 12:
                break
        await asyncio.gather(*jobs)
