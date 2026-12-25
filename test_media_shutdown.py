"""Block free-form drawing, preserve scoped creative features and voice input."""
import unittest
from io import BytesIO
from PIL import Image
from veritas_print import clues, poster, rebus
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

    async def test_posters_use_authorized_drafts_and_local_layouts(self):
        with patch.object(self.m, "ai_news_prepare", AsyncMock()) as prepare:
            await self.group("*poster Yakshanba kuni kitobxonlar uchrashuvi")
            prepare.assert_not_called()
        post = self.m.one("SELECT * FROM ai_news_posts")
        self.assertEqual(post["target_chat_id"], -789)
        self.assertIn("kitobxonlar", post["uz_text"])
        calls = await self.send(callback="poster:styles:"+str(post["id"]))
        self.assertIn("poster:make:", str(calls))
        with patch.object(self.m, "can_manage", AsyncMock(return_value=False)):
            bad = await self.send(callback=f"poster:make:{post['id']}:gold",uid=202)
        self.assertNotIn("sendPhoto", str(bad))
        self.assertFalse(self.m.one("SELECT 1 FROM ai_news_posters"))

    async def test_rebus_start_and_correct_input_are_restored(self):
        self.assertIn("rebus:start",str(await self.send("🧩 Rebus")))
        self.assertIn("REBUS",str(await self.send(callback="rebus:start")))
        await self.group("*rebus",reply=True)
        self.assertEqual(self.m.STATE[101]["mode"],"rebus_group_count")
        await self.send("2")
        await self.send("   ")
        self.assertEqual(self.m.STATE[101]["answers"],[])
        await self.send("Kitob")
        self.assertEqual(self.m.STATE[101]["answers"],["Kitob"])

    async def test_local_rebus_scores_and_advances(self):
        with self.m.db() as db:
            db.executescript("""
                INSERT INTO rebuses(id,creator_id,channel_id,answer_group_id,answer,answer_norm,created_at)
                  VALUES(3,101,-789,-789,'Olma','olma',1);
                INSERT INTO rebus_sessions(id,creator_id,group_id,target_chat_id,total,current_no,created_at)
                  VALUES(4,101,-789,-789,2,1,1);
                INSERT INTO rebus_session_items(session_id,item_no,answer,rebus_id,status)
                  VALUES(4,1,'Olma',3,'active'),(4,2,'Nok',0,'waiting');
            """)
        import asyncio
        with patch.object(self.m,"_launch_session_item",new_callable=AsyncMock) as next_round:
            await self.group("Olma",uid=202)
            await asyncio.sleep(0)
            next_round.assert_awaited_once()
            self.assertEqual(next_round.await_args.args[1:],(4,2))
        self.assertEqual(self.m.one("SELECT winner_id FROM rebuses WHERE id=3")[0],202)
        self.assertEqual(self.m.one("SELECT wins FROM rebus_session_scores WHERE user_id=202")[0],1)


class LocalDesigns(unittest.TestCase):
    def test_local_styles_and_puzzle_solutions(self):
        for style in ("gold","books","islam","school","auto"):
            image = poster("Kitobxonlar uchrashuvi\nBugun soat 20:00 da kutib qolamiz.",style)
            with Image.open(BytesIO(image)) as painted:
                self.assertEqual(painted.size,(1080,1350))
        for word in ("Olma","O‘ZBEKISTON","Ona yurt","Салом","Tasavvur qilganimdan ham ajoyib"):
            text, parts, hint = clues(word)
            if hint.startswith("Raqam"):
                self.assertEqual("".join(w[i-1] for w,i in parts),text.upper())
            else:
                self.assertEqual("".join(w[::-1] for w,i in sorted(parts,key=lambda p:p[1])),text)
            with Image.open(BytesIO(rebus(word)[2])) as image:
                self.assertEqual(image.format,"PNG")
        with self.assertRaises(ValueError):
            clues(" ")


class MediaIntentTests(unittest.TestCase):
    def test_disabled_requests_and_visual_analysis(self):
        for phrase in ("Dengiz chiz", "Oq quyonni chizibber", "Menga rasim yasab ber",
                       "Нарисуй рассвет", "Please generate an image of a city"):
            with self.subTest(phrase=phrase):
                self.assertEqual(studio_media.disabled_request(phrase), studio_media.IMAGE_OFF)
        for phrase in ("Rasmdagi matnni o‘qib ber", "Stikerni tahlil qil", "Rasmni tasvirlab ber",
                       "Rasmdagi misolni yechib ber", "Suratdan hikoya yozib ber", "Rasmni matnga o‘girib ber",
                       "How to draw a smile?", "Qanday chizib o‘rganaman?",
                       "Rasmiy xat yozib ber", "Rasm chizma", "Rasmni tarjima qilib ber",
                       "Ovozli o‘qib ber","Mem yasab ber","Komiks qilib ber","Audio kitob nima?"):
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
