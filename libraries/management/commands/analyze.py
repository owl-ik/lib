"""
Команда analyze — показывает текущее состояние и насколько оно «кривое».

Без аргументов даёт сводку по сети. С --book <isbn> или --book-id <id> — детальный
расклад по одной книге.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from libraries.models import Book
from libraries.services.analyzer import imbalances_for_book, total_imbalance
from libraries.services.stock import build_snapshot


class Command(BaseCommand):
    help = "Показать текущее распределение запасов и метрику дисбаланса."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--book", help="ISBN книги для детального вывода.")
        parser.add_argument("--book-id", type=int, help="ID книги для детального вывода.")
        parser.add_argument(
            "--top", type=int, default=10,
            help="Сколько самых перекошенных книг показать в общей сводке.",
        )

    def handle(self, *args, **opts) -> None:
        snap = build_snapshot()

        self.stdout.write(self.style.MIGRATE_HEADING("Библиотеки:"))
        for lib_id, name in sorted(snap.library_names.items(), key=lambda x: x[1]):
            cap = snap.library_capacity[lib_id]
            load = snap.library_load.get(lib_id, 0)
            self.stdout.write(
                f"  {name:<25} вместимость={cap:>4}  "
                f"занято={load:>4} ({load * 100 // cap if cap else 0}%)  "
                f"свободно={cap - load}"
            )

        if opts["book"] or opts["book_id"]:
            book = self._resolve_book(opts)
            self._print_book(book, snap)
            return

        # общий обзор
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Дисбаланс:"))
        per_book = []
        for book_id in snap.total_per_book:
            imb = imbalances_for_book(book_id, snap)
            per_book.append((imb.deviation, book_id, imb))
        per_book.sort(reverse=True)

        grand_total = sum(d for d, _, _ in per_book)
        self.stdout.write(
            f"  Всего книг в каталоге: {len(per_book)}"
        )
        self.stdout.write(
            f"  Суммарная метрика дисбаланса (|actual - target|, "
            f"по AVAILABLE): {grand_total}"
        )

        top = opts["top"]
        self.stdout.write("")
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Топ-{top} самых перекошенных книг:")
        )
        book_titles = dict(
            Book.objects.filter(
                id__in=[b for _, b, _ in per_book[:top]]
            ).values_list("id", "title")
        )
        for dev, book_id, imb in per_book[:top]:
            title = book_titles.get(book_id, f"book_id={book_id}")
            self.stdout.write(
                f"  [{dev:>3}] {title} (всего копий: {imb.total_copies})"
            )

    def _resolve_book(self, opts) -> Book:
        if opts["book_id"]:
            return Book.objects.get(pk=opts["book_id"])
        try:
            return Book.objects.get(isbn=opts["book"])
        except Book.DoesNotExist as exc:
            raise CommandError(f"Книга с ISBN {opts['book']!r} не найдена") from exc

    def _print_book(self, book: Book, snap) -> None:
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Книга: {book.title} ({book.author}, ISBN {book.isbn})"
        ))
        imb = imbalances_for_book(book.id, snap)
        self.stdout.write(f"  Всего копий по сети: {imb.total_copies}")
        self.stdout.write(
            f"  Суммарное отклонение |actual - target|: {imb.deviation}"
        )
        self.stdout.write("")
        self.stdout.write(
            f"  {'Библиотека':<25} {'есть':>6} {'нужно':>6} {'дельта':>7}"
        )
        for lib_id, name in sorted(snap.library_names.items(), key=lambda x: x[1]):
            current = imb.current_per_library.get(lib_id, 0)
            target = imb.target_per_library.get(lib_id, 0)
            delta = current - target
            marker = ""
            if delta > 0:
                marker = "  излишек"
            elif delta < 0:
                marker = "  нужно"
            self.stdout.write(
                f"  {name:<25} {current:>6} {target:>6} {delta:>+7}{marker}"
            )
