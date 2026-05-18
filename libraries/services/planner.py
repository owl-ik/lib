"""
Планировщик перераспределения.

Для каждой книги отдельно:
  1. Берём целевое распределение (см. analyzer.compute_targets).
  2. Считаем «доноров» (held > target) и «получателей» (held < target).
  3. Жадно стыкуем: самый большой излишек уходит к самой большой нужде,
     пока обе стороны не закроются. На каждом шаге проверяем, что у
     получателя физически есть место (free_space > 0).

Почему жадный, а не транспортная задача?
  - Цель — равенство по копиям, а не минимизация расстояния. Стоимостей
    перемещения мы не моделируем (это легко добавить позже).
  - Жадный matching по сортированным спискам — O(K log K) на книгу, где
    K — число библиотек. При постоянной стоимости даёт оптимум по
    суммарному числу перемещений.
  - При большом числе книг алгоритм линеен по их числу.

Ограничения, которые алгоритм соблюдает:
  - перемещать можно только AVAILABLE (loaned / in_transit остаются);
  - получатель не переполняется (free_space обновляется по ходу плана);
  - если у донора нет копий конкретной книги — он не донор по этой книге.

Точки расширения (намеренно не реализованы — это MVP):
  - матрица расстояний → транспортная задача;
  - учёт спроса (история выдач) → вес в compute_targets вместо capacity;
  - минимальная партия, чтобы избегать одиночных пересылок.
"""
from __future__ import annotations

from dataclasses import dataclass

from .analyzer import compute_targets
from .stock import StockSnapshot


@dataclass(frozen=True)
class PlannedTransfer:
    book_id: int
    from_library_id: int
    to_library_id: int
    quantity: int
    reason: str = ""


@dataclass
class PlanResult:
    transfers: list[PlannedTransfer]
    imbalance_before: int
    imbalance_after: int

    @property
    def moved_copies(self) -> int:
        return sum(t.quantity for t in self.transfers)


def _plan_book(
    book_id: int,
    total_copies: int,
    available_per_library: dict[int, int],
    held_per_library: dict[int, int],
    capacity: dict[int, int],
    free_space: dict[int, int],
) -> tuple[list[PlannedTransfer], int, int]:
    """План для одной книги.

    Возвращает (transfers, deviation_before, deviation_after_plan).

    Ключевая идея: дисбаланс считаем по `held` (физически числится за
    библиотекой, включая выдачи) — то, что реально вернётся на полку.
    А «двигать» можем только `available`.

    `free_space` мутируется по мере планирования: учёт переполнения
    работает и между книгами — план не уложит в одну библиотеку больше
    копий, чем у неё свободно мест.
    """
    targets = compute_targets(total_copies, capacity)
    held = {
        lib_id: held_per_library.get(lib_id, 0) for lib_id in capacity
    }
    available = {
        lib_id: available_per_library.get(lib_id, 0)
        for lib_id in capacity
    }

    deviation_before = sum(
        abs(held[lib_id] - targets.get(lib_id, 0))
        for lib_id in capacity
    )

    donors: list[list[int]] = []  # [surplus_to_move, library_id]
    receivers: list[list[int]] = []  # [need, library_id]
    for lib_id in capacity:
        diff = held[lib_id] - targets.get(lib_id, 0)
        if diff > 0:
            # Отдать можем только то, что физически на полке.
            movable = min(diff, available[lib_id])
            if movable > 0:
                donors.append([movable, lib_id])
        elif diff < 0:
            receivers.append([-diff, lib_id])

    donors.sort(reverse=True)
    receivers.sort(reverse=True)

    transfers: list[PlannedTransfer] = []

    r_idx = 0
    d_idx = 0
    while r_idx < len(receivers) and d_idx < len(donors):
        r_need, r_id = receivers[r_idx]
        d_surplus, d_id = donors[d_idx]

        if r_need <= 0:
            r_idx += 1
            continue
        if d_surplus <= 0:
            d_idx += 1
            continue

        space = free_space.get(r_id, 0)
        if space <= 0:
            receivers[r_idx][0] = 0
            r_idx += 1
            continue

        qty = min(r_need, d_surplus, space)
        if qty <= 0:
            r_idx += 1
            continue

        transfers.append(
            PlannedTransfer(
                book_id=book_id,
                from_library_id=d_id,
                to_library_id=r_id,
                quantity=qty,
                reason=(
                    f"held {held[d_id]}->target {targets[d_id]}; "
                    f"held {held[r_id]}->target {targets[r_id]}"
                ),
            )
        )

        receivers[r_idx][0] -= qty
        donors[d_idx][0] -= qty
        free_space[r_id] -= qty
        free_space[d_id] = free_space.get(d_id, 0) + qty
        held[d_id] -= qty
        held[r_id] += qty
        available[d_id] -= qty
        available[r_id] += qty

    deviation_after = sum(
        abs(held[lib_id] - targets.get(lib_id, 0))
        for lib_id in capacity
    )

    return transfers, deviation_before, deviation_after


def build_plan(snapshot: StockSnapshot) -> PlanResult:
    """Сформировать полный план по всем книгам."""
    free_space = {
        lib_id: snapshot.free_space(lib_id)
        for lib_id in snapshot.library_capacity
    }
    transfers: list[PlannedTransfer] = []
    imbalance_before = 0
    imbalance_after = 0

    avail_by_book: dict[int, dict[int, int]] = {}
    for (lib_id, book_id), qty in snapshot.available.items():
        avail_by_book.setdefault(book_id, {})[lib_id] = qty

    held_by_book: dict[int, dict[int, int]] = {}
    for (lib_id, book_id), qty in snapshot.held.items():
        held_by_book.setdefault(book_id, {})[lib_id] = qty

    book_ids = sorted(
        snapshot.total_per_book.keys(),
        key=lambda bid: snapshot.total_per_book[bid],
        reverse=True,
    )

    for book_id in book_ids:
        total = snapshot.total_per_book.get(book_id, 0)
        if total == 0:
            continue
        avail = avail_by_book.get(book_id, {})
        held = held_by_book.get(book_id, {})
        sub_transfers, dev_before, dev_after = _plan_book(
            book_id=book_id,
            total_copies=total,
            available_per_library=avail,
            held_per_library=held,
            capacity=snapshot.library_capacity,
            free_space=free_space,
        )
        transfers.extend(sub_transfers)
        imbalance_before += dev_before
        imbalance_after += dev_after

    return PlanResult(
        transfers=transfers,
        imbalance_before=imbalance_before,
        imbalance_after=imbalance_after,
    )
