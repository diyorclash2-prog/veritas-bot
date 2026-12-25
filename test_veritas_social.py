import asyncio
from datetime import datetime
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from telegram import Update

import test_bot_navigation_learning as existing
from veritas_social import Social, TZ, unsafe

MEME = json.dumps({"top":"Bitta bob o‘qiyman","bottom":"Tong ham o‘qib bo‘ldi",
                   "scene":"Quyon yonida uxlab qolgan budilnik, derazadan quyosh qarayapti."})
FM = "Efirda Veritas FM. Reja bir bob edi, tong ham kitobxon bo‘lib ketdi. Kim qancha o‘qidi?"
CHAT = ["Bitta bob o‘qiyman deb kitob ochdim", "Soat nechchi bo‘lgan ekan",
        "Choy ham sovib qolibdi", "Tong ham kutib o‘tirmadi",
        "Bir qarasam, quyosh derazada", "Kitobni kim yozgan o‘zi",
        "Asar hali tugaganicha yo‘q", "Bugun davom ettiramiz"]


class VeritasSocial(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = existing.DispatchTests.asyncTearDown
    send = existing.DispatchTests.send

    async def asyncSetUp(self):
        await existing.DispatchTests.asyncSetUp(self)
        self.m = self.bot_module
        self.m.AI_RATE_CACHE.clear()
        self.s = self.app.bot_data['studio']
        self.social = self.s.social
        self.social.card = AsyncMock(return_value=b'PNG')
        self.api = self.s.media
        self.api.key = 'offline'
        self.api.answer = AsyncMock(return_value=FM)
        self.api.speech = AsyncMock(return_value=b'OggS')
        self.api.image = AsyncMock(return_value=b'PNG')
        self.ctx = NS(bot=self.app.bot,application=self.app)
        self.time = int(datetime(2026,12,14,20,30,tzinfo=TZ).timestamp())
        self.enterContext(patch.object(self.m,'now',side_effect=lambda:self.time))
        self.enterContext(patch.object(self.m,'protected',AsyncMock(return_value=True)))
        self.enterContext(patch.object(self.m,'can_manage',AsyncMock(side_effect=lambda bot,cid,uid:uid==101)))
        self.enterContext(patch.object(self.m,'greenlezard_group_engage',AsyncMock()))
        self.enterContext(patch.object(self.m,'mazgila_maybe_reply',AsyncMock()))
        self.m.execute("INSERT INTO ai_group_subscriptions VALUES(-789,101,2200000000,'test',1)")

    def calls(self,kind):
        return [data for name,data in self.request.calls if name==kind]

    async def settle(self):
        for _ in range(100):
            await asyncio.sleep(.002)
            if not self.s.busy and not self.social.running:
                break
        self.assertFalse(self.s.busy or self.social.running)
        self.assertFalse(self.errors)

    async def post(self,text,uid=202,cid=-789,topic=0,wait=True,quoted=None,**extra):
        self.sequence+=1
        chat = dict(id=cid,type="supergroup",title="Test",is_forum=bool(topic))
        person = dict(id=uid,first_name="Synthetic",is_bot=False)
        msg = {"message_id":self.sequence,"chat":chat,"from":person,"date":self.time,
               "message_thread_id":topic or None,"text":text,**extra}
        if uid<0:
            msg['sender_chat'] = dict(id=uid,title='Bir xil',username='channel'+str(-uid),type='channel')
            msg['from'] = dict(id=136817688,is_bot=True,first_name='Channel')
        if quoted:
            msg["reply_to_message"] = dict(msg,message_id=49,text=quoted)
        if text.startswith('/'):
            msg['entities']=[dict(type='bot_command',offset=0,length=len(text.split()[0]))]
        up = Update.de_json({"update_id":self.sequence,"message":msg},self.app.bot)
        await self.app.process_update(up)
        if wait:
            await self.settle()
        return up.message

    async def discussion(self,n=8,topic=0,users=(201,202)):
        for i,line in enumerate(CHAT[:n]):
            await self.post(line,users[i%len(users)],topic=topic)

    async def test_fm_scheduled_once_right_topic_after_restart(self):
        self.assertEqual(len(self.app.job_queue.get_jobs_by_name('veritas-fm')),1)
        await self.discussion(topic=12)
        await self.post("Boshqa mavzu chiqmasin",topic=13)
        await self.social.tick(self.ctx)
        self.api.answer.assert_not_called()
        self.time+=1800
        await self.social.tick(self.ctx)
        await self.settle()
        await Social(self.s).tick(self.ctx)
        self.api.answer.assert_awaited_once()
        self.assertNotIn("Boshqa mavzu",self.api.answer.await_args.args[1])
        self.assertNotIn("Synthetic",self.api.answer.await_args.args[1])
        self.api.speech.assert_not_awaited()
        voice,=[m for m in self.calls("sendMessage") if "Matnli efir" in m["text"]]
        self.assertIn(FM,voice["text"])
        self.assertTrue(voice['disable_notification'])
        self.assertEqual(voice['message_thread_id'],12)
        self.assertEqual(voice['chat_id'],-789)
        self.time+=86400
        await self.social.tick(self.ctx)
        self.assertFalse(self.m.one('SELECT 1 FROM social_line'))
        self.api.answer.assert_awaited_once()

    async def test_fm_quiet_days_off_and_expired(self):
        await self.discussion(7)
        self.time+=1800
        await self.social.tick(self.ctx)
        await self.post(CHAT[-1])
        await self.post('/fm off',101)
        await self.social.tick(self.ctx)
        await self.post('/fm on',101)
        self.m.execute("DELETE FROM ai_group_subscriptions")
        await self.social.tick(self.ctx)
        self.api.answer.assert_not_called()

    async def test_admin_settings_and_guards(self):
        await self.post('/fm 18:23')
        await self.post('/mem off',-34)
        self.assertEqual(self.social.room(-789)['minute'],1260)
        self.assertTrue(self.social.room(-789)['meme'])
        await self.post('/fm 26:19',101)
        self.assertIn("23:59",self.calls('sendMessage')[-1]['text'])
        await self.post('*fm 19:13',101)
        await self.post('/mem off',101)
        await self.post('/ijtimoiy')
        reply=self.calls('sendMessage')[-1]['text']
        self.assertIn('19:13',reply)
        self.assertIn('Avtomem — o‘chiq',reply)
        await self.post('/fm@other_bot 11:34',101)
        self.assertEqual(self.social.room(-789)['minute'],19*60+13)
        self.api.answer.assert_not_called()

    async def test_meme_and_join_deduplication(self):
        self.api.answer.return_value=MEME
        await self.discussion(3)
        await self.post('Ana endi yaxshi kuldik 😂',-67)
        await self.post('Kitobga budilnik qo‘yaylik 😂',-68)
        self.social.card.assert_awaited_once()
        self.assertFalse(self.social.card.await_args.kwargs["quote"])
        self.api.image.assert_not_called()
        self.assertEqual(len(self.calls('sendPhoto')),1)
        self.assertNotIn("channel",self.social.card.await_args.args[1])
        self.assertNotIn("Synthetic",self.social.card.await_args.args[1])
        self.time+=2000
        await self.discussion(3)
        await self.post('Ana endi yaxshi kuldik 😂',-67)
        await self.post('Kitobga budilnik qo‘yaylik 😂',-68)
        self.social.card.assert_awaited_once()
        self.api.answer.return_value="Choy ham oxirgi bobga yetibdi."
        for _ in range(4):
            self.time+=2000
            await self.discussion(users=(201,202,203))
        self.assertEqual(len(self.calls('sendMessage')),3)
        self.assertTrue(all(c['disable_notification'] for c in self.calls('sendMessage')))

    async def test_optout_lock_sensitive_and_moderation(self):
        await self.post('/xarakter off',202)
        await self.post('Profilimga kirmasin',202)
        await self.post('Maxfiy raqam 1234567',203)
        await self.post('Obuna bo‘ling @example',204)
        await self.post('Oddiy gap',205,has_protected_content=True)
        await self.post('Oldingi post',-320,is_automatic_forward=True)
        self.assertFalse(self.m.one("SELECT 1 FROM social_line"))
        await self.discussion(users=(203,204,205))
        self.api.answer.assert_not_called()
        self.time+=1800
        self.m.execute("UPDATE groups SET locks=? WHERE chat_id=-789",('{"voice":true}',))
        await self.social.tick(self.ctx)
        self.api.answer.assert_not_called()
        await self.post('*aisuhbat off',101)
        self.assertFalse(self.m.one('SELECT 1 FROM social_line'))
        self.time+=3600
        await self.discussion(users=(203,204,205))
        self.api.answer.assert_not_called()

    async def test_suppress_inflight_when_admin_clears(self):
        first, release=asyncio.Event(),asyncio.Event()
        async def wait(*args,**kwargs):
            first.set()
            await release.wait()
            return MEME
        self.social.card.side_effect=wait
        await self.discussion(3)
        await self.post("Tong otibdi 😂",202)
        await self.post("Kitob ham uyg‘onibdi 😂",203,wait=False)
        await asyncio.wait_for(first.wait(),1)
        await self.post('*aixotira clear',101,wait=False)
        release.set()
        await self.settle()
        self.assertFalse(self.m.one('SELECT 1 FROM social_line'))
        self.api.image.assert_not_called()
        self.assertFalse(self.calls('sendPhoto'))

    async def test_profiles_scoped_and_used_in_chat(self):
        msg=await self.post('Veritas, meni Anvar deb chaqir',-67)
        self.assertEqual(self.social.preferences(msg,-67)['Murojaat'],'Anvar')
        await self.post('/xarakter Qalam | she’r | jiddiy',-68)
        other=await self.post('Veritas, salom',-68)
        prompt=self.api.answer.await_args.args[1]
        self.assertIn("Qalam",prompt)
        self.assertNotIn("Anvar",prompt)
        self.assertNotIn("Qalam",self.social.context(msg,-67))
        await self.post('Bugun shaxmat boshladik 😆',-67)
        await self.post('Men shaxmat o‘ynayman 😆',-67)
        await self.post('Judayam yaxshi 😆',-67)
        self.assertIn('shaxmat',self.social.context(msg,-67))
        self.assertIn('yengil hazil',self.social.context(msg,-67))
        self.assertNotIn('shaxmat',self.social.context(other,-68))
        another=await self.post('Boshqa guruh',-67,cid=-790)
        self.assertFalse(self.social.context(another,-67))
        await self.post('*aixotira off',101)
        self.assertFalse(self.m.one("SELECT 1 FROM social_profile WHERE enabled=1"))
        await self.post('/xarakter Ism',202)
        self.assertIn('xotira o‘chiq',self.calls('sendMessage')[-1]['text'])

    async def test_manual_requests_and_private_history(self):
        await self.send('/xarakter Ali | kino | qitmir')
        await self.send('/ovoz Bugun nima gap')
        await self.settle()
        self.assertIn('Ali',self.api.answer.await_args.args[1])
        self.m.AI_RATE_CACHE.clear()
        await self.send('/fm Bugun hamma choy ichib kitob o‘qidi')
        await self.settle()
        self.assertNotIn('Ali',self.api.answer.await_args.args[1])
        self.assertFalse(self.calls('sendVoice'))
        self.api.answer.return_value=MEME
        await self.post("Veritas, mem qil",quoted='Bir bob deb tong ottirdim')
        self.social.card.assert_awaited_once()
        self.assertEqual(len(self.calls('sendPhoto')),1)
        self.assertIn('tong ottirdim',self.social.card.await_args.args[1])
        self.assertFalse(self.social.card.await_args.kwargs['quote'])
        self.api.image.assert_not_called()
        await self.post('/mem Kitob',203)
        self.social.card.assert_awaited_once()
        await self.post('/mem Kitob',204,cid=-990)
        self.social.card.assert_awaited_once()

    async def test_skip_and_speech_failure(self):
        self.api.answer.return_value='SKIP'
        await self.discussion(users=(201,202,203))
        self.assertFalse(self.calls("sendMessage"))
        self.api.answer.return_value=FM
        self.time+=1800
        await self.social.tick(self.ctx)
        await self.settle()
        self.assertIn('Matnli efir',self.calls("sendMessage")[-1]['text'])
        self.assertFalse(self.calls("sendVoice"))

    async def test_own_topic_meme_without_key_or_paid_planning(self):
        self.api.key = ""
        await self.post("/mem Kitobni ochib uxlab qoldim")
        self.assertTrue(self.social.card.await_args.kwargs["quote"])
        self.api.answer.assert_not_called()
        self.api.image.assert_not_called()
        self.assertEqual(len(self.calls("sendPhoto")), 1)

    def test_sensitive_data(self):
        self.assertTrue(unsafe("telegram.me/someone"))
        self.assertTrue(unsafe("Qo‘ng‘iroq +998 99 000 00 00"))

    async def test_moderation_precedes_social_learning(self):
        await self.post("Dastlabki suhbat",203)
        self.m.protected.return_value=False
        self.m.execute("INSERT INTO blacklist VALUES(-789,'taqiqlangan')")
        await self.post('Taqiqlangan futbol',202)
        self.assertTrue(self.calls("deleteMessage"))
        self.assertFalse(self.m.one("SELECT 1 FROM social_profile WHERE uid=202"))
        self.assertFalse(self.m.one("SELECT 1 FROM social_line WHERE uid=202"))

    async def test_group_fm_and_meme_independent_cooldowns(self):
        await self.discussion()
        await self.post("Veritas FM")
        self.m.AI_RATE_CACHE.clear()
        self.api.answer.return_value=MEME
        await self.post("/mem@offline_bot Dushanba va budilnik")
        self.assertFalse(self.calls("sendVoice"))
        self.assertTrue(any("Matnli efir" in m["text"] for m in self.calls("sendMessage")))
        self.assertEqual(len(self.calls("sendPhoto")),1)

    async def test_profile_and_memory_off_cancel_private_learning(self):
        await self.send("Veritas, meni Nodir deb chaqir")
        self.assertEqual(self.m.one("SELECT name FROM social_profile WHERE uid=101")[0],"Nodir")
        await self.send("*aixotira clear")
        self.assertFalse(self.m.one("SELECT 1 FROM social_profile WHERE uid=101"))
        await self.send("*aixotira off")
        await self.send("/xarakter Yangi")
        self.assertFalse(self.m.one("SELECT 1 FROM social_profile WHERE uid=101"))
