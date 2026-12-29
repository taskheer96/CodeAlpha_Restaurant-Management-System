from __future__ import annotations

import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
import io
from typing import Iterable

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate, TruncHour
from django.utils import timezone

from .models import (
    DiningTable,
    InventoryItem,
    MenuItem,
    Order,
    OrderItem,
    Reservation,
    StockMovement,
)

MONEY_QUANT = Decimal("0.01")
QTY_QUANT = Decimal("0.001")

ORDER_STATUS_TRANSITIONS: dict[str, set[str]] = {
    Order.Status.PENDING: {
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
        Order.Status.CANCELLED,
    },
    Order.Status.CONFIRMED: {
        Order.Status.PREPARING,
        Order.Status.CANCELLED,
    },
    Order.Status.PREPARING: {
        Order.Status.READY,
        Order.Status.CANCELLED,
    },
    Order.Status.READY: {
        Order.Status.SERVED,
        Order.Status.COMPLETED,
        Order.Status.CANCELLED,
    },
    Order.Status.SERVED: {
        Order.Status.COMPLETED,
    },
    Order.Status.COMPLETED: set(),
    Order.Status.CANCELLED: set(),
}

RESERVATION_STATUS_TRANSITIONS: dict[str, set[str]] = {
    Reservation.Status.PENDING: {
        Reservation.Status.CONFIRMED,
        Reservation.Status.SEATED,
        Reservation.Status.CANCELLED,
        Reservation.Status.NO_SHOW,
    },
    Reservation.Status.CONFIRMED: {
        Reservation.Status.SEATED,
        Reservation.Status.CANCELLED,
        Reservation.Status.NO_SHOW,
    },
    Reservation.Status.SEATED: {
        Reservation.Status.COMPLETED,
        Reservation.Status.CANCELLED,
    },
    Reservation.Status.COMPLETED: set(),
    Reservation.Status.CANCELLED: set(),
    Reservation.Status.NO_SHOW: set(),
}


def _money(val: Decimal) -> Decimal:
    return val.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _qty(val: Decimal) -> Decimal:
    return val.quantize(QTY_QUANT, rounding=ROUND_HALF_UP)


def _ensure_aware(dt: datetime) -> datetime:
    if timezone.is_naive(dt):
        return timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def sync_table_status(table: DiningTable | None) -> None:
    """Recompute table status based on live dine-in orders and seated/upcoming reservations."""
    if table is None or table.status == DiningTable.Status.MAINTENANCE:
        return

    now = timezone.now()
    has_active_order = Order.objects.filter(
        table=table,
        order_type=Order.OrderType.DINE_IN,
        status__in=Order.ACTIVE_STATUSES,
    ).exists()
    has_seated_res = Reservation.objects.filter(
        table=table,
        status=Reservation.Status.SEATED,
    ).exists()

    if has_active_order or has_seated_res:
        new_status = DiningTable.Status.OCCUPIED
    else:
        soon_end = now + timedelta(hours=2)
        has_upcoming_res = Reservation.objects.filter(
            table=table,
            status__in=(Reservation.Status.PENDING, Reservation.Status.CONFIRMED),
            reservation_time__gte=now - timedelta(minutes=30),
            reservation_time__lte=soon_end,
        ).exists()
        new_status = DiningTable.Status.RESERVED if has_upcoming_res else DiningTable.Status.AVAILABLE

    if table.status != new_status:
        table.status = new_status
        table.save(update_fields=["status"])


# ---------------------------------------------------------------------------
# Table Availability & Reservation Logic
# ---------------------------------------------------------------------------


def _overlapping_reservations_qs(
    table: DiningTable,
    start_dt: datetime,
    end_dt: datetime,
    exclude_reservation_id: int | None = None,
):
    # Filter candidates that could overlap: start < requested_end and started within last 24 hours
    earliest_possible_start = start_dt - timedelta(hours=24)
    qs = Reservation.objects.filter(
        table=table,
        status__in=Reservation.ACTIVE_STATUSES,
        reservation_time__lt=end_dt,
        reservation_time__gte=earliest_possible_start,
    )
    if exclude_reservation_id is not None:
        qs = qs.exclude(pk=exclude_reservation_id)
    # Exact Python-side end_time check keeps logic DB-agnostic across SQLite/Postgres
    return [res for res in qs if res.end_time > start_dt]


