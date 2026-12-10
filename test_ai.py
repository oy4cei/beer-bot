import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

import ai_service
import handlers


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
                return completion(json.dumps({"kind": kind, "comment": "Жарт"}))
            await self.check_transport(respond)
            self.assertEqual(await ai_service.analyze_drink(b"JPEG", ["previous"]), ("Жарт", expected))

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
            return completion("Тост!")
        await self.check_transport(respond)
        self.assertEqual(await ai_service.roast_voice(b"voice", "user", "sir"), "Тост!")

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

    async def test_portrait_and_title(self):
        def respond(request):
            messages = json.loads(request.content)["messages"]
            self.assertIn(ai_service.SIR, messages[0]["content"])
            if isinstance(messages[1]["content"], list):
                self.assertEqual(messages[1]["content"][1]["type"], "image_url")
            else:
                self.assertIn("7", messages[1]["content"])
            return completion("Сер!")
        await self.check_transport(respond)
        self.assertEqual(await ai_service.roast_selfie(b"JPEG", "user", "sir"), "Сер!")
        self.assertEqual(await ai_service.analyze_sommelier_collection(7, "user", "sir"), "Сер!")
