import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, types
from aiogram.fsm.storage.memory import SimpleEventIsolation
from dotenv import load_dotenv

from common import init_logger, init_db
from handlers import special_days
from common import run_reminder

load_dotenv()

BOT_TOKEN = os.getenv('BOT_TOKEN')
ALLOWED_UPDATES = ['message']  # События, на которые может реагировать бот


async def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit('Укажите BOT_TOKEN в файле .env или в переменных окружения.')

    init_logger()  # Инициализация глобального конфига логера
    logger = logging.getLogger(__name__)  # Инициализация логера для main.py

    try:
        # Создать/проверить таблицы с БД
        init_db()

        # Создать бота
        bot = Bot(token=BOT_TOKEN)
        # Обрабатываем сообщения одного пользователя в одном чате по очереди.
        # Если он отправит дату и сразу текст события, обработчик даты успеет
        # переключить состояние на ожидание текста.
        dp = Dispatcher(events_isolation=SimpleEventIsolation())

        # Подключить роутеры (порядок роутеров важен)
        dp.include_router(special_days.router)

        # async with bot управляет HTTP-сессией бота и закрывает её при выходе из блока
        async with bot:
            # Пропустить сообщения, полученные, пока бот был отключён
            await bot.delete_webhook(drop_pending_updates=True)

            # Проверяем напоминания параллельно с обработкой команд.
            stopped = asyncio.Event()
            reminder_task = asyncio.create_task(run_reminder(bot, stopped))
            try:
                # close_bot_session=False оставляет HTTP-сессию открытой после остановки polling. 
                # Её закроет внешний async with bot. Сам бот и reminder использую общую HTTP-сессию,
                # поэтому нельзя, чтобы бот закрыл её до того, как reminder отправит всем сообщения.
                await dp.start_polling(bot, allowed_updates=ALLOWED_UPDATES, close_bot_session=False)
            # finally выполняется, когда polling завершается, в том числе при ошибке. stopped.set() будит задачу, 
            # если она ждёт следующей проверки. Если она уже отправляет напоминания, она закончит текущую проверку и
            # выйдет из цикла. await reminder_task дожидается этого, и только потом async with bot закрывает HTTP-сессию.
            finally:
                # Даём задаче напоминаний завершиться до закрытия соединения с Telegram.
                stopped.set()
                await reminder_task
    except Exception:
        logger.exception('Ошибка при старте бота')
        raise


if __name__ == '__main__':
    asyncio.run(main())
