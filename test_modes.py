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
        for roll, phrase in [(0, "Пряма прожарка"), (.6, "Український абсурд"),
                             (.8, "Удавана похвала"), (.9, "Романтична пастка")]:
            with self.subTest(roll=roll), patch("random.random", return_value=roll):
                self.assertIn(phrase, ai_service._drink_style("oldschool"))
        self.assertEqual(ai_service._drink_style("sir"), ai_service.SIR)
