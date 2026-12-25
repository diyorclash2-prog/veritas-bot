"""Shared, button-driven stories and daily dilemmas. No model or chat history."""

import asyncio
import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Markup
from telegram import ReplyParameters
from telegram.error import BadRequest

from veritas_social import TZ, topic_of

COMMANDS = {"tanlov": "choice", "hikoya": "story"}
HELP = """🎪 Davra

🌓 /tanlov — ikkita imkoniyatdan birini tanlang. Uch kishi ovoz bergach, natija va voqeaning davomi ochiladi. Kim nimani tanlagani ko‘rsatilmaydi.

🗝 /hikoya — bir kishi yo‘l tanlaydi, keyingi burilishni boshqa kishi hal qiladi. Uch qaror, sakkiz xil yakun. Juft bo‘lib ham o‘ynay olasiz.

Hammasi bitta xabarda kechadi. Ishtirok ixtiyoriy. Pullik AI ishlatilmaydi."""

# Prompt, choices and the two consequences. There is no correct answer.
DILEMMAS = (
    (
        "Sizga bir soat umringizni qaytarib berishdi. Uni qayerga sarflaysiz?",
        "Eski suhbatga",
        "Yangi imkoniyatga",
        "Suhbatdosh avval gap boshladi. U ham aynan shu soatni so‘ragan ekan.",
        "Siz avval jur’at qilmagan eshikni taqillatdingiz. Ichkaridan «Nihoyat!» degan ovoz keldi.",
    ),
    (
        "Qitmir ikki xil choy damladi. Biri fikrni o‘qitadi, biri sukutni tushuntiradi.",
        "Fikrni o‘qiyman",
        "Sukutni tushunaman",
        "Do‘stingiz piyolaga tikildi. «Ishqilib, u ham mening fikrimni o‘qimayotgan bo‘lsin».",
        "Jim o‘tirgan do‘stingizning piyolasiga yana choy quydingiz. U kulib qo‘ydi.",
    ),
    (
        "Kutubxonada o‘zingiz haqingizdagi kitobni topdingiz. Faqat bir betini ochish mumkin.",
        "Birinchi bet",
        "Oxirgi bet",
        "Birinchi jumla siz tug‘ilishingizdan oldin aytilgan duo ekan.",
        "Oxirgi betda bittagina savol bor. «Xo‘sh, qolganini qachon yozamiz?»",
    ),
    (
        "Ertaga uyg‘onsangiz, sizga g‘aroyib qobiliyat beriladi. Qaysi biri?",
        "Hamma tilni bilish",
        "Har dardni sezish",
        "Mushuk ham gapira boshladi. Birinchi talabi o‘ziga alohida xona bo‘ldi.",
        "Eng ko‘p hazillashadigan do‘stingizga «O‘zing qalaysan?» deb yozdingiz.",
    ),
    (
        "Bir haftaga faqat bittasini o‘chirishingiz mumkin. Qaysi tugmani bosasiz?",
        "Budilnikni",
        "Bildirishnomani",
        "Tonggi oltida uyg‘onib ketdingiz. Qo‘shnining xo‘rozi yangilanishni olmagan ekan.",
        "Xabarlar jim bo‘ldi. Anchadan beri eshitilmagan tovush keldi. Deraza ortida yomg‘ir yog‘ardi.",
    ),
    (
        "Siz yaratgan asarni butun dunyo o‘qiydi, lekin imzo qo‘yishning ikki yo‘li bor.",
        "Ismim yashirin",
        "Faqat bir do‘st bilsin",
        "Avtobusda yoningizdagi odam o‘z asaringizni sizga tavsiya qildi.",
        "Birinchi taqriz keldi. «Bilgan edim. Uchinchi betdagi choyxona ikkalamizniki-ku!»",
    ),
    (
        "Qaysi lahzani suratga olib, keyin ichiga qayta kira olishni istaysiz?",
        "Oilaviy dasturxon",
        "Bolalikdagi ko‘cha",
        "Hamma suratga tushishga shay. Kadr ortidagi odamni ham bu safar stolga o‘tqazdingiz.",
        "Darvoza oldiga to‘p dumalab keldi. «Amaki, siz ham biz bilan o‘ynaysizmi?»",
    ),
    (
        "Ko‘rinmas chopon bilan vaqtni to‘xtatuvchi soat bir xil narxda. Bittasini oling.",
        "Chopon",
        "Soat",
        "Chopon zo‘r ishladi. Faqat etiklar havoda yurib ketaverdi.",
        "Vaqtni to‘xtatdingiz. Soatdagi «davom etish» tugmasi ham qotib qoldi. Qitmir yordamga keldi.",
    ),
    (
        "Bir savolingizga javob olish imkoni bor. Kimga murojaat qilasiz?",
        "O‘n yoshli o‘zimga",
        "Keksaygan o‘zimga",
        "Bola javob berishdan oldin so‘radi. «Hali ham osmonga qarab yulduz sanaysanmi?»",
        "Qariya daftarni ochdi. Siz so‘ramoqchi bo‘lgan savolni u ham o‘nlab yil yozib yuribdi.",
    ),
    (
        "Har gal «besh daqiqada yetaman» desangiz, sehr ishlaydi. Qaysi biri?",
        "Darrov yetib borish",
        "Vaqtni rost aytish",
        "Bir zumda yetib keldingiz. Kalit, telefon va ikkinchi paypoq uyda qoldi.",
        "Birinchi marta «qirq ikki daqiqa» dedingiz. Do‘stlaringiz telefonni boshqa odam olgan deb o‘yladi.",
    ),
    (
        "Sizda bitta chipta bor. Manzil noma’lum. Hamrohni tanlang.",
        "Eski do‘stim",
        "Kelajakdagi do‘stim",
        "Manzil bolaligingizdagi bekat ekan. Birinchi bo‘lib ikkovingiz bir xil hazilni esladingiz.",
        "Vagonda yoningizga bir odam o‘tirdi. «Nihoyat tanishdik», dedi u.",
    ),
    (
        "Kechasi stolingizda bir xat paydo bo‘ldi. Konvertni qachon ochasiz?",
        "Hozir",
        "Bir yildan keyin",
        "«Ertaga keyinga suradigan ishingni bugun boshla». Pastida o‘zingizning imzoingiz.",
        "«Bir yil meni kutding. O‘sha orzuing ham seni shuncha kutdi».",
    ),
    (
        "Butun shahar bir daqiqaga sizni eshitadi. Nima qilasiz?",
        "Bir gap aytaman",
        "Tinglab ko‘raman",
        "Shahar bo‘ylab bitta so‘z yangradi. «Rahmat». Minglab odamlar bir kishini esladi.",
        "Birinchi marta maydon o‘rtasidagi favvoraning ham kuylashini sezishdi.",
    ),
    (
        "Qaysi g‘aroyib kasbni sinab ko‘rasiz?",
        "Tushlar rejissyori",
        "Bulutlar rassomi",
        "Birinchi buyurtma tayyor. «Maktabni bitirganimga ancha bo‘ldi, tushimdagi imtihonni olib tashlang».",
        "Osmonga ulkan somsa chizdingiz. Tushlikka besh daqiqa qolgan edi.",
    ),
    (
        "Sirli do‘konda ikkita kitob sotiladi. Ikkalasi ham faqat bir marta o‘qiladi.",
        "Aytilmagan so‘zlar",
        "Yurilmagan yo‘llar",
        "Eng qalin bob «Rahmat» deb nomlangan ekan.",
        "Xaritadagi eng uzun yo‘l uyingiz yonidagi kutubxonadan boshlanarkan.",
    ),
    (
        "Qitmir sizga g‘aroyib qobiliyat bermoqchi.",
        "Uyquni saqlash",
        "Kulgi ulashish",
        "Yakshanbaning ikki soatini dushanbaga o‘tkazdingiz. Dushanba ilk bor sizdan qo‘rqdi.",
        "Birinchi kulgingiz qahvaxonada aks sado berdi. Hozir yarim shahar nimaga kulayotganini izlayapti.",
    ),
    (
        "Qaysi xotirangizni boshqalarga bir daqiqaga ko‘rsatgan bo‘lardingiz?",
        "Ilk muvaffaqiyatim",
        "Ilk urinishim",
        "Hamma sizning kulgingizni ko‘rdi. Siz esa orqa qatorda qarsak chalgan insonni payqadingiz.",
        "«Men ham shunday boshlaganman», dedi siz ustoz deb bilgan inson.",
    ),
    (
        "Bir kunlik sayohatga qaysi transportni tanlaysiz?",
        "Uchar gilam",
        "Vaqt poyezdi",
        "Gilam osmonga ko‘tarildi. Pastdan ovoz keldi. «Avval qoqib olsang bo‘lmasmidi?»",
        "Poyezd kechagi bekatga ertaga yetib keladi. Chipta sotuvchi ham hali tushunmadi.",
    ),
    (
        "Yulduz sizdan bir orzu so‘radi, lekin uni boshqa odamga sovg‘a qilishingiz kerak.",
        "Ustozimga",
        "Bir bolaga",
        "Ustoz yana bir bor birinchi darsiga kirdi. Bu safar qo‘rqmasdan.",
        "Bola yana osmonni ko‘rsatdi. «O‘sha yulduzning o‘zida ham orzu bormi?»",
    ),
    (
        "Nimani har safar birinchisidek hayajon bilan boshdan kechirishni istaysiz?",
        "Sevimli kitobni o‘qish",
        "Yangi shaharni ko‘rish",
        "Asar yakuni sizni yana hayratga soldi. Kitob orasidan eski chiptangiz ham chiqdi.",
        "Yo‘lboshchi sizni o‘z mahallangizga olib keldi. Ko‘p yillik chinorni birinchi marta ko‘rdingiz.",
    ),
    (
        "Bir kecha mehmon bo‘lasiz. Derazadan qanday manzara ko‘rinsin?",
        "Dengiz tubi",
        "Oy sathi",
        "Baliq oynani taqillatdi. «Iltimos, chiroqni o‘chiring, ertaga erta turaman».",
        "Osmonda Yer chiqdi. Hamma bir vaqtning o‘zida «Uyimiz!» deb yubordi.",
    ),
)