def check_table_availability(
    table: DiningTable,
    reservation_time: datetime,
    party_size: int,
    duration_minutes: int | None = None,
    exclude_reservation_id: int | None = None,
) -> tuple[bool, str | None]:
    """Return (is_available, reason_if_unavailable)."""
    duration = duration_minutes or settings.RESTAURANT_DEFAULT_RESERVATION_MINUTES
    start_dt = _ensure_aware(reservation_time)
    end_dt = start_dt + timedelta(minutes=duration)

    if not table.is_active:
        return False, f"Table {table.table_number} is inactive."
    if table.status == DiningTable.Status.MAINTENANCE:
        return False, f"Table {table.table_number} is currently under maintenance."
    if party_size > table.capacity:
        return (
            False,
            f"Party size ({party_size}) exceeds Table {table.table_number} capacity ({table.capacity}).",
        )

    conflicts = _overlapping_reservations_qs(
        table, start_dt, end_dt, exclude_reservation_id=exclude_reservation_id
    )
    if conflicts:
        conflict = conflicts[0]
        local_start = timezone.localtime(conflict.reservation_time).strftime("%H:%M")
        local_end = timezone.localtime(conflict.end_time).strftime("%H:%M")
        return (
            False,
            f"Table {table.table_number} is already reserved from {local_start} to {local_end} ({conflict.reservation_code}).",
        )

    # If the requested window overlaps "right now" (within 30 min), block if currently occupied by an active dine-in order
    now = timezone.now()
    if start_dt <= now + timedelta(minutes=30) and end_dt >= now:
        if Order.objects.filter(
            table=table,
            order_type=Order.OrderType.DINE_IN,
            status__in=Order.ACTIVE_STATUSES,
        ).exists():
            return False, f"Table {table.table_number} is currently occupied by an active dine-in order."

    return True, None


def find_available_tables(
    reservation_time: datetime,
    party_size: int,
    duration_minutes: int | None = None,
    location: str | None = None,
) -> list[DiningTable]:
    qs = DiningTable.objects.filter(is_active=True, capacity__gte=party_size).exclude(
        status=DiningTable.Status.MAINTENANCE
    )
    if location:
        qs = qs.filter(location=location)
    qs = qs.order_by("capacity", "table_number")

    available = []
    for table in qs:
        ok, _ = check_table_availability(
            table,
            reservation_time=reservation_time,
            party_size=party_size,
            duration_minutes=duration_minutes,
        )
        if ok:
            available.append(table)
    return available


@transaction.atomic
def create_reservation(
    *,
    customer_name: str,
    customer_phone: str,
    party_size: int,
    reservation_time: datetime,
    table: DiningTable | None = None,
    customer_email: str = "",
    duration_minutes: int | None = None,
    special_requests: str = "",
    location: str | None = None,
    status: str = Reservation.Status.CONFIRMED,
) -> Reservation:
    duration = duration_minutes or settings.RESTAURANT_DEFAULT_RESERVATION_MINUTES
    start_dt = _ensure_aware(reservation_time)

    if start_dt < timezone.now() - timedelta(minutes=15):
        raise ValidationError({"reservation_time": "Reservation time cannot be in the past."})

    if table is not None:
        locked_table = DiningTable.objects.select_for_update().get(pk=table.pk)
        ok, reason = check_table_availability(
            locked_table,
            reservation_time=start_dt,
            party_size=party_size,
            duration_minutes=duration,
        )
        if not ok:
            raise ValidationError({"table": reason})
        chosen_table = locked_table
    else:
        candidates = find_available_tables(
            reservation_time=start_dt,
            party_size=party_size,
            duration_minutes=duration,
            location=location,
        )
        if not candidates:
            raise ValidationError(
                {"table": "No suitable table is available for the requested time and party size."}
            )
        chosen_table = DiningTable.objects.select_for_update().get(pk=candidates[0].pk)
        # Re-check under row lock
        ok, reason = check_table_availability(
            chosen_table,
            reservation_time=start_dt,
            party_size=party_size,
            duration_minutes=duration,
        )
        if not ok:
            raise ValidationError({"table": reason})

    reservation = Reservation.objects.create(
        table=chosen_table,
        customer_name=customer_name,
        customer_email=customer_email,
        customer_phone=customer_phone,
        party_size=party_size,
        reservation_time=start_dt,
        duration_minutes=duration,
        status=status,
        special_requests=special_requests,
    )
    sync_table_status(chosen_table)
    return reservation


