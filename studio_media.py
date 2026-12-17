"""Bounded media calls. No message or provider response bodies in logs."""
import asyncio
import base64
import io
import json
import logging
import re
from datetime import date

import httpx
from PIL import Image, ImageOps

from ai_spending import MeteredAPI, PRIVATE_SCOPE, UNIT
from astra_support import AIUnavailable, CHAT_ASTRA, api_error
from studio_deck import plan_prompt, parse_plan, render_deck, slide_count

LOG = logging.getLogger(__name__)
MAX_PHOTO = 6_000_000


class UserHint(ValueError):
    pass


async def download(media, limit):
    if (media.file_size or 0) > limit:
        raise UserHint('Fayl katta. Kichikroq nusxasini yuboring.')
    remote = await media.get_file()
    if (remote.file_size or 0) > limit:
        raise UserHint('Fayl katta. Kichikroq nusxasini yuboring.')
    raw = await remote.download_as_bytearray()
    if not raw or len(raw) > limit:
        raise UserHint('Faylni o‘qib bo‘lmadi. Kichikroq nusxasini yuboring.')
    return bytes(raw)


def for_vision(raw):
    with Image.open(io.BytesIO(raw)) as source:
        if source.width * source.height > 18_000_000:
            raise UserHint('Rasmni kichraytirib yuboring.')
        source.thumbnail((1280, 1280))
        image = ImageOps.exif_transpose(source).convert('RGBA')
        bg = Image.new('RGB', image.size, '#f0efeb')
        bg.paste(image, mask=image.getchannel('A'))
        output = io.BytesIO()
        bg.save(output, 'JPEG', quality=91)
        return 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode()


def sticker_info(sticker):
    style = 'animatsion' if sticker.is_animated else 'video' if sticker.is_video else 'statik'
    return f'[{style} stiker, emoji {sticker.emoji or "—"}, to‘plam {sticker.set_name or "—"}]'


async def visual(message):
    sticker = message.sticker
    if sticker:
        preview = sticker.is_animated or sticker.is_video
        file = sticker.thumbnail if preview else sticker
        label = sticker_info(sticker)
        if not file:
            return label + ' Tasvir mavjud emas.', None
        if preview:
            label += ' Faqat bitta oldindan ko‘rish kadri mavjud. Harakatni taxmin qilmang.'
    elif message.photo:
        file, label = message.photo[-1], 'Foto'
    elif message.document and message.document.mime_type in ('image/jpeg', 'image/png', 'image/webp'):
        file, label = message.document, 'Rasm'
    else:
        return '', None
    return label, await asyncio.to_thread(for_vision, await download(file, MAX_PHOTO))


class Media:
    def __init__(self, key, spending):
        self.key, self.spending = key, spending
        self.model = MeteredAPI(spending, PRIVATE_SCOPE, model=CHAT_ASTRA)
        self.model.upstream.key = key

    async def post(self, endpoint, limit, **kwargs):
        async with httpx.AsyncClient(timeout=httpx.Timeout(175, connect=10)) as client:
            async with client.stream('POST', 'https://api.openai.com/v1/' + endpoint,
                                     headers={'Authorization':'Bearer ' + self.key}, **kwargs) as r:
                data = bytearray()
                async for chunk in r.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise AIUnavailable('invalid_response')
                if not r.is_success:
                    raise api_error(httpx.Response(r.status_code, content=bytes(data)))
                return bytes(data)

    async def bounded(self, name, cents, call):
        # Flat conservative allowance for non-text APIs with fixed sizes. Unknown
        # outcomes retain the reservation. Never retry a paid image request.
        amount = cents * UNIT // 100
        ident = self.spending.reserve(amount, 'studio:' + name)
        try:
            result = await call()
        except AIUnavailable as exc:
            if exc.status in (400, 401, 403, 404, 429):
                self.spending.settle(ident, 0)
            raise
        self.spending.settle(ident, amount)
        return result

    async def answer(self, rules, text, photo=None, tokens=1000):
        content = [{'type':'input_text', 'text':text}]
        if photo:
            content.append({'type':'input_image','image_url':photo,'detail':'auto'})
        result = await self.model.json('POST', '/responses', payload={
            'model':CHAT_ASTRA, 'reasoning':{'effort':'low'}, 'max_output_tokens':tokens,
            'instructions':rules, 'input':[{'role':'user','content':content}]})
        output = '\n'.join(p['text'] for item in result.get('output', []) if item.get('type') == 'message'
                           for p in item.get('content', []) if p.get('type') == 'output_text').strip()
        if not output or result.get('status') != 'completed':
            raise AIUnavailable('incomplete')
        return output

    async def deck(self, prompt, source=''):
        try:
            count = slide_count(prompt)
        except ValueError as exc:
            raise UserHint(str(exc)) from exc
        rules = plan_prompt(count)
        for attempt in range(2):
            answer = await self.answer(rules, prompt + '\nReference material only:\n' + source[:7000],
                                       tokens=min(8000, 900 + 345 * count))
            try:
                slides = parse_plan(answer, count)
                break
            except ValueError:
                if attempt:
                    raise AIUnavailable('invalid_response') from None
                rules += f' Strict JSON. Exactly {count} slides, each with title, idea, points array of 3.'
        title = re.sub(r'[^\w -]+', '', slides[0]['title']).strip()[:65] or 'Veritas'
        return await asyncio.to_thread(render_deck, slides), title, count

    async def image(self, prompt):
        if len(prompt) > 2400:
            raise UserHint('Rasm tavsifini 2400 belgigacha qisqartiring.')
        async def generate():
            data = await self.post('images/generations', 14_000_000, json={
                'model':'gpt-image-2', 'size':'1024x1024', 'quality':'medium', 'n':1,
                'prompt':prompt})
            return base64.b64decode(json.loads(data)['data'][0]['b64_json'], validate=True)
        return await self.bounded('image', 15, generate)

    async def transcribe(self, voice):
        duration = voice.duration
        seconds = duration.total_seconds() if hasattr(duration, 'total_seconds') else duration
        if not seconds or seconds > 120:
            raise UserHint('Ovozli xabarni 2 daqiqagacha qisqartiring.')
        raw = await download(voice, 4_000_000)
        async def recognize():
            data = await self.post('audio/transcriptions', 100_000,
                                   files={'file':('message.ogg',raw,'audio/ogg')},
                                   data={'model':'gpt-transcribe'})
            text = json.loads(data).get('text', '').strip()
            if not text:
                raise UserHint('Ovoz tushunarsiz. Biroz aniqroq gapirib yuboring.')
            return text[:4000]
        return await self.bounded('input_voice', 2, recognize)

