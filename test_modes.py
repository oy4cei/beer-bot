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

    def test_all_angles(self):
        for roll, phrase, source, count in [
            (0, "Міжнародна лайка", ai_service.INTERNATIONAL, 3),
            (.6, "Український абсурд", ai_service.UKRAINIAN_INSULTS, 3),
            (.8, "захоплений фанат", ai_service.PRAISE_COMMENTS, 1),
            (.9, "закоханий романтик", ai_service.SONG_LINES, 3),
        ]:
            with self.subTest(roll=roll), patch("random.random", return_value=roll):
                prompt, phrases = ai_service._drink_style("oldschool")
                self.assertIn(phrase, prompt)
                self.assertEqual(len(phrases), count)
                for line in phrases:
                    self.assertIn(line, source)
                    self.assertIn(line, prompt)
        self.assertEqual(ai_service._drink_style("sir"), (ai_service.SIR, []))

    def test_avoid_recent_quotes(self):
        with patch("random.random", return_value=.85):
            _, phrases = ai_service._drink_style("oldschool", ai_service.PRAISE_COMMENTS[:-1])
            self.assertEqual(phrases, ai_service.PRAISE_COMMENTS[-1:])
