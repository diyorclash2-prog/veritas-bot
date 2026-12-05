"""Respond only to the configured private Telegram conversation."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from telegram import ReplyParameters
from telegram.ext import (ApplicationHandlerStop, BusinessConnectionHandler,
                          BusinessMessagesDeletedHandler, MessageHandler, filters)
import json
import logging
import os
import re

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
    username = os.getenv('SAKRANUM_DM_PEER', '').strip().lstrip('@').casefold()
    if not owner or not username or not app.job_queue:
        return
    with closing(ns['db']()) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS sakranum_business_chat '
                     '(cid TEXT, uid INTEGER, last_id INTEGER, pending INTEGER, paused INTEGER DEFAULT 0, '
                     'PRIMARY KEY(cid, uid))')
        conn.execute('CREATE TABLE IF NOT EXISTS sakranum_business_turn '
                     '(cid TEXT, uid INTEGER, mid INTEGER, question TEXT, answer TEXT, PRIMARY KEY(cid,uid,mid))')

    def authorized(link):
        return (link.is_enabled and (link.user.username or '').casefold() == owner
                and link.rights and link.rights.can_reply)

    async def connection_changed(update, ctx):
        link = update.business_connection
        if (link.user.username or '').casefold() == owner:
            LOG.info('SAKRANUM_BUSINESS connection reply_enabled=%s', bool(authorized(link)))
        raise ApplicationHandlerStop

    def fresh(msg):
        return (datetime.now(timezone.utc) - msg.date).total_seconds() < FRESH_SECONDS

    def finish(msg, pause=False):
        with closing(ns['db']()) as conn, conn:
            return conn.execute('UPDATE sakranum_business_chat SET pending=0,paused=? '
                                'WHERE cid=? AND uid=? AND last_id=? AND pending=1 AND paused=0',
                                (int(pause),msg.business_connection_id,msg.chat.id,msg.message_id)).rowcount == 1

    async def deliver(ctx):
        msg = ctx.job.data
        cid, uid, mid = msg.business_connection_id, msg.chat.id, msg.message_id
        key = (cid, uid)
        with closing(ns['db']()) as conn:
            pending = conn.execute('SELECT last_id,pending,paused FROM sakranum_business_chat '
                                   'WHERE cid=? AND uid=?', key).fetchone()
            history = conn.execute('SELECT question,answer FROM sakranum_business_turn '
                                   'WHERE cid=? AND uid=? ORDER BY mid DESC LIMIT 8', key).fetchall()
        if not pending or tuple(pending) != (mid, 1, 0) or not fresh(msg):
            return
        context = []
        for question, answer in reversed(history):
            context.extend([{'role':'user','content':question}, {'role':'assistant','content':answer}])
        context.append({'role':'user','content':msg.text})
        try:
            result = await api.json('POST','/responses',payload={
                'model':model, 'reasoning':{'effort':'xhigh'}, 'instructions':rules+DM_RULES,
                'input':context, 'tools':[file_tool,STOP_TOOL], 'parallel_tool_calls':False,
                'max_output_tokens':8000,
            })
            if result.get('status') != 'completed':
                return
            items = result.get('output', [])
            call = next((item for item in items if item.get('type') == 'function_call'),None)
            if call and call['name'] == 'private_chat_action':
                finish(msg, pause=json.loads(call['arguments'])['action'] == 'pause')
                return
            file = None
            if call and call['name'] == 'make_file':
                file = await asyncio.to_thread(render_file,call['arguments'])
            reply = '\n'.join(part['text'] for item in items for part in item.get('content', [])
                              if part.get('type') == 'output_text' and part.get('text')).strip()
            if not file and (not reply or len(reply.encode('utf-16-le')) > 7900):
                return
            link = await ctx.bot.get_business_connection(cid)
            if not authorized(link) or not fresh(msg) or not finish(msg):
                return
            dest = dict(chat_id=uid,business_connection_id=cid,reply_parameters=ReplyParameters(message_id=mid))
            if file:
                name,data = file
                await ctx.bot.send_document(**dest,document=data,filename=name,caption='Sakranum · Tayyor.')
            else:
                await ctx.bot.send_message(**dest,text='Sakranum · '+reply,parse_mode=None)
            with closing(ns['db']()) as conn, conn:
                conn.execute('INSERT OR REPLACE INTO sakranum_business_turn VALUES(?,?,?,?,?)',
                             (*key,mid,msg.text[:3500],(file[0] if file else reply)[:3500]))
                conn.execute('DELETE FROM sakranum_business_turn WHERE cid=? AND uid=? AND mid NOT IN '
                             '(SELECT mid FROM sakranum_business_turn WHERE cid=? AND uid=? ORDER BY mid DESC LIMIT 8)',
                             key+key)
        except Exception as exc:
            LOG.warning('SAKRANUM_BUSINESS reply deferred: %s',type(exc).__name__)

    async def received(update,ctx):
        msg = update.business_message or update.edited_business_message
        if not msg or msg.chat.type != 'private' or msg.chat.id not in ids:
            raise ApplicationHandlerStop
        if (msg.chat.username or '').casefold() != username:
            raise ApplicationHandlerStop
        cid, uid, mid = msg.business_connection_id, msg.chat.id, msg.message_id
        link = await ctx.bot.get_business_connection(cid)
        if not authorized(link):
            raise ApplicationHandlerStop
        incoming = msg.from_user and msg.from_user.id == uid and not msg.sender_business_bot
        stop = bool(incoming and explicit_stop(msg.text or ''))
        wait = bool(incoming and not stop and msg.text and fresh(msg))
        if update.edited_business_message:
            # A job still holding the original wording must not reply after an edit.
            with closing(ns['db']()) as conn, conn:
                conn.execute('UPDATE sakranum_business_chat SET pending=0,paused=MAX(paused,?) '
                             'WHERE cid=? AND uid=? AND last_id=?', (int(stop),cid,uid,mid))
            raise ApplicationHandlerStop
        with closing(ns['db']()) as conn, conn:
            added = conn.execute('INSERT INTO sakranum_business_chat VALUES(?,?,?,?,?) '
                                 'ON CONFLICT(cid,uid) DO UPDATE SET last_id=excluded.last_id,'
                                 'pending=excluded.pending,paused=MAX(paused,excluded.paused) '
                                 'WHERE excluded.last_id>last_id AND paused=0',
                                 (cid,uid,mid,int(wait),int(stop))).rowcount
        if wait and added:
            ctx.job_queue.run_once(deliver,when=2,data=msg)
        raise ApplicationHandlerStop

    async def check_mode(ctx):
        bot = await ctx.bot.get_me()
        LOG.info('SAKRANUM_BUSINESS listener ready; telegram_mode=%s',bool(bot.can_connect_to_business))

    async def deleted(update,ctx):
        change = update.deleted_business_messages
        if change.chat.id in ids:
            with closing(ns['db']()) as conn, conn:
                conn.executemany('UPDATE sakranum_business_chat SET pending=0 '
                                 'WHERE cid=? AND uid=? AND last_id=?',
                                 [(change.business_connection_id,change.chat.id,mid) for mid in change.message_ids])
        raise ApplicationHandlerStop

    app.add_handler(BusinessConnectionHandler(connection_changed),group=-1000)
    app.add_handler(BusinessMessagesDeletedHandler(deleted),group=-1000)
    app.add_handler(MessageHandler(filters.UpdateType.BUSINESS_MESSAGES,received),group=-1000)
    app.job_queue.run_once(check_mode,when=4)