# Each path is a string of decisions, e.g. "01" = first button then second button.
# Nodes contain a scene plus two possible next moves. A leaf is a full ending.
STORIES = (
    (
        "Soat 25:00",
        {
            "": (
                "Yarim tunda devor soati 25:00 ni ko‘rsatdi. Qitmir qulog‘ingizga shivirladi. «Bu soat kalendarga kirmaydi. Tez bo‘l!»",
                "Soatni ochamiz",
                "Tashqariga chiqamiz",
            ),
            "0": (
                "Soat ichida mitti bekat bor. Bir poyezd «Kecha»ga, biri «Hech qachon»ga jo‘nayapti.",
                "Kecha",
                "Hech qachon",
            ),
            "1": (
                "Ko‘cha jim. Faqat bir novvoy tandirga non o‘rniga mitti quyoshlarni yopmoqda.",
                "Quyosh so‘raymiz",
                "Yordam beramiz",
            ),
            "00": (
                "Kecha aytilmay qolgan so‘zlar vagonda qolib ketibdi. Olib tushishga bir nafas vaqt bor.",
                "Kechir",
                "Sog‘indim",
            ),
            "01": (
                "Vagon ortga surilgan ishlar bilan to‘la. Bir burchakda chang bosgan ikki narsa yotibdi.",
                "Daftarni olamiz",
                "Gitarani olamiz",
            ),
            "10": (
                "Novvoy sizga issiq quyoshni tutqazdi. «Faqat sovitib qo‘ymang!»",
                "Osmonga otamiz",
                "Uyga olib boramiz",
            ),
            "11": (
                "Oxirgi quyosh tandirga yopishib qoldi. Tonggacha o‘n soniya.",
                "Birga tortamiz",
                "Qitmirni chaqiramiz",
            ),
            "000": "Ertalab ikki telefon bir paytda jiringladi. Ikkala tomondan ham bir xil so‘z eshitildi. «Kechir».",
            "001": "Soat yana yarim tunni ko‘rsatdi. Eshik taqilladi. Sog‘ingan insoningiz ham o‘sha poyezdda ekan.",
            "010": "Birinchi betda shu tun haqida bir jumla yozdingiz. «Hech qachon» bekati xaritadan o‘chdi.",
            "011": "Birinchi akkordda qo‘shnilar uyg‘ondi. Ikkinchisida ulardan biri doira ko‘tarib keldi.",
            "100": "Quyosh osmonga chiqdi. O‘sha kuni butun shahar tongda yangi uzilgan non hidini sezdi.",
            "101": "Uyda tun bo‘lmadi. Qitmir ko‘zoynak taqib, muzlatkichga «qutb» deb yozib qo‘ydi.",
            "110": "Quyosh ikkiga bo‘lindi. Birini osmonga qo‘ydingiz, ikkinchisini bulutli kunlar uchun asradingiz.",
            "111": "Qitmir tandirga «Kech qolyapsan!» dedi. Quyosh sakrab chiqdi. Dunyo birinchi marta budilnik bilan uyg‘ondi.",
        },
    ),
    (
        "Yo‘qolgan oxirgi bet",
        {
            "": (
                "Eski kutubxonadagi barcha kitoblarning oxirgi beti oppoq. Deraza tokchasida siyoh izi, javonda g‘alati shivir.",
                "Izdan boramiz",
                "Shivirni tinglaymiz",
            ),
            "0": (
                "Iz hovuzgacha boradi. Suv ostida harflar baliqdek suzyapti. Qitmir ikkita asbob uzatdi.",
                "Qalamni olamiz",
                "G‘alvirni olamiz",
            ),
            "1": (
                "Javon ortidan bir qahramon chiqdi. «Har gal kitob tugasa, hammamiz shu yerga qamalib qolamiz».",
                "Eshik ochamiz",
                "Yakun yozamiz",
            ),
            "00": (
                "Qalam suvga tegishi bilan «Uyga qaytish uchun bitta so‘z yozing» degan yozuv ko‘rindi.",
                "Uy",
                "Biz",
            ),
            "01": (
                "To‘rga faqat nuqta va so‘roq belgisi ilindi. Qaysi birini sahifaga qo‘yamiz?",
                "Nuqta",
                "So‘roq belgisi",
            ),
            "10": (
                "Eshikning ikki tomoni ham tutqichli. Biri shahar ko‘chasiga, biri o‘quv zaliga ochiladi.",
                "Ko‘chaga",
                "O‘quv zaliga",
            ),
            "11": (
                "Bo‘sh betning tepasida «Davomini kim aytadi?» degan yozuv paydo bo‘ldi.",
                "Qahramon",
                "Kitobxon",
            ),
            "000": "Suvdan yuzlab qog‘oz qush uchib chiqdi. Har biri o‘z kitobidagi oxirgi betga qo‘ndi.",
            "001": "Hovuz aksida butun davrangiz bir muqova ichida ko‘rindi. Sizlar endi bir kitobning qahramonlarisiz.",
            "010": "Barcha kitoblar yopildi. Faqat Qitmirning lug‘ati ochiq qoldi. «Tamom» so‘zini u yeb qo‘yibdi.",
            "011": "Endi biror kitob tugashi bilan keyingi javondan unga javob beradigan asar tushadi.",
            "100": "Ko‘chada ertak qahramonlari saf tortdi. Birinchi ish qilib, kutubxonaga a’zo bo‘lishdi.",
            "101": "Qahramonlar o‘z kitoblarini ilk bor o‘qishdi. Bittasi kuldi. «Meni buncha jiddiy qilib yozishgan!»",
            "110": "Qahramon birinchi marta o‘zi gapirdi. «Ertaga adashib ko‘raman». Kitobning ikkinchi jildi boshlandi.",
            "111": "Kutubxonachi yuzta bo‘sh daftar qo‘ydi. Ertasiga javonda bir asarning yuz xil yakuni turardi.",
        },
    ),
    (
        "Orbitadagi choyxona",
        {
            "": (
                "Samarqanddan uchgan birinchi choyxona Oy yonida adashdi. Choynakdan noma’lum ovoz keldi. «Ikki kishilik joy bormi?»",
                "Mehmonni kutamiz",
                "Manzilni so‘raymiz",
            ),
            "0": (
                "Eshikdan ikkita kichkina bulut suzib kirdi. «Biz hech qachon Yer taomini tatimaganmiz».",
                "Palov suzamiz",
                "Somsa beramiz",
            ),
            "1": (
                "«Sizlar Somon yo‘li bilan Somsa yo‘lini adashtiribsiz». Oldinda ikkita belgi yondi.",
                "Somon yo‘li",
                "Somsa yo‘li",
            ),
            "00": (
                "Guruch donalari vaznsizlikda yulduzlardek tarqaldi. Bulutlar aksira boshlashdi.",
                "Likopni aylantiramiz",
                "Derazani ko‘rsatamiz",
            ),
            "01": (
                "Somsa issig‘idan bulutlar erib, shiftdan yomg‘ir yog‘di. Nimani qutqaramiz?",
                "Dasturxonni",
                "Urug‘larni",
            ),
            "10": (
                "Yulduzlar yo‘l haqi sifatida bitta yerdagi odatni o‘rgatishni so‘radi.",
                "Salomlashishni",
                "Choy qaytarishni",
            ),
            "11": (
                "Hid ortidan ulkan tandir sayyorasiga yetib keldingiz. Kirish uchun parol kerak.",
                "Osh bo‘lsin!",
                "Issiqqina!",
            ),
            "000": "Palov spiral shaklida yig‘ildi. Bulutlar uyiga «O‘zbek choyxonasida galaktikani ham tatib ko‘rdik» deb xat yozdi.",
            "001": "Bulutlar yulduz bilan guruchning farqini bilib oldi. Shundan beri osmonda faqat bitta yulduzdan zira hidi keladi.",
            "010": "Dasturxon parashyutdek ochildi. Choyxona muloyimlik bilan Registonga qo‘ndi. Hisobni Oy to‘ladi.",
            "011": "Urug‘lar unib, Oyda birinchi rayhon o‘sdi. Endi har juma choyxonada o‘z bog‘ingizdan choy damlaysiz.",
            "100": "Yulduzlar qo‘lini ko‘ksiga qo‘ydi. Shu kecha Yerda hech kim osmonga qaraganda o‘zini yolg‘iz his qilmadi.",
            "101": "Uch piyola qaytargach, Somon yo‘li shunaqa aylanib ketdiki, to‘g‘ri Samarqandga chiqdingiz.",
            "110": "Darvoza ochildi. Sizga sayyoraning eng baland unvoni berildi. «Birinchi bo‘lib mehmonni o‘ylagan mehmon».",
            "111": "Tandirdan «Hali besh daqiqa bor!» degan ovoz keldi. Qitmir kuldi. «Uyga kelibmiz, shekilli».",
        },
    ),
)

