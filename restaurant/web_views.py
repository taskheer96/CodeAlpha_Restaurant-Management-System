from datetime import date, timedelta
import re

from django.contrib.auth.views import LoginView
from django.db.models import Prefetch
from django.shortcuts import render
from django.utils import timezone

from .models import Category, DiningTable, InventoryItem, MenuItem, Order, Reservation, StockMovement
from .permissions import (
    FRONT_DESK_ROLES,
    KDS_ROLES,
    MANAGEMENT_ROLES,
    ROLE_CASHIER,
    ROLE_KITCHEN,
    get_user_role,
    has_role,
    role_required,
)
from .services import (
    get_daily_sales_report,
    get_dashboard_summary,
    get_sales_range_report,
    get_stock_alerts_report,
)


def _natural_table_key(table):
    parts = re.split(r"(\d+)", table.table_number)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def _enrich_svg_bars(rows, value_key="revenue", width=520, height=160, pad_x=24, pad_top=18, pad_bottom=30):
    """Prepare SVG coordinate data for clean, dependency-free bar charts."""
    count = len(rows)
    if count == 0:
        return {"bars": [], "width": width, "height": height, "max_val": 0}
    max_val = max((float(r.get(value_key, 0)) for r in rows), default=0.0) or 1.0
    plot_w = width - pad_x * 2
    plot_h = height - pad_top - pad_bottom
    slot_w = plot_w / count
    bar_w = min(44, max(12, slot_w * 0.58))

    bars = []
    for idx, r in enumerate(rows):
        val = float(r.get(value_key, 0))
        bar_h = max(4, (val / max_val) * plot_h) if val > 0 else 2
        x = pad_x + idx * slot_w + (slot_w - bar_w) / 2
        y = pad_top + (plot_h - bar_h)
        label = r.get("label") or r.get("date", "")[5:] or r.get("hour", "")
        bars.append(
            {
                "x": round(x, 1),
                "y": round(y, 1),
                "w": round(bar_w, 1),
                "h": round(bar_h, 1),
                "cx": round(x + bar_w / 2, 1),
                "val": f"{val:.2f}" if value_key == "revenue" else str(int(val)),
                "label": label,
                "orders": r.get("orders", 0),
                "full_date": r.get("date", label),
            }
        )
    return {"bars": bars, "width": width, "height": height, "baseline": pad_top + plot_h, "max_val": max_val}


class BistroLoginView(LoginView):
    template_name = "restaurant/login.html"
    redirect_authenticated_user = False

    def get_success_url(self):
        next_url = self.get_redirect_url()
        if next_url:
            return next_url
        role = get_user_role(self.request.user)
        if role == ROLE_KITCHEN:
            return "/kds/"
        if role == ROLE_CASHIER:
            return "/menu/"
        return "/"


def home_view(request):
    tables = sorted(DiningTable.objects.filter(is_active=True), key=_natural_table_key)
    can_manage = has_role(request.user, MANAGEMENT_ROLES)
    today = timezone.localdate()

    active_orders = (
        Order.objects.filter(status__in=Order.ACTIVE_STATUSES)
        .select_related("table")
        .prefetch_related("items__menu_item")
        .order_by("-created_at")[:8]
        if can_manage
        else []
    )
    upcoming_reservations = (
        Reservation.objects.filter(
            status__in=Reservation.ACTIVE_STATUSES,
            reservation_time__gte=timezone.now() - timedelta(hours=1),
        )
        .select_related("table")
        .order_by("reservation_time")[:6]
        if can_manage
        else []
    )
    summary = get_dashboard_summary() if can_manage else None
    stock_alerts = get_stock_alerts_report() if can_manage else None
    range_report = get_sales_range_report(today - timedelta(days=6), today) if can_manage else None
    trend_chart = _enrich_svg_bars(range_report["daily_trend"], value_key="revenue") if range_report else None

    featured_dishes = (
        MenuItem.objects.filter(is_available=True)
        .exclude(image_url="")
        .select_related("category")
        .order_by("category__display_order", "name")[:8]
    )

    public_stats = {
        "total_tables": len(tables),
        "available_tables": sum(1 for t in tables if t.status == DiningTable.Status.AVAILABLE),
        "menu_items": MenuItem.objects.filter(is_available=True).count(),
        "categories": Category.objects.filter(is_active=True).count(),
    }

    return render(
        request,
        "restaurant/home.html",
        {
            "active_nav": "home",
            "page_title": "Operations Overview" if can_manage else "Welcome to BistroOps",
            "page_subtitle": f"Live dining room, orders & inventory snapshot · {today.isoformat()}" if can_manage else "Modern Indian Hospitality & Dining Operations",
            "tables": tables,
            "active_orders": active_orders,
            "upcoming_reservations": upcoming_reservations,
            "summary": summary,
            "stock_alerts": stock_alerts,
            "range_report": range_report,
            "trend_chart": trend_chart,
            "featured_dishes": featured_dishes,
            "hero_dishes": list(featured_dishes[:4]),
            "public_stats": public_stats,
        },
    )


