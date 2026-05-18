"""
Срез текущего состояния запасов по сети библиотек.

Здесь сосредоточены все обращения к БД, нужные планировщику и анализатору.
Это нарочно отделено от логики, чтобы:
  - алгоритм можно было покрыть юнит-тестами без БД;
  - при росте данных эту прослойку можно заменить (материализованная
    таблица остатков, обновляемая сигналами / периодической задачей).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Count, Q

from libraries.models import BookCopy, Library


@dataclass
class StockSnapshot:
    """Срез запасов в момент времени T.

    Все словари индексируются числовыми id, чтобы алгоритм работал быстро
    и не таскал ORM-объекты.
    """

    library_capacity: dict[int, int] = field(default_factory=dict)
    library_load: dict[int, int] = field(default_factory=dict)
    """Сколько всего экземпляров (любого статуса) сейчас числится за библиотекой.

    Loaned-копии остаются «прикреплены» к выдавшей библиотеке — туда же
    они физически вернутся, поэтому занимаемое место считаем по ним тоже.
    """

    available: dict[tuple[int, int], int] = field(default_factory=dict)
    """(library_id, book_id) -> сколько копий на полке (доступно к перемещению)."""

    held: dict[tuple[int, int], int] = field(default_factory=dict)
    """(library_id, book_id) -> всего числится за библиотекой (available + loaned).

    Loaned-копии «принадлежат» выдавшей библиотеке: читатель вернёт их именно
    туда, и место они физически занимают там же. Поэтому для расчёта таргета
    мы смотрим на held, а не только на available.
    """

    total_per_book: dict[int, int] = field(default_factory=dict)
    """book_id -> всего копий по сети (любого статуса)."""

    library_names: dict[int, str] = field(default_factory=dict)

    def free_space(self, library_id: int) -> int:
        return self.library_capacity[library_id] - self.library_load.get(library_id, 0)

    def stock_at(self, library_id: int, book_id: int) -> int:
        return self.available.get((library_id, book_id), 0)


_HELD_STATUSES = (BookCopy.STATUS_AVAILABLE, BookCopy.STATUS_LOANED)


def build_snapshot() -> StockSnapshot:
    """Собрать снимок одним проходом по БД.

    Запросы:
      1. Все библиотеки (capacity + общая загрузка held).
      2. Available копии по (lib, book).
      3. Held (available+loaned) копии по (lib, book) — нужно для расчёта таргета.
      4. Всего копий каждой книги.

    Все запросы агрегированные и используют индексы из BookCopy.Meta.
    Итого: O(1) запросов (4), независимо от размера данных.

    in_transit копии намеренно исключены — это копии, для которых перемещение
    уже стартовало; они не могут быть учтены ни в исходной, ни в целевой
    библиотеке, пока перевозка не завершится.
    """
    snap = StockSnapshot()

    libs = (
        Library.objects
        .annotate(
            held_copies=Count(
                "copies",
                filter=Q(copies__status__in=_HELD_STATUSES),
            ),
        )
        .values("id", "name", "capacity", "held_copies")
    )
    for row in libs:
        snap.library_capacity[row["id"]] = row["capacity"]
        snap.library_load[row["id"]] = row["held_copies"]
        snap.library_names[row["id"]] = row["name"]

    available_rows = (
        BookCopy.objects
        .filter(status=BookCopy.STATUS_AVAILABLE)
        .values("library_id", "book_id")
        .annotate(qty=Count("id"))
    )
    for row in available_rows:
        snap.available[(row["library_id"], row["book_id"])] = row["qty"]

    held_rows = (
        BookCopy.objects
        .filter(status__in=_HELD_STATUSES)
        .values("library_id", "book_id")
        .annotate(qty=Count("id"))
    )
    for row in held_rows:
        snap.held[(row["library_id"], row["book_id"])] = row["qty"]

    totals = (
        BookCopy.objects
        .filter(status__in=_HELD_STATUSES)
        .values("book_id")
        .annotate(qty=Count("id"))
    )
    for row in totals:
        snap.total_per_book[row["book_id"]] = row["qty"]

    return snap
