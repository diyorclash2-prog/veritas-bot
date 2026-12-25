"""Text, slides and analysis of user-supplied visuals. No media generation."""
import asyncio
import base64
import io
import re

from PIL import Image, ImageOps

from ai_spending import MeteredAPI, PRIVATE_SCOPE
from astra_support import AIUnavailable, CHAT_ASTRA
from studio_deck import plan_prompt, parse_plan, render_deck, slide_count

MAX_PHOTO = 6_000_000
IMAGE_OFF = 'Rasm chizish xizmati o‘chirilgan.'
AUDIO_OFF = 'Ovozli xizmatlar o‘chirilgan. Iltimos, matn yozing.'

MAKE = (r'(?:tay+or\w*|yarat\w*|yasa\w*|chiz\w*|tuz\w*|qil\w*|ql\w*|ber\w*|kerak|'
        r'yubor\w*|jonat\w*|ishla\w*|draw|make|create|generate|нарисуй|сделай|создай)')
_PICTURE = re.compile(
    r'\b(?:rasm(?!iy)\w*|surat\w*|kartina\w*|ill?ustratsiya\w*|logo\w*|poster\w*|'
    r'avatar\w*|portret\w*|image|picture|photo|рисунок|картин\w*|изображени\w*)\b')
_ART = re.compile(
    r'\b(?:sti[c]?ker\w*|komiks\w*|comic\w*|mem(?:e|ga|ni|lar)?|bayroq\w*|gerb\w*|'
    r'эмблем\w*|стикер\w*|комикс\w*|мем)\b')
_AUDIO = re.compile(
    r'\b(?:ovozli|ovozda|ovoz bilan|ovozing\w*|ovozlashtir\w*|ovozga (?:aylantir|ogir)\w*|'
    r'(?:audio|avdiyo|avdio|ovoz)\s*(?:qil\w*|javob|xabar|yubor\w*|jonat\w*|tay+or\w*|yas\w*|yarat\w*)|'
    r'gapirib ber\w*|voice message|read aloud|out loud|text to speech|голосом|озвуч\w*|'
    r'голосово[ем]|transcribe|(?:audio|avdiyo|avdio|ovoz)\w*\s+(?:matnga|transkript\w*))\b')


def disabled_request(text):
    """Recognize direct media requests locally, before any paid text planning."""
    t = re.sub("[‘’ʻʼ'`]", '', (text or '').casefold()).strip()
    if re.search(r'\b(?:chizma|yasama|tayyorlama|yaratma|yuborma|qilma|berma|kerak emas|'
                 r'shart emas|kerakmas|qanday qilib|qanday chizish|nima degani|qanday ishlay\w*|'
                 r'qancha turadi|do not|dont)\b', t):
        return None
    # Reading words from a photo is still supported as a text response.
    picture = _PICTURE.search(t)
    if _AUDIO.search(t) or (not picture and re.search(r'\boqib ber\w*\b', t)):
        return AUDIO_OFF
    if re.search(r'\b(?:chiz(?:ib|ibber\w*|ing|gin|vor\w*)?|нарисуй\w*|draw)\b', t):
        return IMAGE_OFF
    # A request for a sticker description or a saved sticker is not an art order.
    if _ART.search(t) and re.search(
            r'\b(?:yarat\w*|yasa\w*|tay+or\w*|qil\w*|ql\w*|aylantir\w*|make|create|generate|сделай|создай)\b', t
    ) and not re.search(r'\b(?:tahlil|tarjima|izoh|tavsif|nima|haqida)\w*\b', t):
        return IMAGE_OFF
    if (picture and re.search(r'\b' + MAKE + r'\b', t)
            and not re.search(r'\b(?:nima|kim|tahlil|tushuntir|tasvirla|izohla|oqi|tani|tarjima|'
                              r'tavsif|tekshir|haqida|describe|explain|analy[sz]e|translate|опиши)\w*\b', t)):
        return IMAGE_OFF
    return None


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

    # Fail closed for stale jobs and clients, even with a configured API key.
    async def image(self, prompt):
        raise UserHint(IMAGE_OFF)

    async def transcribe(self, voice):
        raise UserHint(AUDIO_OFF)
