"""Offline checks of recipient-only delivery, scheduler claims and consent."""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from telegram import ForceReply
from telegram.error import Forbidden, TimedOut

from veritas_friends import DELIVERY, FALLBACK, PROMPT, TZ, Friends, when


class FriendsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        def db():
            conn = sqlite3.connect(Path(self.tmp.name) / "unit.sqlite")
            conn.row_factory = sqlite3.Row
            return conn

        def execute(query, args=()):
            with db() as conn:
                return conn.execute(query, args)

        self.one = lambda q, args=(): execute(q, args).fetchone()
        self.active = True
        self.time = int(datetime(2026, 12, 31, 23, 55, tzinfo=TZ).timestamp())
        ns = dict(
            db=db,
            execute=execute,
            one=self.one,
            all_=lambda q, args=(): execute(q, args).fetchall(),
            ai_group_active=lambda cid: self.active,
            ai_rate_ok=lambda *args: True,
            can_manage=AsyncMock(return_value=False),
        )
        self.judge = AsyncMock(
            return_value=json.dumps(
                {
                    "tarafdor": {"ball": [1, 2, 2, 2, 2], "izoh": "Misol fikrni asosladi."},
                    "qarshi": {"ball": [1, 0, 2, 2, 2], "izoh": "Asos yetishmadi."},
                }
            )
        )
        self.life = NS(
            ns=ns, studio=NS(media=NS(key="offline", answer=self.judge)), social=NS(now=lambda: self.time)
        )
        self.f = Friends(self.life)
        self.log, self.tasks, self.left = [], [], set()

        async def send_message(**kw):
            self.log.append(kw)
            return NS(message_id=len(self.log), from_user=NS(id=9001), text=kw["text"])

        async def get_member(cid, uid):
            return NS(status="left" if uid in self.left else "member")

        self.bot = NS(
            id=9001,
            username="offline_bot",
            send_message=AsyncMock(side_effect=send_message),
            get_chat_member=AsyncMock(side_effect=get_member),
        )
        self.ctx = NS(
            bot=self.bot, application=NS(create_task=lambda job: self.tasks.append(asyncio.create_task(job)))
        )

    @staticmethod
    def msg(uid=1, reply=None, topic=70, cid=-77, text=""):
        return NS(
            chat=NS(
                id=cid, title="Kitobxonlar", is_forum=bool(topic), type="private" if cid > 0 else "supergroup"
            ),
            message_thread_id=topic,
            from_user=NS(id=uid, is_bot=False, first_name=f"Ism{uid}"),
            text=text,
            caption=None,
            sender_chat=None,
            forward_origin=None,
            reply_to_message=reply,
            reply_text=AsyncMock(),
        )

    async def group(self, kind, arg="", uid=1, to=None, topic=70):
        msg = self.msg(uid, self.msg(to, topic=topic) if to else None, topic)
        await self.f.handle(msg, uid, kind, arg, self.ctx)
        return msg

    async def private(self, uid, text, reply=None):
        return await self.f.private(NS(effective_message=self.msg(uid, reply, 0, uid, text)), self.ctx)

    async def click(self, action, ident, uid, topic=70, cid=None):
        msg = self.msg(9001, topic=topic, cid=(cid or (-77 if action == "join" else uid)))
        await self.f.callback(
            NS(data=f"vf:{action}:{ident}", message=msg, from_user=self.msg(uid).from_user), self.ctx
        )

    async def letter(self, accept=True):
        await self.group("kindness", "00:05", to=2)
        row = self.one("SELECT * FROM vf_letter")
        self.assertEqual(row["due"], self.time + 600)
        self.assertEqual(self.log[-1]["chat_id"], -77)
        self.assertEqual(self.log[-1]["message_thread_id"], 70)
        self.assertTrue(self.log[-1]["reply_markup"].inline_keyboard[0][0].url.endswith("vf_" + row["id"]))
        if accept:
            self.assertTrue(await self.private(2, "/start vf_" + row["id"]))
            self.assertFalse(self.one("SELECT accepted FROM vf_letter")[0])
            await self.click("accept", row["id"], 2)
            self.assertTrue(self.one("SELECT accepted FROM vf_letter")[0])
        return row["id"]

    async def prompt(self, uid, ident):
        self.assertTrue(await self.private(uid, "/start vf_" + ident))
        self.assertTrue(self.log[-1]["text"].startswith(PROMPT))
        self.assertIsInstance(self.log[-1]["reply_markup"], ForceReply)
        return NS(message_id=len(self.log), text=self.log[-1]["text"], from_user=NS(id=self.bot.id))

    async def write(self, uid, ident, body="Imtihonda omad, do‘stim!"):
        prompt = await self.prompt(uid, ident)
        self.assertTrue(await self.private(uid, "/tilak " + body, prompt))
        return prompt

    def deliveries(self):
        return [msg for msg in self.log if msg["text"].startswith(DELIVERY)]

    async def test_private_scheduled_once_across_restart_and_parallel_ticks(self):
        ident = await self.letter()
        await self.write(3, ident)
        await self.write(4, ident, "Biz ishonamiz.")
        await self.f.tick(self.ctx)
        self.assertFalse(self.deliveries())
        self.time += 600
        await asyncio.gather(self.f.tick(self.ctx), Friends(self.life).tick(self.ctx))
        await Friends(self.life).tick(self.ctx)
        (out,) = self.deliveries()
        self.assertEqual(out["chat_id"], 2)
        self.assertTrue(out["protect_content"] and out["_skip_i18n"] and out["disable_web_page_preview"])
        self.assertIn("Imtihonda omad", out["text"])
        self.assertIn("Biz ishonamiz", out["text"])
        self.assertTrue(all("Imtihonda omad, do‘stim" not in m["text"] for m in self.log if m is not out))
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))
        self.assertFalse(self.one("SELECT 1 FROM vf_letter"))
        self.judge.assert_not_called()

    async def test_unrelated_messages_stale_prompts_and_deleted_replies(self):
        ident = await self.letter()
        prompt = await self.prompt(3, ident)
        self.assertFalse(await self.private(3, "/start"))
        self.assertTrue(await self.private(3, "/start vf_invalid"))
        own_wish = NS(text="/tilak Mening yozgan tilagim", from_user=NS(id=3))
        self.assertTrue(await self.private(3, "/chat", own_wish))
        self.assertFalse(await self.private(3, "Oddiy savol"))
        self.assertTrue(await self.private(3, "/tilak Yuborma"))
        self.assertTrue(await self.private(3, "Oddiy xabar", prompt))
        self.assertTrue(await self.private(3, "/tilak parol 2345678", prompt))
        self.assertTrue(await self.private(4, "/tilak Begona", prompt))
        self.assertTrue(await self.private(3, "/tilak @reklama", prompt))
        self.assertFalse(self.one("SELECT body FROM vf_note")[0])
        self.f = Friends(self.life)
        await self.prompt(3, ident)
        self.assertTrue(await self.private(3, "/tilak Eski", prompt))
        self.assertFalse(self.one("SELECT body FROM vf_note")[0])
        self.f.reset(-77)
        self.assertTrue(await self.private(3, "/tilak Endi yo‘q", prompt))
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))
        old = NS(text=DELIVERY + " · Kitobxonlar", from_user=NS(id=9001))
        self.assertTrue(await self.private(3, "/chat", old))
        self.judge.assert_not_called()

    async def test_outsider_opt_in_and_no_unsolicited_dm(self):
        ident = await self.letter(False)
        self.assertEqual([m["chat_id"] for m in self.log], [-77])
        self.left.add(7)
        await self.private(7, "/start vf_" + ident)
        self.assertNotIn("Kitobxonlar", self.log[-1]["text"])
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))
        await self.click("accept", ident, 3)
        await self.click("accept", ident, 2, cid=-77)
        self.assertFalse(self.one("SELECT accepted FROM vf_letter")[0])
        await self.write(3, ident)
        self.time += 600
        await self.f.tick(self.ctx)
        self.assertFalse(self.deliveries())
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))
        self.assertFalse(any(m["chat_id"] == 2 for m in self.log))

    async def test_remove_opt_out_and_recheck_current_members(self):
        ident = await self.letter()
        for uid in range(3, 8):
            await self.write(uid, ident, f"Yaxshi tilak {uid}")
        await self.click("undo", ident, 3)
        self.f.forget(-77, 70, 4)
        self.f.forget(-77, 71, 6)
        self.left.add(5)
        self.time += 600
        await self.f.tick(self.ctx)
        (out,) = self.deliveries()
        for uid in (3, 4, 5):
            self.assertNotIn(f"tilak {uid}", out["text"])
        self.assertIn("tilak 6", out["text"])
        self.assertIn("tilak 7", out["text"])

    async def test_only_eight_short_signed_wishes_and_no_replay(self):
        ident = await self.letter()
        for uid in range(10, 19):
            prompt = await self.write(uid, ident, "💚" * 180)
            await self.private(uid, "/tilak Ikkinchi xat", prompt)
        self.assertEqual(self.one("SELECT count(body) FROM vf_note")[0], 8)
        self.time += 600
        await self.f.tick(self.ctx)
        (out,) = self.deliveries()
        self.assertLess(len(out["text"].encode("utf-16-le")), 8192)
        self.assertNotIn("Ikkinchi xat", out["text"])
        self.assertNotIn("Ism18", out["text"])

    async def test_group_reply_scope_and_sender_identity(self):
        wrong_topic = self.msg(1, self.msg(2, topic=71))
        for fake in (wrong_topic, self.msg(1, self.msg(1)), self.msg(1, self.msg(2, cid=-78))):
            await self.f.handle(fake, 1, "kindness", "00:05", self.ctx)
        self.assertFalse(self.one("SELECT 1 FROM vf_letter"))
        self.assertFalse(await self.f.private(NS(effective_message=self.msg(1, text="/tilak Sir")), self.ctx))
        self.left.add(1)
        await self.group("kindness", "00:05", to=2)
        self.assertFalse(self.one("SELECT 1 FROM vf_letter"))
        self.left.clear()
        await self.letter(False)
        await self.group("letter", "bekor", uid=4)
        self.assertTrue(self.one("SELECT 1 FROM vf_letter"))
        await self.group("letter", "bekor", uid=1)
        self.assertFalse(self.one("SELECT 1 FROM vf_letter"))

    async def test_no_delivery_after_consent_revocation(self):
        ident = await self.letter()
        await self.write(3, ident)
        await self.click("stop", ident, 5)
        self.assertTrue(self.one("SELECT 1 FROM vf_letter"))
        await self.click("stop", ident, 2)
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))
        self.time += 600
        await self.f.tick(self.ctx)
        self.assertFalse(self.deliveries())

    async def test_membership_ambiguous_send_and_subsequent_tick(self):
        ident = await self.letter()
        await self.write(3, ident)
        self.time += 600
        self.bot.get_chat_member.side_effect = TimedOut()
        await self.f.tick(self.ctx)
        self.assertFalse(self.deliveries())
        self.assertTrue(self.one("SELECT 1 FROM vf_letter"))
        self.bot.get_chat_member.side_effect = None
        self.bot.get_chat_member.return_value = NS(status="member")
        self.bot.send_message.reset_mock()
        self.bot.send_message.side_effect = Forbidden("blocked")
        await self.f.tick(self.ctx)
        await self.f.tick(self.ctx)
        self.bot.send_message.assert_awaited_once()
        self.assertFalse(self.one("SELECT 1 FROM vf_note"))

    async def test_expiry_missing_subscription_and_recipient_exit(self):
        for reason in ("late", "left", "expired"):
            self.active = True
            self.left.clear()
            ident = await self.letter()
            await self.write(3, ident)
            if reason == "left":
                self.left.add(2)
            self.active = reason != "expired"
            self.time += 1800 if reason == "late" else 600
            await self.f.tick(self.ctx)
            self.assertFalse(self.deliveries())
            self.assertFalse(self.one("SELECT 1 FROM vf_note"))
            self.time = int(datetime(2026, 12, 31, 23, 55, tzinfo=TZ).timestamp())

    def test_clock_validation(self):
        for value in ("25:00", "10:99", "23:56", "no", "6:2"):
            self.assertIsNone(when(value, self.time))
        self.assertEqual(when("0:05", self.time), self.time + 600)

    async def start_debate(self):
        await self.group("debate", "Qog‘ozda o‘qish yaxshiroq", to=2)
        ident = self.one("SELECT id FROM vf_debate")[0]
        await self.group("argument", "Tarafdorning erta gapi")
        for who, topic, cid in ((1, 70, -77), (3, 70, -77), (2, 71, -77), (2, 70, -78)):
            await self.click("join", ident, who, topic, cid)
        self.assertIsNone(self.one("SELECT opponent FROM vf_debate")[0])
        self.left.add(2)
        await self.click("join", ident, 2)
        self.assertIsNone(self.one("SELECT opponent FROM vf_debate")[0])
        self.left.clear()
        await self.click("join", ident, 2)
        self.assertEqual(self.one("SELECT opponent FROM vf_debate")[0], 2)
        await self.group("argument", "Uchinchi odamning gapi", uid=3)
        await self.group("argument", "Kitobda eslatma qoldirish qulay.")
        await self.group("argument", "O‘zgartirilgan dalil.")
        await self.group("judge", uid=2)
        self.assertFalse(self.tasks)
        await self.group("argument", "Elektron kitobda ham bu mumkin.", uid=2)
        await self.group("judge", uid=3)
        self.assertFalse(self.tasks)

    async def test_two_sided_debate_scoped_and_anonymous(self):
        await self.start_debate()
        await self.group("judge")
        await self.group("judge", uid=2)
        await asyncio.gather(*self.tasks)
        self.judge.assert_awaited_once()
        payload = json.loads(self.judge.await_args.args[1])
        self.assertEqual(
            payload,
            {
                "mavzu": "Qog‘ozda o‘qish yaxshiroq",
                "tarafdor": "Kitobda eslatma qoldirish qulay.",
                "qarshi": "Elektron kitobda ham bu mumkin.",
            },
        )
        self.assertEqual(self.log[-1]["message_thread_id"], 70)
        self.assertIn("Tarafdor ustun", self.log[-1]["text"])
        self.assertIn("9/10", self.log[-1]["text"])
        self.assertFalse(self.one("SELECT 1 FROM vf_debate"))

    async def test_invalid_or_unavailable_judge_never_invents_winner(self):
        for answer in (TimeoutError(), "bad", '{"tarafdor":{"ball":[9],"izoh":"@spam"}}'):
            await self.start_debate()
            self.judge.side_effect = answer if isinstance(answer, Exception) else None
            self.judge.return_value = answer
            await self.group("judge")
            await asyncio.gather(*self.tasks)
            self.assertEqual(self.log[-1]["text"], FALLBACK)
            self.tasks.clear()

    async def test_debate_cancel_and_timeout_invalidate_buttons(self):
        await self.group("debate", "Velosipedda yurish afzal")
        ident = self.one("SELECT id FROM vf_debate")[0]
        await self.group("debate", "bekor", uid=3)
        self.assertTrue(self.one("SELECT 1 FROM vf_debate"))
        await self.group("debate", "bekor")
        await self.click("join", ident, 3)
        self.assertFalse(self.one("SELECT 1 FROM vf_debate"))
        await self.group("debate", "Yurish foydali")
        self.time += 1200
        await self.f.tick(self.ctx)
        self.assertFalse(self.one("SELECT 1 FROM vf_debate"))
        self.judge.assert_not_called()

    async def test_opt_out_suppresses_pending_judgment(self):
        await self.start_debate()
        before = len(self.log)
        self.judge.side_effect = lambda *a, **kw: self.f.forget(-77, 70, 2)
        await self.group("judge")
        await asyncio.gather(*self.tasks)
        self.assertEqual(before, len(self.log))
        self.assertFalse(self.one("SELECT 1 FROM vf_debate"))


