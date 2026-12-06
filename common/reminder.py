import asyncio
import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from sqlalchemy.exc import SQLAlchemyError

from common.db_conf import get_notes_for_reminders


logger = logging.getLogger(__name__)
TIMEZONE = ZoneInfo("Asia/Omsk")
REMINDER_START = time(9, 0)
REMINDER_END = time(10, 0)
# Обычно повторяем проверку через 60 секунд.
CHECK_INTERVAL = 60
# Ключ — сколько дней осталось до события, значение — подпись в сообщении.
REMINDER_LABELS = {
    7: "через 7 дней", 
    2: "через 2 дня", 
    0: "сегодня"
}

# Функция send_event_notification() выполняет одну проверку. Она ищет заметки, о которых пора напомнить сегодня, 
# отправляет сообщения и возвращает число секунд до следующей проверки.
# bot - нужен для отправки сообщений
# now - время, которое передал run_reminder()
# sent_today — набор отметок об отправке из run_reminder().
# Параметр указывает на тот же набор, который передал run_reminder().
async def send_event_notification(bot: Bot, now: datetime, sent_today: set[tuple[int, int, date, str]]) -> int:
    local_now = now.astimezone(TIMEZONE)
    # Проверяем заметки с 09:00 включительно до 10:00 по Омску.
    if not REMINDER_START <= local_now.time() < REMINDER_END:
        return CHECK_INTERVAL

    # .date() берёт только календарную дату.
    today = local_now.date()
    # От сегодняшней даты отсчитываем 7, 2 и 0 дней вперёд. Например,
    # 27 декабря проверяем 3 января, 29 декабря и 27 декабря.
    labels_by_day = {}
    # .items() выдаёт пары из словаря. На первом проходе это (7, "через 7 дней"), поэтому days_ahead = 7, а label = "через 7 дней"
    for days_ahead, label in REMINDER_LABELS.items():
        # Прибавляем 7 дней к 27 декабря. event_date получает дату 2027-01-03. Переход на январь и в новый год Python учитывает сам
        event_date = today + timedelta(days=days_ahead)
        # Преобразуем строку в формат "03.01"
        formatted_day = event_date.strftime("%d.%m")
        # Записываем подпись под ключом "03.01". Теперь в словаре {"03.01": "через 7 дней"}
        labels_by_day[formatted_day] = label
        # На каждом проходе добавляется одна запись. После цикла labels_by_day содержит:
        # {
        #     "03.01": "через 7 дней",
        #     "29.12": "через 2 дня",
        #     "27.12": "сегодня",
        # }

    # Получаем подходящие заметки. Синхронный запрос к SQLite выполняем в отдельном потоке.
    # list(labels_by_day) берёт ключи словаря: ["03.01", "29.12", "27.12"]
    # Т.к. здесь асинхронный код, то через .to_thread() первым аргументом вызываем функцию,
    # а вторым аргументом указываем, какой аргумент передать уже внутрь get_notes_for_reminders.
    # Это тоже самое, как синхронно сделать get_notes_for_reminders(list(labels_by_day)).
    notes = await asyncio.to_thread(get_notes_for_reminders, list(labels_by_day))
    for note, telegram_id in notes:
        # По этой комбинации проверяем, отправляли ли сегодня именно эту заметку этому человеку.
        reminder = (note.id, telegram_id, note.day, note.event)
        if reminder in sent_today:
            continue

        # Форматируем дату
        formatted_day = note.day.strftime("%d.%m")
        # when ищет текст по ключу formatted_day. Например ключ formatted_day "27.12" выдаст текст "сегодня"
        when = labels_by_day[formatted_day]
        # Подготовить сообщения для пользователя
        text = f"Напоминание - {when} ({formatted_day})\n\n{note.event}"
        try:
            # Длинная заметка может не поместиться в одно сообщение, дробим.
            for offset in range(0, len(text), 2000):
                part = text[offset:offset + 2000]
                if part.strip():
                    # parse_mode=None говорит Telegram показать текст заметки как есть. 
                    # Например, если пользователь написал <важно> или _текст_, эти символы останутся
                    # частью заметки, даже если у бота позже включат HTML или Markdown по умолчанию.
                    await bot.send_message(telegram_id, part, parse_mode=None)
        except TelegramRetryAfter as error:
            # Если бот отправляет сообщения слишком часто, Telegram возвращает retry_after.
            # Ждём как минимум столько секунд, сколько указал Telegram.
            return max(CHECK_INTERVAL, error.retry_after)
        except TelegramAPIError:
            # Не отмечаем заметку как отправленную. Повторим попытку при следующей проверке.
            logger.exception("Не удалось отправить напоминание о заметке %s", note.id)
            continue

        # Отмечаем отправку только после успешного ответа Telegram.
        # add() меняет содержимое общего набора. Присваивание sent_today = {...}
        # создало бы новый набор только для локального имени внутри этой функции.
        sent_today.add(reminder)

    return CHECK_INTERVAL


# Функция run_reminder запускает сам reminder для отправки сообщений пользователям.
# bot нужен для отправки сообщений. stopped — сигнал, который main.py выставляет при выключении бота
async def run_reminder(bot: Bot, stopped: asyncio.Event) -> None:
    # Создаём sent_today один раз перед циклом. На каждой проверке передаём этот же набор.
    # После успешной отправки send_event_notification() добавляет туда
    # отметку в виде кортежа (ID заметки, Telegram ID владельца, дата события, текст заметки).
    sent_today: set[tuple[int, int, date, str]] = set()
    # current_day хранит дату, к которой относятся эти отметки.
    # При запуске он равен None, потому что цикл ещё не начинался.
    current_day = None
    # stopped.is_set() возвращает True, если main.py уже вызвал stopped.set(). Пока сигнала нет, цикл работает
    while not stopped.is_set():
        # На каждом проходе now получает текущее время по Омску
        now = datetime.now(TIMEZONE)

        # now.date() берёт из now только дату. Если она отличается от сохранённой, запоминаем новую дату 
        # и очищаем набор. При первом запуске это тоже происходит, потому что current_day ещё равен None. 
        # В течение того же дня отметки остаются в наборе, и бот пропускает уже отправленные напоминания.
        if now.date() != current_day:
            current_day = now.date()
            sent_today.clear()

        try:
            # await ждёт окончания проверки. Отметки уже добавлены в общий набор,
            # поэтому их видно на следующем проходе. Функция возвращает только delay,
            # то есть число секунд до следующей проверки, обычно 60.
            delay = await send_event_notification(bot, now, sent_today)
        except SQLAlchemyError:
            # Если ошибка, 
            logger.exception("Не удалось обработать напоминания")
            delay = CHECK_INTERVAL

        try:
            # Обычно ждём CHECK_INTERVAL секунд. Если Telegram ограничил отправку,
            # delay учитывает паузу из retry_after. При остановке бота выходим из ожидания сразу.
            await asyncio.wait_for(stopped.wait(), timeout=delay)
        except TimeoutError:
            # Если delay секунд прошло, а сигнал остановки так и не пришёл, wait_for() выбрасывает TimeoutError. 
            # Здесь это нормальная ситуация: пора снова проверить напоминания. pass игнорирует ошибку
            # и цикл идёт на следующий проход.
            pass
