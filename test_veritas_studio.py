import asyncio
import io
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch, Mock

from PIL import Image
from pptx import Presentation
from telegram import Update
import test_bot_navigation_learning as existing
from studio_deck import parse_plan, render_deck, slide_count
from studio_media import IMAGE_OFF, for_vision, visual, Media, UserHint
from veritas_studio import select, natural, prompt_missing


class StudioTests(unittest.TestCase):
    def test_real_language(self):
        for prompt,kind in [('Bahor haqida slayt yasabber','deck'),('5ta slayd kerak','deck'),
                            ('Oq quyonni chizibber','image'),('Oy rasmini chiz','image'),
                            ('Gul suratini yarat','image'),('Ovozli xabar yubor','talk'),
                            ('Ovozda aytib ber','talk'),('Chatda nima bo‘ldi?','chat'),
                            ('rasm chizma',None),('Bu rasmda kim?',None),
                            ('Menga slayd kerak emas',None),('Rasmiy xat yozib ber',None),('Nima uchun oy yorug‘? Ovozli ayt','talk')]:
            self.assertEqual(natural(prompt),kind,prompt)
        self.assertTrue(prompt_missing('Menga 5ta slayd kerak'))
        self.assertFalse(prompt_missing('Yer haqida 3 ta slayd'))

    def test_group_addressing_and_admin(self):
        bot = NS(id=123, username='test_bot')
        msg = NS(chat=NS(type='supergroup'), from_user=NS(is_bot=False), sender_chat=None,
                 reply_to_message=None, voice=None,caption=None, sticker=None, photo=None, document=None)
        for text, expected in [('Rasm chiz',None),('Veritas, Oy haqida slayd tayyorla','deck'),
                               ('@test_bot salom','talk'),('/rasm@test_bot Oy','image'),
                               ('/ovoz@other_bot savol',None),('Veritas ban qil',None),
                               ('Veritas yukla',None),('*aixotira off',None)]:
            msg.text=text
            self.assertEqual((select(msg,bot) or (None,))[0],expected,text)
        msg.reply_to_message=NS(from_user=bot,sticker=None,photo=None,voice=None,document=None)
        msg.text='Dengiz chiz'
        self.assertEqual(select(msg,bot)[0],'image')
        msg.from_user.is_bot=True
        self.assertIsNone(select(msg,bot))

    def test_deck(self):
        for t,n in [('7 ta slayd',7),('Slayt: 3',3),('Quyosh 5ta slayt yasab ber',5),
                    ('Tarix 12 betlik slayd',12),('Suv haqida',7)]:
            self.assertEqual(slide_count(t),n)
        with self.assertRaises(ValueError): slide_count('21 ta slayd')
        with self.assertRaises(ValueError): parse_plan('[]',2)
        plan = [{'title':f'Sahifa {n}', 'idea':'Misol', 'points':['Bir','Ikki','Uch']} for n in range(5)]
        raw=render_deck(parse_plan(json.dumps(plan),5))
        deck=Presentation(io.BytesIO(raw))
        self.assertEqual(len(deck.slides),5)
        for n,slide in enumerate(deck.slides):
            self.assertIn('Sahifa '+str(n),[s.text for s in slide.shapes if s.has_text_frame])

    def test_webp_sticker_normalizes_to_jpeg(self):
        out=io.BytesIO()
        Image.new('RGBA',(512,512),'#88007780').save(out,'WEBP')
        self.assertTrue(for_vision(out.getvalue()).startswith('data:image/jpeg;base64,/9j'))


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_video_sticker_only_uses_preview(self):
        sticker=NS(is_animated=False,is_video=True,emoji='👍',set_name='emo',thumbnail=None)
        label,photo=await visual(NS(sticker=sticker))
        self.assertIn('👍',label)
        self.assertIsNone(photo)
        sticker.thumbnail=object()
        with patch('studio_media.download',new_callable=AsyncMock) as download, patch('studio_media.for_vision',return_value='jpeg'):
            label,photo=await visual(NS(sticker=sticker))
            self.assertEqual(photo,'jpeg')
            self.assertIs(download.await_args.args[0],sticker.thumbnail)
            self.assertIn('kadr',label)

    async def test_long_voice_is_rejected_before_download(self):
        media=Media('fake',Mock())
        with self.assertRaises(UserHint):
            await media.transcribe(NS(duration=121))
        media.spending.reserve.assert_not_called()


