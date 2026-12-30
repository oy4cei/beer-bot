import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from telegram.error import BadRequest, TimedOut

import ai_service
import handlers


COMMENT = (
    "На столі пляшка брюту, а поруч паперове горнятко з написом Олег. "
    "Зате тепер усім зрозуміло, навіщо на цьому стакані пишуть ім’я. "
    "Хтось мусить узяти на себе відповідальність за замовлення."
)


def completion(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}]})


class OpenAITests(unittest.IsolatedAsyncioTestCase):
    async def check_transport(self, handler):
        client = httpx.AsyncClient(base_url=ai_service.BASE_URL, transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(client.aclose)
        patcher = patch.object(ai_service, "client", client)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_drink_classification(self):
        for kind, expected in [("alcohol", True), ("non_alcohol", False), ("unknown", None)]:
            def respond(request):
                body = json.loads(request.content)
                self.assertEqual(request.url.path, "/v1/chat/completions")
                self.assertEqual(body["response_format"]["type"], "json_schema")
                parts = body["messages"][1]["content"]
                self.assertIn("previous", parts[0]["text"])
                self.assertEqual(parts[1]["image_url"]["url"], "data:image/jpeg;base64,SlBFRw==")
                return completion(json.dumps({"kind": kind, "comment": COMMENT}))
            await self.check_transport(respond)
            self.assertEqual(await ai_service.analyze_drink(b"JPEG", ["previous"], "sir"), (COMMENT, expected))

    async def test_broken_reply(self):
        await self.check_transport(lambda request: completion("invalid"))
        self.assertEqual(await ai_service.analyze_drink(b"JPEG"), (ai_service.UNAVAILABLE, None))

    async def test_voice(self):
        def respond(request):
            if request.url.path.endswith("transcriptions"):
                self.assertIn(b'toast.ogg', request.content)
                self.assertIn(b'audio/ogg', request.content)
                return httpx.Response(200, json={"text": "Будьмо!"})
            messages = json.loads(request.content)["messages"]
            self.assertIn("Будьмо!", messages[1]["content"])
            self.assertIn(ai_service.SIR, messages[0]["content"])
            return completion(COMMENT)
        await self.check_transport(respond)
        self.assertEqual(await ai_service.roast_voice(b"voice", "user", "sir"), COMMENT)

    async def test_photo_recovers_from_telegram_timeouts_and_counts_once(self):
        msg = AsyncMock(caption="")
        msg.reply_chat_action.side_effect = TimedOut()
        msg.photo = [AsyncMock()]
        file = AsyncMock()
        msg.photo[-1].get_file.side_effect = [TimedOut(), file, file]

        async def download(buffer, **kwargs):
            if file.download_to_memory.await_count == 1:
                buffer.write(b"partial")
                raise TimedOut()
            buffer.write(b"JPEG")

        file.download_to_memory.side_effect = download
        update = Mock(message=msg, effective_user=Mock(id=10, first_name="Олег", username="tester"))
        with patch("handlers.asyncio.sleep", new_callable=AsyncMock), \
             patch.object(handlers.database, "get_user_mode", return_value="oldschool"), \
             patch.object(handlers.database, "get_todays_comments", return_value=[]), \
             patch.object(handlers.database, "get_user_stats", return_value=1), \
             patch.object(handlers.database, "add_drink") as add, \
             patch.object(ai_service, "analyze_drink", return_value=(COMMENT, True)) as analyze:
            await handlers.handle_photo(update, None)
            analyze.assert_awaited_once_with(b"JPEG", [], bot_mode="oldschool")
            add.assert_awaited_once()
            msg.reply_text.assert_awaited_once()
            self.assertIn(COMMENT, msg.reply_text.await_args.args[0])

    async def test_failed_photo_notifies_sender_without_counting(self):
        for error, attempts in [(TimedOut(), 3), (BadRequest("invalid file"), 1)]:
            msg = AsyncMock(caption="")
            msg.photo = [AsyncMock()]
            msg.photo[-1].get_file.side_effect = error
            with patch("handlers.asyncio.sleep", new_callable=AsyncMock), \
                 patch.object(handlers.database, "add_drink") as add, \
                 patch.object(ai_service, "analyze_drink") as analyze:
                await handlers.handle_photo(Mock(message=msg), None)
                self.assertEqual(msg.photo[-1].get_file.await_count, attempts)
                msg.reply_text.assert_awaited_once()
                self.assertIn("Надішли", msg.reply_text.await_args.args[0])
                analyze.assert_not_awaited()
                add.assert_not_awaited()

    async def test_no_record_for_unconfirmed_photo(self):
        for status in [None, False]:
            msg = AsyncMock(caption="")
            msg.photo = [AsyncMock()]
            update = Mock(message=msg)
            with patch.object(handlers.database, "get_user_mode", AsyncMock(return_value="sir")), \
                 patch.object(handlers.database, "get_todays_comments", AsyncMock(return_value=[])), \
                 patch.object(ai_service, "analyze_drink", AsyncMock(return_value=("Жарт", status))), \
                 patch.object(handlers.database, "add_drink", AsyncMock()) as add:
                await handlers.handle_photo(update, None)
                add.assert_not_awaited()
                msg.reply_text.assert_awaited_once_with("Жарт")

    async def test_photo_name_is_local_to_the_reply(self):
        msg = AsyncMock(caption="")
        msg.photo = [AsyncMock()]
        user = Mock(id=10, first_name="Олег", username="tester")
        update = Mock(message=msg, effective_user=user)
        comment = "Прожарка\n\n🎭 Іспанія"
        with patch.object(handlers.database, "get_user_mode", AsyncMock(return_value="oldschool")), \
             patch.object(handlers.database, "get_todays_comments", AsyncMock(return_value=[])), \
             patch.object(ai_service, "analyze_drink", AsyncMock(return_value=(comment, True))) as analyze, \
             patch.object(handlers.database, "get_user_stats", AsyncMock(return_value=1)), \
             patch.object(handlers.database, "add_drink", AsyncMock()) as add:
            await handlers.handle_photo(update, None)
            analyze.assert_awaited_once_with(b"", [], bot_mode="oldschool")
            add.assert_awaited_once_with(10, "tester", ai_comment=comment)
            self.assertTrue(msg.reply_text.await_args.args[0].startswith("🎯 Олег\n\n" + comment))
        for text in ["Захоплений фанат!", ai_service.UNAVAILABLE]:
            self.assertEqual(handlers._address_roast(text, "Олег"), text)

    async def test_photo_quote_alone_is_not_a_personal_roast(self):
        line = "Ти глазговська пизда!"
        style = ai_service._roast_style({"Тест": [line]}, photo_roast=True)
        first = f"{line} У келиху вино. Вечір у розпалі."
        final = f"{line} Ти залишив відбитки на келиху, наче автограф. Слідчий дякує."
        with patch.object(ai_service, "_chat", side_effect=[first, final]) as chat:
            result = await ai_service._commentary(style, "", "")
            self.assertEqual(chat.await_count, 2)
            self.assertIn("Поза цитатою вживи", chat.await_args.args[0])
            self.assertEqual(result["comment"], final + "\n\n🎭 Тест")

    async def test_dark_humor_only_for_photo_roasts(self):
        with patch.object(ai_service, "_commentary", AsyncMock(return_value={"comment": "OK"})) as generate:
            await ai_service.roast_selfie(b"JPEG", "user")
            self.assertTrue(generate.await_args.args[0].photo_roast)
            self.assertNotIn("user", generate.await_args.args[2][0]["text"])
            await ai_service.roast_selfie(b"JPEG", "user", "sir")
            self.assertFalse(generate.await_args.args[0].photo_roast)
            await ai_service.analyze_sommelier_collection(7, "user")
            self.assertFalse(generate.await_args.args[0].photo_roast)

    async def test_portrait_and_title(self):
        def respond(request):
            messages = json.loads(request.content)["messages"]
            self.assertIn(ai_service.SIR, messages[0]["content"])
            if isinstance(messages[1]["content"], list):
                self.assertEqual(messages[1]["content"][1]["type"], "image_url")
            else:
                self.assertIn("7", messages[1]["content"])
            return completion(COMMENT)
        await self.check_transport(respond)
        self.assertEqual(await ai_service.roast_selfie(b"JPEG", "user", "sir"), COMMENT)
        self.assertEqual(await ai_service.analyze_sommelier_collection(7, "user", "sir"), COMMENT)


    def test_sentence_boundaries(self):
        for text, expected in [
            ("Оце так! Невже?!", 2),
            ('«Годі!» — сказав бариста. Брют 12.5% мовчав. І я теж…', 3),
            ("Негайно в Лувр! Це мистецтво! 🎨 А келих де? На мийці. 🍷", 4),
            ("Раз. Два. Три. Чотири. П’ять.", 5),
        ]:
            with self.subTest(text=text):
                self.assertEqual(ai_service._sentence_count(text), expected)

    async def test_long_comment_is_rewritten(self):
        with patch.object(ai_service, "_chat", side_effect=[COMMENT + " Ще одне. І ще.", COMMENT]) as chat:
            result = await ai_service.roast_selfie(b"JPEG", "user", "sir")
            self.assertEqual(result, COMMENT)
            self.assertEqual(chat.await_count, 2)

    async def test_editorial_retry_uses_the_same_phrase_and_counts_once(self):
        selection = ai_service.Style("Абсурд", ("Най ті качка копне!",), "Народна лайка")
        for first in ["Най ті качка копне!", COMMENT, "Ідіот! " + COMMENT,
                      "Най ті качка копне! Мудак, блядь! Все."]:
            with self.subTest(first=first):
                final = "Най ті качка копне! " + COMMENT.replace("Зате тепер", "Зате тепер, блядь,")
                replies = [json.dumps({"kind": "alcohol", "comment": t}) for t in (first, final)]
                with patch.object(ai_service, "_drink_style", return_value=selection) as style, \
                     patch.object(ai_service, "_chat", side_effect=replies) as chat:
                    self.assertEqual(await ai_service.analyze_drink(b"JPEG"), (final + "\n\n🎭 Народна лайка", True))
                    style.assert_called_once()
                    self.assertEqual(chat.await_count, 2)

    async def test_roast_counts_swears_in_quote_and_retries_only_once(self):
        for line, first, final in [
            ("Най ті качка копне!", "Оце так.", "Оце, блядь, так."),
            ("Най ті качка копне!", "Оце так.", "Оце так."),
            ("Шо за нахуй?", "Заєбісь, блядь.", "Заєбісь."),
            ("Всьо чотко, заєбісь, і ніяких, блядь, нюансів.", "Пиздець.", "Оце так."),
        ]:
            with self.subTest(line=line, first=first, final=final):
                style = ai_service._roast_style({"Тест": [line]})
                replies = [f"{line} {take} Де келих?" for take in (first, final)]
                with patch.object(ai_service, "_chat", side_effect=replies) as chat:
                    result = await ai_service._commentary(style, "", "")
                    self.assertEqual(result["comment"], replies[1] + "\n\n🎭 Тест")
                    self.assertEqual(chat.await_count, 2)

    async def test_swear_limit_survives_retry(self):
        style = ai_service._roast_style({"Тест": ["Кінська залупа!"]})
        with patch.object(ai_service, "_chat", return_value="Кінська залупа! Заєбісь, блядь. І де келих?"):
            with self.assertRaises(ValueError):
                await ai_service._commentary(style, "", "")

    def test_swear_vocabulary_and_rotation(self):
        text = "Бляха, Олег рахує келихи, а бариста страхує. В’їбав, охуїти, нахуя!"
        self.assertEqual(ai_service.SWEAR.findall(ai_service._normalize(text)), ["їбав", "охуїти", "нахуя"])
        prompt = ai_service._swearing_prompt("Най ті качка копне!", ["Блядь, пиздець!", "Нахуй!"])
        for word in ("блядь", "пиздець", "нахуй"):
            self.assertNotIn(word, prompt)

    async def test_repeated_short_output_is_not_counted(self):
        raw = json.dumps({"kind": "alcohol", "comment": "Оце так!"})
        with patch.object(ai_service, "_chat", return_value=raw) as chat:
            result = await ai_service.analyze_drink(b"JPEG", bot_mode="sir")
            self.assertEqual(result, (ai_service.UNAVAILABLE, None))
            self.assertEqual(chat.await_count, 2)

    async def test_roast_vocabulary_in_other_oldschool_verdicts(self):
        chosen = ai_service.Style("Лайка", ("Най ті качка копне!",), "Народна лайка")
        with patch.object(ai_service, "_roast_style", return_value=chosen), \
             patch.object(ai_service, "_chat", return_value="Най ті качка копне! Заєбісь. А келих де?"), \
             patch.object(ai_service, "_post", return_value={"text": "Тост!"}):
            for reply in [await ai_service.roast_selfie(b"photo", "user"),
                          await ai_service.roast_voice(b"audio", "user"),
                          await ai_service.analyze_sommelier_collection(7, "user")]:
                self.assertIn("Най ті качка копне!", reply)
                self.assertTrue(reply.endswith("🎭 Народна лайка"))
