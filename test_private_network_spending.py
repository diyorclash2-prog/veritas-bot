import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

from ai_spending import BudgetError, LIMIT, MeteredAPI, PRIVATE_SCOPE, Spending
from astra_support import AIUnavailable


class PrivateNetworkSpendingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'spending.db'
        self.now = 1_797_000_000
        self.book = Spending(self, clock=lambda: self.now)
        self.model = 'gpt-6.2-astra'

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
        upstream.json.side_effect = [{'input_tokens': 10}, outcome]
        api = MeteredAPI(self.book, scope, upstream=upstream, model=self.model)
        return await api.json('POST', '/responses', payload={
            'model': self.model, 'input': 'Salom', 'max_output_tokens': 50,
        })

    async def test_63_private_model_settles_usage_including_dated_versions(self):
        self.model = 'gpt-6.3-astra'
        for suffix in ('', '-2026-12-10'):
            answer = {'model': self.model + suffix, 'service_tier': 'default',
                      'usage': {'input_tokens': 10, 'output_tokens': 4}}
            self.assertEqual(await self.request(PRIVATE_SCOPE, answer), answer)
        self.assertFalse(self.book.snapshot()['blocked'])
        self.assertEqual(self.book.snapshot()['reserved_usd'], 0)
        self.assertGreater(self.book.snapshot(PRIVATE_SCOPE)['task_usd'], 0)

    async def test_network_failure_keeps_full_hold_and_allows_next_private_request(self):
        with self.assertRaises(AIUnavailable):
            await self.request(PRIVATE_SCOPE, AIUnavailable('network'))
        with self.assertRaises(TimeoutError):
            await self.request(PRIVATE_SCOPE, TimeoutError())
        snapshot = self.book.snapshot()
        self.assertGreater(snapshot['reserved_usd'], 0)
        self.assertFalse(snapshot['blocked'])
        answer = {'model': self.model, 'service_tier': 'default',
                  'usage': {'input_tokens': 10, 'output_tokens': 4}}
        self.assertEqual(await self.request(PRIVATE_SCOPE, answer), answer)
        self.assertEqual(self.book.snapshot()['reserved_usd'], snapshot['reserved_usd'])
        with self.assertRaises(BudgetError):
            self.book.reserve(LIMIT, PRIVATE_SCOPE)

    async def test_repair_scope_and_inconsistent_billing_remain_blocked(self):
        with self.assertRaises(AIUnavailable):
            await self.request('repair:1', AIUnavailable('network'))
        self.assertTrue(self.book.snapshot()['blocked'])
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))

    async def test_invalid_private_usage_cannot_be_recovered_as_network_failure(self):
        with self.assertRaises(BudgetError):
            await self.request(PRIVATE_SCOPE, {'model': 'unexpected', 'service_tier': 'default'})
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.assertTrue(self.book.snapshot()['blocked'])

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
            self.assertEqual(conn.execute('SELECT state FROM ai_spending WHERE id=?',
                                          (original,)).fetchone()[0], 'reserved')

    def test_ambiguous_or_out_of_window_legacy_holds_stay_blocked(self):
        self.book.reserve(1, PRIVATE_SCOPE)
        self.legacy_block()
        self.now += 1000
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.now -= 1000
        with self.db() as conn:
            conn.execute("INSERT INTO ai_spending (id,period,scope,created,reserved) "
                         "VALUES ('other','2026-12','repair:1',?,1)", (self.now,))
        self.assertFalse(self.book.recover_private_network_hold(self.timestamp()))
        self.assertTrue(self.book.snapshot()['blocked'])