class FriendsDispatchTests(unittest.IsolatedAsyncioTestCase):
    """Exercise actual PTB handler order and the bot's i18n layer, without network access."""

    async def asyncSetUp(self):
        from unittest.mock import patch

        import test_bot_navigation_learning as existing

        await existing.DispatchTests.asyncSetUp(self)
        self.addAsyncCleanup(existing.DispatchTests.asyncTearDown, self)
        self.m = self.bot_module
        self.time = int(datetime(2026, 12, 31, 23, 55, tzinfo=TZ).timestamp())
        self.enterContext(patch.object(self.m, "now", side_effect=lambda: self.time))
        self.enterContext(
            patch.object(type(self.app.bot), "get_chat_member", AsyncMock(return_value=NS(status="member")))
        )
        self.enterContext(patch.object(self.m, "protected", AsyncMock(return_value=True)))
        self.enterContext(patch.object(self.m, "greenlezard_group_engage", AsyncMock()))
        self.enterContext(patch.object(self.m, "mazgila_maybe_reply", AsyncMock()))
        self.f = self.app.bot_data["studio"].life.friends
        self.f.studio.media.answer = AsyncMock()
        self.m.execute("INSERT INTO ai_group_subscriptions VALUES(-789,101,2200000000,'test',1)")

    async def dispatch(self, uid, text, group=False, reply=None, action=None):
        from telegram import Update

        self.sequence += 1
        chat = (
            {"id": -789, "type": "supergroup", "title": "Kitobxonlar"}
            if group
            else {"id": uid, "type": "private"}
        )
        user = {"id": uid, "first_name": "Ali", "is_bot": False}
        message = {"message_id": self.sequence, "date": self.time, "chat": chat, "text": text, "from": user}
        if text.startswith("/"):
            message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        if reply:
            author, body = reply
            message["reply_to_message"] = {
                "message_id": 77,
                "date": self.time,
                "chat": chat,
                "text": body,
                "from": {"id": author, "first_name": "Writer", "is_bot": author == self.app.bot.id},
            }
        raw = {"update_id": self.sequence}
        if action:
            # Telegram callback messages are sent by the bot, not the user clicking.
            message["from"] = self.app.bot.bot.to_dict()
            raw["callback_query"] = {
                "id": str(self.sequence),
                "from": user,
                "chat_instance": "test",
                "data": action,
                "message": message,
            }
        else:
            raw["message"] = message
        start = len(self.request.calls)
        await self.app.process_update(Update.de_json(raw, self.app.bot))
        self.assertFalse(self.errors)
        return [kw for method, kw in self.request.calls[start:] if method == "sendMessage"]

    async def test_ptb_private_deeplink_preempts_navigation_and_preserves_confidentiality(self):
        from unittest.mock import patch

        (sent,) = await self.dispatch(101, "/mehr 00:05", group=True, reply=(202, "Ertaga imtihon."))
        self.assertEqual(sent["chat_id"], -789)
        self.assertEqual(sent["protect_content"], True)
        ident = self.m.one("SELECT id FROM vf_letter")[0]
        i18n = self.enterContext(
            patch.object(self.m, "i18n_text", AsyncMock(side_effect=lambda text, lang: text))
        )
        (accept,) = await self.dispatch(202, "/start vf_" + ident)
        self.assertIn("rozimisiz", accept["text"])
        await self.dispatch(202, "Bot", action="vf:accept:" + ident)
        self.assertTrue(self.m.one("SELECT accepted FROM vf_letter")[0])
        self.m.STATE[303] = {"mode": "v9_plan_class"}
        (prompt,) = await self.dispatch(303, "/start vf_" + ident)
        self.assertTrue(prompt["text"].startswith(PROMPT))
        self.assertTrue(prompt["reply_markup"]["force_reply"])
        quote = (self.app.bot.id, prompt["text"])
        await self.dispatch(303, "Veritas", reply=quote)
        self.assertIsNone(self.m.one("SELECT body FROM vf_note")[0])
        await self.dispatch(303, "/tilak Maxfiy dalda", reply=quote)
        self.assertEqual(self.m.one("SELECT body FROM vf_note")[0], "Maxfiy dalda")
        self.assertEqual(self.m.STATE[303], {"mode": "v9_plan_class"})
        await self.dispatch(303, "/tilak Yangi tilak")
        self.assertEqual(self.m.one("SELECT body FROM vf_note")[0], "Maxfiy dalda")
        self.time += 600
        await self.f.tick(NS(bot=self.app.bot))
        (delivery,) = [
            kw
            for endpoint, kw in self.request.calls
            if endpoint == "sendMessage" and "Maxfiy dalda" in kw["text"]
        ]
        self.assertEqual(delivery["chat_id"], 202)
        self.assertTrue(delivery["protect_content"])
        await self.dispatch(202, "/chat", reply=(self.app.bot.id, delivery["text"]))
        await self.dispatch(303, "/tilak Endi eskirdi", reply=quote)
        self.assertFalse(self.m.one("SELECT 1 FROM vf_note"))
        self.assertFalse(self.m.one("SELECT 1 FROM v11_memory WHERE body LIKE '%Maxfiy dalda%'"))
        i18n.assert_not_called()
        self.f.studio.media.answer.assert_not_called()

    async def test_ptb_group_open_debate_uses_only_volunteered_arguments(self):
        self.m.AI_RATE_CACHE.clear()
        studio = self.f.studio
        studio.media.key = "offline"
        item = {"ball": [2, 1, 2, 2, 1], "izoh": "Mantiq ravshan, ammo misol kam."}
        studio.media.answer.return_value = json.dumps({"tarafdor": item, "qarshi": item})
        (invite,) = await self.dispatch(101, "/bahs Erta turish afzal", group=True)
        join = invite["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        await self.dispatch(202, "Taklif", group=True, action=join)
        self.assertEqual(self.m.one("SELECT opponent FROM vf_debate")[0], 202)
        await self.dispatch(101, "/dalil Tongda havo salqinroq.", group=True)
        await self.dispatch(202, "/dalil Kechqurun ham salqin.", group=True)
        await self.dispatch(101, "/hukm", group=True)
        for _ in range(100):
            if any("Durang" in kw.get("text", "") for _, kw in self.request.calls):
                break
            await asyncio.sleep(0.005)
        studio.media.answer.assert_awaited_once()
        self.assertNotIn("Ali", studio.media.answer.await_args.args[1])
        self.assertFalse(self.errors)
        (verdict,) = [kw for _, kw in self.request.calls if "Durang" in kw.get("text", "")]
        self.assertEqual(verdict["chat_id"], -789)
        self.assertIn("8/10", verdict["text"])
