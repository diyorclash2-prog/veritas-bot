import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from telegram import Update

import test_veritas_studio as studio_tests
from ai_spending import (
    INPUT_RATE,
    LIMIT,
    OUTPUT_RATE,
    PRIVATE_SCOPE,
    BudgetError,
    MeteredAPI,
    Spending,
)
from astra_support import AIUnavailable, api_error
from veritas_studio import register_studio


class PrivateNetworkSpendingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "spending.db"
        self.now = 1_797_000_000
        self.book = Spending(self, clock=lambda: self.now)
        self.model = "gpt-6.2-astra"

    def db(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def timestamp(self):
        return datetime.fromtimestamp(self.now, timezone.utc).isoformat()

    def legacy_block(self):
        with self.db() as conn:
            conn.execute("INSERT INTO ai_spending_meta VALUES ('blocked', '1')")

    async def request(self, scope, outcome):
        upstream = AsyncMock()
        upstream.json.side_effect = [{"input_tokens": 10}, outcome]
        api = MeteredAPI(self.book, scope, upstream=upstream, model=self.model)
        return await api.json(
            "POST",
            "/responses",
            payload={
                "model": self.model,
                "input": "Salom",
                "max_output_tokens": 50,
            },
        )

    async def test_63_private_model_settles_usage_including_dated_versions(self):
        self.model = "gpt-6.3-astra"
        for suffix in ("", "-2026-12-10"):
            answer = {
                "model": self.model + suffix,
                "service_tier": "default",
                "usage": {"input_tokens": 10, "output_tokens": 4},
            }
            self.assertEqual(await self.request(PRIVATE_SCOPE, answer), answer)
        self.assertFalse(self.book.snapshot()["blocked"])
        self.assertEqual(self.book.snapshot()["reserved_usd"], 0)
        self.assertGreater(self.book.snapshot(PRIVATE_SCOPE)["task_usd"], 0)

    async def test_network_failure_keeps_full_hold_and_allows_next_private_request(
        self,
    ):
        with self.assertRaises(AIUnavailable):
            await self.request(PRIVATE_SCOPE, AIUnavailable("network"))
        with self.assertRaises(TimeoutError):
            await self.request(PRIVATE_SCOPE, TimeoutError())
        snapshot = self.book.snapshot()
        self.assertGreater(snapshot["reserved_usd"], 0)
        self.assertFalse(snapshot["blocked"])
        answer = {
            "model": self.model,
            "service_tier": "default",
            "usage": {"input_tokens": 10, "output_tokens": 4},
        }
        self.assertEqual(await self.request(PRIVATE_SCOPE, answer), answer)
        self.assertEqual(self.book.snapshot()["reserved_usd"], snapshot["reserved_usd"])
        with self.assertRaises(BudgetError):
            self.book.reserve(LIMIT, PRIVATE_SCOPE)

    async def test_repair_scope_and_inconsistent_billing_remain_blocked(self):
        with self.assertRaises(AIUnavailable):
            await self.request("repair:1", AIUnavailable("network"))
        self.assertTrue(self.book.snapshot()["blocked"])
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))

    async def test_invalid_private_usage_cannot_be_recovered_as_network_failure(self):
        with self.assertRaises(BudgetError):
            await self.request(
                PRIVATE_SCOPE, {"model": "unexpected", "service_tier": "default"}
            )
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.assertTrue(self.book.snapshot()["blocked"])

    async def test_503_keeps_full_reservation_without_retry_or_global_block(self):
        api = AsyncMock()
        failure = api_error(
            httpx.Response(503, json={"error": {"code": "server_is_overloaded"}})
        )
        api.json.side_effect = [{"input_tokens": 42}, failure]
        client = MeteredAPI(self.book, PRIVATE_SCOPE, upstream=api, model=self.model)
        with self.assertRaises(AIUnavailable):
            await client.json(
                "POST",
                "/responses",
                payload={
                    "model": self.model,
                    "input": "Salom",
                    "max_output_tokens": 1400,
                },
            )
        self.assertEqual(api.json.await_count, 2)
        reserved = (1024 + 42) * INPUT_RATE + 1400 * OUTPUT_RATE
        self.assertFalse(self.book.snapshot()["blocked"])
        self.book.reserve(LIMIT - reserved, PRIVATE_SCOPE)
        with self.assertRaisesRegex(BudgetError, "monthly_budget"):
            self.book.reserve(1, PRIVATE_SCOPE)

    async def test_non_chat_503_and_unexpected_errors_still_require_review(self):
        for scope, status in [
            ("repair:1", 503),
            (PRIVATE_SCOPE, 400),
            (PRIVATE_SCOPE, 500),
        ]:
            with self.db() as db:
                db.execute("DELETE FROM ai_spending_meta WHERE key='blocked'")
            with self.assertRaises(AIUnavailable):
                await self.request(scope, AIUnavailable("api_error", status))
            self.assertTrue(self.book.snapshot()["blocked"])

    def test_verified_503_is_one_time_and_keeps_all_costs_across_restart(self):
        self.book.reserve(5000, PRIVATE_SCOPE)
        self.now += 600
        reserved = 1400 * OUTPUT_RATE + 1500 * INPUT_RATE
        self.book.reserve(reserved, PRIVATE_SCOPE)
        self.book.block()
        self.now += 17
        incident = self.timestamp()
        self.now += 3 * 86400
        before = self.book.snapshot()
        self.assertEqual(self.book.recover_reviewed_talk_503(incident), "applied")
        self.assertEqual(self.book.snapshot(), dict(before, blocked=False))
        self.now += 40 * 86400
        new_book = Spending(self, clock=lambda: self.now)
        new_book.reserve(LIMIT - reserved - 5000, PRIVATE_SCOPE)
        with self.assertRaisesRegex(BudgetError, "monthly_budget"):
            new_book.reserve(1, PRIVATE_SCOPE)
        self.now -= 40 * 86400
        new_book.block()
        self.assertEqual(
            new_book.recover_reviewed_talk_503(incident), "already_applied"
        )
        self.assertTrue(new_book.snapshot()["blocked"])

    def test_reviewed_503_refuses_ambiguous_or_unrelated_holds(self):
        cost = 1400 * OUTPUT_RATE + 1600 * INPUT_RATE
        for scope, amount, elapsed, duplicate in [
            ("repair:1", cost, 1, False),
            (PRIVATE_SCOPE, cost + 1, 1, False),
            (PRIVATE_SCOPE, 42, 1, False),
            (PRIVATE_SCOPE, cost, 96, False),
            (PRIVATE_SCOPE, cost, -1, False),
            (PRIVATE_SCOPE, cost, 2, True),
        ]:
            with self.subTest(
                scope=scope, amount=amount, elapsed=elapsed, duplicate=duplicate
            ):
                with self.db() as db:
                    db.execute("DELETE FROM ai_spending")
                    db.execute("DELETE FROM ai_spending_meta WHERE key='blocked'")
                self.book.reserve(amount, scope)
                if duplicate:
                    self.book.reserve(amount, scope)
                self.book.block()
                self.now += elapsed
                incident = self.timestamp()
                self.now += 300
                before = self.book.snapshot()
                self.assertNotEqual(
                    self.book.recover_reviewed_talk_503(incident), "applied"
                )
                self.assertEqual(self.book.snapshot(), before)

    def test_reviewed_503_refuses_stale_time_and_subsequent_activity(self):
        for when in (
            "2026-01-01T00:00:00Z",
            "2037-12-31T00:00:00Z",
            "2026-02-01",
            "bad",
        ):
            with self.assertRaises(ValueError):
                self.book.recover_reviewed_talk_503(when)
        self.book.reserve(1400 * OUTPUT_RATE + 1025 * INPUT_RATE, PRIVATE_SCOPE)
        incident = self.timestamp()
        self.now += 120
        self.book.settle(self.book.reserve(10, PRIVATE_SCOPE), 10)
        self.book.block()
        self.assertEqual(self.book.recover_reviewed_talk_503(incident), "superseded")
        self.assertTrue(self.book.snapshot()["blocked"])

    def test_confirmed_legacy_hold_reopens_once_and_remains_reserved_next_month(self):
        original = self.book.reserve(LIMIT - 100, PRIVATE_SCOPE)
        self.legacy_block()
        self.now += 90
        incident = self.timestamp()
        self.assertTrue(self.book.recover_private_network_hold(incident))
        self.assertFalse(self.book.recover_private_network_hold(incident))
        self.now += 40 * 86400
        reopened = Spending(self, clock=lambda: self.now)
        with self.assertRaises(BudgetError):
            reopened.reserve(101, PRIVATE_SCOPE)
        reopened.reserve(100, PRIVATE_SCOPE)
        with self.db() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT state FROM ai_spending WHERE id=?", (original,)
                ).fetchone()[0],
                "reserved",
            )

    def test_ambiguous_or_out_of_window_legacy_holds_stay_blocked(self):
        self.book.reserve(1, PRIVATE_SCOPE)
        self.legacy_block()
        self.now += 1000
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.now -= 1000
        with self.db() as conn:
            conn.execute(
                "INSERT INTO ai_spending (id,period,scope,created,reserved) "
                "VALUES ('other','2026-12','repair:1',?,1)",
                (self.now,),
            )
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.assertTrue(self.book.snapshot()["blocked"])


