"""Offline tests for consent, forum boundaries, delivery and restart safety."""

import asyncio
import sqlite3
import unittest
from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from PIL import Image
from telegram import Message
from telegram.error import BadRequest, TimedOut

import test_veritas_social as base
from veritas_heraldry import render
from veritas_social import TZ, Social
from veritas_world import REALMS, ROLES, World


class WorldTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE groups(chat_id INTEGER,locks TEXT);
            INSERT INTO groups VALUES(-12,'{}');
            CREATE TABLE ai_group_subscriptions(chat_id INTEGER,paid_until INTEGER);
            INSERT INTO ai_group_subscriptions VALUES(-12,2200000000);
            CREATE TABLE v11_chat_settings(chat_id INTEGER,memory_on INTEGER,natural_on INTEGER);
            INSERT INTO v11_chat_settings VALUES(-12,1,1);
            INSERT INTO v11_chat_settings VALUES(-15,1,1);
        """)
        self.time = datetime(2026, 12, 23, 19, 59, tzinfo=TZ)
        self.mid = 0
        self.opted = set()
        self.quotes = {}
        self.locked = False
        self.ctx = NS(bot=NS(send_message=AsyncMock(), send_photo=AsyncMock(), id=9000))
        one = lambda sql, args=(): self.db.execute(sql, args).fetchone()
        self.ns = dict(
            db=lambda: self.db,
            one=one,
            execute=self.db.execute,
            all_=lambda sql, args=(): self.db.execute(sql, args).fetchall(),
            now=lambda: int(self.time.timestamp()),
            can_manage=AsyncMock(side_effect=lambda bot, cid, uid: uid == 1),
            v11_setting=lambda cid: one("SELECT * FROM v11_chat_settings WHERE chat_id=?", (cid,)),
            ai_group_active=lambda cid: bool(
                one(
                    "SELECT 1 FROM ai_group_subscriptions WHERE chat_id=? AND paid_until>?",
                    (cid, self.time.timestamp()),
                )
            ),
            rose_row=lambda cid: {"lock_photo": self.locked},
        )
        self.media = NS(image=AsyncMock(return_value=b"art"), key="", answer=AsyncMock())
        studio = NS(ns=self.ns, media=self.media)
        self.social = Social(studio)
        self.life = NS(
            ns=self.ns,
            studio=studio,
            social=self.social,
            consented=lambda *key: key in self.opted,
            quotes=lambda cid, topic: self.quotes.get((cid, topic), []),
        )
        self.world = World(self.life)

    def msg(self, uid=2, topic=9, text="Bugun kitob o‘qiymizmi?", cid=-12, **kwargs):
        self.mid += 1
        return Message.de_json(
            {
                "message_id": self.mid,
                "date": int(self.time.timestamp()),
                "chat": {"type": "supergroup", "id": cid, "is_forum": bool(topic)},
                "message_thread_id": topic or None,
                "text": text,
                "from": {"is_bot": uid == self.ctx.bot.id, "first_name": f"Ism{uid}", "id": uid},
                **kwargs,
            },
            bot=None,
        )

    def record(self, uid=2, topic=9, text="Bugun kitob o‘qiymizmi?", **kwargs):
        msg = self.msg(uid, topic, text, **kwargs)
        self.world.observe(msg, uid)
        return msg

    def activity(self, topic=9, n=8, users=(2, 3)):
        for i in range(n):
            uid = users[i % len(users)]
            msg = self.record(uid, topic, f"Bugun kitobdan {i} bob o‘qidikmi?")
            self.social.observe(msg, uid, self.ctx)

    async def ask(self, kind="analysis", uid=2, arg="", topic=9, msg=None):
        await self.world.handle(msg or self.msg(uid, topic), uid, kind, arg, self.ctx)

    @property
    def text(self):
        return self.ctx.bot.send_message.await_args.kwargs["text"]

    async def test_opt_in_anonymous_and_self_only(self):
        self.record(text="Toshkentdan Sardor yozdi")
        self.record(text="Parol 999999")
        self.record(has_protected_content=True)
        self.record(text="http://example.org")
        self.record(text="/test")
        data = self.db.execute("SELECT * FROM world_day").fetchall()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["uid"], 0)
        self.assertNotIn("Sardor", data[0]["stats"])
        self.assertEqual(self.world.totals(-12, 9, self.time.date())["messages"], 1)
        await self.ask()
        self.assertIn("/xotira on", self.text)
        self.opted.update({(-12, 9, 2), (-12, 9, 3), (-12, 10, 4)})
        await self.ask()
        self.assertIn("3 ta", self.text)
        for i in range(3):
            msg = self.record()
            self.world.observe(msg, 2)
            self.record(3)
            self.record(4, topic=10)
            self.record(5)
        await self.ask()
        self.assertIn("3 ta xabar", self.text)
        self.assertIn("«kitob» ×3", self.text)
        self.assertIn("Ism3", self.text)
        self.assertNotIn("Ism4", self.text)
        self.assertNotIn("Ism5", self.text)
        self.assertIn("Savollar sardori", self.text)
        await self.ask(msg=self.msg(9000))
        self.assertIn("Ism3", self.text)
        await self.ask(arg="@Ism3")
        self.assertIn("Faqat o‘zingiz", self.text)
        await self.ask(msg=self.msg(reply_to_message=self.msg(3).to_dict()))
        self.assertIn("Faqat o‘zingiz", self.text)
        await self.ask(msg=self.msg(3))
        self.assertIn("o‘z profilingizdan", self.text)
        self.opted.discard((-12, 9, 3))
        await self.ask()
        self.assertNotIn("Ism3", self.text)
        self.world.forget(-12, 9, 2)
        self.assertFalse(self.world.totals(-12, 9, self.time.date(), 2))
        self.assertTrue(self.world.totals(-12, 10, self.time.date(), 4))
        self.world.reset(-12)
        self.assertFalse(self.db.execute("SELECT 1 FROM world_day").fetchone())

    async def test_local_card_once_after_restart_and_expiry(self):
        self.opted.add((-12, 9, 2))
        self.activity()
        self.activity(topic=10, n=10)
        self.quotes[-12, 10] = ["Kitob ham meni o‘qidi"]
        self.quotes[-12, 9] = ["Choy ham sovidi"]
        await self.world.tick(self.ctx)
        self.ctx.bot.send_photo.assert_not_called()
        self.time += timedelta(minutes=1)
        await asyncio.gather(self.world.tick(self.ctx), World(self.life).tick(self.ctx))
        await World(self.life).tick(self.ctx)
        self.ctx.bot.send_photo.assert_awaited_once()
        data = self.ctx.bot.send_photo.await_args.kwargs
        self.assertTrue(data["disable_notification"])
        self.assertEqual(data["message_thread_id"], 10)
        self.assertIn("10 ta xabar", data["caption"])
        self.assertIn("Kitob ham meni", data["caption"])
        self.assertNotIn("Choy ham", data["caption"])
        self.assertNotIn("Ism2", data["caption"])
        with Image.open(BytesIO(data["photo"])) as card:
            self.assertEqual(card.size, (1080, 600))
            card.verify()
        self.media.image.assert_not_called()
        self.media.answer.assert_not_called()
        self.time += timedelta(days=7)
        await self.world.tick(self.ctx)
        self.assertFalse(self.db.execute("SELECT 1 FROM world_day").fetchone())

    async def test_durable_anonymous_timeline_separate_from_daily_totals(self):
        msg = self.record()
        self.world.observe(msg, 2)
        self.record()
        await self.ask("tv")
        await self.ask("legends")
        self.assertIn("Kitobxonlar yurti · savol poytaxti", self.text)
        self.assertIn("Ilk TV efiri · 2 ta xabar", self.text)
        self.assertNotIn("Ism2", self.text)
        self.db.execute("UPDATE world_history SET total=99")
        self.time += timedelta(days=1)
        self.record()
        self.db.execute("UPDATE world_history SET total=999")
        self.time += timedelta(days=7)
        self.record()
        await self.world.tick(self.ctx)
        self.world = World(self.life)
        await self.ask("tv")
        await self.ask("legends")
        self.assertIn("23.12.2026 · Ilk TV efiri · 2 ta xabar", self.text)
        self.assertIn("24.12.2026 · 100-xabar", self.text)
        self.assertIn("31.12.2026 · 1 000-xabar", self.text)
        self.assertNotIn("Kitobxonlar yurti", self.text)
        await self.ask("legends", topic=12)
        self.assertNotIn("1 000-xabar", self.text)
        self.world.reset(-12)
        self.assertFalse(self.db.execute("SELECT 1 FROM world_history").fetchone())

    async def test_controls_blocked_expired_and_no_fm_collision(self):
        await self.ask("tv", arg="off")
        self.assertTrue(self.world.room(-12)["tv"])
        await self.ask("tv", uid=1, arg="25:01")
        self.assertIn("23:59", self.text)
        await self.ask("tv", uid=1, arg="20:55")
        self.assertIn("30 daqiqa", self.text)
        await self.ask("tv", uid=1, arg="19:59")
        await self.ask("tv", uid=1, arg="off")
        self.activity()
        await self.world.tick(self.ctx)
        await self.ask("tv", uid=1, arg="on")
        for sql, undo in (
            ("UPDATE v11_chat_settings SET memory_on=0", "UPDATE v11_chat_settings SET memory_on=1"),
            ("UPDATE v11_chat_settings SET natural_on=0", "UPDATE v11_chat_settings SET natural_on=1"),
            (
                "UPDATE ai_group_subscriptions SET paid_until=0",
                "UPDATE ai_group_subscriptions SET paid_until=2200000000",
            ),
            ("UPDATE social_room SET minute=1199", "UPDATE social_room SET minute=1260"),
            ("UPDATE social_room SET quiet=2200000000", "UPDATE social_room SET quiet=0"),
        ):
            self.db.execute(sql)
            await self.world.tick(self.ctx)
            self.db.execute(undo)
        self.ctx.bot.send_photo.assert_not_called()
        await self.world.tick(self.ctx)
        self.ctx.bot.send_photo.assert_awaited_once()

    async def test_photo_lock_safe_fallback_and_no_ambiguous_retry(self):
        self.record()
        self.locked = True
        await self.ask("tv")
        self.ctx.bot.send_photo.assert_not_called()
        self.assertIn("Veritas TV", self.text)
        self.locked = False
        self.time += timedelta(minutes=2)
        self.ctx.bot.send_photo.side_effect = BadRequest("photo forbidden")
        await self.ask("tv")
        self.assertIn("Veritas TV", self.text)
        self.assertEqual(self.ctx.bot.send_message.await_count, 2)
        self.time += timedelta(minutes=2)
        self.ctx.bot.send_photo.side_effect = TimedOut()
        with self.assertRaises(TimedOut):
            await self.ask("tv")
        self.assertEqual(self.ctx.bot.send_message.await_count, 2)
        self.time += timedelta(minutes=2)
        with patch("veritas_world.card", side_effect=OSError("no font")):
            await self.ask("tv")
        self.assertEqual(self.ctx.bot.send_message.await_count, 3)

    async def test_world_art_respects_locks_consent_and_clear(self):
        self.opted.add((-12, 9, 2))
        self.quotes[-12, 9] = ["Choy ham sovidi"]
        self.quotes[-12, 10] = ["Ertaga"]
        for _ in range(3):
            self.record()
        await self.ask("legends")
        self.assertIn("Choy ham sovidi", self.text)
        self.assertIn("Ism2", self.text)
        self.assertNotIn("Ertaga", self.text)
        await self.ask("crest", arg="Draw something else")
        self.assertIn("matnsiz", self.text)
        self.locked = True
        await self.ask("flag")
        self.assertIn("cheklangan", self.text)
        self.locked = False
        await self.ask("avatar", uid=3)
        self.media.image.assert_not_called()
        for kind in ("flag", "crest", "portrait", "avatar"):
            await self.ask(kind)
            self.time += timedelta(minutes=2)
        self.assertEqual(self.ctx.bot.send_photo.await_count, 4)
        self.media.image.assert_not_called()
        self.media.answer.assert_not_called()
        for call in self.ctx.bot.send_photo.await_args_list:
            self.assertNotIn("Ism2", call.kwargs["caption"])
            self.assertNotIn("Choy", call.kwargs["caption"])
            with Image.open(BytesIO(call.kwargs["photo"])) as photo:
                photo.verify()
        self.assertIn("Savollar sardori", call.kwargs["caption"])
        with patch("veritas_world.render", side_effect=OSError("Unavailable")):
            await self.ask("crest")
        self.assertIn("tayyor bo‘lmadi", self.text)
        self.time += timedelta(minutes=2)

        async def reset(*args):
            self.world.reset(-12)
            return b"art"

        with patch("veritas_world.asyncio.to_thread", side_effect=reset) as thread:
            await self.ask("avatar")
        thread.assert_awaited_once_with(render, "avatar", "star", "questions")
        self.assertEqual(self.ctx.bot.send_photo.await_count, 4)
        self.assertFalse(self.social.running)

    def test_templates_for_each_realm_and_personality(self):
        for kind in ("flag", "crest", "portrait", "avatar"):
            pictures = {render(kind, key) for _, _, key, _ in REALMS}
            self.assertEqual(len(pictures), 6)
            for raw in pictures:
                with Image.open(BytesIO(raw)) as image:
                    self.assertEqual(image.size, (900, 600 if kind == "flag" else 900))
                    image.verify()
        self.assertEqual(len({render("avatar", "sail", key) for key, *_ in ROLES}), 4)

    async def test_no_automatic_tv_for_one_speaker_or_after_manual(self):
        self.activity(users=(2,))
        self.time += timedelta(minutes=1)
        await self.world.tick(self.ctx)
        self.ctx.bot.send_photo.assert_not_called()
        self.activity(n=2)
        await self.ask("tv")
        await self.world.tick(self.ctx)
        self.ctx.bot.send_photo.assert_awaited_once()


class WorldDispatch(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.VeritasSocial.asyncSetUp
    asyncTearDown = base.VeritasSocial.asyncTearDown
    post = base.VeritasSocial.post
    settle = base.VeritasSocial.settle
    calls = base.VeritasSocial.calls
    discussion = base.VeritasSocial.discussion

    async def test_forum_tv_through_ptb_with_no_ai_or_unapproved_names(self):
        self.api.key = ""
        self.time -= 31 * 60
        await self.discussion(topic=12)
        await self.post("/tv@other_bot", topic=12)
        self.assertFalse(self.calls("sendPhoto"))
        self.time += 60
        await self.s.life.tick(self.ctx)
        await self.s.life.tick(self.ctx)
        (auto,) = self.calls("sendPhoto")
        self.assertIn("Veritas TV", auto["caption"])
        self.assertIn("8 ta xabar", auto["caption"])
        self.assertNotIn("Synthetic", auto["caption"])
        self.assertEqual(auto["message_thread_id"], 12)
        self.assertTrue(auto["disable_notification"])
        await self.post("/tv off", uid=101, topic=12)
        await self.post("/ijtimoiy", topic=12)
        self.assertIn("Veritas TV — 20:00 (Toshkent), o‘chiq", self.calls("sendMessage")[-1]["text"])
        await self.post("/tv", topic=13)
        self.assertIn("hali oddiy xabarlar yo‘q", self.calls("sendMessage")[-1]["text"])
        await self.post("Veritas, bugungi yangiliklarni ber", topic=12)
        self.assertEqual(len(self.calls("sendPhoto")), 2)
        self.assertEqual(self.calls("sendPhoto")[-1]["message_thread_id"], 12)
        self.api.answer.assert_not_called()
        self.api.image.assert_not_called()

    async def test_local_art_dispatch_with_consent_and_shared_cooldown(self):
        await self.post("/xotira on", topic=12)
        await self.discussion(n=6, topic=12)
        await self.post("/avatar", topic=12)
        await self.post("/gerb", topic=12)
        self.api.image.assert_not_called()
        self.assertIn("Shaxsiy avatar", self.calls("sendPhoto")[-1]["caption"])
        self.assertEqual(self.calls("sendPhoto")[-1]["message_thread_id"], 12)
        self.time += 61
        await self.post("Veritas, guruhimiz gerbini chiz", topic=12)
        self.assertIn("Gerb", self.calls("sendPhoto")[-1]["caption"])
        self.assertEqual(len(self.calls("sendPhoto")), 2)
        self.api.image.assert_not_called()
        self.api.answer.assert_not_called()
        self.assertFalse(self.errors)
