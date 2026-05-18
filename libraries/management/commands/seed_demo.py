"""
Засеять БД синтетическими данными.

Не пытается быть реалистичным каталогом — нужно лишь дать материал, на котором
видна работа алгоритма: библиотеки с разной вместимостью и заведомо
несбалансированное распределение копий популярных книг.
"""
from __future__ import annotations

import random

from django.core.management.base import BaseCommand
from django.db import transaction

from libraries.models import Book, BookCopy, Library


LIB_NAMES = [
    "Центральная", "Северная", "Южная", "Западная", "Восточная",
    "Университетская", "Детская", "Технологическая", "Историческая",
    "Литературная", "Семейная", "Городская №12",
]

AUTHORS = [
    ("Лев Толстой", ["Война и мир", "Анна Каренина", "Воскресение"]),
    ("Фёдор Достоевский", ["Преступление и наказание", "Идиот", "Братья Карамазовы"]),
    ("Антон Чехов", ["Палата №6", "Вишнёвый сад", "Дама с собачкой"]),
    ("Михаил Булгаков", ["Мастер и Маргарита", "Собачье сердце", "Белая гвардия"]),
    ("Иван Тургенев", ["Отцы и дети", "Рудин"]),
    ("Александр Пушкин", ["Капитанская дочка", "Евгений Онегин"]),
    ("Николай Гоголь", ["Мёртвые души", "Тарас Бульба"]),
    ("Михаил Лермонтов", ["Герой нашего времени"]),
    ("Иван Бунин", ["Тёмные аллеи"]),
    ("Андрей Платонов", ["Котлован"]),
]


class Command(BaseCommand):
    help = "Сгенерировать тестовые библиотеки, книги и копии с заведомым перекосом."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--libraries", type=int, default=6)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument(
            "--copies-per-title", type=int, default=20,
            help="Среднее число копий на одну книгу (распределяется неравномерно).",
        )
        parser.add_argument(
            "--reset", action="store_true",
            help="Очистить таблицы перед заполнением.",
        )

    @transaction.atomic
    def handle(self, *args, **opts) -> None:
        rng = random.Random(opts["seed"])
        n_libs = opts["libraries"]
        copies_per_title = opts["copies_per_title"]

        if opts["reset"]:
            self.stdout.write("Очищаю существующие данные...")
            BookCopy.objects.all().delete()
            Book.objects.all().delete()
            Library.objects.all().delete()

        if Library.objects.exists() or Book.objects.exists():
            self.stdout.write(self.style.WARNING(
                "В БД уже есть данные. Используйте --reset, чтобы перезаписать."
            ))
            return

        libraries: list[Library] = []
        for i in range(n_libs):
            name = LIB_NAMES[i % len(LIB_NAMES)]
            if i >= len(LIB_NAMES):
                name = f"{name} {i // len(LIB_NAMES) + 1}"
            # вместимость: 50..500, ступенчато — будут заметно разные
            capacity = rng.choice([50, 80, 120, 200, 300, 500])
            libraries.append(
                Library.objects.create(
                    name=name,
                    address=f"г. Город, ул. Книжная, д. {i + 1}",
                    capacity=capacity,
                )
            )

        # книги
        books: list[Book] = []
        isbn_counter = 1
        for author, titles in AUTHORS:
            for title in titles:
                books.append(Book.objects.create(
                    title=title,
                    author=author,
                    isbn=f"978-0-{isbn_counter:07d}-0",
                ))
                isbn_counter += 1

        # Распределение копий: для перекоса —
        # 1) сосредоточим много копий популярных книг в одной библиотеке;
        # 2) часть книг вообще не появится в части библиотек.
        copies_to_create: list[BookCopy] = []
        # учёт текущей загрузки, чтобы не лезть за capacity
        load: dict[int, int] = {lib.id: 0 for lib in libraries}

        # «горячие» книги — первая треть
        hot_books = books[: max(1, len(books) // 3)]
        cold_books = books[len(books) // 3:]

        # горячие — концентрируем в первых двух библиотеках
        hot_dump_libs = libraries[:2]
        for book in hot_books:
            n_copies = max(2, int(rng.gauss(copies_per_title, copies_per_title / 3)))
            for _ in range(n_copies):
                lib = rng.choice(hot_dump_libs)
                # пара процентов копий — выданы (loaned)
                status = (
                    BookCopy.STATUS_LOANED if rng.random() < 0.05
                    else BookCopy.STATUS_AVAILABLE
                )
                if load[lib.id] >= lib.capacity:
                    # не лезет — кладём в любую с местом
                    fitters = [l for l in libraries if load[l.id] < l.capacity]
                    if not fitters:
                        continue
                    lib = rng.choice(fitters)
                copies_to_create.append(BookCopy(book=book, library=lib, status=status))
                load[lib.id] += 1

        # холодные — раскидываем неравномерно: некоторые библиотеки получают ноль
        for book in cold_books:
            n_copies = max(1, int(rng.gauss(copies_per_title // 2, copies_per_title / 4)))
            # из всех библиотек случайно выбираем подмножество, куда вообще пойдут
            target_libs = rng.sample(libraries, k=rng.randint(1, max(1, n_libs // 2)))
            for _ in range(n_copies):
                lib = rng.choice(target_libs)
                if load[lib.id] >= lib.capacity:
                    fitters = [l for l in target_libs if load[l.id] < l.capacity]
                    if not fitters:
                        fitters = [l for l in libraries if load[l.id] < l.capacity]
                    if not fitters:
                        continue
                    lib = rng.choice(fitters)
                status = (
                    BookCopy.STATUS_LOANED if rng.random() < 0.05
                    else BookCopy.STATUS_AVAILABLE
                )
                copies_to_create.append(BookCopy(book=book, library=lib, status=status))
                load[lib.id] += 1

        BookCopy.objects.bulk_create(copies_to_create, batch_size=1000)

        self.stdout.write(self.style.SUCCESS(
            f"Готово: {len(libraries)} библиотек, {len(books)} книг, "
            f"{len(copies_to_create)} экземпляров."
        ))