MAX_ROOMS = 256
MAX_VOTES = 200
STEPS = 3
TOKEN = re.compile(r"vd:(choice|story):([\w-]{12}):([0-2]):([01])", re.ASCII)


@dataclass
class Board:
    index: int
    expires: int
    last_notice: int
    token: str = field(default_factory=lambda: secrets.token_urlsafe(9))
    mid: int = 0
    votes: dict = field(default_factory=dict)
    path: str = ""
    last_player: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def keyboard(self, kind, labels):
        return Markup(
            [
                [
                    Button(label, callback_data=f"vd:{kind}:{self.token}:{len(self.path)}:{i}")
                    for i, label in enumerate(labels)
                ]
            ]
        )

    def choice(self):
        question, a, b, first, second = DILEMMAS[self.index]
        n = len(self.votes)
        text = f"🌓 Kun tanlovi · {n} ovoz\n\n{question}\n\n"
        if n < 3:
            text += f"🔒 Natijani ochish uchun yana {3 - n} kishi kerak.\nHar kim bir marta tanlaydi."
        else:
            right = sum(self.votes.values())
            left = n - right
            twist = (
                first
                if left > right
                else second
                if right > left
                else ("Qitmir tangani havoga otdi. Tanga qirrasi bilan tik turib qoldi. Hozircha durang!")
            )
            text += f"◐ {a} · {left}\n◑ {b} · {right}\n\n🐇 {twist}"
        text += "\n\nYangi tanlov har kuni Toshkent vaqti bilan 00:00 da."
        return text, self.keyboard("choice", (a, b)) if n < MAX_VOTES else None

    def story(self):
        title, scenes = STORIES[self.index]
        depth = len(self.path)
        label = "Yakun" if depth == STEPS else f"{depth + 1}/{STEPS}"
        lines = [f"🗝 {title} · {label}"]
        for pos, move in enumerate(self.path):
            scene = scenes[self.path[:pos]]
            lines.append(scene[0] + "\n↳ " + scene[int(move) + 1])
        node = scenes[self.path]
        if depth == STEPS:
            lines += ["✨ " + node, "🎬 Sakkiz yakundan biri. Boshqa sarguzasht uchun /hikoya"]
            return "\n\n".join(lines), None
        lines += [
            node[0],
            "Navbat boshqa ishtirokchida." if depth else "Navbat bilan tanlang. Bir soat vaqt bor.",
        ]
        return "\n\n".join(lines), self.keyboard("story", node[1:])

    def render(self, kind):
        return self.story() if kind == "story" else self.choice()