@transaction.atomic
def update_reservation(reservation: Reservation, **fields) -> Reservation:
    """Atomically update mutable reservation details while enforcing capacity and overlap rules."""
    locked_res = Reservation.objects.select_for_update().select_related("table").get(pk=reservation.pk)
    if locked_res.status not in Reservation.ACTIVE_STATUSES:
        raise ValidationError(
            {"status": f"Cannot modify a reservation in terminal status '{locked_res.status}'."}
        )

    old_table = locked_res.table
    new_table = fields.get("table", old_table)
    new_party_size = fields.get("party_size", locked_res.party_size)
    new_time = _ensure_aware(fields.get("reservation_time", locked_res.reservation_time))
    new_duration = fields.get("duration_minutes", locked_res.duration_minutes)

    if new_time != locked_res.reservation_time and new_time < timezone.now() - timedelta(minutes=15):
        raise ValidationError({"reservation_time": "Reservation time cannot be in the past."})

    # Lock both tables in deterministic PK order if changing tables to avoid deadlocks
    table_ids = sorted({old_table.pk, new_table.pk})
    locked_tables = {
        t.pk: t for t in DiningTable.objects.select_for_update().filter(pk__in=table_ids).order_by("id")
    }
    target_table = locked_tables[new_table.pk]

    ok, reason = check_table_availability(
        target_table,
        reservation_time=new_time,
        party_size=new_party_size,
        duration_minutes=new_duration,
        exclude_reservation_id=locked_res.pk,
    )
    if not ok:
        raise ValidationError({"table": reason})

    for attr in (
        "customer_name",
        "customer_email",
        "customer_phone",
        "special_requests",
    ):
        if attr in fields:
            setattr(locked_res, attr, fields[attr])

    locked_res.table = target_table
    locked_res.party_size = new_party_size
    locked_res.reservation_time = new_time
    locked_res.duration_minutes = new_duration
    locked_res.save()

    for tbl in locked_tables.values():
        sync_table_status(tbl)
    return locked_res


@transaction.atomic
def transition_reservation_status(reservation: Reservation, new_status: str) -> Reservation:
    reservation = Reservation.objects.select_for_update().select_related("table").get(pk=reservation.pk)
    if new_status == reservation.status:
        return reservation

    allowed = RESERVATION_STATUS_TRANSITIONS.get(reservation.status, set())
    if new_status not in allowed:
        raise ValidationError(
            {
                "status": (
                    f"Cannot transition reservation from '{reservation.status}' to '{new_status}'. "
                    f"Allowed next statuses: {sorted(allowed) or 'none'}."
                )
            }
        )

    reservation.status = new_status
    reservation.save(update_fields=["status", "updated_at"])
    sync_table_status(reservation.table)
    return reservation


# ---------------------------------------------------------------------------
# Inventory Adjustment Logic
# ---------------------------------------------------------------------------


@transaction.atomic
def adjust_inventory_stock(
    *,
    inventory_item: InventoryItem,
    quantity_change: Decimal,
    movement_type: str = StockMovement.MovementType.ADJUSTMENT,
    note: str = "",
    reference_order: Order | None = None,
    user=None,
) -> tuple[InventoryItem, StockMovement]:
    change = _qty(Decimal(str(quantity_change)))
    if change == Decimal("0.000"):
        raise ValidationError({"quantity_change": "Quantity change cannot be zero."})

    locked = InventoryItem.objects.select_for_update().get(pk=inventory_item.pk)
    previous = locked.quantity_in_stock
    new_qty = _qty(previous + change)

    if new_qty < Decimal("0.000"):
        raise ValidationError(
            {
                "quantity_change": (
                    f"Insufficient stock for '{locked.name}'. "
                    f"Available: {previous} {locked.unit}, requested change: {change} {locked.unit}."
                )
            }
        )

    locked.quantity_in_stock = new_qty
    locked.save(update_fields=["quantity_in_stock", "updated_at"])

    movement = StockMovement.objects.create(
        inventory_item=locked,
        movement_type=movement_type,
        quantity_change=change,
        previous_quantity=previous,
        new_quantity=new_qty,
        reference_order=reference_order,
        note=note,
        created_by=user if (user and user.is_authenticated) else None,
    )
    return locked, movement


# ---------------------------------------------------------------------------
# Order Processing & Inventory Auto-Update Logic
# ---------------------------------------------------------------------------