class Dispatch(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = existing.DispatchTests.asyncSetUp
    asyncTearDown = existing.DispatchTests.asyncTearDown
    send = existing.DispatchTests.send

    @property
    def studio(self):
        return self.app.bot_data['studio']

    async def settle(self):
        for _ in range(100):
            if not self.studio.busy:
                break
            await asyncio.sleep(.005)
        self.assertFalse(self.studio.busy)
        self.assertFalse(self.errors)

    async def test_private_menu_and_subscription(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='offline'
        calls=await self.send('/studio')
        self.assertEqual([e for e,d in calls],['sendMessage'])
        self.assertNotIn("studio:image", str(calls[0][1]["reply_markup"]))
        self.assertIn("studio:voice", str(calls[0][1]["reply_markup"]))
        self.studio.media.image = AsyncMock()
        self.studio.media.answer = AsyncMock()
        calls = await self.send(callback='studio:image')
        self.assertEqual(calls[0][1]["text"], IMAGE_OFF)
        self.assertNotIn('studio_wait', self.app.user_data[101])
        for uid in (101,202):
            for prompt in ("/rasm Quyosh", "/rasim Quyon", "Gul rasmini chizibber", "/chat Rasm yarat"):
                calls = await self.send(prompt, uid=uid)
                self.assertEqual(calls[-1][1]['text'], IMAGE_OFF, prompt)
        self.studio.media.image.assert_not_called()
        self.studio.media.answer.assert_not_called()
        self.assertFalse(self.studio.busy)
        self.assertFalse(any(e=='sendPhoto' for e,d in self.request.calls))

    async def test_voice_cannot_reactivate_drawing(self):
        self.bot_module.AI_RATE_CACHE.clear()
        media = self.studio.media
        media.key = 'offline'
        media.image = AsyncMock()
        media.transcribe = AsyncMock(return_value='Menga oy rasmini chizib ber')
        media.answer = AsyncMock()
        await self.incoming({'voice':{'file_id':'F','file_unique_id':'U','duration':3}})
        media.transcribe.assert_awaited_once()
        media.image.assert_not_called()
        media.answer.assert_not_called()
        self.assertTrue(any(d.get("text") == IMAGE_OFF for e,d in self.request.calls))

    async def test_private_voice_and_summary(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='offline'
        self.studio.media.answer=AsyncMock(return_value='Yaxshi')
        self.studio.media.speech=AsyncMock(return_value=b'fake_voice')
        await self.send('/ovoz Qandaysan?')
        await self.settle()
        self.assertEqual(sum(e=='sendVoice' for e,d in self.request.calls),0)
        self.bot_module.AI_RATE_CACHE.clear()
        await self.send('/chat')
        await self.settle()
        self.assertIn('Qandaysan?',self.studio.media.answer.await_args.args[1])
        self.assertNotIn('Qandaysan?',self.bot_module.v11_memory_context(202))
        await self.send('*aixotira off')
        self.assertFalse(self.bot_module.v11_memory_context(101))

    async def test_slide_and_cancel(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='offline'
        self.studio.media.deck=AsyncMock(return_value=(b'PPTX','Oy',3))
        await self.send('Oy haqida 3 ta slayd yasab ber')
        await self.settle()
        self.assertEqual(sum(e=='sendDocument' for e,d in self.request.calls),1)
        await self.send('/slayd')
        self.assertIn('studio_wait',self.app.user_data[101])
        await self.send('/cancel')
        self.assertNotIn('studio_wait',self.app.user_data[101])

    async def test_group_dispatch_and_memory(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='offline'
        self.studio.media.answer=AsyncMock(return_value='Reja')
        user={'id':202,'first_name':'Test','is_bot':False}
        chat={'id':-1212,'type':'supergroup','title':'Offline'}
        self.bot_module.execute("INSERT INTO ai_group_subscriptions VALUES(?,?,?,?,?)",
                                (chat['id'],101,2200000000,'test',1))
        async def send(text):
            self.sequence+=1
            m={'message_id':self.sequence,'date':1,'chat':chat,'from':user,'text':text}
            up=Update.de_json({'update_id':self.sequence,'message':m},self.app.bot)
            await self.app.process_update(up)
            await self.settle()
        with patch.object(self.bot_module,'protected',AsyncMock(return_value=True)), \
             patch.object(self.bot_module,'can_manage',AsyncMock(return_value=False)):
            await send('Xiva')
            await send('Veritas, chatda nima gap?')
        self.studio.media.answer.assert_awaited_once()
        self.assertIn('Xiva',self.studio.media.answer.await_args.args[1])
        self.assertNotIn('Xiva',self.bot_module.v11_memory_context(101))

    async def incoming(self, extra):
        self.sequence += 1
        user = {'id':101,'first_name':'Test','is_bot':False}
        m = {'message_id': self.sequence,'date':1,'chat':{'id':101,'type':'private'},'from':user,**extra}
        await self.app.process_update(Update.de_json({'update_id':self.sequence,'message':m},self.app.bot))
        await self.settle()

    async def test_voice_input_uses_text_answer(self):
        self.bot_module.AI_RATE_CACHE.clear()
        media=self.studio.media
        media.key='offline'
        media.transcribe=AsyncMock(return_value='Quyosh qanday yulduz?')
        media.answer=AsyncMock(return_value='Quyosh sariq mitti yulduz.')
        media.speech=AsyncMock(return_value=b'OggS')
        await self.incoming({'voice':{'file_id':'F','file_unique_id':'U','duration':3}})
        self.assertIn('Quyosh qanday yulduz?',media.answer.await_args.args[1])
        media.speech.assert_not_awaited()
        self.assertTrue(any(e=="sendMessage" and d.get("text")=="Quyosh sariq mitti yulduz." for e,d in self.request.calls))
        self.assertEqual(sum(e=='sendVoice' for e,d in self.request.calls),0)

    async def test_sticker_vision_in_dispatch(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='offline'
        self.studio.media.answer=AsyncMock(return_value='Kulib turibdi')
        with patch('veritas_studio.visual',AsyncMock(return_value=('sticker','base64-photo'))):
            await self.incoming({'sticker':{'file_id':'emoji','file_unique_id':'abc','width':512,'height':512,
                                            'is_animated':False,'is_video':False,'type':'regular','emoji':'😁'}})
        self.assertEqual(self.studio.media.answer.await_args.args[2],'base64-photo')
        self.assertEqual(sum(e=='sendMessage' and d['text']=='Kulib turibdi' for e,d in self.request.calls),1)

    async def test_topic_isolation_and_clear(self):
        first = NS(chat=NS(id=-333,is_forum=True),message_thread_id=5)
        other = NS(chat=first.chat,message_thread_id=6)
        self.studio.remember(first,101,'user','faqat beshinchi')
        self.studio.remember(other,101,'user','faqat oltinchi')
        self.assertEqual(self.studio.history(other),'faqat oltinchi')
        self.assertEqual(self.studio.history(first),'faqat beshinchi')
        self.studio.clear(first.chat.id)
        self.assertFalse(self.studio.history(first))
        self.assertFalse(self.studio.history(other))

    async def test_image_reservation_and_rejection(self):
        api=self.studio.media
        api.post=AsyncMock(return_value=b'{"data":[{"b64_json":"SGVsbG8="}]}')
        with self.assertRaisesRegex(UserHint, IMAGE_OFF):
            await api.image('Oy')
        self.assertEqual(api.spending.snapshot('studio:image')['task_usd'],0)
        api.post.assert_not_awaited()

    async def test_deck_validation_before_delivery(self):
        api=self.studio.media
        slides=[{'title':'Oy','idea':'Fakt','points':['A','B','C']}] * 3
        api.answer=AsyncMock(side_effect=['[]',json.dumps(slides)])
        raw,title,count=await api.deck('3 ta slayd')
        self.assertEqual(count,3)
        self.assertEqual(title,'Oy')
        self.assertEqual(len(Presentation(io.BytesIO(raw)).slides),3)
        api.answer.assert_awaited()


class GroupModeration(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = existing.DispatchTests.asyncSetUp
    asyncTearDown = existing.DispatchTests.asyncTearDown

    async def burst(self, chat_id, *, channel=False, identical=False, spacing=0, count=16, bot=False, duplicate=False):
        from time import time
        module=self.bot_module
        user={'id':136817688 if channel else 403,'is_bot':bot,'first_name':'Channel' if channel else 'Member'}
        group={'id':chat_id,'type':'supergroup','title':'Fixture'}
        orgtime=int(time())-count*spacing
        with patch.object(module,'protected',AsyncMock(return_value=False)), \
             patch.object(module,'can_manage',AsyncMock(return_value=False)), \
             patch.object(module,'mazgila_maybe_reply',AsyncMock()), \
             patch.object(module,'greenlezard_group_engage',AsyncMock()):
            for idx in range(count):
                item={'date':orgtime+idx*spacing, 'chat':group,'from':user,
                      'message_id':1 if duplicate else idx+1,
                      'text':'Salom' if identical else f'Gap {idx}'}
                if channel:
                    item['sender_chat']={'id':-300-idx%2,'type':'channel','title':'Muzata'}
                update=Update.de_json({'message':item,'update_id':idx+1},self.app.bot)
                await self.app.process_update(update)
                await asyncio.sleep(0)
        self.assertFalse(self.errors)
        return [endpoint for endpoint,data in self.request.calls if endpoint in ('restrictChatMember','sendMessage')]

    async def test_channel_messages_never_use_shared_sender_for_mute(self):
        self.assertEqual(await self.burst(-3001,channel=True,identical=True),[])
        self.assertEqual(await self.burst(-3002,channel=True,bot=True),[])
        self.assertNotIn((-3002,136817688), self.bot_module.FLOOD_CACHE)
        self.assertFalse(self.bot_module.one('SELECT 1 FROM members WHERE chat_id=-3001'))

    async def test_real_flood_restricts_and_notifies_only_once(self):
        self.assertEqual(await self.burst(-3003),['restrictChatMember','sendMessage'])

    async def test_repeated_spam_uses_same_cooldown(self):
        self.assertEqual(await self.burst(-3004,identical=True),['restrictChatMember','sendMessage'])

    async def test_delayed_messages_and_duplicates_are_not_bursts(self):
        self.assertEqual(await self.burst(-3005,spacing=5),[])
        self.assertEqual(await self.burst(-3006,duplicate=True),[])

    async def test_no_success_notice_when_restriction_fails(self):
        self.request.failure=('restrictChatMember','not enough rights')
        self.assertEqual(await self.burst(-3007,count=6),['restrictChatMember'])


class ChannelChat(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = existing.DispatchTests.asyncSetUp
    asyncTearDown = existing.DispatchTests.asyncTearDown
    send = existing.DispatchTests.send
    studio = Dispatch.studio
    settle = Dispatch.settle

    def enable(self):
        self.bot_module.AI_RATE_CACHE.clear()
        self.studio.media.key='test'
        self.studio.media.answer=AsyncMock(return_value='Qani, gapiring!')
        self.bot_module.execute('INSERT INTO ai_group_subscriptions VALUES (?,?,?,?,?)',
                                (-789,101,2200000000,'test',1))

    async def post(self, text, cid=-123, username='muzata', title='Muzata', automatic=False,
                   reply=False, no_from=False, anonymous=False, group=-789):
        self.sequence+=1
        chat={'id':group,'type':'supergroup','title':'Offline'}
        msg={'message_id':self.sequence,'date':1,'chat':chat,'text':text}
        if cid:
            msg['sender_chat']=chat if anonymous else {'id':cid,'type':'channel','title':title,'username':username}
            msg['is_automatic_forward']=automatic
            if not no_from:
                msg['from']={'is_bot':True,'id':136817688,'first_name':'Channel'}
        else:
            msg['from']={'is_bot':False,'id':101,'first_name':'Test'}
        if reply:
            msg['reply_to_message']={'message_id':40,'chat':chat,'from':{'is_bot':True,'id':900001,
                                    'first_name':'Offline'},'date':1,'text':'Labbay'}
        before=len(self.request.calls)
        up=Update.de_json({'update_id':self.sequence,'message':msg},self.app.bot)
        await self.app.process_update(up)
        await self.settle()
        return [d['text'] for e,d in self.request.calls[before:] if e=='sendMessage']

    async def test_exact_wake_once_without_group_ai_or_paid_call(self):
        self.studio.media.answer=AsyncMock()
        for who in (None,-123):
            self.assertEqual(await self.post('Veritas',who),['Labbay'])
            self.assertEqual(await self.post(' VERITAS! ',who),['Labbay'])
        self.assertEqual(await self.post('@offline_bot',no_from=True),['Labbay'])
        self.assertEqual(await self.post('Veritas',automatic=True),[])
        self.assertEqual(await self.post('Veritas',anonymous=True),[])
        self.assertEqual(await self.post('Veritasga yozdim'),[])
        calls=await self.send('Veritas',uid=202)
        self.assertEqual([d['text'] for e,d in calls if e=='sendMessage'],['Labbay'])
        self.studio.media.answer.assert_not_called()

    async def test_shared_fake_sender_separate_histories_rate_and_nicks(self):
        self.enable()
        self.assertEqual(await self.post('Kechagi manzil Xiva'),[])
        self.assertEqual(await self.post('Veritas, qayerga boramiz?'),['Muzata (@muzata) — Qani, gapiring!'])
        self.assertEqual(await self.post('Salom!',-456,'boshqa','Muzata',reply=True),
                         ['Muzata (@boshqa) — Qani, gapiring!'])
        calls=self.studio.media.answer.await_args_list
        self.assertIn('Xiva',calls[0].args[1])
        self.assertIn('qitmir',calls[0].args[0])
        self.assertIn('@boshqa',calls[1].args[1])
        self.assertNotIn('Xiva',calls[1].args[1])
        self.assertNotIn('@muzata',calls[1].args[1])
        self.assertFalse(self.bot_module.one('SELECT 1 FROM members WHERE chat_id=-789'))
        self.assertFalse(any(e=='restrictChatMember' for e,d in self.request.calls))

    async def test_rename_and_no_public_username(self):
        self.enable()
        await self.post('Moviy daftar')
        result=await self.post('Veritas, nega?',username=None,title='Yangi nom',no_from=True)
        self.assertEqual(result,['Yangi nom — Qani, gapiring!'])
        prompt=self.studio.media.answer.await_args.args[1]
        self.assertIn('Yangi nom',prompt)
        self.assertIn('Moviy daftar',prompt)
        self.assertNotIn('136817688',prompt)
        self.assertEqual(await self.post('Veritas, yangilik?',group=-790),
                         ['Bu guruhda AI faol emas. Tariflar uchun *ai yozing.'])

    async def test_no_memory_when_disabled_or_message_blocked(self):
        self.enable()
        self.bot_module.v11_setting(-789)
        self.bot_module.execute('UPDATE v11_chat_settings SET memory_on=0 WHERE chat_id=-789')
        await self.post('Veritas, men kimman?')
        self.assertFalse(self.bot_module.one('SELECT 1 FROM v11_memory WHERE chat_id=-789'))
        self.bot_module.execute("INSERT INTO blacklist VALUES(-789,'taqiqlangan')")
        self.assertEqual(await self.post('Veritas taqiqlangan',cid=-456),[])
        self.assertEqual(await self.post('Veritas https://t.me/example',cid=-7890),[])
        self.assertEqual(await self.post('Veritas https://example.org',cid=-456),[])
        self.assertEqual(sum(e=='deleteMessage' for e,d in self.request.calls),1)
        self.studio.media.answer.assert_awaited_once()
        self.bot_module.execute('UPDATE groups SET links=0 WHERE chat_id=-789')
        self.assertTrue(await self.post('Veritas https://example.org',cid=-456))
        self.assertEqual(self.studio.media.answer.await_count,2)

    async def test_forum_topic_and_chat_isolation(self):
        self.enable()
        def forum(topic, cid=-123):
            return NS(chat=NS(id=-789,type='supergroup',is_forum=True),message_thread_id=topic,
                      sender_chat=NS(id=cid,type='channel'),is_automatic_forward=False)
        self.studio.remember(forum(1),-123,'user','A')
        self.studio.remember(forum(1),-456,'user','B')
        self.studio.remember(forum(2),-123,'user','C')
        self.assertEqual(self.studio.history(forum(1)), 'user: A')
        self.assertEqual(self.studio.history(forum(1,-456)), 'user: B')
        self.assertEqual(self.studio.history(forum(1),whole_chat=True), 'A\nB')
        self.studio.clear(-789)
        self.assertEqual(self.studio.history(forum(2)), '')

    async def test_freeform_group_and_channel(self):
        self.enable()
        for who in (None,-123):
            for phrase in ("Veritas, chizibber", "Veritas, rasm yarat", "/rasm@offline_bot Xiva", "*rasim Uy"):
                self.assertEqual(await self.post(phrase, who), [IMAGE_OFF])
        self.studio.media.answer.assert_not_awaited()

    async def test_voice_profile_and_tone(self):
        self.enable()
        self.studio.media.speech=AsyncMock(return_value=b'ogg')
        await self.post('Veritas, ovozli javob ber, uxlayapsanmi?')
        self.studio.media.speech.assert_not_awaited()
        self.assertIn('qitmir',self.studio.media.answer.await_args.args[0])
        self.assertEqual(sum(e=='sendVoice' for e,d in self.request.calls),0)
