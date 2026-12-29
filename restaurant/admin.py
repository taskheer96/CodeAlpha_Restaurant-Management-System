from decimal import Decimal

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import F
from django.utils.html import format_html

from .models import (
    Category,
    DiningTable,
    InventoryItem,
    MenuItem,
    Order,
    OrderItem,
    RecipeIngredient,
    Reservation,
    StockMovement,
)
from .services import (
    adjust_inventory_stock,
    transition_order_status,
    transition_reservation_status,
)

admin.site.site_header = f"{settings.RESTAURANT_NAME} Administration"
admin.site.site_title = f"{settings.RESTAURANT_NAME} Admin"
admin.site.index_title = "Restaurant Operations & Reporting Control Panel"


class StockStatusFilter(admin.SimpleListFilter):
    title = "stock status"
    parameter_name = "stock_status"

    def lookups(self, request, model_admin):
        return (
            ("out_of_stock", "Out of Stock"),
            ("low_stock", "Low Stock"),
            ("alerts", "All Alerts (Low + Out)"),
            ("in_stock", "Healthy Stock"),
        )

    def queryset(self, request, queryset):
        if self.value() == "out_of_stock":
            return queryset.filter(quantity_in_stock__lte=0)
        if self.value() == "low_stock":
            return queryset.filter(quantity_in_stock__gt=0, quantity_in_stock__lte=F("reorder_level"))
        if self.value() == "alerts":
            return queryset.filter(quantity_in_stock__lte=F("reorder_level"))
        if self.value() == "in_stock":
            return queryset.filter(quantity_in_stock__gt=F("reorder_level"))
        return queryset


class StockMovementInline(admin.TabularInline):
    model = StockMovement
    extra = 0
    can_delete = False
    readonly_fields = (
        "movement_type",
        "quantity_change",
        "previous_quantity",
        "new_quantity",
        "reference_order",
        "note",
        "created_by",
        "created_at",
    )

    def has_add_permission(self, request, obj=None):
        return False


class RecipeIngredientInline(admin.TabularInline):
    model = RecipeIngredient
    extra = 1
    autocomplete_fields = ("inventory_item",)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ("menu_item", "quantity", "unit_price", "line_total", "special_instructions")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "display_order", "item_count", "is_active")
    list_editable = ("display_order", "is_active")
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}

    @admin.display(description="Menu Items")
    def item_count(self, obj):
        return obj.menu_items.count()


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "sku",
        "quantity_display",
        "reorder_level",
        "stock_badge",
        "unit_cost",
        "stock_value_display",
        "supplier",
        "updated_at",
    )
    list_filter = (StockStatusFilter, "unit", "is_active")
    search_fields = ("name", "sku", "supplier")
    ordering = ("name",)
    inlines = [StockMovementInline]
    actions = ["restock_to_double_reorder"]

    @admin.display(description="In Stock", ordering="quantity_in_stock")
    def quantity_display(self, obj):
        return f"{obj.quantity_in_stock} {obj.unit}"

    @admin.display(description="Stock Value")
    def stock_value_display(self, obj):
        return f"{settings.RESTAURANT_CURRENCY}{obj.stock_value}"

    @admin.display(description="Status")
    def stock_badge(self, obj):
        if obj.is_out_of_stock:
            color, bg, label = "#991b1b", "#fee2e2", "OUT OF STOCK"
        elif obj.is_low_stock:
            color, bg, label = "#92400e", "#fef3c7", "LOW STOCK"
        else:
            color, bg, label = "#166534", "#dcfce7", "IN STOCK"
        return format_html(
            '<span style="background:{};color:{};padding:2px 8px;border-radius:12px;'
            'font-size:11px;font-weight:600;white-space:nowrap;">{}</span>',
            bg,
            color,
            label,
        )

    @admin.action(description="Restock selected items to 2x reorder level")
    def restock_to_double_reorder(self, request, queryset):
        restocked = 0
        for item in queryset:
            target = max(item.reorder_level * 2, Decimal("1.000"))
            delta = target - item.quantity_in_stock
            if delta > 0:
                adjust_inventory_stock(
                    inventory_item=item,
                    quantity_change=delta,
                    movement_type=StockMovement.MovementType.RESTOCK,
                    note="Admin bulk restock to 2x reorder level",
                    user=request.user,
                )
                restocked += 1
        self.message_user(
            request,
            f"Restocked {restocked} inventory item(s) to 2x reorder level.",
            level=messages.SUCCESS,
        )


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "inventory_item",
        "movement_type",
        "quantity_change",
        "previous_quantity",
        "new_quantity",
        "reference_order",
        "created_by",
    )
    list_filter = ("movement_type", "created_at")
    search_fields = ("inventory_item__name", "note", "reference_order__order_number")
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in StockMovement._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "category",
        "price_display",
        "is_available",
        "is_vegetarian",
        "prep_availability",
        "max_servings",
        "preparation_time_minutes",
    )
    list_filter = ("category", "is_available", "is_vegetarian", "is_spicy")
    list_editable = ("is_available",)
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}
    inlines = [RecipeIngredientInline]

    @admin.display(description="Price", ordering="price")
    def price_display(self, obj):
        return f"{settings.RESTAURANT_CURRENCY}{obj.price}"

    @admin.display(description="Orderable")
    def prep_availability(self, obj):
        if obj.can_prepare:
            return format_html(
                '<span style="color:#166534;font-weight:600;">Ready</span>'
            )
        return format_html(
            '<span style="color:#991b1b;font-weight:600;">Unavailable</span>'
        )

    @admin.display(description="Est. Servings")
    def max_servings(self, obj):
        val = obj.max_servings_available
        return "Untracked" if val is None else val


