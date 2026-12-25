"""Durable reservations for this service's model calls, not an OpenAI invoice.

No request is sent without an atomic reservation. Unknown outcomes keep their
reservation across restarts/month boundaries. All amounts are integer nanodollars.
"""
from __future__ import annotations
import asyncio
from datetime import datetime
import json
import time
import uuid
from zoneinfo import ZoneInfo

from astra_support import AIUnavailable, ASTRA, CHAT_ASTRA, OpenAITransport

UNIT = 1_000_000_000
LIMIT = 60 * UNIT
TZ = ZoneInfo('America/New_York')
# Standard, short-context Astra prices checked 2026-11-17. Treat ALL input as
# the most expensive 30-minute cache write; actual invoices can be lower.
INPUT_RATE = 12_500  # $12.50 / million, in nanodollars/token
OUTPUT_RATE = 50_000
MAX_INPUT = 200_000
MAX_OUTPUT = 8_000
GENERATION_TIMEOUT = 95
PRIVATE_SCOPE = 'private_assistant'
# The existing $12.50/$50 ceilings also cover 6.3 Standard with default cache
# retention ($10/$40 per million). MAX_INPUT stays below the 272k threshold.
PRIVATE_MODELS = frozenset({'gpt-6.2-astra', CHAT_ASTRA})


class BudgetError(AIUnavailable):
    def __init__(self, code='monthly_budget'):
        super().__init__(code)

    @property
    def user_message(self):
        return {
            'monthly_budget': 'Oylik $60 AI sarf chegarasida bu so‘rovga mablag‘ yetmaydi. Yangi pullik so‘rov yuborilmadi.',
            'budget_uncertain': 'Oldingi AI so‘rovi xarajati tasdiqlanmadi. Ortiqcha sarf bo‘lmasligi uchun yangi pullik so‘rovlar to‘xtatildi.',
            'budget_rollover': 'Hisob oyi almashmoqda. Bir necha daqiqadan keyin qayta yuboring.',
            'budget_pricing': 'AI narxi yoki hisob formati tekshiruvni talab qiladi. Yangi pullik so‘rov yuborilmadi.',
        }.get(self.code, 'AI sarf nazorati so‘rovni to‘xtatdi.')


def period(stamp):
    now = datetime.fromtimestamp(stamp, TZ)
    year, month = (now.year+1, 1) if now.month == 12 else (now.year, now.month+1)
    return now.strftime('%Y-%m'), datetime(year, month, 1, tzinfo=TZ).timestamp()


