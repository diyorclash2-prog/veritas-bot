"""Exercise the real Telegram callback dispatcher without a network or a live chat."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telegram import Update
from telegram.error import Forbidden

import test_bot_navigation_learning as offline


class Directory(unittest.IsolatedAsyncioTestCase):
    send = offline.DispatchTests.send
    asyncTearDown = offline.DispatchTests.asyncTearDown

    async def asyncSetUp(self):
        await offline.DispatchTests.asyncSetUp(self)
        self.m = self.bot_module
        self.chats = {}
        self.read = self.enterContext(
            patch.object(self.m.VeritasI18nBot, "get_chat", new_callable=AsyncMock)
        )
        self.count = self.enterContext(
            patch.object(
                self.m.VeritasI18nBot,
                "get_chat_member_count",
                new_callable=AsyncMock,
                return_value=1234,
            )
        )
        self.read.side_effect = lambda cid: self.chats[cid]
        self.enterContext(
            patch.object(
                self.m, "chat_lang", side_effect=AssertionError("paid translation")
            )
        )

    def add(self, cid, title, name=None, mid=None, kind="supergroup"):
        self.m.execute(
            "INSERT INTO groups(chat_id,title,created_at) VALUES (?,?,?)",
            (cid, title, 1700000000),
        )
        if mid:
            self.m.execute(
                "INSERT INTO group_message_history VALUES (?,?,?,?)",
                (cid, 12, mid, 1700000000),
            )
        self.chats[cid] = NS(
            id=cid,
            title=title,
            username=name,
            type=kind,
            pinned_message=None,
            description="Kitobxonlar davrasi",
            invite_link="https://t.me/+NEVER_SHARE",
        )
        return self.chats[cid]

    async def panel(self, data, uid=101):
        calls = await self.send(callback=data, uid=uid)
        self.assertEqual(
            [op for op, args in calls], ["answerCallbackQuery", "editMessageText"]
        )
        edit = calls[-1][1]
        self.assertNotIn("NEVER_SHARE", str(edit))
        return edit["text"], edit["reply_markup"]["inline_keyboard"]

    async def test_public_and_private_links_and_details(self):
        group = self.add(-1002345678001, "Old title", "KitobDavrasi")
        group.title = "Kundalik <kitob> & choy"
        self.add(-1002345678002, ".", mid=321)
        text, rows = await self.panel("botgroups:0")
        self.assertIn("Jami 2", text)
        self.assertIn(group.title, rows[0][0]["text"])
        self.assertEqual(rows[0][0]["url"], "https://t.me/KitobDavrasi")
        self.assertIn("8001", rows[0][1]["text"])
        self.assertEqual(rows[1][0]["url"], "https://t.me/c/2345678002/321")
        self.count.assert_not_called()
        for idx in (0, 1):
            body, buttons = await self.panel(rows[idx][1]["callback_data"])
            self.assertIn("1 234 a’zo", body)
            self.assertIn("Kitobxonlar davrasi", body)
            self.assertIn(str(-1002345678001 - idx), body)
            self.assertIn("@KitobDavrasi" if idx == 0 else "kirish huquqi", body)
            self.assertEqual(buttons[0][0]["url"], rows[idx][0]["url"])
            self.assertEqual(buttons[-1][0]["callback_data"], "botgroups:0")

    async def test_private_without_known_message_and_ordinary_groups(self):
        self.add(-1002111222333, "Yopiq")
        self.add(-251, "Yopiq", mid=12, kind="group")
        _, rows = await self.panel("botgroups:0")
        for row in rows[:2]:
            self.assertEqual(len(row), 1)
            self.assertNotIn("url", row[0])
            body, buttons = await self.panel(row[0]["callback_data"])
            self.assertIn("havola topilmadi", body)
            self.assertNotIn("url", str(buttons))

    async def test_pin_and_untrusted_names(self):
        group = self.add(-1002345678899, "Yangi", "../wrong", mid=12)
        group.pinned_message = NS(chat=group, message_id=19)
        _, rows = await self.panel("botgroups:0")
        self.assertEqual(rows[0][0]["url"], "https://t.me/c/2345678899/19")
        group.pinned_message = NS(chat=NS(id=-555), message_id=98)
        _, rows = await self.panel("botgroups:0")
        self.assertEqual(rows[0][0]["url"], "https://t.me/c/2345678899/12")
        group.active_usernames = ["FaqatKitob"]
        _, rows = await self.panel("botgroups:0")
        self.assertEqual(rows[0][0]["url"], "https://t.me/FaqatKitob")

    async def test_pagination_with_identical_names_and_stale_buttons(self):
        for i in range(61):
            self.add(-1003000000000 - i, "Bir xil")
        text, rows = await self.panel("botgroups:0")
        self.assertIn("1/8", text)
        self.assertEqual(len({r[0]["text"] for r in rows[:8]}), 8)
        self.assertEqual(rows[-2][0]["callback_data"], "botgroups:1")
        self.assertEqual(self.read.await_count, 8)
        text, rows = await self.panel("botgroups:99")
        self.assertIn("8/8", text)
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[-2][0]["callback_data"], "botgroups:6")
        self.assertEqual(self.read.await_count, 13)
        detail, buttons = await self.panel(rows[0][0]["callback_data"])
        self.assertIn("-1003000000056", detail)
        self.assertEqual(buttons[-1][0]["callback_data"], "botgroups:7")
        self.m.execute("DELETE FROM groups")
        self.read.reset_mock()
        self.assertIn("topilmadi", (await self.panel(rows[0][0]["callback_data"]))[0])
        self.assertIn("topilmadi", (await self.panel("botgroups:7"))[0])
        self.read.assert_not_called()

    async def test_unavailable_chat_does_not_break_other_rows(self):
        self.add(-1003222222222, "Saqlangan")
        group = self.add(-1003222222223, "Ochiq", "YangiGuruh")
        self.read.side_effect = [Forbidden("left"), group, TimeoutError()]
        self.count.side_effect = Forbidden("left")
        _, rows = await self.panel("botgroups:0")
        self.assertEqual(rows[1][0]["url"], "https://t.me/YangiGuruh")
        body, _ = await self.panel(rows[0][0]["callback_data"])
        self.assertIn("Saqlangan", body)
        self.assertIn("olinmadi", body)
        self.assertNotIn("a’zo", body)

    async def test_permissions_and_invalid_ids(self):
        self.add(-300, "Secret")
        for data in ("botgroups:0", "botgroup:-300:0"):
            calls = await self.send(callback=data, uid=202)
            self.assertEqual([op for op, args in calls], ["answerCallbackQuery"])
            u = Update.de_json(
                {
                    "update_id": 100,
                    "callback_query": {
                        "from": {"id": 101, "first_name": "Owner", "is_bot": False},
                        "id": "q",
                        "chat_instance": "77",
                        "data": data,
                        "message": {
                            "message_id": 88,
                            "date": 1,
                            "chat": {"id": -200, "type": "group"},
                        },
                    },
                },
                self.app.bot,
            )
            start = len(self.request.calls)
            await self.app.process_update(u)
            self.assertFalse(self.errors)
            self.assertEqual(
                [op for op, args in self.request.calls[start:]], ["answerCallbackQuery"]
            )
        for data in (
            "botgroups:-1",
            "botgroup:42:0",
            "botgroup:-300:abc",
            "botgroups:99999999999999",
        ):
            self.assertEqual(
                [op for op, args in await self.send(callback=data)],
                ["answerCallbackQuery"],
            )
        self.assertIn("topilmadi", (await self.panel("botgroup:-999:0"))[0])
        self.read.assert_not_called()
        self.count.assert_not_called()
        self.m.execute(
            "INSERT INTO super_admins(user_id,added_by,created_at) VALUES (202,101,1)"
        )
        self.assertIn("Secret", (await self.panel("botgroup:-300:0", uid=202))[0])