def recalculate_order_totals(order: Order) -> Order:
    subtotal = sum(
        (item.line_total for item in order.items.all()),
        Decimal("0.00"),
    )
    subtotal = _money(subtotal)
    discount = _money(min(order.discount_amount or Decimal("0.00"), subtotal))
    taxable_amount = max(Decimal("0.00"), subtotal - discount)
    tax_amount = _money(taxable_amount * order.tax_rate)
    total_amount = _money(taxable_amount + tax_amount)

    order.subtotal = subtotal
    order.discount_amount = discount
    order.tax_amount = tax_amount
    order.total_amount = total_amount
    order.save(update_fields=["subtotal", "discount_amount", "tax_amount", "total_amount", "updated_at"])
    return order


@transaction.atomic
def create_order(
    *,
    items_data: Iterable[dict],
    order_type: str = Order.OrderType.DINE_IN,
    table: DiningTable | None = None,
    customer_name: str = "",
    customer_phone: str = "",
    discount_amount: Decimal = Decimal("0.00"),
    notes: str = "",
    user=None,
) -> tuple[Order, list[dict]]:
    """
    Create an order atomically:
    1. Validate items, availability, and table rules.
    2. Aggregate recipe ingredient requirements across all line items.
    3. Lock inventory rows in deterministic ID order and verify sufficient stock.
    4. Deduct inventory and create StockMovement audit entries.
    5. Create Order & OrderItems, compute totals, and update table status.
    Returns (order, low_stock_alerts_triggered).
    """
    items_list = list(items_data)
    if not items_list:
        raise ValidationError({"items": "An order must contain at least one menu item."})

    if order_type == Order.OrderType.DINE_IN:
        if table is None:
            raise ValidationError({"table": "A table is required for dine-in orders."})
        locked_table = DiningTable.objects.select_for_update().get(pk=table.pk)
        if not locked_table.is_active or locked_table.status == DiningTable.Status.MAINTENANCE:
            raise ValidationError(
                {"table": f"Table {locked_table.table_number} is not available for service."}
            )
    else:
        locked_table = None

    discount = _money(Decimal(str(discount_amount or "0.00")))
    if discount < Decimal("0.00"):
        raise ValidationError({"discount_amount": "Discount amount cannot be negative."})

    # Pre-fetch menu items and their recipes
    menu_ids = {item["menu_item"].pk if isinstance(item["menu_item"], MenuItem) else item["menu_item"] for item in items_list}
    menu_map = {
        m.pk: m
        for m in MenuItem.objects.filter(pk__in=menu_ids).prefetch_related(
            "recipe_ingredients__inventory_item"
        )
    }

    normalized_items = []
    required_inventory: dict[int, Decimal] = {}

    for entry in items_list:
        raw_mi = entry["menu_item"]
        mi_id = raw_mi.pk if isinstance(raw_mi, MenuItem) else raw_mi
        menu_item = menu_map.get(mi_id)
        if menu_item is None:
            raise ValidationError({"items": f"Menu item ID {mi_id} does not exist."})
        if not menu_item.is_available:
            raise ValidationError({"items": f"Menu item '{menu_item.name}' is currently unavailable."})

        qty = int(entry["quantity"])
        if qty < 1:
            raise ValidationError({"items": f"Quantity for '{menu_item.name}' must be at least 1."})

        normalized_items.append(
            {
                "menu_item": menu_item,
                "quantity": qty,
                "special_instructions": entry.get("special_instructions", ""),
            }
        )

        for recipe_ing in menu_item.recipe_ingredients.all():
            if not recipe_ing.inventory_item.is_active:
                continue
            inv_id = recipe_ing.inventory_item_id
            needed = _qty(recipe_ing.quantity_required * qty)
            required_inventory[inv_id] = _qty(required_inventory.get(inv_id, Decimal("0.000")) + needed)

    # Lock inventory items in ascending PK order to prevent deadlocks
    locked_inventory: dict[int, InventoryItem] = {}
    if required_inventory:
        for inv in (
            InventoryItem.objects.select_for_update()
            .filter(pk__in=sorted(required_inventory.keys()))
            .order_by("id")
        ):
            locked_inventory[inv.pk] = inv

        shortages = []
        for inv_id, needed in required_inventory.items():
            inv = locked_inventory[inv_id]
            if inv.quantity_in_stock < needed:
                shortages.append(
                    f"{inv.name}: need {needed} {inv.unit}, only {inv.quantity_in_stock} {inv.unit} available"
                )
        if shortages:
            raise ValidationError(
                {
                    "inventory": "Insufficient inventory to fulfill this order: " + "; ".join(shortages)
                }
            )

    order = Order.objects.create(
        table=locked_table,
        order_type=order_type,
        status=Order.Status.PENDING,
        customer_name=customer_name,
        customer_phone=customer_phone,
        tax_rate=settings.RESTAURANT_TAX_RATE,
        discount_amount=discount,
        notes=notes,
        stock_deducted=bool(required_inventory),
        created_by=user if (user and user.is_authenticated) else None,
    )

    for entry in normalized_items:
        OrderItem.objects.create(
            order=order,
            menu_item=entry["menu_item"],
            quantity=entry["quantity"],
            unit_price=entry["menu_item"].price,
            special_instructions=entry["special_instructions"],
        )

    # Deduct inventory and log audit movements
    triggered_alerts = []
    for inv_id in sorted(required_inventory.keys()):
        needed = required_inventory[inv_id]
        inv = locked_inventory[inv_id]
        previous = inv.quantity_in_stock
        new_qty = _qty(previous - needed)
        inv.quantity_in_stock = new_qty
        inv.save(update_fields=["quantity_in_stock", "updated_at"])

        StockMovement.objects.create(
            inventory_item=inv,
            movement_type=StockMovement.MovementType.ORDER_DEDUCTION,
            quantity_change=-needed,
            previous_quantity=previous,
            new_quantity=new_qty,
            reference_order=order,
            note=f"Auto-deducted for order {order.order_number}",
            created_by=user if (user and user.is_authenticated) else None,
        )

        if new_qty <= inv.reorder_level:
            triggered_alerts.append(
                {
                    "id": inv.id,
                    "name": inv.name,
                    "sku": inv.sku,
                    "unit": inv.unit,
                    "quantity_in_stock": str(new_qty),
                    "reorder_level": str(inv.reorder_level),
                    "status": inv.stock_status,
                }
            )

    recalculate_order_totals(order)
    if locked_table is not None:
        sync_table_status(locked_table)

    return order, triggered_alerts


