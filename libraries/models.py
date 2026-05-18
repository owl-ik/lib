from django.core.exceptions import ValidationError
from django.db import models


class Library(models.Model):
    name = models.CharField(max_length=200, unique=True)
    address = models.CharField(max_length=300, blank=True)
    capacity = models.PositiveIntegerField(
        help_text="Максимальное количество экземпляров, которые может хранить библиотека",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Book(models.Model):
    title = models.CharField(max_length=300)
    author = models.CharField(max_length=200)
    isbn = models.CharField(max_length=20, unique=True)

    class Meta:
        ordering = ["title"]
        indexes = [models.Index(fields=["author"])]

    def __str__(self) -> str:
        return f"{self.title} ({self.author})"


class BookCopy(models.Model):
    STATUS_AVAILABLE = "available"
    STATUS_LOANED = "loaned"
    STATUS_IN_TRANSIT = "in_transit"
    STATUS_CHOICES = [
        (STATUS_AVAILABLE, "На полке"),
        (STATUS_LOANED, "Выдана читателю"),
        (STATUS_IN_TRANSIT, "Перемещается"),
    ]

    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="copies")
    library = models.ForeignKey(
        Library, on_delete=models.PROTECT, related_name="copies"
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_AVAILABLE
    )

    class Meta:
        indexes = [
            models.Index(fields=["library", "book"]),
            models.Index(fields=["book", "library"]),
            models.Index(fields=["status"]),
            models.Index(fields=["library", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.book.title} @ {self.library.name} [{self.status}]"


class RedistributionPlan(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_APPLIED = "applied"
    STATUS_DISCARDED = "discarded"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Черновик"),
        (STATUS_APPLIED, "Применён"),
        (STATUS_DISCARDED, "Отменён"),
    ]

    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT
    )
    strategy = models.CharField(
        max_length=50,
        default="capacity_weighted",
        help_text="Идентификатор стратегии планирования (для воспроизводимости)",
    )
    imbalance_before = models.FloatField(
        null=True, blank=True,
        help_text="Метрика дисбаланса до применения плана (сумма абсолютных отклонений)",
    )
    imbalance_after = models.FloatField(
        null=True, blank=True,
        help_text="Прогнозируемая метрика дисбаланса после применения плана",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Plan #{self.pk} ({self.status}, {self.created_at:%Y-%m-%d %H:%M})"


class TransferAction(models.Model):
    plan = models.ForeignKey(
        RedistributionPlan, on_delete=models.CASCADE, related_name="actions"
    )
    book = models.ForeignKey(Book, on_delete=models.PROTECT)
    from_library = models.ForeignKey(
        Library, on_delete=models.PROTECT, related_name="outgoing_transfers"
    )
    to_library = models.ForeignKey(
        Library, on_delete=models.PROTECT, related_name="incoming_transfers"
    )
    quantity = models.PositiveIntegerField()
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["plan", "book"]),
        ]

    def clean(self) -> None:
        if self.from_library_id == self.to_library_id:
            raise ValidationError("Источник и получатель должны различаться")
        if self.quantity <= 0:
            raise ValidationError("Количество должно быть положительным")

    def __str__(self) -> str:
        return (
            f"{self.quantity}x {self.book.title}: "
            f"{self.from_library.name} -> {self.to_library.name}"
        )