class Davra:
    """A bounded RAM-only board per chat, topic and command. No background posts."""

    def __init__(self, life):
        self.ns = life.ns
        self.now = life.social.now
        self.boards = OrderedDict()

    def purge(self):
        now = self.now()
        for key, board in list(self.boards.items()):
            if board.expires <= now:
                self.boards.pop(key)

    def reset(self, cid):
        for key in list(self.boards):
            if key[0] == cid:
                self.boards.pop(key)

    def forget(self, cid, topic, uid):
        for kind in COMMANDS.values():
            board = self.boards.get((cid, topic, kind))
            if board:
                board.votes.pop(uid, None)
                if board.last_player == uid:
                    board.last_player = 0

    def active(self, msg, uid):
        return (
            msg
            and msg.chat.type in ("group", "supergroup")
            and msg.chat.id < 0
            and uid > 0
            and not getattr(msg, "sender_chat", None)
            and not getattr(msg, "forward_origin", None)
            and not getattr(msg, "is_automatic_forward", False)
            and self.ns["ai_group_active"](msg.chat.id)
        )

    async def handle(self, msg, uid, kind, arg, ctx):
        if kind not in COMMANDS.values() or not self.active(msg, uid) or not msg.from_user:
            return
        if msg.from_user.id != ctx.bot.id and (msg.from_user.id != uid or msg.from_user.is_bot):
            return
        self.purge()
        cid, topic = msg.chat.id, topic_of(msg)
        key = (cid, topic, kind)
        now = self.now()
        old = self.boards.get(key)
        target = {
            "chat_id": cid,
            "message_thread_id": topic or None,
            "_skip_i18n": True,
            "parse_mode": None,
            "disable_notification": True,
        }
        if old:
            if old.lock.locked() or not old.mid:
                return
            if len(old.path) < STEPS:
                # Point to the original board rather than splitting a vote or restarting a story.
                if now - old.last_notice < 30:
                    return
                old.last_notice = now
                try:
                    await ctx.bot.send_message(
                        **target,
                        text="☝️ Bugungi tanlov shu yerda."
                        if kind == "choice"
                        else "☝️ Hikoyani shu yerdan davom ettiring.",
                        reply_parameters=ReplyParameters(
                            message_id=old.mid, allow_sending_without_reply=False
                        ),
                    )
                    return
                except BadRequest as exc:
                    if "not found" not in str(exc).lower() or self.boards.get(key) is not old:
                        raise
                    # A deleted board can be replaced without losing votes or progress.
            elif now - old.last_notice < 5:
                return
        day = datetime.fromtimestamp(now, TZ)
        seed = abs(cid) + topic + day.toordinal()
        if old and len(old.path) < STEPS:
            board = Board(
                old.index, old.expires, now, votes=old.votes, path=old.path, last_player=old.last_player
            )
        elif kind == "choice":
            midnight = (day + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            board = Board(seed % len(DILEMMAS), int(midnight.timestamp()), now)
        else:
            board = Board(((old.index + 1) if old else seed) % len(STORIES), now + 3600, now)
        self.boards[key] = board  # claim before the first send
        self.boards.move_to_end(key)
        while len(self.boards) > MAX_ROOMS:
            self.boards.popitem(last=False)
        body, buttons = board.render(kind)
        try:
            sent = await ctx.bot.send_message(**target, text=body, reply_markup=buttons)
            board.mid = sent.message_id
        finally:
            if not board.mid and self.boards.get(key) is board:
                self.boards.pop(key)

    async def callback(self, q, ctx):
        match = TOKEN.fullmatch(q.data or "")
        msg, uid = q.message, q.from_user.id
        if (
            not match
            or q.from_user.is_bot
            or not self.active(msg, uid)
            or not msg.from_user
            or msg.from_user.id != ctx.bot.id
        ):
            return
        kind, token, depth, move = match.groups()
        key = (msg.chat.id, topic_of(msg), kind)
        board = self.boards.get(key)
        if not board or token != board.token or msg.message_id != board.mid or not board.mid:
            return
        # Serialize decisions *and* Telegram edits. Old button replays cannot
        # advance the next scene, even when two users choose simultaneously.
        async with board.lock:
            if (
                self.boards.get(key) is not board
                or board.expires <= self.now()
                or int(depth) != len(board.path)
                or not self.ns["ai_group_active"](key[0])
            ):
                return
            if kind == "story":
                if board.last_player == uid or len(board.path) >= STEPS:
                    return
                previous = board.last_player
                board.path += move
                board.last_player = uid
            else:
                if uid in board.votes or len(board.votes) >= MAX_VOTES:
                    return
                board.votes[uid] = int(move)
            body, buttons = board.render(kind)
            try:
                await ctx.bot.edit_message_text(
                    chat_id=key[0],
                    message_id=board.mid,
                    text=body,
                    reply_markup=buttons,
                    parse_mode=None,
                    _skip_i18n=True,
                )
            except BaseException:
                # An unsuccessful edit must leave the visible decision playable.
                if kind == "story":
                    board.path, board.last_player = board.path[:-1], previous
                else:
                    board.votes.pop(uid, None)
                raise
            if self.boards.get(key) is board:
                self.boards.move_to_end(key)
