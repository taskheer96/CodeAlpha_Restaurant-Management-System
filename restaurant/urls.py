from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views, web_views

router = DefaultRouter()
router.register("categories", views.CategoryViewSet, basename="category")
router.register("menu", views.MenuItemViewSet, basename="menu")
router.register("inventory", views.InventoryItemViewSet, basename="inventory")
router.register("stock-movements", views.StockMovementViewSet, basename="stock-movement")
router.register("tables", views.DiningTableViewSet, basename="table")
router.register("reservations", views.ReservationViewSet, basename="reservation")
router.register("orders", views.OrderViewSet, basename="order")

urlpatterns = [
    # Web Interface
    path("", web_views.home_view, name="home"),
    path("login/", web_views.BistroLoginView.as_view(), name="login"),
    path("menu/", web_views.menu_view, name="web-menu"),
    path("kds/", web_views.kds_view, name="web-kds"),
    path("tables/", web_views.tables_view, name="web-tables"),
    path("reservations/", web_views.reservations_view, name="web-reservations"),
    path("menu-management/", web_views.menu_management_view, name="web-menu-management"),
    path("inventory/", web_views.inventory_view, name="web-inventory"),
    path("reports/", web_views.reports_view, name="web-reports"),
    # REST APIs
    path("api/auth/me/", views.CurrentUserView.as_view(), name="api-auth-me"),
    path("api/reports/daily-sales/", views.DailySalesReportView.as_view(), name="report-daily-sales"),
    path(
        "api/reports/daily-sales/export/",
        views.DailySalesExportCSVView.as_view(),
        name="report-daily-sales-export",
    ),
    path("api/reports/sales-summary/", views.SalesSummaryReportView.as_view(), name="report-sales-summary"),
    path("api/reports/stock-alerts/", views.StockAlertsReportView.as_view(), name="report-stock-alerts"),
    path("api/reports/dashboard/", views.DashboardSummaryView.as_view(), name="report-dashboard"),
    path("api/", include(router.urls)),
]
