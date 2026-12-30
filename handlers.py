import asyncio
import io
import logging
import re
from contextlib import suppress

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, ReplyParameters
from telegram.error import BadRequest, NetworkError, TelegramError
from telegram.ext import ContextTypes
import database
import ai_service

logger = logging.getLogger(__name__)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привіт! Я Пивний Бот. 🍺\n"
        "Надішли мені фото свого напою, і я його врахую!\n"
        "Також можеш подивитися /top і /stats.\n\n"
        "🎤 Надішли голосове — прожарю твій тост!\n"
        "🤳 Підпиши фото «селфі» — прожарю кадр!\n\n"
        "💬 Просто пиши в особисті або в групу. Відповідаю на кожне текстове повідомлення, яке бачу, без тегів і команд. "
        "Для відповіді надсилаю текст в OpenAI. У перепалці матюкаюсь в обох режимах.\n\n"
        "⚙️ Використовуй команду /menu, щоб обрати версію бота (Сэр бирбот або Олдскул бирбот)!"
    )

async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    current_mode = await database.get_user_mode(user_id)
    
    # Format message with styling
    mode_text = "🎩 *Сэр бирбот*" if current_mode == "sir" else "🍺 *Олдскул бирбот*"
    
    text = (
        "⚙️ *Налаштування версії бота*\n\n"
        f"Поточний активний режим: {mode_text}\n\n"
        "Оберіть бажану версію:\n"
        "🎩 *Сэр бирбот* — вишуканий англійський лорд, що критикує з витонченим сарказмом джентльмена, без грубощів.\n"
        "🍺 *Олдскул бирбот* — класичний, прямий та нещадний барний критик із гострим слівцем."
    )
    
    keyboard = [
        [
            InlineKeyboardButton("🎩 Сэр бирбот", callback_data="set_mode_sir"),
            InlineKeyboardButton("🍺 Олдскул бирбот", callback_data="set_mode_oldschool")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(text, reply_markup=reply_markup, parse_mode="Markdown")

async def handle_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    data = query.data
    
    if data == "set_mode_sir":
        new_mode = "sir"
        mode_text = "🎩 *Сэр бирбот*"
    elif data == "set_mode_oldschool":
        new_mode = "oldschool"
        mode_text = "🍺 *Олдскул бирбот*"
    else:
        return
        
    await database.set_user_mode(user_id, new_mode)
    
    text = (
        "⚙️ *Налаштування версії бота*\n\n"
        f"Поточний активний режим: {mode_text}\n\n"
        "Оберіть бажану версію:\n"
        "🎩 *Сэр бирбот* — вишуканий англійський лорд, що критикує з витонченим сарказмом джентльмена, без грубощів.\n"
        "🍺 *Олдскул бирбот* — класичний, прямий та нещадний барний критик із гострим слівцем."
    )
    
    keyboard = [
        [
            InlineKeyboardButton("🎩 Сэр бирбот", callback_data="set_mode_sir"),
            InlineKeyboardButton("🍺 Олдскул бирбот", callback_data="set_mode_oldschool")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="Markdown")

def _address_roast(comment, first_name):
    # Add the name only in Telegram, outside the shared history and model input.
    name = " ".join((first_name or "").split())[:48]
    if name and "\n\n🎭 " in comment:
        return f"🎯 {name}\n\n{comment}"
    return comment


async def _typing(message):
    with suppress(TelegramError):
        await message.reply_chat_action("typing", connect_timeout=2, read_timeout=2)


async def _download_media(message, media):
    # Only repeat reads. Never repeat the AI request, database write or message send.
    for attempt in range(3):
        try:
            file = await media.get_file(connect_timeout=8, read_timeout=12)
            buffer = io.BytesIO()
            await file.download_to_memory(buffer, connect_timeout=8, read_timeout=20)
            return buffer.getvalue()
        except TelegramError as exc:
            logger.warning("Telegram media read %d failed (%s)", attempt + 1, type(exc).__name__)
            if isinstance(exc, BadRequest) or not isinstance(exc, NetworkError) or attempt == 2:
                break
            await asyncio.sleep(0.5 * (attempt + 1))
    await message.reply_text("Не вдалося завантажити файл із Telegram. Надішли його ще раз.")
    return None


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_name = user.username or user.first_name
    await _typing(update.message)
    raw_bytes = await _download_media(update.message, update.message.photo[-1])
    if raw_bytes is None:
        return
    try:
        await update.message.set_reaction(reaction="👀")
    except Exception:
        pass

    # Retrieve bot mode
    bot_mode = await database.get_user_mode(user.id)

    # Check if this is a selfie
    caption = (update.message.caption or "").lower()
    selfie_keywords = ["селфі", "selfie", "моє фото", "дивись на мене"]
    is_selfie = any(kw in caption for kw in selfie_keywords)

    if is_selfie:
        result = await ai_service.roast_selfie(raw_bytes, user_name, bot_mode=bot_mode)
        if bot_mode == "sir":
            result = f"🎩 Світський портрет\n\n{result}"
        else:
            result = _address_roast(result, user.first_name)
        await update.message.reply_text(result)
        return

    # Regular drink photo flow
    todays_comments = await database.get_todays_comments()
    ai_comment, is_alcoholic = await ai_service.analyze_drink(raw_bytes, todays_comments, bot_mode=bot_mode)
    reply = _address_roast(ai_comment, user.first_name) if bot_mode == "oldschool" else ai_comment
    
    if is_alcoholic is False:
        try:
            await update.message.set_reaction(reaction="🤢" if bot_mode == "sir" else "🤮")
        except Exception:
            pass

    if is_alcoholic is not True:
        await update.message.reply_text(reply)
        return

    await database.add_drink(user.id, user_name, ai_comment=ai_comment)
    count = await database.get_user_stats(user.id)

    if bot_mode == "sir":
        suffix = f"(Це ваша {count}-а порція напою в моєму записнику.)"
    else:
        suffix = f"(Це твій {count}-й напій у моєму списку!)"

    await update.message.reply_text(
        f"{reply}\n\n"
        f"{suffix}"
    )

    # Every 7 drinks — roast the sommelier and award a title
    if count % 7 == 0:
        await _typing(update.message)
        roast = await ai_service.analyze_sommelier_collection(count, user_name, bot_mode=bot_mode)
        header = f"🏅 МОМЕНТ ІСТИНИ, {user_name.upper()}!"
        if bot_mode == "sir":
            header = f"🎖 УРОЧИСТЕ ПРИСВОЄННЯ ТИТУЛУ, {user_name.upper()}!"
        await update.message.reply_text(
            f"{header}\n\n{roast}"
        )


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_name = user.username or user.first_name

    await _typing(update.message)
    try:
        await update.message.set_reaction(reaction="🎤")
    except Exception:
        pass

    voice_bytes = await _download_media(update.message, update.message.voice)
    if voice_bytes is None:
        return

    bot_mode = await database.get_user_mode(user.id)

    result = await ai_service.roast_voice(voice_bytes, user_name, bot_mode=bot_mode)
    header = f"🎤 Тост від {user_name}"
    await update.message.reply_text(
        f"{header}\n\n{result}"
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.from_user or msg.from_user.is_bot or not msg.text:
        return
    private = msg.chat.type == "private"
    parent = msg.reply_to_message
    to_bot = bool(parent and parent.from_user and parent.from_user.id == context.bot.id)
    handle = "@" + context.bot.username
    mentions = msg.parse_entities(types=[MessageEntity.MENTION])
    mentioned = any(value.casefold() == handle.casefold() for value in mentions.values())
    # CommandHandler already verifies the target username for /chat@bot.
    command = re.match(r"^/chat(?:" + re.escape(handle) + r")?(?:\s+|$)", msg.text, re.IGNORECASE)
    text = msg.text[command.end():] if command else msg.text
    if command and not text.strip():
        await msg.reply_text("Просто пиши сюди, без тегів і команд.")
        return
    if mentioned:
        text = re.sub(re.escape(handle) + r"\b", "", text, flags=re.IGNORECASE).strip(" ,:")

    # Only the bot's own quoted message can supply extra context in groups.
    previous = (parent.text or "") if to_bot else ""
    if private and not parent:
        previous = context.chat_data.get("last_exchange", "")
    reply = await ai_service.chat_reply(text or "Агов!", previous)
    await msg.reply_text(reply, reply_parameters=ReplyParameters(
        message_id=msg.message_id, allow_sending_without_reply=True
    ))
    logger.info("Text reply delivered")
    if private:
        data = context.chat_data
        timer = data.pop("chat_expiry", None)
        if timer:
            timer.cancel()
        data["last_exchange"] = f"Автор: {text[:350]}\nБірбот: {reply}"
        data["chat_expiry"] = asyncio.get_running_loop().call_later(600, data.pop, "last_exchange", None)

async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    top_users = await database.get_top_users()
    bot_mode = await database.get_user_mode(update.effective_user.id)
    if not top_users:
        if bot_mode == "sir":
            await update.message.reply_text("На превеликий жаль, ніхто ще не задокументував свої дегустації. Станьте першим першопрохідцем! 🍺")
        else:
            await update.message.reply_text("Поки що ніхто нічого не пив. Будь першим! 🍺")
        return

    if bot_mode == "sir":
        text = "🏆 Реєстр поважних дегустаторів:\n\n"
        for i, (username, count) in enumerate(top_users, 1):
            text += f"{i}. Вельмишановний {username}: {count} дегустацій\n"
    else:
        text = "🏆 Топ сомельє:\n\n"
        for i, (username, count) in enumerate(top_users, 1):
            text += f"{i}. {username}: {count} порцій\n"

    await update.message.reply_text(text)

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    count = await database.get_user_stats(user.id)
    bot_mode = await database.get_user_mode(user.id)

    if count == 0:
        if bot_mode == "sir":
            await update.message.reply_text("Ви ще не зволили розділити дегустацію зі мною. Надішліть, будь ласка, фото напою! 🍻")
        else:
            await update.message.reply_text("Ти ще нічого не пив зі мною. Надішли фото напою! 🍻")
    else:
        if bot_mode == "sir":
            await update.message.reply_text(f"📊 Ваша шляхетна статистика, пане {user.username or user.first_name}:\n\nКількість задокументованих дегустацій: {count} 🍺")
        else:
            await update.message.reply_text(f"📊 Твоя статистика, {user.username or user.first_name}:\n\nВипито порцій: {count} 🍺")

