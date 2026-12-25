"""Exercise legacy image actions through Telegram's real dispatch, offline."""
import unittest
from unittest.mock import AsyncMock, patch

from telegram import Update

import studio_media
import test_bot_navigation_learning as offline


class LegacyMediaShutdown(unittest.IsolatedAsyncioTestCase):
    send = offline.DispatchTests.send

    async def asyncSetUp(self):
        await offline.DispatchTests.asyncSetUp(self)
        self.m = self.bot_module
        self.enterContext(patch.object(self.m, "OPENAI_API_KEY", "offline"))
        self.enterContext(patch.object(self.m, "protected", AsyncMock(return_value=True)))
        self.enterContext(patch.object(self.m, "can_manage", AsyncMock(
            side_effect=lambda bot, cid, uid: uid == 101
        )))
        self.enterContext(patch.object(self.m, "greenlezard_group_engage", AsyncMock()))
        self.enterContext(patch.object(self.m, "mazgila_maybe_reply", AsyncMock()))
        self.http = self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError))
        self.model = self.enterContext(patch.object(self.m, "_openai_response_sync", side_effect=AssertionError))
        self.media = self.app.bot_data["studio"].media
        self.media.key = "offline"
        self.media.answer = AsyncMock(side_effect=AssertionError)
        self.media.image = AsyncMock(side_effect=AssertionError)

    async def asyncTearDown(self):
        await self.app.shutdown()
        self.http.assert_not_called()
        self.model.assert_not_called()
        self.media.answer.assert_not_called()
        self.media.image.assert_not_called()
        self.assertFalse(self.errors)
        self.assertFalse(any(name == "sendPhoto" for name, _ in self.request.calls))

    async def group(self, text, *, reply=False, uid=101):
        self.sequence += 1
        chat = {"id": -789, "type": "supergroup", "title": "Offline"}
        message = {
            "chat": chat, "date": 10, "text": text, "message_id": self.sequence,
            "from": {"id": uid, "first_name": "Example", "is_bot": False},
        }
        if reply:
            message["reply_to_message"] = {
                "chat": chat, "date": 1, "text": "Menu", "message_id": 99,
                "from": {"id": self.app.bot.id, "first_name": "Offline", "is_bot": True},
            }
        start = len(self.request.calls)
        await self.app.process_update(
            Update.de_json({"update_id": self.sequence, "message": message}, self.app.bot)
        )
        return self.request.calls[start:]

    def assert_disabled(self, calls):
        texts = [data["text"] for _, data in calls if data.get("text")]
        self.assertTrue(any(studio_media.IMAGE_OFF in text for text in texts), texts)
        for _, data in calls:
            self.assertNotIn("rebus:start", str(data.get("reply_markup")))
            self.assertNotIn("poster:make", str(data.get("reply_markup")))

    async def test_old_poster_buttons_and_group_command_skip_paid_preparation(self):
        self.m.execute(
            "INSERT INTO ai_news_posts(id,creator_id,uz_text,created_at) VALUES(7,101,'Draft',1)"
        )
        with patch.object(self.m, "ai_news_prepare", AsyncMock()) as prepare:
            self.assert_disabled(await self.group("*poster E’lon"))
            prepare.assert_not_called()
        for action in ("poster:styles:7", "poster:make:7:gold"):
            with self.subTest(action=action):
                self.assert_disabled(await self.send(callback=action))
        posts = self.m.all_("SELECT id,uz_text,status FROM ai_news_posts")
        self.assertEqual([tuple(row) for row in posts], [(7, "Draft", "draft")])
        self.assertFalse(self.m.one("SELECT 1 FROM ai_news_posters"))

    async def test_obsolete_keyboards_cannot_start_a_rebus_session(self):
        self.assert_disabled(await self.send("🧩 Rebus"))
        self.assert_disabled(await self.send(callback="rebus:start"))
        self.assert_disabled(await self.group("*rebus", reply=True))
        self.assertNotIn(101, self.m.STATE)
        self.assertFalse(self.m.one("SELECT 1 FROM rebus_sessions"))

    async def test_pending_rebus_input_is_consumed_without_falling_back_to_chat(self):
        for mode in ("rebus_group_count", "rebus_group_answers", "rebus_topic"):
            with self.subTest(mode=mode):
                self.m.STATE[101] = {
                    "mode": mode, "group_id": -789, "target_chat_id": -789,
                    "channel_id": -789, "count": 1, "answers": [],
                }
                self.assert_disabled(await self.send("1" if mode == "rebus_group_count" else "Olma"))
                self.assertNotIn(101, self.m.STATE)
        self.assertFalse(self.m.one("SELECT 1 FROM rebus_sessions"))
        self.assertFalse(self.m.one("SELECT 1 FROM rebuses"))

    async def test_finishing_an_existing_rebus_never_launches_another_drawing(self):
        with self.m.db() as db:
            db.executescript("""
                INSERT INTO rebuses(id,creator_id,channel_id,answer_group_id,answer,answer_norm,created_at)
                  VALUES(3,101,-789,-789,'Olma','olma',1);
                INSERT INTO rebus_sessions(id,creator_id,group_id,target_chat_id,total,current_no,created_at)
                  VALUES(4,101,-789,-789,2,1,1);
                INSERT INTO rebus_session_items(session_id,item_no,answer,rebus_id,status)
                  VALUES(4,1,'Olma',3,'active'),(4,2,'Nok',0,'waiting');
            """)
        await self.group("Olma", uid=202)
        self.assertEqual(self.m.one("SELECT winner_id FROM rebuses WHERE id=3")[0], 202)
        self.assertEqual(self.m.one("SELECT wins FROM rebus_session_scores WHERE user_id=202")[0], 1)
        self.assertNotEqual(self.m.one("SELECT status FROM rebus_sessions WHERE id=4")[0], "active")
        self.assertEqual(self.m.one("SELECT COUNT(*) FROM rebuses")[0], 1)

    async def test_menus_keep_text_news_and_hide_generated_images(self):
        for markup in (
            self.m.veritas_global_keyboard(), self.m.main_menu_markup(101),
            self.m.main_menu_markup(202), self.m.help_home_markup(),
        ):
            self.assertNotIn("rebus", markup.to_json().lower())
        for builder, target in (
            (self.m.ai_news_preview_markup, "broadcast_all:5"),
            (self.m.ai_news_ready_markup, "broadcast_all:5"),
            (self.m.ai_news_group_preview_markup, "news:sendgroup:5"),
            (self.m.ai_news_group_ready_markup, "news:sendgroup:5"),
        ):
            menu = builder(5).to_json()
            self.assertNotIn("poster:", menu)
            self.assertIn(target, menu)


