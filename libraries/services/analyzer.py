"""
Анализ дисбаланса: расчёт целевого распределения и метрики «насколько
кривое сейчас распределение».

Целевое распределение для книги X — сколько копий «должно» быть в каждой
библиотеке. Простейшая, объяснимая стратегия — пропорция вместимости:
  target[lib] = round(total_copies_of_X * capacity[lib] / total_capacity)

Это близко к реальности: большая библиотека обычно имеет больший поток,
и удерживать там больше копий популярной книги выгоднее.

Округление round() даёт сумму, которая может отличаться от total на ±n.
Поправляем «хвосты» по методу наибольших дробных частей (метод Гамильтона),
чтобы сумма таргетов точно совпала с общим количеством копий.
"""
from __future__ import annotations

from dataclasses import dataclass

from .stock import StockSnapshot


@dataclass
class BookImbalance:
    book_id: int
    total_copies: int
    target_per_library: dict[int, int]
    current_per_library: dict[int, int]

    @property
    def deviation(self) -> int:
        """|actual - target| — целое число копий «не на месте»."""
        keys = (
            set(self.target_per_library) | set(self.current_per_library)
        )
        return sum(
            abs(
                self.current_per_library.get(k, 0)
                - self.target_per_library.get(k, 0)
            )
            for k in keys
        )


def compute_targets(
    total_copies: int, capacity: dict[int, int]
) -> dict[int, int]:
    """Распределить `total_copies` пропорционально вместимости.

    Используется метод наибольших остатков (Хэмилтон): сначала floor от
    идеальной доли, потом «лишние» единицы раздаём библиотекам с
    наибольшей дробной частью. Это гарантирует sum(targets) ==
    total_copies и минимизирует ошибку округления.
    """
    if total_copies == 0 or not capacity:
        return {lib_id: 0 for lib_id in capacity}

    total_capacity = sum(capacity.values())
    if total_capacity == 0:
        # Все библиотеки нулевой вместимости — кладём всё в первую,
        # вызывающий код всё равно потом не сможет ничего туда положить.
        first = next(iter(capacity))
        return {
            lib_id: (total_copies if lib_id == first else 0)
            for lib_id in capacity
        }

    ideal: dict[int, float] = {}
    floor_target: dict[int, int] = {}
    for lib_id, cap in capacity.items():
        share = total_copies * cap / total_capacity
        ideal[lib_id] = share
        floor_target[lib_id] = int(share)

    remainder = total_copies - sum(floor_target.values())
    # Сортировка по убыванию дробной части; при равенстве — по убыванию
    # вместимости (большие библиотеки получают «лишнее» первыми).
    fractional = sorted(
        capacity.keys(),
        key=lambda k: (ideal[k] - floor_target[k], capacity[k]),
        reverse=True,
    )
    for lib_id in fractional[:remainder]:
        floor_target[lib_id] += 1
    return floor_target


def imbalances_for_book(
    book_id: int, snapshot: StockSnapshot
) -> BookImbalance:
    total = snapshot.total_per_book.get(book_id, 0)
    target = compute_targets(total, snapshot.library_capacity)
    # «Текущее» считаем по held (available + loaned): таргет и факт
    # сравнимы, потому что оба учитывают копии, которые физически
    # числятся за библиотекой и вернутся туда же.
    current = {
        lib_id: snapshot.held.get((lib_id, book_id), 0)
        for lib_id in snapshot.library_capacity
    }
    return BookImbalance(
        book_id=book_id,
        total_copies=total,
        target_per_library=target,
        current_per_library=current,
    )


def total_imbalance(snapshot: StockSnapshot) -> float:
    """Интегральная метрика: сумма |held - target| по всем книгам.

    0 = идеальный баланс, чем больше — тем хуже. Считается по held,
    а не только available: иначе всплеск выдач выглядел бы как
    «улучшение баланса», что неверно.
    """
    total = 0
    for book_id in snapshot.total_per_book:
        imb = imbalances_for_book(book_id, snapshot)
        total += imb.deviation
    return total
