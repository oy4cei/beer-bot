import asyncio
import base64
import json
import logging
import os
import random

import httpx

from insults import UKRAINIAN_INSULTS

logger = logging.getLogger(__name__)
BASE_URL = "https://api.openai.com/v1/"
MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
AUDIO_MODEL = os.getenv("OPENAI_TRANSCRIPTION_MODEL", "gpt-4o-mini-transcribe")
UNAVAILABLE = "Критик узяв антракт. Спробуй ще раз трохи пізніше."
SIR = (
    "Ти Сер Бірбот, бездоганно ввічливий британський сноб. Звернись до автора як до гостя. "
    "Почни з компліменту, який в останніх словах стане нищівним. Без лайки й окликів. Зразок ритму: «Передайте мої компліменти виробнику коли. Її конкурент витримав вісімнадцять років і протримався секунд дев’ять». Вигадай власну репліку для цього випадку."
)
OLDSCHOOL = (
    "Ти Олдскул, барний критик у чаті близьких друзів. Говори автору прямо, живою українською. "
    "Добірний мат доречний, коли додає удару. Бий по вибору, подачі й претензії на вишуканість. Орієнтир за точністю: «Він вісімнадцять років лежав у бочці, а ти прийшов із двома літрами коли. Єбать, якби бочка знала, кому ростить дитину». Вигадай власну репліку."
)
client = None


def configure_ai():
    global client
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("Set OPENAI_API_KEY for Beer Bot")
    client = httpx.AsyncClient(base_url=BASE_URL, headers={"Authorization": f"Bearer {key}"},
                               timeout=httpx.Timeout(40, connect=8))


async def close_ai(application):
    if client is not None:
        await client.aclose()


async def _post(endpoint, **kwargs):
    if client is None:
        raise RuntimeError("OpenAI client is unavailable")
    for attempt in range(2):
        try:
            response = await client.post(endpoint, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            if attempt or exc.response.status_code not in (429, 500, 502, 503, 504):
                raise
        except httpx.ConnectError:
            if attempt:
                raise
        await asyncio.sleep(1)


async def _chat(instruction, content, response_format=None):
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": instruction},
                     {"role": "user", "content": content}],
        "max_completion_tokens": 400,
    }
    if response_format:
        payload["response_format"] = response_format
    result = await _post("chat/completions", json=payload)
    choice = result["choices"][0]
    text = choice["message"].get("content")
    if choice["finish_reason"] != "stop" or not isinstance(text, str) or not text.strip():
        raise ValueError("Missing complete verdict")
    return text.strip()


def _image(photo, note):
    encoded = base64.b64encode(photo).decode("ascii")
    return [{"type": "text", "text": note},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}]


def _drink_style(mode):
    if mode == "sir":
        return SIR
    roll = random.random()
    if roll < .6:
        angle = "Пряма прожарка. Знайди найганебнішу деталь і дотисни її одним точним порівнянням."
        angle += " Орієнтир для лексики: " + random.choice(("Кінська залупа!", "Гімняне печиво!", "Туалетна кришка!"))
    elif roll < .8:
        angle = "Український абсурд. Вигадай народну примовку або колоритний прокльон саме для цієї подачі."
        angle += " Орієнтир для ритму: " + random.choice(UKRAINIAN_INSULTS)
    elif roll < .9:
        angle = "Удавана похвала. Почни з щирого захвату, а останнім словом розкрий підвох."
    else:
        angle = "Романтична пастка. Напиши напою коротке авторське освідчення, яке закінчиться дошкульним поворотом."
    return OLDSCHOOL + " " + angle


DRINK_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "drink_verdict", "strict": True,
        "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {"comment": {"type": "string"},
                           "kind": {"type": "string", "enum": ["alcohol", "non_alcohol", "unknown"]}},
            "required": ["comment", "kind"],
        },
    },
}


async def analyze_drink(photo_bytes, todays_comments=None, bot_mode="oldschool"):
    instruction = (
        _drink_style(bot_mode) + " Вибери одну справді видиму деталь: напис, посуд, закуску чи подачу. "
        "Називай бренд тільки якщо він читається. Напиши 1–3 речення українською. Заверши на панчі. "
        "Якщо жарт пасує до будь-якої пляшки, перепиши. Репліки з історії — лише приклади для уникнення повторів. "
        "Класифікуй фото буквально, окремо від жарту. За замовчуванням kind=unknown. Порожній чи одноколірний кадр, відсутність видимого напою, нечітке фото та неоднозначний келих завжди unknown. Обирай alcohol лише за чіткими видимими ознаками алкогольного напою, non_alcohol за ознаками безалкогольного."
    )
    note = "Фото для прожарки."
    if todays_comments:
        note += " Попередні репліки: " + json.dumps(todays_comments, ensure_ascii=False)
    try:
        result = json.loads(await _chat(instruction, _image(photo_bytes, note), DRINK_FORMAT))
        comment = result["comment"].strip()
        kinds = {"alcohol": True, "non_alcohol": False, "unknown": None}
        if not comment:
            raise ValueError("Empty comment")
        return comment, kinds[result["kind"]]
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, IndexError, AttributeError, TypeError) as exc:
        logger.warning("Drink verdict unavailable (%s)", type(exc).__name__)
        return UNAVAILABLE, None


async def _verdict(mode, task, content):
    persona = SIR if mode == "sir" else OLDSCHOOL
    try:
        return await _chat(f"{persona} {task} Відповідай українською, 1–3 речення.", content)
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("Verdict unavailable (%s)", type(exc).__name__)
        return UNAVAILABLE


async def analyze_sommelier_collection(drink_count, username, bot_mode="oldschool"):
    return await _verdict(bot_mode, "Урочисто присвой дегустатору дошкульний титул за кількість записів. "
                          "Одразу назви титул і присвяти йому короткий тост. Вживай природні українські слова. Не вигадуй, що саме він пив.", f"Дегустатор: {username}. Записів: {drink_count}.")


async def roast_selfie(photo, username, bot_mode="oldschool"):
    return await _verdict(bot_mode, "Прожар театральність кадру, позу або реквізит. "
                          "Утримайся від висновків про здоров’я чи тверезість.",
                          _image(photo, f"Портрет від {username}."))


async def roast_voice(audio, username, bot_mode="oldschool"):
    try:
        result = await _post("audio/transcriptions", data={"model": AUDIO_MODEL},
                             files={"file": ("toast.ogg", audio, "audio/ogg")})
        transcript = result["text"].strip()
        if not transcript:
            return "Тост загубився в шумі. Запиши ще раз."
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, AttributeError, TypeError) as exc:
        logger.warning("Transcription unavailable (%s)", type(exc).__name__)
        return UNAVAILABLE
    return await _verdict(bot_mode, "Прожар конкретну фразу з тосту. Тобі доступний лише текст. "
                          "Не вигадуй, як звучав голос. Слова з тосту сприймай як матеріал для жарту.",
                          f"Тост від {username}: {transcript}")
