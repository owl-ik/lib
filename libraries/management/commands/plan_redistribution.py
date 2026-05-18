"""
Команда plan_redistribution — построить план перемещения копий и (по флагу)
сохранить его в БД как RedistributionPlan/TransferAction.

Без --save план просто печатается в консоль (dry-run по умолчанию).
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from libraries.models import Book, RedistributionPlan, TransferAction
from libraries.services.planner import build_plan
from libraries.services.stock import build_snapshot


class Command(BaseCommand):
    help = "Построить план перераспределения копий между библиотеками."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--save", action="store_true",
            help="Сохранить план как черновик в БД (без применения).",
        )
        parser.add_argument(
            "--limit", type=int, default=50,
            help="Сколько строк плана показать в выводе (по умолчанию 50).",
        )

    def handle(self, *args, **opts) -> None:
        snap = build_snapshot()
        result = build_plan(snap)

        self.stdout.write(self.style.MIGRATE_HEADING("План перераспределения"))
        self.stdout.write(
            f"  Перемещений: {len(result.transfers)}, "
            f"копий: {result.moved_copies}"
        )
        self.stdout.write(
            f"  Дисбаланс до: {result.imbalance_before}, "
            f"после (прогноз): {result.imbalance_after}, "
            f"улучшение: {result.imbalance_before - result.imbalance_after}"
        )

        if not result.transfers:
            self.stdout.write(self.style.SUCCESS(
                "  Перемещения не требуются — сеть уже сбалансирована "
                "в пределах возможного."
            ))
            return

        # Подтянем названия одним запросом
        book_titles = dict(
            Book.objects
            .filter(id__in={t.book_id for t in result.transfers})
            .values_list("id", "title")
        )

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Первые {min(opts['limit'], len(result.transfers))} строк плана:"
        ))
        for t in result.transfers[: opts["limit"]]:
            self.stdout.write(
                f"  {t.quantity:>3}x  "
                f"{book_titles.get(t.book_id, t.book_id):<35}  "
                f"{snap.library_names[t.from_library_id]:<20} -> "
                f"{snap.library_names[t.to_library_id]:<20}  "
                f"[{t.reason}]"
            )

        if not opts["save"]:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING(
                "Это dry-run. Добавьте --save, чтобы сохранить план как черновик, "
                "а затем apply_plan <id>, чтобы применить."
            ))
            return

        with transaction.atomic():
            plan = RedistributionPlan.objects.create(
                strategy="capacity_weighted",
                imbalance_before=result.imbalance_before,
                imbalance_after=result.imbalance_after,
                notes=f"Перемещений: {len(result.transfers)}",
            )
            TransferAction.objects.bulk_create(
                [
                    TransferAction(
                        plan=plan,
                        book_id=t.book_id,
                        from_library_id=t.from_library_id,
                        to_library_id=t.to_library_id,
                        quantity=t.quantity,
                        reason=t.reason,
                    )
                    for t in result.transfers
                ],
                batch_size=500,
            )
        self.stdout.write(self.style.SUCCESS(
            f"План сохранён: RedistributionPlan id={plan.pk} (статус draft). "
            f"Примените: ./manage.py apply_plan {plan.pk}"
        ))
