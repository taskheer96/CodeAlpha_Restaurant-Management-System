from django.conf import settings
from django.db.models import F

from .models import InventoryItem, Order
from .permissions import (
    FRONT_DESK_ROLES,
    KDS_ROLES,
    MANAGEMENT_ROLES,
    get_user_role,
)


def restaurant_settings(request):
    user = getattr(request, "user", None)
    role = get_user_role(user)
    nav_counts = {"active_orders": 0, "kds_orders": 0, "stock_alerts": 0}
    if role in (MANAGEMENT_ROLES | FRONT_DESK_ROLES | KDS_ROLES):
        active_cnt = Order.objects.filter(status__in=Order.ACTIVE_STATUSES).count()
        nav_counts["active_orders"] = active_cnt
        nav_counts["kds_orders"] = Order.objects.filter(
            status__in=(
                Order.Status.PENDING,
                Order.Status.CONFIRMED,
                Order.Status.PREPARING,
                Order.Status.READY,
            )
        ).count()
    if role in MANAGEMENT_ROLES:
        nav_counts["stock_alerts"] = InventoryItem.objects.filter(
            is_active=True, quantity_in_stock__lte=F("reorder_level")
        ).count()

    return {
        "restaurant_name": settings.RESTAURANT_NAME,
        "restaurant_currency": settings.RESTAURANT_CURRENCY,
        "restaurant_tax_rate_percent": settings.RESTAURANT_TAX_RATE * 100,
        "user_role": role,
        "can_manage": role in MANAGEMENT_ROLES,
        "can_front_desk": role in FRONT_DESK_ROLES,
        "can_kds": role in KDS_ROLES,
        "nav_counts": nav_counts,
    }