@transaction.atomic
def _restore_order_inventory(order: Order, user=None) -> list[StockMovement]:
    """Refund exact quantities deducted for this order back into inventory."""
    if not order.stock_deducted:
        return []

    deductions = list(
        order.stock_movements.filter(
            movement_type=StockMovement.MovementType.ORDER_DEDUCTION
        ).order_by("inventory_item_id")
    )
    if not deductions:
        order.stock_deducted = False
        order.save(update_fields=["stock_deducted", "updated_at"])
        return []

    inv_ids = sorted({m.inventory_item_id for m in deductions})
    locked_map = {
        inv.pk: inv
        for inv in InventoryItem.objects.select_for_update().filter(pk__in=inv_ids).order_by("id")
    }

    created_movements = []
    for ded in deductions:
        refund_qty = _qty(abs(ded.quantity_change))
        inv = locked_map[ded.inventory_item_id]
        previous = inv.quantity_in_stock
        new_qty = _qty(previous + refund_qty)
        inv.quantity_in_stock = new_qty
        inv.save(update_fields=["quantity_in_stock", "updated_at"])

        created_movements.append(
            StockMovement.objects.create(
                inventory_item=inv,
                movement_type=StockMovement.MovementType.ORDER_REFUND,
                quantity_change=refund_qty,
                previous_quantity=previous,
                new_quantity=new_qty,
                reference_order=order,
                note=f"Auto-restored on cancellation of {order.order_number}",
                created_by=user if (user and user.is_authenticated) else None,
            )
        )

    order.stock_deducted = False
    order.save(update_fields=["stock_deducted", "updated_at"])
    return created_movements


@transaction.atomic
def transition_order_status(order: Order, new_status: str, user=None) -> Order:
    order = Order.objects.select_for_update().select_related("table").get(pk=order.pk)
    if new_status == order.status:
        return order

    allowed = ORDER_STATUS_TRANSITIONS.get(order.status, set())
    if new_status not in allowed:
        raise ValidationError(
            {
                "status": (
                    f"Cannot transition order from '{order.status}' to '{new_status}'. "
                    f"Allowed next statuses: {sorted(allowed) or 'none'}."
                )
            }
        )

    order.status = new_status
    update_fields = ["status", "updated_at"]

    if new_status == Order.Status.CANCELLED:
        _restore_order_inventory(order, user=user)
        if order.payment_status == Order.PaymentStatus.PAID:
            order.payment_status = Order.PaymentStatus.REFUNDED
            update_fields.append("payment_status")

    order.save(update_fields=update_fields)
    sync_table_status(order.table)
    return order


