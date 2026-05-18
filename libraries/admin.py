from django.contrib import admin

from .models import (
    Book,
    BookCopy,
    Library,
    RedistributionPlan,
    TransferAction,
)


@admin.register(Library)
class LibraryAdmin(admin.ModelAdmin):
    list_display = ("name", "capacity", "address")
    search_fields = ("name", "address")


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "isbn")
    search_fields = ("title", "author", "isbn")


@admin.register(BookCopy)
class BookCopyAdmin(admin.ModelAdmin):
    list_display = ("book", "library", "status")
    list_filter = ("status", "library")
    search_fields = ("book__title", "book__isbn")
    raw_id_fields = ("book", "library")


class TransferActionInline(admin.TabularInline):
    model = TransferAction
    extra = 0
    raw_id_fields = ("book", "from_library", "to_library")


@admin.register(RedistributionPlan)
class RedistributionPlanAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at",
        "status",
        "strategy",
        "imbalance_before",
        "imbalance_after",
    )
    list_filter = ("status", "strategy")
    inlines = [TransferActionInline]


@admin.register(TransferAction)
class TransferActionAdmin(admin.ModelAdmin):
    list_display = ("plan", "book", "from_library", "to_library", "quantity")
    list_filter = ("plan",)
    raw_id_fields = ("plan", "book", "from_library", "to_library")
