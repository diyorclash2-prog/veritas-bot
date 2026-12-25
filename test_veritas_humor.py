"""Exercise Qitmir's templates offline, including the production font fallback."""

from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageFont

import veritas_humor as humor


class HumorTests(TestCase):
    def test_topic_selection_and_private_source(self):
        for text, options in [
            ("Bugun kim kitob olib keldi?", {"Yana bir bob!", "Davomi qani?"}),
            ("Besh daqiqada boraman", {"Yetib qoldim!", "Sal qoldi!"}),
            ("Futbol zo‘r!", {"Pas ber!", "Gol bo‘ldi!"}),
            ("Choyni quying!", {"Choy bormi?", "Yana quy!"}),
        ]:
            with self.subTest(text=text):
                story, _ = humor._script(text, 42, True)
                self.assertEqual(story[0], text)
                self.assertIn(story[-1], options)
                hidden, _ = humor._script("MaxsusSo‘z " + text, 42, False)
                self.assertNotIn("MaxsusSo‘z", " ".join(hidden))
                self.assertIn(hidden[-1], options)

    def test_nonquoted_templates_contain_no_input_or_metadata(self):
        for kind in ("meme", "comic", "sticker"):
            with self.subTest(kind=kind):
                data = humor.humor_card(kind, "PrivateName kitob haqida", quote=False)
                self.assertNotIn(b"PrivateName", data)
                with Image.open(BytesIO(data)) as photo:
                    self.assertEqual(photo.format, "PNG")
                    self.assertEqual(photo.size, (960, 960))
                    self.assertFalse(photo.text)
                    self.assertEqual(photo.getextrema()[3], (0, 255) if kind == "sticker" else (255, 255))
                    if kind == "sticker":
                        self.assertEqual(photo.getpixel((0, 0))[3], 0)
                        webp = BytesIO()
                        photo.resize((512, 512), Image.Resampling.LANCZOS).save(webp, "WEBP", quality=89)
                        self.assertLessEqual(webp.tell(), 512 * 1024)

    def test_seeded_variants_and_noise(self):
        self.assertEqual(humor._script("Choy!", 14, True), humor._script("Choy!", 14, True))
        reactions = {humor._script("Choy!", i, True)[0][-1] for i in range(25)}
        self.assertEqual(len(reactions), 2)
        self.assertTrue(humor._script("🥕😆", 13, True)[0][0])
        self.assertNotIn("🥕", humor._script("🥕😆", 13, True)[0][0])
        with self.assertRaises(ValueError):
            humor.humor_card("image", "A city")

    def test_all_comic_punchlines_fit(self):
        for _, options in humor.BITS:
            for setup, beat, payoff, reaction in options:
                for text, box in zip(
                    (setup, beat, payoff, reaction),
                    ((421, 288, 50), (407, 147, 41), (407, 147, 41), (782, 145, 92)),
                ):
                    with self.subTest(text=text):
                        font, lines, step = humor._layout(text, *box)
                        self.assertEqual(" ".join(lines), text)
                        self.assertLessEqual(step * len(lines), box[1])
                        self.assertLessEqual(max(map(font.getlength, lines)), box[0])

    def test_unbroken_input_and_missing_system_font(self):
        original = ImageFont.truetype

        def without_system_font(path, size):
            if isinstance(path, str):
                raise OSError
            return original(path, size)

        with patch.object(ImageFont, "truetype", side_effect=without_system_font):
            font, lines, step = humor._layout("Ҳар бир " + "W" * 200, 421, 288, 50)
            self.assertLessEqual(max(map(font.getlength, lines)), 421)
            self.assertLessEqual(len(lines) * step, 288)
            self.assertTrue(lines[-1].endswith("…"))
            self.assertTrue(humor.humor_card("meme", "Салом, дўстлар!"))
