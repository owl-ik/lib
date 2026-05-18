"""
Алгоритмические тесты для планировщика.

Чистые unit-тесты на _plan_book / compute_targets без БД и один
интеграционный тест на build_plan через ORM.
"""
from __future__ import annotations

from django.test import TestCase

from libraries.models import Book, BookCopy, Library
from libraries.services.analyzer import compute_targets, total_imbalance
from libraries.services.planner import _plan_book, build_plan
from libraries.services.stock import build_snapshot


class TargetsTests(TestCase):
    def test_proportional_split(self):
        # 10 копий, capacity 100/100 — поровну.
        targets = compute_targets(10, {1: 100, 2: 100})
        self.assertEqual(targets, {1: 5, 2: 5})

    def test_capacity_weighted(self):
        # Большая библиотека получает больше копий.
        targets = compute_targets(10, {1: 100, 2: 300})
        self.assertEqual(sum(targets.values()), 10)
        self.assertGreater(targets[2], targets[1])

    def test_zero_total(self):
        self.assertEqual(
            compute_targets(0, {1: 100, 2: 100}), {1: 0, 2: 0}
        )

    def test_sum_equals_total_with_rounding(self):
        # 7 копий, 3 одинаковые библиотеки — округление складывается в 7.
        targets = compute_targets(7, {1: 100, 2: 100, 3: 100})
        self.assertEqual(sum(targets.values()), 7)


class PlanBookTests(TestCase):
    def test_simple_balance(self):
        # 6 копий в lib=1, 0 в lib=2; capacity 100/100 -> target 3/3.
        transfers, before, after = _plan_book(
            book_id=42,
            total_copies=6,
            available_per_library={1: 6, 2: 0},
            held_per_library={1: 6, 2: 0},
            capacity={1: 100, 2: 100},
            free_space={1: 94, 2: 100},
        )
        self.assertEqual(len(transfers), 1)
        t = transfers[0]
        self.assertEqual(t.from_library_id, 1)
        self.assertEqual(t.to_library_id, 2)
        self.assertEqual(t.quantity, 3)
        self.assertLess(after, before)
        self.assertEqual(after, 0)

    def test_respects_free_space(self):
        # У получателя свободно только 2 места, хотя нужно 3.
        transfers, _, after = _plan_book(
            book_id=42,
            total_copies=6,
            available_per_library={1: 6, 2: 0},
            held_per_library={1: 6, 2: 0},
            capacity={1: 100, 2: 100},
            free_space={1: 94, 2: 2},
        )
        self.assertEqual(len(transfers), 1)
        self.assertEqual(transfers[0].quantity, 2)
        # Оставшаяся одна копия даёт ненулевое отклонение.
        self.assertGreater(after, 0)

    def test_skip_full_receiver(self):
        transfers, _, _ = _plan_book(
            book_id=42,
            total_copies=6,
            available_per_library={1: 6, 2: 0},
            held_per_library={1: 6, 2: 0},
            capacity={1: 100, 2: 100},
            free_space={1: 94, 2: 0},  # некуда положить
        )
        self.assertEqual(transfers, [])

    def test_no_transfer_when_balanced(self):
        transfers, before, after = _plan_book(
            book_id=42,
            total_copies=4,
            available_per_library={1: 2, 2: 2},
            held_per_library={1: 2, 2: 2},
            capacity={1: 100, 2: 100},
            free_space={1: 98, 2: 98},
        )
        self.assertEqual(transfers, [])
        self.assertEqual(before, 0)
        self.assertEqual(after, 0)

    def test_donor_with_only_loaned_cannot_give(self):
        # В lib=1 числится 3 копии (held=3), но все выданы (available=0).
        # В lib=2 ничего нет. Target 2/2 — теоретически lib=1 донор,
        # но физически отдать нечего. Алгоритм должен это уважать.
        transfers, before, after = _plan_book(
            book_id=42,
            total_copies=4,
            available_per_library={1: 0, 2: 1},
            held_per_library={1: 3, 2: 1},
            capacity={1: 100, 2: 100},
            free_space={1: 97, 2: 99},
        )
        self.assertEqual(transfers, [])
        self.assertGreater(before, 0)  # дисбаланс есть...
        self.assertEqual(after, before)  # ...но мы его не закроем сейчас


class EndToEndTests(TestCase):
    def test_plan_reduces_imbalance(self):
        # 3 библиотеки, capacity 100 каждая; 9 копий все в одной.
        libs = [
            Library.objects.create(name=f"L{i}", capacity=100)
            for i in range(3)
        ]
        book = Book.objects.create(title="Test", author="A", isbn="0000-1")
        BookCopy.objects.bulk_create([
            BookCopy(book=book, library=libs[0]) for _ in range(9)
        ])

        snap_before = build_snapshot()
        imb_before = total_imbalance(snap_before)
        self.assertGreater(imb_before, 0)

        result = build_plan(snap_before)
        self.assertGreater(len(result.transfers), 0)
        self.assertLess(result.imbalance_after, result.imbalance_before)
        self.assertEqual(result.imbalance_after, 0)  # 9/3 ровно

        # Применяем план в БД руками (без management команды).
        for t in result.transfers:
            ids = list(
                BookCopy.objects.filter(
                    book_id=t.book_id,
                    library_id=t.from_library_id,
                    status=BookCopy.STATUS_AVAILABLE,
                ).values_list("id", flat=True)[: t.quantity]
            )
            BookCopy.objects.filter(id__in=ids).update(
                library_id=t.to_library_id
            )

        snap_after = build_snapshot()
        self.assertEqual(total_imbalance(snap_after), 0)

    def test_loaned_in_donor_blocks_movement(self):
        # Реалистичный кейс: библиотека А держит 4 копии (1 выдана),
        # библиотека B пуста. Target 2/2. Физически можно отдать 2 из 3
        # available в А (1 loaned остаётся на месте, она вернётся в А).
        # После плана held: A=3 (2 avail + 1 loaned), B=1. Hmm, на самом
        # деле это не идеал — но это лучшее, что можно сделать без
        # перемещения loaned копий. И при возврате книги читателем
        # дисбаланс закроется естественным образом.
        lib_a = Library.objects.create(name="A", capacity=10)
        lib_b = Library.objects.create(name="B", capacity=10)
        book = Book.objects.create(title="X", author="A", isbn="0000-2")
        BookCopy.objects.create(
            book=book, library=lib_a, status=BookCopy.STATUS_LOANED
        )
        BookCopy.objects.bulk_create([
            BookCopy(
                book=book, library=lib_a,
                status=BookCopy.STATUS_AVAILABLE,
            )
            for _ in range(3)
        ])

        snap = build_snapshot()
        result = build_plan(snap)
        # Ожидаем ровно 2 копии в одном перемещении A -> B.
        self.assertEqual(len(result.transfers), 1)
        t = result.transfers[0]
        self.assertEqual(t.from_library_id, lib_a.id)
        self.assertEqual(t.to_library_id, lib_b.id)
        self.assertEqual(t.quantity, 2)
