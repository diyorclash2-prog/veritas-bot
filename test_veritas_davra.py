"""Offline coverage of paths, concurrent button presses and Telegram routing."""

import asyncio
from itertools import product
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

from telegram import Update
from telegram.error import BadRequest

import test_veritas_social as base
from veritas_davra import DILEMMAS, MAX_ROOMS, STORIES, TOKEN, Board, Davra


class Content(TestCase):
    def test_every_story_branch_reaches_a_unique_ending(self):
        endings = set()
        for i, (_, scenes) in enumerate(STORIES):
            for length in range(4):
                for path in product("01", repeat=length):
                    board = Board(i, 0, 0, path="".join(path))
                    text, markup = board.story()
                    self.assertLess(len(text), 2000)
                    if length == 3:
                        self.assertIsNone(markup)
                        self.assertIn(scenes[board.path], text)
                        endings.add(scenes[board.path])
                    else:
                        buttons = markup.inline_keyboard[0]
                        self.assertEqual(len(buttons), 2)
                        for btn in buttons:
                            self.assertLessEqual(len(btn.callback_data.encode()), 64)
                            self.assertRegex(btn.callback_data, TOKEN)
        self.assertEqual(len(endings), 8 * len(STORIES))

    def test_consequences_hidden_then_reflect_the_vote(self):
        for i, (_, a, b, first, second) in enumerate(DILEMMAS):
            board = Board(i, 0, 0, votes={1: 1, 2: 0})
            self.assertNotIn(first, board.choice()[0])
            self.assertNotIn(second, board.choice()[0])
            board.votes[3] = 0
            self.assertIn(first, board.choice()[0])
            board.votes[4] = 1
            self.assertIn("durang", board.choice()[0])
            board.votes[5] = 1
            self.assertIn(second, board.choice()[0])