class Spending:
    def __init__(self, database, *, clock=time.time):
        self.database, self.clock = database, clock
        with database.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS ai_spending (
                    id TEXT PRIMARY KEY, period TEXT NOT NULL, scope TEXT NOT NULL,
                    created INTEGER NOT NULL, reserved INTEGER NOT NULL,
                    charged INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'reserved');
                CREATE TABLE IF NOT EXISTS ai_spending_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL);
            ''')
            db.execute("INSERT OR IGNORE INTO ai_spending_meta VALUES('started',?)", (str(int(clock())),))

    def reserve(self, amount, scope):
        if type(amount) is not int or not 0 < amount <= LIMIT:
            raise BudgetError()
        now = self.clock()
        month, end = period(now)
        if end-now < 120: raise BudgetError('budget_rollover')
        with self.database.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM ai_spending_meta WHERE key='blocked'").fetchone():
                raise BudgetError('budget_uncertain')
            used = db.execute("SELECT COALESCE(SUM(CASE WHEN state='reserved' THEN reserved ELSE charged END),0) "
                              "FROM ai_spending WHERE period=? OR state='reserved'", (month,)).fetchone()[0]
            if used+amount > LIMIT: raise BudgetError()
            ident = uuid.uuid4().hex
            db.execute('INSERT INTO ai_spending(id,period,scope,created,reserved) VALUES(?,?,?,?,?)',
                       (ident, month, str(scope)[:80], int(now), amount))
        return ident

    def block(self):
        with self.database.db() as db:
            db.execute("INSERT OR REPLACE INTO ai_spending_meta VALUES('blocked','review')")

    def recover_private_network_hold(self, failure_time):
        """Unlock only a legacy hold correlated with an operator-verified network error."""
        failed = datetime.fromisoformat(failure_time.replace('Z', '+00:00'))
        if failed.utcoffset() is None or failed.timestamp() > self.clock():
            raise ValueError('Expected a past timestamp with a timezone')
        with self.database.db() as db:
            db.execute('BEGIN IMMEDIATE')
            flag = db.execute("SELECT value FROM ai_spending_meta WHERE key='blocked'").fetchone()
            if not flag or flag[0] != '1':
                return False
            pending = db.execute(
                "SELECT scope, created FROM ai_spending WHERE state='reserved' LIMIT 2"
            ).fetchall()
            if len(pending) != 1 or pending[0]['scope'] != PRIVATE_SCOPE:
                return False
            # created is truncated to whole seconds. Only match the original call window.
            age = failed.timestamp() - pending[0]['created']
            if not 0 <= age < GENERATION_TIMEOUT + 1:
                return False
            # Keep the entire reservation outstanding, including after a month change.
            db.execute("DELETE FROM ai_spending_meta WHERE key='blocked' AND value='1'")
            return True

    def recover_reviewed_talk_503(self, failure_time):
        """Match one logged Studio 503 to a pending talk call. Never release money."""
        failure = datetime.fromisoformat(failure_time.replace('Z', '+00:00'))
        if failure.utcoffset() is None or not 0 <= self.clock() - failure.timestamp() <= 7 * 86400:
            raise ValueError('Expected a recent, verified UTC incident time')
        stamp = int(failure.timestamp())
        marker = f'reviewed_talk_503:{stamp}'
        with self.database.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM ai_spending_meta WHERE key=?', (marker,)).fetchone():
                return 'already_applied'
            flag = db.execute("SELECT value FROM ai_spending_meta WHERE key='blocked'").fetchone()
            if not flag or flag[0] != 'review':
                return 'no_matching_hold'
            # The previous version stored no HTTP status. Only an operator-verified
            # talk failure can be matched. Reject ambiguous or superseded incidents.
            pending = db.execute("""
                SELECT id,scope,created,reserved,charged,period FROM ai_spending
                WHERE state='reserved' AND created>=? LIMIT 2
            """, (stamp - GENERATION_TIMEOUT,)).fetchall()
            if len(pending) != 1:
                return 'no_unique_reservation'
            row = pending[0]
            age = failure.timestamp() - row['created']
            if (row['scope'] != PRIVATE_SCOPE or row['charged'] != 0
                    or not 0 <= age < GENERATION_TIMEOUT + 1
                    or row['period'] != period(row['created'])[0]):
                return 'reservation_mismatch'
            # Studio talk uses a 1,400-token output bound and 1,024-token input margin.
            bound, remainder = divmod(row['reserved'] - 1400 * OUTPUT_RATE, INPUT_RATE)
            if remainder or not 1024 <= bound <= MAX_INPUT:
                return 'amount_mismatch'
            if db.execute('SELECT 1 FROM ai_spending WHERE created>? LIMIT 1', (stamp,)).fetchone():
                return 'superseded'
            db.execute('INSERT INTO ai_spending_meta(key,value) VALUES(?,?)', (marker, row['id']))
            db.execute("DELETE FROM ai_spending_meta WHERE key='blocked' AND value='review'")
            return 'applied'

    def settle(self, ident, charge):
        with self.database.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM ai_spending WHERE id=?', (ident,)).fetchone()
            if not row or row['state'] != 'reserved': raise ValueError('Unknown reservation')
            if type(charge) is not int or not 0 <= charge <= row['reserved']:
                db.execute("INSERT OR REPLACE INTO ai_spending_meta VALUES('blocked','review')")
                invalid = True
            else:
                db.execute("UPDATE ai_spending SET charged=?,state='settled' WHERE id=?", (charge,ident))
                invalid = False
        if invalid: raise BudgetError('budget_uncertain')

    def snapshot(self, scope=None):
        month, _ = period(self.clock())
        with self.database.db() as db:
            rows = db.execute("SELECT * FROM ai_spending WHERE period=? OR state='reserved'", (month,)).fetchall()
            started = db.execute("SELECT value FROM ai_spending_meta WHERE key='started'").fetchone()[0]
            blocked = bool(db.execute("SELECT 1 FROM ai_spending_meta WHERE key='blocked'").fetchone())
            task = db.execute("SELECT COALESCE(SUM(CASE WHEN state='reserved' THEN reserved ELSE charged END),0) "
                              "FROM ai_spending WHERE scope=?", (scope,)).fetchone()[0] if scope else None
        charged = sum(r['charged'] for r in rows if r['state']=='settled')
        reserved = sum(r['reserved'] for r in rows if r['state']=='reserved')
        return {'period':month, 'limit_usd':60, 'accounted_usd':charged/UNIT,
                'reserved_usd':reserved/UNIT, 'remaining_usd':max(0,LIMIT-charged-reserved)/UNIT,
                'task_usd':task/UNIT if task is not None else None,
                'blocked':blocked, 'started':int(started), 'basis':'conservative_model_cost'}


class MeteredAPI(OpenAITransport):
    def __init__(self, spending, scope, *, upstream=None, model=ASTRA):
        if model != ASTRA and model not in PRIVATE_MODELS:
            raise ValueError("Unpriced model")
        self.model = model
        self.spending, self.scope = spending, scope
        self.upstream = upstream or OpenAITransport()

    async def json(self, method, path, *, payload=None, **kwargs):
        if method != 'POST' or path != '/responses' or kwargs:
            raise BudgetError('budget_pricing')
        # No hosted tools, uploads, cache retention upgrades, background jobs or
        # unknown models can bypass the model-only accounting policy.
        allowed = {'model','input','instructions','tools','tool_choice','parallel_tool_calls',
                   'reasoning','include','max_output_tokens','store','service_tier'}
        if (not isinstance(payload,dict) or set(payload)-allowed or payload.get('model') != self.model
                or len(json.dumps(payload)) > (12_000_000 if self.model in PRIVATE_MODELS else 900_000)
                or any(t.get('type')!='function' for t in payload.get('tools',[]))):
            raise BudgetError('budget_pricing')
        output = payload.get('max_output_tokens',MAX_OUTPUT)
        if type(output) is not int or not 1 <= output <= MAX_OUTPUT:
            raise BudgetError('budget_pricing')
        count_fields = {'model','input','instructions','tools','tool_choice','parallel_tool_calls','reasoning'}
        counted = await self.upstream.json('POST','/responses/input_tokens',
            payload={k:v for k,v in payload.items() if k in count_fields})
        n = counted.get('input_tokens')
        if type(n) is not int or not 0 <= n <= MAX_INPUT: raise BudgetError('budget_pricing')
        # Small protocol/tokenizer margin; cap input below long-context pricing.
        bound = min(MAX_INPUT, n+1024)
        reserved = bound*INPUT_RATE + output*OUTPUT_RATE
        ident = self.spending.reserve(reserved,self.scope)
        request = {**payload,'service_tier':'default','store':False,'max_output_tokens':output}
        try:
            data = await asyncio.wait_for(self.upstream.json('POST','/responses',payload=request),timeout=GENERATION_TIMEOUT)
            usage = data.get('usage') or {}
            incoming, outgoing = usage.get('input_tokens'), usage.get('output_tokens')
            actual_model = data.get('model') or ''
            model_matches = actual_model == self.model or (
                self.model in PRIVATE_MODELS and actual_model.startswith(self.model + '-20'))
            if (not model_matches or data.get('service_tier') != 'default'
                    or type(incoming) is not int or not 0 <= incoming <= bound
                    or type(outgoing) is not int or not 0 <= outgoing <= output):
                raise BudgetError('budget_uncertain')
            self.spending.settle(ident,incoming*INPUT_RATE+outgoing*OUTPUT_RATE)
        except AIUnavailable as exc:
            if exc.code in {'authentication','permission','quota','rate_limit','model_not_found'}:
                # Explicit pre-generation rejection: no inference ran. Funding
                # or fixing the key should not require erasing an unknown bill.
                self.spending.settle(ident,0)
            elif self.scope == PRIVATE_SCOPE and (
                    exc.code == 'network' or (exc.code == 'api_error' and exc.status == 503)):
                # Keep the entire reservation against this and future months.
                # No retry, refund or permanent outage for other conversations.
                pass
            else:
                self.spending.block()
            raise
        except asyncio.TimeoutError:
            if self.scope != PRIVATE_SCOPE:
                self.spending.block()
            # Generation may have been billed. The full reservation remains outstanding.
            raise
        except BaseException:
            self.spending.block()
            raise
        return data