@admin.register(DiningTable)
class DiningTableAdmin(admin.ModelAdmin):
    list_display = ("table_number", "capacity", "location", "status_badge", "status", "is_active")
    list_filter = ("status", "location", "is_active")
    list_editable = ("status", "is_active")
    search_fields = ("table_number", "notes")

    @admin.display(description="Current State")
    def status_badge(self, obj):
        palette = {
            "available": ("#166534", "#dcfce7"),
            "occupied": ("#991b1b", "#fee2e2"),
            "reserved": ("#1e40af", "#dbeafe"),
            "maintenance": ("#475569", "#e2e8f0"),
        }
        color, bg = palette.get(obj.status, ("#334155", "#f1f5f9"))
        return format_html(
            '<span style="background:{};color:{};padding:2px 8px;border-radius:12px;'
            'font-size:11px;font-weight:600;">{}</span>',
            bg,
            color,
            obj.get_status_display().upper(),
        )


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = (
        "reservation_code",
        "customer_name",
        "customer_phone",
        "table",
        "party_size",
        "reservation_time",
        "duration_minutes",
        "status_badge",
    )
    list_filter = ("status", "table__location", "reservation_time")
    search_fields = ("reservation_code", "customer_name", "customer_phone", "customer_email")
    date_hierarchy = "reservation_time"
    readonly_fields = ("reservation_code", "created_at", "updated_at")
    actions = ["mark_confirmed", "mark_seated", "mark_completed", "mark_cancelled"]

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        palette = {
            "pending": ("#92400e", "#fef3c7"),
            "confirmed": ("#1e40af", "#dbeafe"),
            "seated": ("#6b21a8", "#f3e8ff"),
            "completed": ("#166534", "#dcfce7"),
            "cancelled": ("#991b1b", "#fee2e2"),
            "no_show": ("#475569", "#e2e8f0"),
        }
        color, bg = palette.get(obj.status, ("#334155", "#f1f5f9"))
        return format_html(
            '<span style="background:{};color:{};padding:2px 8px;border-radius:12px;'
            'font-size:11px;font-weight:600;">{}</span>',
            bg,
            color,
            obj.get_status_display().upper(),
        )

    def _bulk_transition(self, request, queryset, new_status):
        ok, skipped = 0, 0
        for res in queryset:
            try:
                transition_reservation_status(res, new_status)
                ok += 1
            except ValidationError:
                skipped += 1
        msg = f"Updated {ok} reservation(s) to '{new_status}'."
        if skipped:
            msg += f" Skipped {skipped} invalid transition(s)."
        self.message_user(request, msg, level=messages.SUCCESS if ok else messages.WARNING)

    @admin.action(description="Confirm selected reservations")
    def mark_confirmed(self, request, queryset):
        self._bulk_transition(request, queryset, Reservation.Status.CONFIRMED)

    @admin.action(description="Mark selected reservations as Seated")
    def mark_seated(self, request, queryset):
        self._bulk_transition(request, queryset, Reservation.Status.SEATED)

    @admin.action(description="Mark selected reservations as Completed")
    def mark_completed(self, request, queryset):
        self._bulk_transition(request, queryset, Reservation.Status.COMPLETED)

    @admin.action(description="Cancel selected reservations")
    def mark_cancelled(self, request, queryset):
        self._bulk_transition(request, queryset, Reservation.Status.CANCELLED)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "order_type",
        "table",
        "customer_name",
        "status_badge",
        "payment_status",
        "total_display",
        "stock_deducted",
        "created_at",
    )
    list_filter = ("status", "order_type", "payment_status", "payment_method", "created_at")
    search_fields = ("order_number", "customer_name", "customer_phone", "table__table_number")
    date_hierarchy = "created_at"
    readonly_fields = (
        "order_number",
        "subtotal",
        "tax_rate",
        "tax_amount",
        "total_amount",
        "stock_deducted",
        "created_by",
        "created_at",
        "updated_at",
    )
    inlines = [OrderItemInline]
    actions = ["mark_preparing", "mark_ready", "mark_completed", "cancel_and_restore_stock"]

    @admin.display(description="Total", ordering="total_amount")
    def total_display(self, obj):
        return f"{settings.RESTAURANT_CURRENCY}{obj.total_amount}"

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        palette = {
            "pending": ("#92400e", "#fef3c7"),
            "confirmed": ("#1e40af", "#dbeafe"),
            "preparing": ("#9a3412", "#ffedd5"),
            "ready": ("#0f766e", "#ccfbf1"),
            "served": ("#6b21a8", "#f3e8ff"),
            "completed": ("#166534", "#dcfce7"),
            "cancelled": ("#991b1b", "#fee2e2"),
        }
        color, bg = palette.get(obj.status, ("#334155", "#f1f5f9"))
        return format_html(
            '<span style="background:{};color:{};padding:2px 8px;border-radius:12px;'
            'font-size:11px;font-weight:600;">{}</span>',
            bg,
            color,
            obj.get_status_display().upper(),
        )

    def _bulk_transition(self, request, queryset, new_status):
        ok, skipped = 0, 0
        for order in queryset:
            try:
                transition_order_status(order, new_status, user=request.user)
                ok += 1
            except ValidationError:
                skipped += 1
        msg = f"Updated {ok} order(s) to '{new_status}'."
        if skipped:
            msg += f" Skipped {skipped} invalid transition(s)."
        self.message_user(request, msg, level=messages.SUCCESS if ok else messages.WARNING)

    @admin.action(description="Mark selected orders as Preparing")
    def mark_preparing(self, request, queryset):
        self._bulk_transition(request, queryset, Order.Status.PREPARING)

    @admin.action(description="Mark selected orders as Ready")
    def mark_ready(self, request, queryset):
        self._bulk_transition(request, queryset, Order.Status.READY)

    @admin.action(description="Mark selected orders as Completed")
    def mark_completed(self, request, queryset):
        self._bulk_transition(request, queryset, Order.Status.COMPLETED)

    @admin.action(description="Cancel selected orders (auto-restore inventory)")
    def cancel_and_restore_stock(self, request, queryset):
        self._bulk_transition(request, queryset, Order.Status.CANCELLED)
