"""Respond only to the configured private Telegram conversation."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import io
import json
import logging
import os
import re
import time

LOG = logging.getLogger(__name__)
FRESH_SECONDS = 180
STOP_TOOL = {
    "type": "function", "name": "private_chat_action",
    "description": "Pause this DM on an explicit stop request, or stay silent on personal and delegated requests.",
    "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["pause", "silent"]}},
                   "required": ["action"], "additionalProperties": False}, "strict": True,
}
DM_RULES = """
This is the owner's personal Telegram chat with the authorized peer. You speak as the assistant Sakranum.
Never speak as Diyor or invent his feelings, decisions, availability or promises.
For a personal message addressed to the owner choose private_chat_action silent.
For a request to stop this private correspondence choose pause, send no reply.
Stopping a game or cancelling one task is not a request to pause the conversation.
For tasks requiring external accounts, device control, live browsing or actions outside this chat, choose silent
so the separate hourly assistant can handle the request. Never promise that a task has been performed.
For ordinary questions answer briefly in Uzbek. For a file request send the requested file with make_file.
Choose a single response: one short text, one file or one private_chat_action.
"""


def explicit_stop(text):
    text = text.translate(str.maketrans('', '', "'‘’ʻʼ`"))
    words = ' '.join(re.sub(r"[^\w\s]", '', text.casefold()).split())
    return words in {'boshqa yozma', 'boshqa yozmang', 'menga yozma', 'menga yozmang',
                     'menga boshqa yozma', 'menga boshqa yozmang', 'yozishni toxtat',
                     'yozishmani toxtat', 'yozishmani toxtating', 'stop messaging me'}


def register_dm(app, ns, ids, api, model, rules, file_tool, render_file):
    owner = os.getenv('SAKRANUM_DM_OWNER', '').strip().lstrip('@').casefold()
    username = os.getenv('SAKRANUM_DM_PEER', '').strip().lstrip('@')
    if not owner or not username or not app.job_queue:
        return
    from telethon import TelegramClient, errors
    from telethon.sessions import StringSession

    client = None
    peer = None
    retry_at = 0.0
    initialized = False
    with closing(ns['db']()) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS sakranum_dm_state '
                     '(uid INTEGER PRIMARY KEY, last_id INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0)')
    async def open_peer():
        nonlocal client, peer
        if client is None:
            client = TelegramClient(StringSession(ns['TG_SESSION']), ns['TG_API_ID'], ns['TG_API_HASH'],
                                    receive_updates=False, flood_sleep_threshold=0, request_retries=1)
        if not client.is_connected():
            await client.connect()
            peer = None
        if peer is None:
            me = await client.get_me()
            if (not me or me.bot or (me.username or '').casefold() != owner
                    or me.id not in ns['SUPER_OWNERS']):
                raise PermissionError('owner_mismatch')
            candidate = await client.get_input_entity(username)
            if getattr(candidate, 'user_id', None) not in ids:
                raise PermissionError('peer_mismatch')
            peer = candidate
        return peer

    def advance(uid, mid, pause=False):
        with closing(ns['db']()) as conn, conn:
            row = conn.execute('UPDATE sakranum_dm_state SET last_id=?, paused=? '
                               'WHERE uid=? AND last_id<? AND paused=0', (mid, int(pause), uid, mid))
            return row.rowcount == 1

    async def check(ctx):
        nonlocal retry_at, initialized
        if time.monotonic() < retry_at:
            return
        try:
            target = await open_peer()
            uid = target.user_id
            with closing(ns['db']()) as conn:
                row = conn.execute('SELECT last_id,paused FROM sakranum_dm_state WHERE uid=?', (uid,)).fetchone()
            if row and row[1]:
                return
            recent = await client.get_messages(target, limit=16)
            if not recent:
                return
            newest = recent[0]
            if not row:
                # An existing conversation starts at the current position, without replaying old messages.
                with closing(ns['db']()) as conn, conn:
                    conn.execute('INSERT OR IGNORE INTO sakranum_dm_state(uid,last_id) VALUES(?,?)', (uid,newest.id))
                LOG.info('SAKRANUM_DM ready; baseline saved')
                initialized = True
                return
            if not initialized:
                LOG.info('SAKRANUM_DM ready; cursor restored')
                initialized = True
            if newest.id <= row[0]:
                return
            pending = [m for m in reversed(recent) if m.id > row[0] and not m.out and m.sender_id == uid]
            if any(explicit_stop(m.raw_text or '') for m in pending):
                advance(uid, newest.id, True)
                return
            if (not pending or newest.out or newest.sender_id != uid or
                    (datetime.now(timezone.utc) - newest.date).total_seconds() >= FRESH_SECONDS):
                advance(uid, newest.id)
                return
            last_sent = max((m.id for m in recent if m.out), default=0)
            pending = [m for m in pending if m.id > last_sent]
            # Leave attachments for the hourly assistant, which can inspect and deliver them.
            if any(m.media or not m.raw_text for m in pending):
                advance(uid, newest.id)
                return
            context = []
            for m in reversed(recent):
                if not m.raw_text:
                    continue
                if not m.out and m.sender_id == uid:
                    context.append({'role':'user', 'content':m.raw_text[:4000]})
                elif m.out and m.raw_text.startswith('Sakranum · '):
                    context.append({'role':'assistant', 'content':m.raw_text[:4000]})
            result = await api.json('POST', '/responses', payload={
                'model': model, 'reasoning': {'effort':'xhigh'}, 'instructions': rules + DM_RULES,
                'input': context, 'tools': [file_tool, STOP_TOOL], 'parallel_tool_calls': False,
                'max_output_tokens': 8000,
            })
            if result.get('status') != 'completed':
                advance(uid,newest.id)
                return
            items = result.get('output', [])
            call = next((item for item in items if item.get('type') == 'function_call'), None)
            if call and call['name'] == 'private_chat_action':
                advance(uid, newest.id, json.loads(call['arguments'])['action'] == 'pause')
                return
            file = None
            if call and call['name'] == 'make_file':
                name, data = await asyncio.to_thread(render_file, call['arguments'])
                file = io.BytesIO(data)
                file.name = name
            reply = '\n'.join(part['text'] for item in items for part in item.get('content', [])
                              if part.get('type') == 'output_text' and part.get('text')).strip()
            # File delivery and long messages can be completed by the hourly worker if needed.
            latest = await client.get_messages(target, limit=1)
            if (not latest or latest[0].id != newest.id or
                    (datetime.now(timezone.utc) - newest.date).total_seconds() >= FRESH_SECONDS):
                return
            if not advance(uid, newest.id):
                return
            if file:
                await client.send_file(target, file, caption='Sakranum · Tayyor.', reply_to=newest.id)
            elif reply and len(reply.encode('utf-16-le')) <= 7900:
                await client.send_message(target, 'Sakranum · ' + reply, reply_to=newest.id,
                                          parse_mode=None, link_preview=False)
        except errors.FloodWaitError as exc:
            retry_at = time.monotonic() + max(30, exc.seconds + 1)
        except Exception as exc:
            retry_at = time.monotonic() + 120
            reason = str(exc) if isinstance(exc, PermissionError) else type(exc).__name__
            LOG.warning('SAKRANUM_DM unavailable: %s', reason)

    app.job_queue.run_repeating(check, interval=20, first=5, name='sakranum-private-dm',
                                job_kwargs={'max_instances': 1, 'coalesce': True, 'misfire_grace_time': 10})
