import asyncio
import logging
import re
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from sqlalchemy.exc import SQLAlchemyError

from common import save_special_day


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
        "Чтобы добавить заметку на дату, отправьте /add. "
        "Для отмены ввода используйте /cancel."
    )


@router.message(Command("add"))
async def add(message: Message, state: FSMContext) -> None:
    # Повторная команда /add сбрасывает предыдущий ввод и начинает диалог заново.
    await state.clear()
    await state.set_state(AddSpecialDay.waiting_for_date)
    await message.answer("Укажите дату в формате ДД.ММ.ГГГГ, например 03.11.2026.")


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext) -> None:
    if await state.get_state() is None:
        await message.answer("Сейчас вы не добавляете заметку. Чтобы начать, отправьте /add.")
        return

    # При отмене удаляем состояние и дату, если пользователь уже её ввёл.
    await state.clear()
    await message.answer("Добавление заметки отменено.")


@router.message(AddSpecialDay.waiting_for_date)
async def receive_date(message: Message, state: FSMContext) -> None:
    value = (message.text or "").strip()
    # Сначала проверяем, что день и месяц записаны двумя цифрами, а год — четырьмя.
    if not re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", value):
        await message.answer("Введите дату в формате ДД.ММ.ГГГГ, например 03.11.2026.")
        return

    # Затем проверяем, существует ли дата в календаре, включая високосные годы.
    try:
        day = datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        await message.answer("Такой даты нет. Введите существующую дату в формате ДД.ММ.ГГГГ.")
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
    formatted_day = day.strftime("%d.%m.%Y")
    await message.answer(f"Заметка на {formatted_day} сохранена.")