class Boards(IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1797112345
        self.subscribed = True
        self.d = Davra(
            NS(ns={"ai_group_active": lambda cid: self.subscribed}, social=NS(now=lambda: self.now))
        )
        self.bot = NS(
            id=44, send_message=AsyncMock(return_value=NS(message_id=77)), edit_message_text=AsyncMock()
        )
        self.ctx = NS(bot=self.bot)
        self.msg = NS(
            chat=NS(id=-123, type="supergroup", is_forum=True),
            message_thread_id=8,
            from_user=NS(id=44, is_bot=True),
            message_id=77,
        )
        self.key = (-123, 8, "story")

    async def start(self, kind="story"):
        await self.d.handle(self.msg, 1, kind, "", self.ctx)
        return self.d.boards[(-123, self.msg.message_thread_id, kind)]

    async def press(self, data, uid, **kwargs):
        msg = NS(**{**vars(self.msg), **kwargs})
        await self.d.callback(NS(data=data, from_user=NS(id=uid, is_bot=False), message=msg), self.ctx)

    async def test_stale_buttons_and_turn_taking(self):
        board = await self.start()
        data = board.story()[1].inline_keyboard[0][0].callback_data
        await asyncio.gather(self.press(data, 1), self.press(data, 2))
        self.assertEqual(board.path, "0")
        self.bot.edit_message_text.assert_awaited_once()
        self.assertTrue(self.bot.edit_message_text.await_args.kwargs["_skip_i18n"])
        self.assertTrue(self.bot.send_message.await_args.kwargs["_skip_i18n"])
        latest = board.story()[1].inline_keyboard[0][1].callback_data
        await self.press(latest, board.last_player)
        self.assertEqual(board.path, "0")
        await self.press(latest, 5)
        await self.press(board.story()[1].inline_keyboard[0][1].callback_data, 6)
        self.assertEqual(board.path, "011")
        self.assertIsNone(self.bot.edit_message_text.await_args.kwargs["reply_markup"])
        self.now += 10
        newer = await self.start()
        self.assertNotEqual(newer.index, board.index)
        await self.press(data, 2)
        self.assertEqual(newer.path, "")

    async def test_topic_message_author_and_expiry_checks(self):
        board = await self.start()
        data = board.story()[1].inline_keyboard[0][1].callback_data
        for opts in [
            {"message_id": 1},
            {"message_thread_id": 7},
            {"from_user": NS(id=33)},
            {"chat": NS(id=-999, type="group", is_forum=False)},
            {"forward_origin": True},
        ]:
            await self.press(data, 2, **opts)
        await self.press(data + "?", 3)
        self.subscribed = False
        await self.press(data, 2)
        self.subscribed = True
        self.now += 3600
        await self.press(data, 2)
        self.d.purge()
        self.assertFalse(self.d.boards)
        self.bot.edit_message_text.assert_not_awaited()

    async def test_vote_idempotence_and_midnight(self):
        board = await self.start("choice")
        data = board.choice()[1].inline_keyboard[0][1].callback_data
        await asyncio.gather(*(self.press(data, i) for i in (1, 1, 2, 3, 3)))
        self.assertEqual(self.bot.edit_message_text.await_count, 3)
        self.assertIn(DILEMMAS[board.index][4], self.bot.edit_message_text.await_args.kwargs["text"])
        self.d.forget(-123, 8, 1)
        self.assertEqual(len(board.votes), 2)
        self.now = board.expires
        other = await self.start("choice")
        self.assertFalse(other.votes)
        self.assertNotEqual(other.index, board.index)
        self.d.reset(-123)
        self.assertFalse(self.d.boards)

    async def test_retry_after_failed_send_and_edit(self):
        self.bot.send_message.side_effect = BadRequest("send failed")
        with self.assertRaises(BadRequest):
            await self.start()
        self.assertFalse(self.d.boards)
        self.bot.send_message.side_effect = None
        board = await self.start()
        self.bot.edit_message_text.side_effect = BadRequest("edit failed")
        data = board.story()[1].inline_keyboard[0][0].callback_data
        with self.assertRaises(BadRequest):
            await self.press(data, 1)
        self.assertEqual(board.path, "")
        self.bot.edit_message_text.side_effect = None
        await self.press(data, 1)
        self.assertEqual(board.path, "0")

    async def test_repeats_are_bounded_and_deleted_boards_can_resume(self):
        board = await self.start()
        await self.start()
        self.bot.send_message.assert_awaited_once()
        await self.press(board.story()[1].inline_keyboard[0][0].callback_data, 1)
        self.now += 40
        self.bot.send_message.side_effect = [BadRequest("Replied message not found"), NS(message_id=88)]
        restored = await self.start()
        self.assertEqual(restored.path, "0")
        self.assertEqual(restored.mid, 88)
        self.bot.send_message.side_effect = None
        for i in range(MAX_ROOMS + 1):
            self.msg.message_thread_id = i + 100
            await self.start()
        self.assertEqual(len(self.d.boards), MAX_ROOMS)


class Dispatch(IsolatedAsyncioTestCase):
    asyncSetUp = base.VeritasSocial.asyncSetUp
    asyncTearDown = base.VeritasSocial.asyncTearDown
    post = base.VeritasSocial.post
    calls = base.VeritasSocial.calls
    settle = base.VeritasSocial.settle

    async def click(self, data, uid=303):
        self.sequence += 1
        q = dict(
            id=str(self.sequence),
            data=data,
            chat_instance="test",
            **{"from": {"id": uid, "first_name": "Click", "is_bot": False}},
            message={
                "message_id": 77,
                "date": self.time,
                "message_thread_id": 7,
                "from": {"id": self.app.bot.id, "first_name": "Bot", "is_bot": True},
                "chat": {"id": -789, "title": "Test", "type": "supergroup", "is_forum": True},
            },
        )
        await self.app.process_update(
            Update.de_json({"update_id": self.sequence, "callback_query": q}, self.app.bot)
        )
        await self.settle()

    async def test_real_command_and_menu_button(self):
        await self.click("vl:page:davra")
        menu = self.calls("editMessageText")[-1]
        self.assertIn("/tanlov", menu["text"])
        self.assertEqual([b["callback_data"] for b in menu["reply_markup"]["inline_keyboard"][0]],
                         ["vl:run:choice", "vl:run:story"])
        await self.post("/tanlov@offline_bot", topic=7)
        first = self.calls("sendMessage")[-1]
        self.assertIn("Kun tanlovi", first["text"])
        self.assertEqual(first["message_thread_id"], 7)
        await self.click(first["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
        self.assertIn("1 ovoz", self.calls("editMessageText")[-1]["text"])
        await self.click("vl:run:story")
        self.assertIn("1/3", self.calls("sendMessage")[-1]["text"])
        self.api.answer.assert_not_awaited()
        self.api.image.assert_not_awaited()