class StudioRecovery(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = studio_tests.Dispatch.asyncSetUp
    asyncTearDown = studio_tests.Dispatch.asyncTearDown
    studio = studio_tests.Dispatch.studio
    settle = studio_tests.Dispatch.settle

    async def test_group_reply_after_verified_503_and_restart(self):
        bot = self.bot_module
        bot.execute(
            "INSERT INTO ai_group_subscriptions VALUES(?,?,?,?,?)",
            (-1212, 101, 2200000000, "test", 1),
        )
        media = self.studio.media
        media.key = "offline"
        book = media.spending
        book.reserve(1400 * OUTPUT_RATE + 1600 * INPUT_RATE, PRIVATE_SCOPE)
        book.block()
        reserve = book.snapshot()["reserved_usd"]
        when = datetime.fromtimestamp(book.clock(), timezone.utc).isoformat()
        with patch.dict(os.environ, {"VERITAS_STUDIO_REVIEWED_503_AT": when}):
            register_studio(Mock(bot_data={}, job_queue=None), vars(bot))
        self.assertFalse(book.snapshot()["blocked"])
        transport = AsyncMock()
        media.model.upstream = transport
        transport.json.side_effect = [
            {"input_tokens": 75},
            AIUnavailable("api_error", 503),
            {"input_tokens": 75},
            {
                "model": media.model.model,
                "status": "completed",
                "service_tier": "default",
                "usage": {"input_tokens": 75, "output_tokens": 9},
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Yaxshi!"}],
                    }
                ],
            },
        ]
        chat = {"id": -1212, "type": "supergroup", "title": "Offline"}
        reply = {
            "message_id": 11,
            "date": 1,
            "chat": chat,
            "text": "Labbay",
            "from": {"id": self.app.bot.id, "first_name": "Bot", "is_bot": True},
        }
        for n, expected in enumerate(("vaqtincha", "Yaxshi!"), 12):
            bot.AI_RATE_CACHE.clear()
            current = {
                "message_id": n,
                "date": 2,
                "chat": chat,
                "text": "Qonday?",
                "from": {"id": 202, "first_name": "Test", "is_bot": False},
                "reply_to_message": reply,
            }
            update = Update.de_json({"message": current, "update_id": n}, self.app.bot)
            start = len(self.request.calls)
            with (
                patch.object(bot, "protected", AsyncMock(return_value=True)),
                patch.object(bot, "can_manage", AsyncMock(return_value=False)),
            ):
                await self.app.process_update(update)
                await self.settle()
            answers = [
                d["text"] for e, d in self.request.calls[start:] if e == "sendMessage"
            ]
            self.assertEqual(len(answers), 1)
            self.assertIn(expected, answers[0])
        self.assertGreater(book.snapshot()["reserved_usd"], reserve)
        self.assertFalse(book.snapshot()["blocked"])
        self.assertEqual(transport.json.await_count, 4)
