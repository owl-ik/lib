"""
Команда apply_plan <plan_id> — применить ранее сохранённый план.

Применение = для каждого TransferAction взять `quantity` AVAILABLE-копий
указанной книги из from_library и переместить в to_library.

Делаем под `transaction.atomic` с `select_for_update`, чтобы:
  - параллельные выдачи копий не «увели» нужные экземпляры из-под нас;
  - в случае любой ошибки откатить полностью (план либо применяется
    целиком, либо никак).
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from libraries.models import BookCopy, RedistributionPlan


class Command(BaseCommand):
    help = "Применить ранее сохранённый план перераспределения."

    def add_arguments(self, parser) -> None:
        parser.add_argument("plan_id", type=int)

    def handle(self, *args, **opts) -> None:
        plan_id = opts["plan_id"]
        try:
            plan = RedistributionPlan.objects.get(pk=plan_id)
        except RedistributionPlan.DoesNotExist as exc:
            raise CommandError(f"План id={plan_id} не найден") from exc

        if plan.status == RedistributionPlan.STATUS_APPLIED:
            raise CommandError(f"План id={plan_id} уже применён")
        if plan.status == RedistributionPlan.STATUS_DISCARDED:
            raise CommandError(f"План id={plan_id} отменён, нельзя применить")

        moved = 0
        skipped = 0
        with transaction.atomic():
            actions = list(plan.actions.select_related("book", "from_library", "to_library"))
            for action in actions:
                # выбираем ровно quantity AVAILABLE-копий из источника.
                # select_for_update нужен, чтобы конкурирующий процесс не
                # пометил эту же копию как loaned пока мы её двигаем.
                copies = list(
                    BookCopy.objects
                    .select_for_update(skip_locked=True)
                    .filter(
                        book_id=action.book_id,
                        library_id=action.from_library_id,
                        status=BookCopy.STATUS_AVAILABLE,
                    )[: action.quantity]
                )
                if len(copies) < action.quantity:
                    # частично — возьмём сколько есть и пометим в логе.
                    # это нормальная ситуация при долгом разрыве между планом
                    # и его применением.
                    skipped += action.quantity - len(copies)
                if not copies:
                    continue
                BookCopy.objects.filter(id__in=[c.id for c in copies]).update(
                    library_id=action.to_library_id
                )
                moved += len(copies)

            plan.status = RedistributionPlan.STATUS_APPLIED
            plan.applied_at = timezone.now()
            plan.save(update_fields=["status", "applied_at"])

        self.stdout.write(self.style.SUCCESS(
            f"План id={plan_id} применён. Перемещено копий: {moved}."
        ))
        if skipped:
            self.stdout.write(self.style.WARNING(
                f"Пропущено копий (не нашлось на полке к моменту применения): {skipped}. "
                f"Это может произойти, если между планированием и применением "
                f"копии были выданы. Запустите plan_redistribution заново."
            ))
