"""Offline end-to-end updates using the production handler ordering."""

import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram import Update
from telegram.ext import ExtBot

import test_veritas_social as base
from studio_media import IMAGE_OFF
from veritas_life import PAGES, Life, natural, panel, promise_time
from veritas_social import TZ


class LifeIntegration(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = base.VeritasSocial.asyncTearDown
    post = base.VeritasSocial.post
    settle = base.VeritasSocial.settle
    send = base.VeritasSocial.send
    calls = base.VeritasSocial.calls
    discussion = base.VeritasSocial.discussion

    async def asyncSetUp(self):
        await base.VeritasSocial.asyncSetUp(self)
        self.life = self.s.life
        self.enterContext(
            patch.object(ExtBot, "get_chat_member", AsyncMock(return_value=NS(status="member")))
        )

    async def click(self, data, uid=202, cid=-789, topic=0):
        self.sequence += 1
        query = {
            "id": str(self.sequence),
            "data": data,
            "chat_instance": "chat",
            "from": {"id": uid, "first_name": "Click", "is_bot": False},
            "message": {
                "chat": dict(id=cid, title="Forum", type="supergroup", is_forum=bool(topic)),
                "message_id": self.sequence,
                "date": self.time,
                "message_thread_id": topic or None,
                "from": dict(id=self.app.bot.id, first_name="Offline", is_bot=True),
                "text": "Menu",
            },
        }
        await self.app.process_update(
            Update.de_json(dict(update_id=self.sequence, callback_query=query), self.app.bot)
        )
        await self.settle()

    def texts(self):
        return [m["text"] for m in self.calls("sendMessage")]

    async def test_menu_uses_clicker_and_keeps_other_bot_commands_out(self):
        self.assertEqual(len(self.app.job_queue.get_jobs_by_name("veritas-life")), 1)
        await self.post("/veritas@other")
        self.assertFalse(self.texts())
        await self.post("/veritas@offline_bot")
        self.assertIn("Bizning davra", self.texts()[-1])
        self.assertEqual(sum(map(len, panel()[1].inline_keyboard)), 8)
        await self.click("vl:page:memory")
        self.assertIn("/esla", self.calls("editMessageText")[-1]["text"])
        await self.click("vl:consent")
        self.assertTrue(self.life.consented(-789, 0, 202))
        self.assertFalse(self.life.consented(-789, 0, 900001))
        await self.click("vl:run:analysis")
        self.assertIn("3 ta", self.texts()[-1])
        await self.post("Veritas, kayfiyating qanday?")
        self.assertIn("🐇", self.texts()[-1])
        self.api.answer.assert_not_called()
        await self.send("/veritas")
        self.assertIn("Bizning davra", self.texts()[-1])

    async def test_memory_uses_only_explicit_author_context(self):
        await self.post("/esla Men sayohat qilaman")
        self.assertFalse(self.m.one("SELECT * FROM life_note"))
        await self.post("/xotira on", topic=5)
        await self.post("Veritas, eslab qol, tog‘da yuguraman", topic=5)
        self.assertIn("Eslab qoldim", self.texts()[-1])
        self.assertFalse(self.m.one("SELECT 1 FROM group_chat_archive WHERE body LIKE '%tog%yuguraman%'"))
        await self.post("Veritas, rejam haqida nima deysan?", topic=5)
        self.assertIn("tog‘da yuguraman", self.api.answer.await_args.args[1])
        for uid, topic in [(202, 8), (203, 5)]:
            self.m.AI_RATE_CACHE.clear()
            await self.post("Veritas, rejam nima?", uid, topic=topic)
            self.assertNotIn("tog‘da yuguraman", self.api.answer.await_args.args[1])
        self.m.execute("INSERT INTO ai_group_subscriptions VALUES(-810,101,2200000000,'test',1)")
        await self.post("/xotira on", cid=-810, topic=5)
        await self.post("/esla Boshqa qayd", cid=-810, topic=5)
        await self.post("/xotira off", topic=5)
        self.assertFalse(self.life.consented(-789, 5, 202))
        self.assertEqual([r["body"] for r in self.m.all_("SELECT * FROM life_note")], ["Boshqa qayd"])
        await self.post("/xotira", cid=-810, topic=5)
        self.assertIn("Boshqa qayd", self.texts()[-1])

    async def test_private_and_sensitive_data_not_saved(self):
        await self.send("/xotira on")
        await self.post("/xotira on", uid=-10)
        await self.post("/xotira on", cid=-333)
        self.assertFalse(self.m.one("SELECT * FROM life_member"))
        await self.post("/xotira on")
        for text, options in [
            ("parol ABC", {}),
            ("tel 123456789", {}),
            ("Gulim chiroyli", dict(has_protected_content=True)),
        ]:
            await self.post("/esla " + text, **options)
        self.assertFalse(self.m.one("SELECT * FROM life_note"))
        await self.post("/esla Bugun gul ekdim")
        self.m.execute("DELETE FROM ai_group_subscriptions")
        await self.post("/xotira off")
        self.assertFalse(self.m.one("SELECT * FROM life_note"))

    async def test_promise_once_after_restart_and_only_its_owner_can_clear(self):
        await self.post("/xotira on", topic=12)
        msg = await self.post("/vada 20:31 Ertalab yuguraman", topic=12)
        note = self.m.one("SELECT * FROM life_note")
        self.assertTrue(note)
        self.time += 60
        await asyncio.gather(self.life.reminders(self.ctx), Life(self.s).reminders(self.ctx))
        emitted = [m for m in self.calls("sendMessage") if "Ikkalamizdan" in m["text"]]
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["reply_parameters"]["message_id"], msg.message_id)
        self.assertEqual(emitted[0]["message_thread_id"], 12)
        await self.click(f"vl:drop:{note['id']}", uid=203, topic=12)
        await self.click(f"vl:done:{note['id']}", topic=11)
        self.assertTrue(self.m.one("SELECT 1 FROM life_note"))
        await self.click(f"vl:done:{note['id']}", topic=12)
        self.assertFalse(self.m.one("SELECT 1 FROM life_note"))
        self.assertTrue(any("usta" in s for s in self.texts()))

    async def test_no_reminder_after_admin_reset_or_departure(self):
        await self.post("/xotira on")
        await self.post("/vada 20:32 Men yuguraman")
        self.time += 125
        with patch("veritas_friends.member", AsyncMock(return_value=False)):
            await self.life.reminders(self.ctx)
        self.assertFalse(any("Ikkalamizdan" in s for s in self.texts()))
        await self.post("*aixotira clear", 101)
        await self.life.tick(self.ctx)
        for table in ("life_note", "life_member", "world_day", "comic_album"):
            self.assertFalse(self.m.one(f"SELECT 1 FROM {table}"))

    async def test_analysis_from_real_messages_after_consent_only(self):
        await self.post("Qiziq kitob?")
        await self.post("/xotira on")
        for text in ("Kitob o‘qiymizmi?", "Bugun qaysi kitob?", "Ha, albatta."):
            await self.post(text)
        await self.post("Veritas, meni tahlil qil")
        self.assertIn("3 ta xabar", self.texts()[-1])
        self.assertIn("Savollar sardori", self.texts()[-1])
        await self.post("/dunyo")
        self.assertIn("Synthetic", self.texts()[-1])
        await self.post("/xarakter off")
        await self.post("/dunyo")
        self.assertNotIn("Synthetic", self.texts()[-1])
        self.assertFalse(self.life.consented(-789, 0, 202))

    async def test_opener_group_limit_and_control(self):
        self.time = int(datetime(2026, 12, 14, 11, 15, tzinfo=TZ).timestamp())
        await self.post("/tashabbus off", 202)
        self.assertTrue(self.life.enabled(-789))
        await self.post("/tashabbus off", 101)
        self.assertFalse(self.life.enabled(-789))
        for i in range(12):
            await self.post(f"Bugun kitob tanlaymiz {i}", uid=202 + i % 3, topic=19)
        self.time += 46 * 60
        await self.life.openers(self.ctx)
        self.assertFalse(any("kitobning" in s for s in self.texts()))
        await self.post("/tashabbus on", 101)
        await self.life.openers(self.ctx)
        await Life(self.s).openers(self.ctx)
        msgs = [r for r in self.calls("sendMessage") if "kitobning" in r["text"]]
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["message_thread_id"], 19)
        self.assertTrue(msgs[0]["disable_notification"])
        self.assertEqual(self.social.room(-789)["joins"], 1)

    async def test_no_sticker_suggestions_even_for_consented_members(self):
        await self.post("/xotira on")
        self.social.room(-789)
        self.m.execute("UPDATE social_room SET meme=1 WHERE cid=-789")
        await self.discussion(3)
        await self.post("Bir bobdan keyin tong otdi 😂")
        self.assertFalse(any("stiker" in s.casefold() for s in self.texts()))
        self.assertFalse(self.life.quotes(-789, 0))
        self.assertFalse(self.life.comic.panels)
        self.api.image.assert_not_called()
        self.api.answer.assert_not_called()

    async def test_retired_image_buttons_and_commands(self):
        self.assertNotRegex(" ".join(PAGES.values()), r"/(?:gerb|bayroq|portret|avatar|komiks|memstiker)")
        for name in ("comic", "meme", "sticker"):
            await self.click(f"vc:{name}:abcdefghijklmn")
            answer = self.calls("answerCallbackQuery")[-1]
            self.assertEqual(answer["text"], IMAGE_OFF)
            self.assertTrue(answer["show_alert"])
        for command in ("/komiks Bir bob", "/memstiker Salom", "Veritas, shu gapni stiker qil"):
            await self.post(command)
            self.assertEqual(self.texts()[-1], IMAGE_OFF)
        self.assertFalse(self.life.comic.panels)
        self.api.image.assert_not_called()
        self.api.answer.assert_not_called()

    def test_natural_and_future_dates(self):
        for phrase, kind in [
            ("meni qanday taniysan?", "analysis"),
            ("guvoh bo‘l, ertaga 07:30 Yuguraman", "promise"),
            ("guruhimiz gerbini chiz", "crest"),
            ("shu gapni stiker qil", "sticker"),
            ("bahs och, Qog‘oz kitoblar qulay", "debate"),
            ("bugungi yangiliklarni ber", "tv"),
        ]:
            self.assertEqual(natural(phrase)[0], kind)
        self.assertIsNone(natural("Meni tahlil qilma"))
        self.assertIsNone(promise_time("bugun 19:30 Umid", self.time))
        self.assertIsNone(promise_time("33:63 Bad time", self.time))
        self.assertEqual(promise_time("ertaga 20:30 Va’da", self.time)[0], self.time + 86400)

    async def test_gentle_one_week_follow_up_never_stores_raw_goal(self):
        await self.post("Ertadan yuguraman", uid=203)
        self.assertFalse(self.m.one("SELECT * FROM life_plan"))
        await self.post("/xotira on")
        await self.post("Ertadan yuguramanmi?")
        self.assertFalse(self.m.one("SELECT * FROM life_plan"))
        await self.post("Ertadan yuguraman!")
        self.assertEqual(self.m.one("SELECT code FROM life_plan")[0], "run")
        self.time += 7 * 86400
        await self.post("Bugungi suhbat boshlandi", uid=203)
        await self.post("Hammaga salom", topic=22)
        self.assertFalse(self.texts()[-1].startswith("Yugurish rejangiz"))
        await self.post("Bugun havo ochiq")
        await asyncio.sleep(0.01)
        self.time += 2000
        await self.post("Bugun yana havo ochiq")
        await asyncio.sleep(0.01)
        self.assertEqual(sum("Yugurish rejangiz" in t for t in self.texts()), 1)
        await self.post("/xotira off")
        self.assertFalse(self.m.one("SELECT * FROM life_plan"))

    async def test_misdirected_wish_is_not_archived_or_fed_to_ai(self):
        await self.post("/tilak Faqat senga atab yozilgan gap")
        self.assertIn("shaxsiy chatga", self.texts()[-1])
        self.assertFalse(self.m.one("SELECT 1 FROM group_chat_archive"))
        self.api.answer.assert_not_called()

    async def test_schedule_separation_even_if_fm_changes_last(self):
        await self.post("/tv 19:30", 101)
        await self.post("/fm 19:45", 101)
        self.assertIn("30 daqiqa", self.texts()[-1])
        self.assertEqual(self.social.room(-789)["minute"], 21 * 60)
        await self.post("/tv off", 101)
        await self.post("/fm 19:45", 101)
        self.assertEqual(self.social.room(-789)["minute"], 19 * 60 + 45)

    async def test_only_message_owner_can_drop_the_selected_note(self):
        await self.post("/xotira on")
        await self.post("/esla Avvalgi reja")
        await self.post("/esla Yangi reja")
        await self.post("/xotira")
        markup = self.calls("sendMessage")[-1]["reply_markup"]
        callback = markup["inline_keyboard"][0][0]["callback_data"]
        await self.click(callback, uid=203)
        self.assertEqual(len(self.life.notes(-789, 0, 202)), 2)
        await self.click(callback)
        self.assertEqual([r["body"] for r in self.life.notes(-789, 0, 202)], ["Avvalgi reja"])