class MediaIntentTests(unittest.TestCase):
    def test_disabled_requests_and_visual_analysis(self):
        for phrase in ("Dengiz chiz", "Oq quyonni chizibber", "Stikerga aylantir",
                       "Kulgili mem yasab ber", "Komiks qilib ber", "Bayroq yarat",
                       "Нарисуй рассвет", "Please generate an image of a city"):
            with self.subTest(phrase=phrase):
                self.assertEqual(studio_media.disabled_request(phrase), studio_media.IMAGE_OFF)
        for phrase in ("Ovozli o‘qib ber", "Avdiyo qilib ber", "Ovozni matnga aylantir",
                       "Read aloud", "Ответь голосом"):
            with self.subTest(phrase=phrase):
                self.assertEqual(studio_media.disabled_request(phrase), studio_media.AUDIO_OFF)
        for phrase in ("Rasmdagi matnni o‘qib ber", "Stikerni tahlil qil", "Rasmni tasvirlab ber",
                       "Rasmiy xat yozib ber", "Rasm chizma", "Rasmni tarjima qilib ber",
                       "Ovoz berish tartibi qanday?", "Audio kitob nima?"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(studio_media.disabled_request(phrase))


class PrivateMediaShutdown(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = offline.DispatchTests.asyncTearDown

    async def asyncSetUp(self):
        import os
        self.enterContext(patch.dict(os.environ, {'VERITAS_PRIVATE_AI_IDS': '202'}))
        await offline.DispatchTests.asyncSetUp(self)

    async def test_private_files_are_rejected_before_download_or_billing(self):
        with patch("ai_spending.MeteredAPI.json", new_callable=AsyncMock) as api, \
             patch.object(self.bot_module, "_i18n_translate_sync", side_effect=AssertionError) as translate, \
             patch.object(self.bot_module, "chat_lang", return_value="ru"):
            for n, (name, caption, expected) in enumerate([
                ("voice.OGG", "", studio_media.AUDIO_OFF),
                ("file.txt", "Ovozli xabar qilib ber", studio_media.AUDIO_OFF),
                ("file.pdf", "Rasm chiz", studio_media.IMAGE_OFF),
            ], 1):
                self.request.calls.clear()
                msg = {
                    "chat": {"id": 202, "type": "private"}, "date": 1, "message_id": n,
                    "from": {"id": 202, "first_name": "Test", "is_bot": False},
                    "caption": caption,
                    "document": {"file_id": "test", "file_unique_id": "test",
                                 "file_name": name, "mime_type": "application/octet-stream"},
                }
                await self.app.process_update(Update.de_json({"update_id": n, "message": msg},self.app.bot))
                self.assertEqual(self.errors, [])
                self.assertEqual([(k, v.get("text")) for k,v in self.request.calls], [("sendMessage", expected)])
            translate.assert_not_called()
            api.assert_not_awaited()