@transaction.atomic
def mark_order_paid(order: Order, payment_method: str, mark_completed: bool = False, user=None) -> Order:
    order = Order.objects.select_for_update().select_related("table").get(pk=order.pk)
    if order.status == Order.Status.CANCELLED:
        raise ValidationError({"order": "Cannot record payment for a cancelled order."})
    if order.payment_status == Order.PaymentStatus.REFUNDED:
        raise ValidationError({"order": "Cannot record payment for a refunded order."})
    if order.payment_status == Order.PaymentStatus.PAID:
        raise ValidationError({"order": "Order is already marked as paid."})

    valid_methods = {choice[0] for choice in Order.PaymentMethod.choices}
    if payment_method not in valid_methods:
        raise ValidationError({"payment_method": f"Invalid payment method '{payment_method}'."})

    order.payment_status = Order.PaymentStatus.PAID
    order.payment_method = payment_method
    update_fields = ["payment_status", "payment_method", "updated_at"]

    if mark_completed and order.status in (Order.Status.READY, Order.Status.SERVED):
        order.status = Order.Status.COMPLETED
        update_fields.append("status")

    order.save(update_fields=update_fields)
    sync_table_status(order.table)
    return order


# ---------------------------------------------------------------------------
# Reporting & Analytics
# ---------------------------------------------------------------------------


def _day_bounds(target_date: date) -> tuple[datetime, datetime]:
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(target_date, time.min), tz)
    end = start + timedelta(days=1)
    return start, end


