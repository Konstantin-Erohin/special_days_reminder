from datetime import date

from sqlalchemy import Date, ForeignKey, String, Text, cast, create_engine, delete, event, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship


# Движок БД под SQLite
engine = create_engine("sqlite:///database.db")


# SQLAlchemy вызывает эту функцию при открытии каждого нового соединения с БД.
@event.listens_for(engine, "connect")
# SQLAlchemy передаёт два аргумента, но connection_record здесь не используется.
def enable_foreign_keys(dbapi_connection, connection_record):
    with dbapi_connection:
        # Включаем проверку внешних ключей для этого соединения и закрываем курсор.
        # Это нужно для SQLite, если переходить на PostgreSQL, то там проверка
        # внешних ключей срабатывает автоматически.
        dbapi_connection.execute("PRAGMA foreign_keys=ON").close()


# DeclarativeBase создаёт для Base реестр моделей и общую схему таблиц.
# User и SpecialDay наследуются от Base, чтобы их таблицы попали в Base.metadata.
class Base(DeclarativeBase):
    pass


# Связь между таблицами хранится в одном столбце, special_days.user_id.
# Внешний ключ ставим на стороне «много», потому что каждая заметка
# хранит ID одного владельца. Несколько заметок могут иметь один и тот же user_id.
#
# Например, в users есть пользователь с id=7. В special_days у заметок
# с id=10 и id=11 указан user_id=7. Обе заметки принадлежат этому пользователю.
# По ForeignKey("users.id") SQLAlchemy выводит условие для обеих сторон:
# users.id = special_days.user_id.
class User(Base):
    __tablename__ = "users"

    # id используется для связей внутри БД, а уникальный tlg_id хранит ID из Telegram.
    id: Mapped[int] = mapped_column(primary_key=True)
    tlg_id: Mapped[int] = mapped_column(unique=True)
    # У пользователя может не быть имени в формате @username.
    username: Mapped[str | None]
    # relationship создаёт свойство Python. Отдельный столбец для списка в users не нужен.
    # При обращении к user.special_days SQLAlchemy берёт user.id (например, 7)
    # и получает список всех объектов SpecialDay с user_id=7 (заметки 10 и 11).
    # Mapped[list["SpecialDay"]] указывает тип списка. Имя класса в кавычках,
    # потому что SpecialDay объявлен ниже.
    # back_populates="user" указывает на парное свойство SpecialDay.user.
    special_days: Mapped[list["SpecialDay"]] = relationship(back_populates="user")


# Таблица заметок. Каждая запись хранит дату и текст события одного пользователя.
class SpecialDay(Base):
    __tablename__ = "special_days"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Здесь хранится внутренний ID владельца из users.id.
    # Владелец обязателен. Индекс помогает искать заметки по user_id.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date] = mapped_column(Date)
    event: Mapped[str] = mapped_column(Text)
    # При обращении к note.user SQLAlchemy берёт note.user_id (например, 7)
    # и получает один объект User с id=7.
    # back_populates="special_days" указывает на парное свойство User.special_days.
    # Оба свойства используют один внешний ключ, объявленный в user_id выше.
    user: Mapped[User] = relationship(back_populates="special_days")


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_notes_for_reminders(days: list[str]) -> list[tuple[SpecialDay, int]]:
    # Сравниваем даты в формате ДД.ММ. Например, 2000-01-03 из БД даёт "03.01".
    query = (
        # Берём заметку и Telegram ID её владельца для отправки в личный чат.
        select(SpecialDay, User.tlg_id)
        .join(User, SpecialDay.user_id == User.id)
        .where(func.strftime("%d.%m", SpecialDay.day).in_(days))
        .order_by(SpecialDay.id)
    )
    with Session(engine) as session:
        # Выполняем запрос. Каждая строка содержит объект SpecialDay и Telegram ID владельца.
        rows = session.execute(query)
        notes = []

        # Распаковываем строку и добавляем пару в список.
        for note, telegram_id in rows:
            notes.append((note, telegram_id))

        # Если строк нет, вернём [].
        return notes


def save_special_day(telegram_id: int, username: str | None, day: date, event_text: str) -> None:
    # Подготавливает запрос на вставку в таблицу users. В запрос попадут tlg_id=123456789 и username="kostya"
    user_insert = insert(User).values(tlg_id=telegram_id, username=username)
    # Дополняет запрос правилом для SQLite. Если вставить строку мешает уже существующая запись
    # с таким же уникальным значением, нужно обновить существующую запись.
    upsert_user = user_insert.on_conflict_do_update(
        # Указывает, по какому столбцу определять совпадение. В этом случае SQLite проверяет
        # уникальный tlg_id. Если 123456789 уже есть в users, срабатывает обновление.
        index_elements=[User.tlg_id],
        # Говорит, что именно обновить. Слева "username" — столбец существующей записи. Справа 
        # user_insert.excluded.username — имя из строки, которую мы пытались вставить, то есть "kostya"
        # Это как SQL-запрос: ON CONFLICT (tlg_id) DO UPDATE SET username = excluded.username
        set_={"username": user_insert.excluded.username},
    # .returning(User.id) просит SQLite вернуть внутренний ID пользователя после вставки
    # или обновления. Он нужен, чтобы записать владельца заметки в special_days.user_id
    ).returning(User.id)

    with Session(engine) as session:
        # session.begin() здесь указан, чтобы вручную не делать commit или rollback при ошибке.
        with session.begin():
            # .scalar_one() возвращает первую строку первого столбца. Если столбцов несколько, то вернёт то, что в 1.
            # Если строк несколько, то вернёт ошибку (для множества строк нужно использовать .all())
            user_id = session.execute(upsert_user).scalar_one() # Возвращает User.id благодаря .returning(User.id)
            # Добавить заметку
            session.add(SpecialDay(user_id=user_id, day=day, event=event_text))


def get_special_days(telegram_id: int) -> list[SpecialDay]:
    # Связываем заметки с владельцем по user_id и ищем его по ID из Telegram.
    query = (
        select(SpecialDay)
        .join(User, SpecialDay.user_id == User.id)
        .where(User.tlg_id == telegram_id)
        # Сортировка по id
        .order_by(SpecialDay.id)
    )
    with Session(engine) as session:
        # Собирает эти объекты в обычный список Python. Если заметок нет, получится [].
        result = session.scalars(query).all()
        return result


def delete_special_day(telegram_id: int, note_id: str) -> bool:
    # Удаляем запись, только если совпали и ID заметки, и её владелец.
    owner_id = select(User.id).where(User.tlg_id == telegram_id).scalar_subquery()
    query = (
        delete(SpecialDay)
        .where(cast(SpecialDay.id, String) == note_id, SpecialDay.user_id == owner_id)
        .returning(SpecialDay.id)
    )
    with Session(engine) as session:
        with session.begin():
            return session.execute(query).scalar_one_or_none() is not None
