import asyncio
import os
import logging
from dotenv import load_dotenv
load_dotenv()

from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart

from common import init_logger

BOT_TOKEN = os.getenv('BOT_TOKEN')
ALLOWED_UPDATES = ['messages'] # События, на которые может реагировать бот

init_logger() # Инициализация глобального конфига логера
logger = logging.getLogger(__name__) # Инициализация логера для main.py

# Создать/проверить таблицы с БД

# Создать бота
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Подключить роутеры (порядок роутеров важен)

async def main() -> None:
    try:
        # Не отвечать на сообщения, когда бот был афк
        await bot.delete_webhook(drop_pending_updates=True)

        # Удалить кнопки (если пригодится)
        await bot.delete_my_commands(scope=types.BotCommandScopeAllPrivateChats())

        # Настроить отображение Menu (снизу слева которое) для всех личных чатов
        # await bot.set_my_commands(commands=private, scope=types.BotCommandScopeAllPrivateChats())

        # Запустить бота
        await dp.start_polling(bot, allowed_updates=ALLOWED_UPDATES)

    except Exception as e:
        logger.error(f'Ошибка при старте бота: {e}')

asyncio.run(main())