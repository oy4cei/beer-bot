import os
import tempfile
import unittest
from unittest.mock import patch

import ai_service
import database


class ModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_settings(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(database, "DB_NAME", os.path.join(tmp, "test.db")):
            database.init_db()
            self.assertEqual(await database.get_user_mode(1), "oldschool")
            for mode in ["sir", "oldschool"]:
                await database.set_user_mode(1, mode)
                self.assertEqual(await database.get_user_mode(1), mode)

    def test_roast_sources(self):
        for roll, sources in [(0, ai_service.INTERNATIONAL), (.6, ai_service.UKRAINIAN)]:
            for source, lines in sources.items():
                with self.subTest(source=source), patch("random.random", return_value=roll), \
                     patch("random.choice", side_effect=lambda items: source if source in items else items[0]):
                    style = ai_service._drink_style("oldschool")
                    self.assertTrue(style.photo_roast)
                    self.assertIn(ai_service.PHOTO_ROAST, style.prompt)
                    self.assertEqual(style.source, source)
                    self.assertEqual(style.phrases, (lines[0],))
                    self.assertIn(source, style.prompt)
                    self.assertIn(lines[0], style.prompt)
                    self.assertTrue(all(len(line.split()) >= 2 for line in lines))

    def test_other_modes(self):
        for roll, phrase, source, count in [
            (.8, "захоплений фанат", ai_service.PRAISE_COMMENTS, 1),
            (.9, "закоханий романтик", ai_service.SONG_LINES, 3),
        ]:
            with self.subTest(roll=roll), patch("random.random", return_value=roll):
                style = ai_service._drink_style("oldschool")
                self.assertFalse(style.photo_roast)
                self.assertNotIn(ai_service.PHOTO_ROAST, style.prompt)
                self.assertIn(phrase, style.prompt)
                self.assertEqual(len(style.phrases), count)
                for line in style.phrases:
                    self.assertIn(line, source)
                    self.assertIn(line, style.prompt)
        self.assertEqual(ai_service._drink_style("sir"), ai_service.Style(ai_service.SIR))

    def test_photo_roast_rotates_recent_dark_themes(self):
        themes = {"помин": "Поминки.", "алібі": "Алібі."}
        with patch.object(ai_service, "DARK_ANGLES", themes):
            style = ai_service._roast_style({"А": ["Най ті качка копне!"]}, ["Влаштував поминки."], photo_roast=True)
            self.assertIn("Алібі.", style.prompt)
            self.assertNotIn("Поминки.", style.prompt)

    def test_rotate_sources_and_avoid_repeating_the_quote(self):
        sources = {"А": ["Перша фраза!", "Друга фраза!"], "Б": ["Третя фраза!"]}
        style = ai_service._roast_style(sources, ["Щось. 🎭 Б", "«Перша фраза!»"])
        self.assertEqual(style.source, "А")
        self.assertEqual(style.phrases, ("Друга фраза!",))

    def test_avoid_recent_quotes(self):
        with patch("random.random", return_value=.85):
            style = ai_service._drink_style("oldschool", ai_service.PRAISE_COMMENTS[:-1])
            self.assertEqual(style.phrases, (ai_service.PRAISE_COMMENTS[-1],))
