import asyncio
import logging
import re
from datetime import date

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from sqlalchemy.exc import SQLAlchemyError

from common import delete_special_day, get_special_days, save_special_day


logger = logging.getLogger(__name__)
router = Router()


# Шаги диалога: сначала дата, затем текст события.
class AddSpecialDay(StatesGroup):
    waiting_for_date = State()
    waiting_for_event = State()


# Обработчики команд идут перед обработчиками состояний, чтобы команды работали во время ввода.
@router.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(
        "Чтобы добавить заметку на дату, отправьте /add.\n"
        "Чтобы посмотреть свои заметки, отправьте /list.\n"
        "Чтобы удалить заметку, отправьте /delete ID.\n"
        "Для отмены ввода используйте /cancel.\n"
    )


# Добавление заметки
@router.message(Command("add"))
async def add(message: Message, state: FSMContext) -> None:
    # Повторная команда /add сбрасывает предыдущий ввод и начинает диалог заново.
    await state.clear()
    await state.set_state(AddSpecialDay.waiting_for_date)
    await message.answer("Укажите день и месяц в формате ДД.ММ, например 03.11.")


# Отмена создания заметки
@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext) -> None:
    if await state.get_state() is None:
        await message.answer("Сейчас вы не добавляете заметку. Чтобы начать, отправьте /add.")
        return

    # При отмене удаляем состояние и дату, если пользователь уже её ввёл.
    await state.clear()
    await message.answer("Добавление заметки отменено.")


# Просмотр созданных заметок
@router.message(Command("list"))
async def list_special_days(message: Message) -> None:
    user = message.from_user

    try:
        notes = await asyncio.to_thread(get_special_days, user.id)
    except SQLAlchemyError:
        logger.exception("Ошибка загрузки заметок")
        await message.answer("Не удалось загрузить заметки. Попробуйте /list ещё раз.")
        return

    if not notes:
        await message.answer("У вас пока нет заметок. Чтобы добавить заметку, отправьте /add.")
        return

    lines = ["Ваши заметки:"]
    for note in notes:
        formatted_day = note.day.strftime("%d.%m")
        lines.append(f"ID {note.id} - {formatted_day} - {note.event}")

    # Длинный список отправляем частями, чтобы уложиться в лимит Telegram.
    reply = "\n\n".join(lines)
    chunk_size = 2000
    for offset in range(0, len(reply), chunk_size):
        # parse_mode=None говорит Telegram показать текст заметки как есть. 
        # Например, если пользователь написал <важно> или _текст_, эти символы останутся
        # частью заметки, даже если у бота позже включат HTML или Markdown по умолчанию.
        await message.answer(reply[offset:offset + chunk_size], parse_mode=None)


@router.message(Command("delete"))
async def delete_note(message: Message, command: CommandObject) -> None:
    user = message.from_user

    # Берёт текст после /delete и убирает пробелы по краям
    note_id = (command.args or "").strip()
    try:
        deleted = await asyncio.to_thread(delete_special_day, user.id, note_id)
    except SQLAlchemyError:
        logger.exception("Ошибка удаления заметки")
        await message.answer("Не удалось удалить заметку. Попробуйте ещё раз.")
        return

    if deleted:
        await message.answer(f"Заметка с ID {note_id} удалена.")
    else:
        await message.answer("Заметка с таким ID не найдена среди ваших заметок.")


@router.message(AddSpecialDay.waiting_for_date)
async def receive_date(message: Message, state: FSMContext) -> None:
    value = (message.text or "").strip()
    # Сначала проверяем, что день и месяц записаны двумя цифрами.
    if not re.fullmatch(r"[0-9]{2}\.[0-9]{2}", value):
        await message.answer("Введите дату в формате ДД.ММ, например 03.11.")
        return

    # Столбец DATE требует год. Берём високосный 2000-й, чтобы хранить и 29 февраля.
    # При отправке напоминаний год из БД игнорируется. Парсит дату из сообщения пользователя.
    parts = value.split(".")
    day_number = int(parts[0])
    month = int(parts[1])
    try:
        day = date(2000, month, day_number)
    except ValueError:
        await message.answer("Такой даты нет. Введите существующую дату в формате ДД.ММ.")
        return

    # Сохраняем дату в состоянии, чтобы использовать её после получения текста.
    await state.update_data(day=day)
    await state.set_state(AddSpecialDay.waiting_for_event)
    await message.answer("Введите текст события.")


@router.message(AddSpecialDay.waiting_for_event)
async def receive_event(message: Message, state: FSMContext) -> None:
    event_text = (message.text or "").strip()
    # Пустые сообщения и команды не должны становиться текстом заметки.
    if not event_text or event_text.startswith("/"):
        await message.answer("Введите текст события или отправьте /cancel для отмены.")
        return

    # Вытащить дату события, которая сохраняется на этапе AddSpecialDay.waiting_for_date
    data = await state.get_data()
    day = data["day"]
    user = message.from_user
    try:
        # Синхронный запрос к SQLite выполняем в отдельном потоке, чтобы бот продолжал обрабатывать сообщения.
        await asyncio.to_thread(save_special_day, user.id, user.username, day, event_text)
    except SQLAlchemyError:
        logger.exception("Ошибка сохранения заметки")
        # Сохраняем состояние и дату, чтобы пользователь мог повторить отправку текста.
        await message.answer("Не удалось сохранить заметку. Отправьте текст ещё раз.")
        return

    # Очищаем состояние после успешной записи в БД.
    await state.clear()
    formatted_day = day.strftime("%d.%m")
    await message.answer(f"Заметка на {formatted_day} сохранена.")