def menu_view(request):
    categories = Category.objects.filter(is_active=True).order_by("display_order", "name")
    tables = sorted(
        DiningTable.objects.filter(is_active=True).exclude(status=DiningTable.Status.MAINTENANCE),
        key=_natural_table_key,
    )
    items = (
        MenuItem.objects.select_related("category")
        .prefetch_related("recipe_ingredients__inventory_item")
        .order_by("category__display_order", "-image_url", "name")
    )
    selected_table_id = request.GET.get("table", "")
    can_front_desk = has_role(request.user, FRONT_DESK_ROLES)
    active_orders = (
        Order.objects.filter(status__in=Order.ACTIVE_STATUSES)
        .select_related("table")
        .prefetch_related("items__menu_item")
        .order_by("-created_at")[:12]
        if can_front_desk
        else []
    )
    return render(
        request,
        "restaurant/menu.html",
        {
            "active_nav": "menu",
            "page_title": "POS & Orders",
            "page_subtitle": "Food-led menu ordering with automatic recipe inventory deduction",
            "categories": categories,
            "menu_items": items,
            "tables": tables,
            "selected_table_id": selected_table_id,
            "active_orders": active_orders,
            "active_tab": request.GET.get("tab", "pos"),
        },
    )


@role_required(KDS_ROLES)
def kds_view(request):
    now = timezone.now()
    statuses = (
        Order.Status.PENDING,
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
        Order.Status.READY,
    )
    live_orders = list(
        Order.objects.filter(status__in=statuses)
        .select_related("table")
        .prefetch_related("items__menu_item")
        .order_by("created_at")
    )
    for o in live_orders:
        o.elapsed_minutes = max(0, int((now - o.created_at).total_seconds() // 60))
        if o.elapsed_minutes >= 20:
            o.urgency = "urgent"
        elif o.elapsed_minutes >= 10:
            o.urgency = "aging"
        else:
            o.urgency = "fresh"

    columns = [
        ("pending", "New Tickets", [o for o in live_orders if o.status == Order.Status.PENDING]),
        ("confirmed", "Confirmed", [o for o in live_orders if o.status == Order.Status.CONFIRMED]),
        ("preparing", "Preparing", [o for o in live_orders if o.status == Order.Status.PREPARING]),
        ("ready", "Ready to Serve", [o for o in live_orders if o.status == Order.Status.READY]),
    ]
    return render(
        request,
        "restaurant/kds.html",
        {
            "active_nav": "kds",
            "page_title": "Kitchen Display System",
            "page_subtitle": "Live kitchen ticket queue — oldest orders prioritized first",
            "columns": columns,
            "total_kds_orders": len(live_orders),
        },
    )


def tables_view(request):
    active_orders_prefetch = Prefetch(
        "orders",
        queryset=Order.objects.filter(
            order_type=Order.OrderType.DINE_IN, status__in=Order.ACTIVE_STATUSES
        ).prefetch_related("items__menu_item").order_by("-created_at"),
        to_attr="live_orders",
    )
    upcoming_res_prefetch = Prefetch(
        "reservations",
        queryset=Reservation.objects.filter(
            status__in=Reservation.ACTIVE_STATUSES,
            reservation_time__gte=timezone.now() - timedelta(minutes=45),
        ).order_by("reservation_time"),
        to_attr="live_reservations",
    )
    tables = sorted(
        DiningTable.objects.filter(is_active=True).prefetch_related(active_orders_prefetch, upcoming_res_prefetch),
        key=lambda t: (t.location, _natural_table_key(t)),
    )
    counts = {
        "total": len(tables),
        "available": sum(1 for t in tables if t.status == DiningTable.Status.AVAILABLE),
        "occupied": sum(1 for t in tables if t.status == DiningTable.Status.OCCUPIED),
        "reserved": sum(1 for t in tables if t.status == DiningTable.Status.RESERVED),
        "maintenance": sum(1 for t in tables if t.status == DiningTable.Status.MAINTENANCE),
    }
    return render(
        request,
        "restaurant/tables.html",
        {
            "active_nav": "tables",
            "page_title": "Floor Plan & Tables",
            "page_subtitle": "Live table capacity, active checks, and quick seating actions",
            "tables": tables,
            "counts": counts,
            "is_staff": has_role(request.user, FRONT_DESK_ROLES),
        },
    )


def reservations_view(request):
    tables = sorted(DiningTable.objects.filter(is_active=True), key=_natural_table_key)
    default_time = (timezone.localtime(timezone.now()) + timedelta(hours=2)).strftime(
        "%Y-%m-%dT%H:00"
    )
    can_front_desk = has_role(request.user, FRONT_DESK_ROLES)
    upcoming = (
        Reservation.objects.filter(
            reservation_time__gte=timezone.now() - timedelta(hours=2),
        )
        .select_related("table")
        .order_by("reservation_time")[:20]
        if can_front_desk
        else []
    )
    return render(
        request,
        "restaurant/reservations.html",
        {
            "active_nav": "reservations",
            "page_title": "Reservations",
            "page_subtitle": "Real-time table availability checker, booking & guest lookup",
            "tables": tables,
            "default_time": default_time,
            "selected_table_id": request.GET.get("table", ""),
            "upcoming_reservations": upcoming,
        },
    )


@role_required(MANAGEMENT_ROLES)
def menu_management_view(request):
    categories = Category.objects.all().order_by("display_order", "name")
    items = (
        MenuItem.objects.select_related("category")
        .prefetch_related("recipe_ingredients__inventory_item")
        .order_by("category__display_order", "name")
    )
    return render(
        request,
        "restaurant/menu_management.html",
        {
            "active_nav": "menu_management",
            "page_title": "Menu Management",
            "page_subtitle": "Add, edit, price, and control availability for dishes and categories",
            "categories": categories,
            "menu_items": items,
            "total_items": items.count(),
            "available_count": items.filter(is_available=True).count(),
            "veg_count": items.filter(is_vegetarian=True).count(),
        },
    )


@role_required(MANAGEMENT_ROLES)
def inventory_view(request):
    items = list(InventoryItem.objects.filter(is_active=True).order_by("name"))
    for item in items:
        cap = max(float(item.reorder_level) * 2.5, float(item.quantity_in_stock), 1.0)
        item.stock_percent = min(100, round((float(item.quantity_in_stock) / cap) * 100, 1))

    alerts = get_stock_alerts_report()
    recent_movements = (
        StockMovement.objects.select_related("inventory_item", "reference_order", "created_by")
        .order_by("-created_at", "-id")[:20]
    )
    units = InventoryItem.Unit.choices
    return render(
        request,
        "restaurant/inventory.html",
        {
            "active_nav": "inventory",
            "page_title": "Inventory & Stock",
            "page_subtitle": "Ingredient stock levels, reorder alerts, restock workflows & audit history",
            "items": items,
            "alerts": alerts,
            "recent_movements": recent_movements,
            "units": units,
        },
    )


@role_required(MANAGEMENT_ROLES)
def reports_view(request):
    today = timezone.localdate()
    date_param = request.GET.get("date")
    try:
        report_date = date.fromisoformat(date_param) if date_param else today
    except ValueError:
        report_date = today

    daily = get_daily_sales_report(report_date)
    range_report = get_sales_range_report(report_date - timedelta(days=6), report_date)
    alerts = get_stock_alerts_report()

    top_ids = [r["menu_item_id"] for r in daily["top_selling_items"]]
    img_map = dict(MenuItem.objects.filter(id__in=top_ids).values_list("id", "image_url"))
    for r in daily["top_selling_items"]:
        r["image_url"] = img_map.get(r["menu_item_id"], "")

    trend_chart = _enrich_svg_bars(range_report["daily_trend"], value_key="revenue", width=560, height=180)
    hourly_chart = _enrich_svg_bars(daily["hourly_breakdown"], value_key="revenue", width=560, height=180)

    for row in daily["by_order_type"]:
        row["label"] = row["order_type"].replace("_", " ").title()

    max_cat = max(
        (float(r["revenue"]) for r in daily["by_category"]),
        default=1.0,
    ) or 1.0
    for row in daily["by_category"]:
        row["percent"] = round((float(row["revenue"]) / max_cat) * 100, 1)

    return render(
        request,
        "restaurant/reports.html",
        {
            "active_nav": "reports",
            "page_title": "Sales Reports & Alerts",
            "page_subtitle": f"Daily analytics, 7-day trend, top dishes & restock planner · {report_date.isoformat()}",
            "report_date": report_date.isoformat(),
            "daily": daily,
            "range_report": range_report,
            "trend_chart": trend_chart,
            "hourly_chart": hourly_chart,
            "alerts": alerts,
        },
    )
