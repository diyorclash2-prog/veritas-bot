"""Offline consent, scoping and media tests for the comic workshop."""

import asyncio
import io
import sqlite3
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from PIL import Image

from veritas_comic import LIFETIME, Comic
from veritas_social import Social


def message(text="Bir bob deb tong ottirdim 😂", uid=12, cid=-21, topic=4, reply=None, **flags):
    values = {
        "chat": NS(id=cid, type="supergroup", is_forum=True),
        "message_thread_id": topic,
        "text": text,
        "caption": None,
        "message_id": 22,
        "from_user": NS(id=uid, is_bot=False),
        "sender_chat": None,
        "forward_origin": None,
        "is_automatic_forward": False,
        "has_protected_content": False,
        "reply_to_message": reply,
        "reply_text": AsyncMock(),
    }
    return NS(**{**values, **flags})


class ComicTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""CREATE TABLE groups(chat_id,locks); INSERT INTO groups VALUES(-21,'{}');
                          CREATE TABLE blacklist(chat_id,word); INSERT INTO blacklist VALUES(-21,'haqorat');""")
        self.db = db
        self.now = 1810000000
        self.active = True
        self.allowed = set()
        self.lock = {"lock_photo": 0, "lock_sticker": 0}
        self.settings = {"memory_on": 1, "natural_on": 1}
        ns = {
            "db": lambda: db,
            "now": lambda: self.now,
            "execute": db.execute,
            "one": lambda *a: db.execute(*a).fetchone(),
            "all_": lambda *a: db.execute(*a).fetchall(),
            "v11_setting": lambda cid: self.settings,
            "ai_group_active": lambda cid: self.active,
            "ai_rate_ok": lambda *a: True,
            "rose_row": lambda cid: self.lock,
        }
        self.media = NS(
            key="",
            answer=AsyncMock(side_effect=AssertionError("No AI planning")),
            image=AsyncMock(side_effect=AssertionError("No paid image generation")),
        )
        self.addCleanup(self.media.answer.assert_not_called)
        self.addCleanup(self.media.image.assert_not_called)
        studio = NS(ns=ns, media=self.media)
        self.life = NS(
            studio=studio, ns=ns, social=Social(studio), consented=lambda *key: key in self.allowed
        )
        self.render_card = self.life.social.card
        self.life.social.card = self.card = AsyncMock(wraps=self.render_card)
        self.comic = Comic(self.life)
        self.bot = NS(
            send_message=AsyncMock(),
            send_photo=AsyncMock(),
            send_sticker=AsyncMock(return_value=NS(sticker=NS(file_id="sample_sticker"))),
        )
        self.ctx = NS(bot=self.bot)

    async def offer(self):
        self.src = message()
        await self.comic.handle(message("/hazil", 20, reply=self.src), 20, "gag", "", self.ctx)
        opts = self.bot.send_message.await_args.kwargs
        self.assertEqual(opts["reply_parameters"].message_id, self.src.message_id)
        self.assertEqual(opts["message_thread_id"], 4)
        self.token = opts["reply_markup"].inline_keyboard[0][0].callback_data.split(":")[-1]

    async def click(self, action, uid=12, topic=4, cid=-21):
        menu = message(cid=cid, topic=topic, reply=self.src)
        q = NS(data=f"vc:{action}:{self.token}", message=menu, from_user=NS(id=uid, is_bot=False))
        await self.comic.callback(q, self.ctx)
        return menu

    async def test_approval_scopes_revocation_and_persistence(self):
        await self.offer()
        for kwargs in ({"uid": 20}, {"topic": 5}, {"cid": -20}):
            await self.click("meme", **kwargs)
            await self.click("save", **kwargs)
        self.assertFalse(self.comic.panels[self.token].body)
        self.card.assert_not_called()
        msg = await self.click("save")
        self.assertIn("/xotira", msg.reply_text.await_args.args[0])
        self.assertFalse(self.db.execute("SELECT * FROM comic_album").fetchall())
        self.allowed.add((-21, 4, 12))
        await self.click("save")
        await self.click("save")
        fresh = Comic(self.life)
        self.assertEqual(fresh.quotes(-21, 4), [self.src.text])
        self.assertFalse(fresh.quotes(-22, 4) or fresh.quotes(-21, 5))
        await self.click("drop", uid=20)
        self.assertTrue(fresh.quotes(-21, 4))
        self.comic = fresh
        await self.click("drop")
        self.assertFalse(fresh.quotes(-21, 4))

    async def test_static_sticker_history_and_cached_resend(self):
        await self.offer()
        self.allowed.add((-21, 4, 12))
        await self.click("sticker")
        opts = self.bot.send_sticker.await_args.kwargs
        with Image.open(io.BytesIO(opts["sticker"].input_file_content)) as result:
            self.assertEqual((result.size, result.format), ((512, 512), "WEBP"))
        self.assertFalse(self.comic.quotes(-21, 4))
        await self.click("save")
        listing = message("/lugat")
        await self.comic.handle(listing, 12, "dictionary", "", self.ctx)
        self.assertIn(self.src.text, self.bot.send_message.await_args.kwargs["text"])
        self.assertTrue(self.bot.send_message.await_args.kwargs["_skip_i18n"])
        self.comic = Comic(self.life)
        await self.click("show", topic=5)
        self.lock["lock_sticker"] = 1
        await self.click("show", uid=20)
        self.bot.send_sticker.assert_awaited_once()
        self.lock["lock_sticker"] = 0
        await self.click("show", uid=20)
        self.assertEqual(self.bot.send_sticker.await_args.kwargs["sticker"], "sample_sticker")
        self.card.assert_awaited_once_with("sticker", self.src.text, self.src.message_id)
        self.comic.forget(-21, 4, 12)
        await self.click("show")
        self.assertEqual(self.bot.send_sticker.await_count, 2)

    async def test_protected_sensitive_and_foreign_requests_never_open(self):
        for src in (
            message(topic=5),
            message(cid=-33),
            message(forward_origin=True),
            message(has_protected_content=True),
            message(sender_chat=NS(id=-88)),
            message(entities=(NS(type="spoiler"),)),
            message("Mening raqamim 1234567"),
            message("haqorat"),
        ):
            await self.comic.handle(message("/hazil", reply=src), 12, "gag", "", self.ctx)
        self.assertFalse(self.comic.panels)
        self.bot.send_message.assert_not_called()

    async def test_cooldown_and_locks_apply_to_all_image_actions(self):
        await self.offer()
        self.db.execute("""UPDATE groups SET locks='{"photo":true,"sticker":true}'""")
        for action in ("meme", "comic", "sticker"):
            await self.click(action)
        self.card.assert_not_called()
        self.db.execute("UPDATE groups SET locks='{}'")
        self.active = False
        await self.click("comic")
        self.card.assert_not_called()
        self.active = True
        await self.click("comic")
        await self.click("meme")
        self.card.assert_awaited_once_with("comic", self.src.text, self.src.message_id)
        self.bot.send_photo.assert_awaited_once()
        opts = self.bot.send_photo.await_args.kwargs
        self.assertTrue(opts["_skip_i18n"])
        self.assertIn("Uch kadr", opts["caption"])
        self.assertEqual(opts["message_thread_id"], 4)
        with Image.open(io.BytesIO(opts["photo"])) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.width, image.height)
        self.assertIn("uch daqiqa", self.bot.send_message.await_args.kwargs["text"])
        self.now += 181
        await self.click("meme")
        self.assertEqual(self.bot.send_photo.await_count, 2)
        self.card.assert_awaited_with("meme", self.src.text, self.src.message_id)
        self.assertNotEqual(opts["photo"], self.bot.send_photo.await_args.kwargs["photo"])

    async def test_suggestions_require_consent_and_all_settings(self):
        msg = message()
        await self.comic.suggest(msg, 12, self.ctx)
        self.allowed.add((-21, 4, 12))
        self.settings["natural_on"] = 0
        await self.comic.suggest(msg, 12, self.ctx)
        self.bot.send_message.assert_not_called()
        self.settings["natural_on"] = 1
        await self.comic.suggest(msg, 12, self.ctx)
        self.assertTrue(self.bot.send_message.await_args.kwargs["disable_notification"])
        self.card.assert_not_called()

    async def test_card_failure_and_malformed_sticker_do_not_retry_paid_generation(self):
        await self.offer()
        self.card.side_effect = [OSError("offline"), b"not a PNG"]
        await self.click("meme")
        self.assertIn("tayyor bo‘lmadi", self.bot.send_message.await_args.kwargs["text"])
        self.now += 181
        await self.click("sticker")
        self.assertEqual(self.card.await_count, 2)
        self.bot.send_photo.assert_not_called()
        self.bot.send_sticker.assert_not_called()
        self.assertFalse(self.life.social.running)
        self.assertFalse(self.comic.rendering)

    async def test_expiration_and_purge(self):
        await self.offer()
        self.allowed.add((-21, 4, 12))
        await self.click("save")
        self.now += 601
        await self.click("comic")
        self.card.assert_not_called()
        self.comic.purge()
        self.assertFalse(self.comic.panels)
        self.assertTrue(self.comic.entries(-21, 4))
        self.now += LIFETIME
        self.comic.purge()
        self.assertFalse(self.db.execute("SELECT * FROM comic_album").fetchall())

    async def test_revocation_during_render_prevents_delivery(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def pause(*args, **kwargs):
            started.set()
            await release.wait()
            return await self.render_card(*args, **kwargs)

        self.card.side_effect = pause
        await self.offer()
        task = asyncio.create_task(self.click("sticker"))
        await asyncio.wait_for(started.wait(), 1)
        self.comic.reset(-21)
        release.set()
        await task
        self.card.assert_awaited_once()
        self.bot.send_sticker.assert_not_called()
        self.assertFalse(self.comic.rendering)
        self.assertFalse(self.life.social.running)

    async def test_real_telegram_reply_panel_and_dictionary_offline(self):
        from telegram import Bot, CallbackQuery, Message

        from test_bot_navigation_learning import TelegramOffline

        transport = TelegramOffline()

        class OfflineBot(Bot):
            async def send_message(self, *args, _skip_i18n=False, **kwargs):
                return await super().send_message(*args, **kwargs)

        async with OfflineBot(
            token="900001:OFFLINE", request=transport, get_updates_request=TelegramOffline()
        ) as bot:
            ctx = NS(bot=bot)

            def payload(uid, mid, text, **extra):
                return {
                    "message_id": mid,
                    "date": self.now,
                    "message_thread_id": 4,
                    "is_topic_message": True,
                    "chat": {"id": -21, "type": "supergroup", "is_forum": True},
                    "from": {"id": uid, "first_name": "U", "is_bot": uid == bot.id},
                    "text": text,
                    **extra,
                }

            src = payload(12, 21, "Besh daqiqada yetaman")
            command = Message.de_json(payload(20, 22, "/hazil", reply_to_message=src), bot)
            await self.comic.handle(command, 20, "gag", "", ctx)
            panel = transport.calls[-1][1]
            self.assertEqual(panel["reply_parameters"]["message_id"], 21)
            self.assertEqual(panel["message_thread_id"], 4)
            data = panel["reply_markup"]["inline_keyboard"][1][0]["callback_data"]
            self.allowed.add((-21, 4, 12))
            q = CallbackQuery.de_json(
                {
                    "id": "3",
                    "from": src["from"],
                    "chat_instance": "test",
                    "data": data,
                    "message": payload(bot.id, 23, panel["text"], reply_to_message=src),
                },
                bot,
            )
            await self.comic.callback(q, ctx)
            self.assertEqual(self.comic.quotes(-21, 4), [src["text"]])
            await self.comic.handle(
                Message.de_json(payload(12, 24, "/lugat"), bot), 12, "dictionary", "", ctx
            )
            self.assertIn(src["text"], transport.calls[-1][1]["text"])
            self.assertEqual(transport.calls[-1][1]["message_thread_id"], 4)

    async def test_no_third_party_panel_for_disabled_member(self):
        self.life.social.save_profile(message(), 12, enabled=False)
        await self.comic.handle(message("/hazil", 20, reply=message()), 20, "gag", "", self.ctx)
        self.assertFalse(self.comic.panels)
        self.bot.send_message.assert_not_called()

    async def test_direct_prompt_works_without_saving_and_after_expiry_of_controls(self):
        async def stall(*args, **kwargs):
            self.now += 60
            self.comic.purge()
            return await self.render_card(*args, **kwargs)

        await self.offer()
        self.now += 595
        self.card.side_effect = stall
        await self.click("sticker")
        self.bot.send_sticker.assert_awaited_once()
        self.now += 181
        await self.comic.handle(message("/komiks Bir bob"), 12, "comic", "Bir bob", self.ctx)
        self.bot.send_photo.assert_awaited_once()
        self.assertFalse(self.comic.quotes(-21, 4))
        self.assertFalse(self.comic.rendering)


class ComicDispatchTests(unittest.IsolatedAsyncioTestCase):
    """Check the live command, callback and opt-out paths against fake Telegram."""

    import test_veritas_social as existing

    asyncSetUp = existing.VeritasSocial.asyncSetUp
    asyncTearDown = existing.VeritasSocial.asyncTearDown
    post = existing.VeritasSocial.post
    calls = existing.VeritasSocial.calls
    settle = existing.VeritasSocial.settle

    async def test_group_menu_save_quote_and_opt_out(self):
        from telegram import Update

        await self.post("/xotira on", topic=9)
        msg = await self.post("/hazil", topic=9, quoted="Bir daqiqada qaytaman")
        offer = self.calls("sendMessage")[-1]
        self.assertIn("ustaxonasi", offer["text"])
        action = offer["reply_markup"]["inline_keyboard"][1][0]["callback_data"]
        callback = {
            "id": "302",
            "from": msg.from_user.to_dict(),
            "data": action,
            "chat_instance": "test",
            "message": {
                "message_id": 92,
                "date": self.time,
                "chat": msg.chat.to_dict(),
                "message_thread_id": 9,
                "is_topic_message": True,
                "text": offer["text"],
                "from": self.app.bot.bot.to_dict(),
                "reply_to_message": msg.reply_to_message.to_dict(),
            },
        }
        await self.app.process_update(
            Update.de_json({"update_id": 302, "callback_query": callback}, self.app.bot)
        )
        await self.settle()
        self.assertTrue(self.calls("answerCallbackQuery"))
        await self.post("/lugat", topic=9)
        self.assertIn("Bir daqiqada qaytaman", self.calls("sendMessage")[-1]["text"])
        await self.post("/xotira off", topic=9)
        self.assertFalse(self.m.one("SELECT 1 FROM comic_album"))
        self.assertFalse(self.s.life.comic.panels)
        self.api.image.assert_not_called()
