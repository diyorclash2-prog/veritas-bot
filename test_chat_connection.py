import json
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

import httpx
from telegram.error import NetworkError
from telegram.request import HTTPXRequest

import bot
from astra_support import CHAT_ASTRA
from bot_runtime import TelegramRequest
from private_assistant import MODEL


class TelegramDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # No outbound transport or ambient proxy in these offline tests.
        with patch.object(HTTPXRequest, '_build_client', side_effect=lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(lambda request: httpx.Response(500)), trust_env=False)):
            self.client = bot.VeritasI18nBot(token='123:test-only')
        self.addAsyncCleanup(self.client.request.shutdown)
        self.addAsyncCleanup(self.client._request[0].shutdown)
        self.assertIsInstance(self.client.request, TelegramRequest)

    @staticmethod
    def error(cause):
        exc = NetworkError('fake network error')
        exc.__cause__ = cause
        return exc

    async def test_pre_send_failures_reconnect_then_deliver_once(self):
        result = (200, b'{"ok":true,"result":{"message_id":123,"date":1,"chat":{"id":3,"type":"private"}}}')
        with patch.object(HTTPXRequest, 'do_request', side_effect=[
                self.error(httpx.ConnectError('offline')),
                self.error(httpx.ConnectTimeout('late')), result]) as request, \
                patch('bot_runtime.asyncio.sleep', new_callable=AsyncMock) as sleep:
            msg = await self.client.send_message(3, 'menu', _skip_i18n=True)
        self.assertEqual(msg.message_id, 123)
        self.assertEqual(request.await_count, 3)
        self.assertEqual(sleep.await_count, 2)

    async def test_no_duplicate_when_delivery_is_uncertain(self):
        for cause in (httpx.ReadTimeout('late'), httpx.WriteError('failed'), None):
            with patch.object(HTTPXRequest, 'do_request', side_effect=self.error(cause)) as request:
                with self.assertRaises(NetworkError):
                    await self.client.send_message(3, 'menu', _skip_i18n=True)
                request.assert_awaited_once()

    async def test_persistent_connection_error_is_bounded(self):
        with patch.object(HTTPXRequest, 'do_request', side_effect=self.error(httpx.ConnectError('offline'))) as request, \
                patch('bot_runtime.asyncio.sleep', new_callable=AsyncMock):
            with self.assertRaises(NetworkError):
                await self.client.get_me()
            self.assertEqual(request.await_count, 3)


class ChatConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_probe_uses_real_chat_path_without_messaging_users(self):
        self.assertEqual(MODEL, 'gpt-6.3-astra')
        client = AsyncMock()
        client.username = 'test'
        client.get_webhook_info.return_value = SimpleNamespace(url='', pending_update_count=0)
        with patch.object(bot, 'OPENAI_MODEL', CHAT_ASTRA), patch.object(bot, 'OPENAI_API_KEY', 'fake'), \
                patch('urllib.request.urlopen') as url, self.assertLogs(bot.log, level='INFO') as logs:
            url.return_value.__enter__.return_value.read.return_value = json.dumps({
                'output': [{'type':'message','content':[{'type':'output_text','text':'67'}]}]}).encode()
            await bot.check_chat_connection(SimpleNamespace(bot=client))
            payload = json.loads(url.call_args.args[0].data)
            self.assertEqual(payload['model'], MODEL)
            self.assertFalse(payload['store'])
            self.assertEqual(payload['reasoning']['effort'], 'low')
            self.assertIn('ok=True', logs.output[-1])
            client.send_message.assert_not_called()