def get_daily_sales_report(target_date: date | None = None) -> dict:
    report_date = target_date or timezone.localdate()
    start_dt, end_dt = _day_bounds(report_date)

    all_orders = Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    # Exclude both cancelled orders AND orders refunded after payment/completion
    valid_orders = all_orders.exclude(status=Order.Status.CANCELLED).exclude(
        payment_status=Order.PaymentStatus.REFUNDED
    )
    cancelled_count = all_orders.filter(status=Order.Status.CANCELLED).count()
    refunded_agg = all_orders.filter(payment_status=Order.PaymentStatus.REFUNDED).aggregate(
        refunded_count=Count("id"),
        refunded_amount=Sum("total_amount"),
    )
    refunded_count = refunded_agg["refunded_count"] or 0
    refunded_amount = _money(refunded_agg["refunded_amount"] or Decimal("0.00"))

    totals = valid_orders.aggregate(
        order_count=Count("id"),
        gross_sales=Sum("subtotal"),
        total_tax=Sum("tax_amount"),
        total_discounts=Sum("discount_amount"),
        net_revenue=Sum("total_amount"),
    )
    order_count = totals["order_count"] or 0
    gross_sales = _money(totals["gross_sales"] or Decimal("0.00"))
    total_tax = _money(totals["total_tax"] or Decimal("0.00"))
    total_discounts = _money(totals["total_discounts"] or Decimal("0.00"))
    net_revenue = _money(totals["net_revenue"] or Decimal("0.00"))
    avg_order_value = _money(net_revenue / order_count) if order_count else Decimal("0.00")

    paid_revenue = _money(
        valid_orders.filter(payment_status=Order.PaymentStatus.PAID).aggregate(
            total=Sum("total_amount")
        )["total"]
        or Decimal("0.00")
    )
    unpaid_revenue = _money(net_revenue - paid_revenue)

    by_order_type = [
        {
            "order_type": row["order_type"],
            "orders": row["orders"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in valid_orders.values("order_type")
        .annotate(orders=Count("id"), revenue=Sum("total_amount"))
        .order_by("-revenue")
    ]

    by_payment_method = [
        {
            "payment_method": row["payment_method"] or "unpaid",
            "orders": row["orders"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in valid_orders.values("payment_method")
        .annotate(orders=Count("id"), revenue=Sum("total_amount"))
        .order_by("-revenue")
    ]

    by_status = [
        {"status": row["status"], "orders": row["orders"]}
        for row in all_orders.values("status").annotate(orders=Count("id")).order_by("status")
    ]

    top_items = [
        {
            "menu_item_id": row["menu_item_id"],
            "name": row["menu_item__name"],
            "category": row["menu_item__category__name"],
            "quantity_sold": row["quantity_sold"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in OrderItem.objects.filter(order__in=valid_orders)
        .values("menu_item_id", "menu_item__name", "menu_item__category__name")
        .annotate(quantity_sold=Sum("quantity"), revenue=Sum("line_total"))
        .order_by("-quantity_sold", "-revenue")[:10]
    ]

    by_category = [
        {
            "category": row["menu_item__category__name"],
            "quantity_sold": row["quantity_sold"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in OrderItem.objects.filter(order__in=valid_orders)
        .values("menu_item__category__name")
        .annotate(quantity_sold=Sum("quantity"), revenue=Sum("line_total"))
        .order_by("-revenue")
    ]

    hourly_breakdown = [
        {
            "hour": timezone.localtime(row["hour"]).strftime("%H:00"),
            "orders": row["orders"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in valid_orders.annotate(hour=TruncHour("created_at"))
        .values("hour")
        .annotate(orders=Count("id"), revenue=Sum("total_amount"))
        .order_by("hour")
    ]

    return {
        "date": report_date.isoformat(),
        "currency": settings.RESTAURANT_CURRENCY,
        "summary": {
            "total_orders": order_count,
            "cancelled_orders": cancelled_count,
            "refunded_orders": refunded_count,
            "refunded_amount": str(refunded_amount),
            "gross_sales": str(gross_sales),
            "total_discounts": str(total_discounts),
            "total_tax": str(total_tax),
            "net_revenue": str(net_revenue),
            "average_order_value": str(avg_order_value),
            "paid_revenue": str(paid_revenue),
            "unpaid_revenue": str(unpaid_revenue),
        },
        "by_order_type": by_order_type,
        "by_payment_method": by_payment_method,
        "by_status": by_status,
        "by_category": by_category,
        "top_selling_items": top_items,
        "hourly_breakdown": hourly_breakdown,
    }


def export_daily_sales_csv(target_date: date | None = None) -> tuple[str, str]:
    report = get_daily_sales_report(target_date)
    start_dt, end_dt = _day_bounds(date.fromisoformat(report["date"]))
    orders = (
        Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .select_related("table")
        .order_by("created_at")
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Order Number",
            "Created At",
            "Order Type",
            "Table",
            "Customer",
            "Status",
            "Payment Status",
            "Payment Method",
            "Subtotal",
            "Discount",
            "Tax",
            "Total",
        ]
    )
    for o in orders:
        writer.writerow(
            [
                o.order_number,
                timezone.localtime(o.created_at).strftime("%Y-%m-%d %H:%M:%S"),
                o.get_order_type_display(),
                o.table.table_number if o.table else "",
                o.customer_name,
                o.get_status_display(),
                o.get_payment_status_display(),
                o.get_payment_method_display() if o.payment_method else "",
                str(o.subtotal),
                str(o.discount_amount),
                str(o.tax_amount),
                str(o.total_amount),
            ]
        )

    filename = f"daily-sales-{report['date']}.csv"
    return filename, buffer.getvalue()


def get_sales_range_report(start_date: date, end_date: date) -> dict:
    if end_date < start_date:
        raise ValidationError({"end_date": "end_date cannot be earlier than start_date."})
    start_dt, _ = _day_bounds(start_date)
    _, end_dt = _day_bounds(end_date)

    all_range_orders = Order.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    valid_orders = all_range_orders.exclude(status=Order.Status.CANCELLED).exclude(
        payment_status=Order.PaymentStatus.REFUNDED
    )
    refunded_agg = all_range_orders.filter(payment_status=Order.PaymentStatus.REFUNDED).aggregate(
        refunded_count=Count("id"),
        refunded_amount=Sum("total_amount"),
    )

    agg = valid_orders.aggregate(
        total_orders=Count("id"),
        net_revenue=Sum("total_amount"),
        gross_sales=Sum("subtotal"),
        total_tax=Sum("tax_amount"),
        total_discounts=Sum("discount_amount"),
    )
    total_orders = agg["total_orders"] or 0
    net_revenue = _money(agg["net_revenue"] or Decimal("0.00"))

    daily_rows = [
        {
            "date": row["day"].isoformat(),
            "orders": row["orders"],
            "revenue": str(_money(row["revenue"] or Decimal("0.00"))),
        }
        for row in valid_orders.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(orders=Count("id"), revenue=Sum("total_amount"))
        .order_by("day")
    ]

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "currency": settings.RESTAURANT_CURRENCY,
        "summary": {
            "total_orders": total_orders,
            "refunded_orders": refunded_agg["refunded_count"] or 0,
            "refunded_amount": str(_money(refunded_agg["refunded_amount"] or Decimal("0.00"))),
            "gross_sales": str(_money(agg["gross_sales"] or Decimal("0.00"))),
            "total_discounts": str(_money(agg["total_discounts"] or Decimal("0.00"))),
            "total_tax": str(_money(agg["total_tax"] or Decimal("0.00"))),
            "net_revenue": str(net_revenue),
            "average_order_value": str(_money(net_revenue / total_orders) if total_orders else Decimal("0.00")),
        },
        "daily_trend": daily_rows,
    }


def get_stock_alerts_report() -> dict:
    alert_items = (
        InventoryItem.objects.filter(is_active=True, quantity_in_stock__lte=F("reorder_level"))
        .prefetch_related("used_in_recipes__menu_item")
        .order_by("quantity_in_stock", "name")
    )

    out_of_stock = []
    low_stock = []
    total_estimated_restock_cost = Decimal("0.00")

    for item in alert_items:
        target_level = max(item.reorder_level * 2, item.reorder_level)
        suggested_qty = _qty(max(target_level - item.quantity_in_stock, item.reorder_level))
        estimated_cost = _money(suggested_qty * item.unit_cost)
        total_estimated_restock_cost += estimated_cost

        affected_menu_items = [
            {
                "id": link.menu_item.id,
                "name": link.menu_item.name,
                "quantity_required_per_serving": str(link.quantity_required),
            }
            for link in item.used_in_recipes.all()
        ]

        entry = {
            "id": item.id,
            "name": item.name,
            "sku": item.sku,
            "unit": item.unit,
            "quantity_in_stock": str(item.quantity_in_stock),
            "reorder_level": str(item.reorder_level),
            "unit_cost": str(item.unit_cost),
            "supplier": item.supplier,
            "stock_status": item.stock_status,
            "suggested_reorder_qty": str(suggested_qty),
            "estimated_restock_cost": str(estimated_cost),
            "affected_menu_items": affected_menu_items,
        }
        if item.is_out_of_stock:
            out_of_stock.append(entry)
        else:
            low_stock.append(entry)

    total_inventory_value = sum(
        (i.stock_value for i in InventoryItem.objects.filter(is_active=True)),
        Decimal("0.00"),
    )

    return {
        "currency": settings.RESTAURANT_CURRENCY,
        "summary": {
            "total_alerts": len(out_of_stock) + len(low_stock),
            "out_of_stock_count": len(out_of_stock),
            "low_stock_count": len(low_stock),
            "estimated_restock_cost": str(_money(total_estimated_restock_cost)),
            "total_inventory_value": str(_money(total_inventory_value)),
        },
        "out_of_stock": out_of_stock,
        "low_stock": low_stock,
    }


def get_dashboard_summary() -> dict:
    today = timezone.localdate()
    daily = get_daily_sales_report(today)
    alerts = get_stock_alerts_report()

    active_tables = DiningTable.objects.filter(is_active=True)
    table_counts = {
        row["status"]: row["count"]
        for row in active_tables.values("status").annotate(count=Count("id"))
    }
    total_tables = active_tables.count()
    occupied_tables = table_counts.get(DiningTable.Status.OCCUPIED, 0)
    occupancy_rate = round((occupied_tables / total_tables) * 100, 1) if total_tables else 0.0

    start_today, end_today = _day_bounds(today)
    todays_reservations = Reservation.objects.filter(
        reservation_time__gte=start_today,
        reservation_time__lt=end_today,
        status__in=Reservation.ACTIVE_STATUSES,
    ).count()

    active_orders = Order.objects.filter(status__in=Order.ACTIVE_STATUSES).count()

    return {
        "date": today.isoformat(),
        "currency": settings.RESTAURANT_CURRENCY,
        "today_revenue": daily["summary"]["net_revenue"],
        "today_orders": daily["summary"]["total_orders"],
        "average_order_value": daily["summary"]["average_order_value"],
        "active_orders": active_orders,
        "todays_active_reservations": todays_reservations,
        "tables": {
            "total": total_tables,
            "available": table_counts.get(DiningTable.Status.AVAILABLE, 0),
            "occupied": occupied_tables,
            "reserved": table_counts.get(DiningTable.Status.RESERVED, 0),
            "maintenance": table_counts.get(DiningTable.Status.MAINTENANCE, 0),
            "occupancy_rate_percent": occupancy_rate,
        },
        "stock_alerts": alerts["summary"],
    }
