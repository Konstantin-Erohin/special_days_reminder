from sqlalchemy import create_engine # Для создания движка

from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import String, Text, Integer
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

from typing import Optional

# Создать движок
engine = create_engine("sqlite://")

class Base(DeclarativeBase):
    pass


# Описание таблицы users, которая хранит информацию о зарегистрированных пользователях.
# У каждого пользователя может быть много особенных дней.
class Users(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    tlg_id: Mapped[str] = mapped_column(String)
    username: Mapped[Optional[str]]

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, tlg_id={self.tlg_id!r}, username={self.username!r})"


# Описание таблицы special_days, которая хранит информацию об особенных днях.
# Один особенный день может быть назначен только одному пользователю.
# Например у 2-х пользователей в один и тот же день разные события.
class Users(Base):
    __tablename__ = "special_days"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer)
    day: Mapped[str] = mapped_column(String)
    event: Mapped[str] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, user_id={self.user_id!r}, day={self.day!r}, event={self.event!r})"