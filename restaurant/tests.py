from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from .models import (
    Category,
    DiningTable,
    InventoryItem,
    MenuItem,
    Order,
    RecipeIngredient,
    Reservation,
    StockMovement,
)
from .services import (
    adjust_inventory_stock,
    check_table_availability,
    create_order,
    create_reservation,
    mark_order_paid,
    transition_order_status,
    transition_reservation_status,
)

User = get_user_model()


class RestaurantBaseTestMixin:
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username="staff",
            email="staff@test.local",
            password="password123",
            is_staff=True,
        )
        self.customer_user = User.objects.create_user(
            username="guest",
            email="guest@test.local",
            password="password123",
            is_staff=False,
        )

        self.cat_pizza = Category.objects.create(name="Pizza", display_order=1)
        self.cat_drinks = Category.objects.create(name="Drinks", display_order=2)

        self.dough = InventoryItem.objects.create(
            name="Dough Ball",
            sku="TST-DOUGH",
            unit="pcs",
            quantity_in_stock=Decimal("5.000"),
            reorder_level=Decimal("3.000"),
            unit_cost=Decimal("1.00"),
            supplier="Bakery",
        )
        self.cheese = InventoryItem.objects.create(
            name="Mozzarella",
            sku="TST-MOZZ",
            unit="kg",
            quantity_in_stock=Decimal("1.000"),
            reorder_level=Decimal("0.600"),
            unit_cost=Decimal("10.00"),
            supplier="Dairy",
        )
        self.soda_can = InventoryItem.objects.create(
            name="Cola Can",
            sku="TST-COLA",
            unit="pcs",
            quantity_in_stock=Decimal("0.000"),
            reorder_level=Decimal("5.000"),
            unit_cost=Decimal("0.50"),
            supplier="Beverages",
        )

        self.margherita = MenuItem.objects.create(
            name="Margherita",
            category=self.cat_pizza,
            price=Decimal("10.00"),
            is_vegetarian=True,
        )
        RecipeIngredient.objects.create(
            menu_item=self.margherita, inventory_item=self.dough, quantity_required=Decimal("1.000")
        )
        RecipeIngredient.objects.create(
            menu_item=self.margherita, inventory_item=self.cheese, quantity_required=Decimal("0.200")
        )

        self.pepperoni = MenuItem.objects.create(
            name="Cheese Feast",
            category=self.cat_pizza,
            price=Decimal("15.00"),
            is_vegetarian=True,
        )
        RecipeIngredient.objects.create(
            menu_item=self.pepperoni, inventory_item=self.dough, quantity_required=Decimal("1.000")
        )
        RecipeIngredient.objects.create(
            menu_item=self.pepperoni, inventory_item=self.cheese, quantity_required=Decimal("0.300")
        )

        self.cola = MenuItem.objects.create(
            name="Cola",
            category=self.cat_drinks,
            price=Decimal("3.00"),
            is_vegetarian=True,
        )
        RecipeIngredient.objects.create(
            menu_item=self.cola, inventory_item=self.soda_can, quantity_required=Decimal("1.000")
        )

        self.table_2 = DiningTable.objects.create(
            table_number="T1", capacity=2, location=DiningTable.Location.INDOOR
        )
        self.table_4 = DiningTable.objects.create(
            table_number="T2", capacity=4, location=DiningTable.Location.PATIO
        )
        self.table_maint = DiningTable.objects.create(
            table_number="T3",
            capacity=6,
            location=DiningTable.Location.INDOOR,
            status=DiningTable.Status.MAINTENANCE,
        )


class OrderAndInventoryLogicTests(RestaurantBaseTestMixin, TestCase):
    def test_order_deducts_shared_ingredients_and_triggers_low_stock_alert(self):
        # Margherita (1 dough, 0.2 cheese) + Cheese Feast (1 dough, 0.3 cheese)
        # Remaining dough: 3.0 (<= reorder 3.0 -> LOW STOCK alert!)
        # Remaining cheese: 0.5 (<= reorder 0.6 -> LOW STOCK alert!)
        order, alerts = create_order(
            items_data=[
                {"menu_item": self.margherita, "quantity": 1},
                {"menu_item": self.pepperoni, "quantity": 1},
            ],
            order_type=Order.OrderType.DINE_IN,
            table=self.table_4,
            discount_amount=Decimal("5.00"),
            user=self.staff_user,
        )
        self.dough.refresh_from_db()
        self.cheese.refresh_from_db()
        self.table_4.refresh_from_db()

        self.assertEqual(self.dough.quantity_in_stock, Decimal("3.000"))
        self.assertEqual(self.cheese.quantity_in_stock, Decimal("0.500"))
        self.assertTrue(order.stock_deducted)
        # Subtotal 25.00, discount 5.00 => taxable 20.00, 5% tax 1.00, total 21.00
        self.assertEqual(order.subtotal, Decimal("25.00"))
        self.assertEqual(order.discount_amount, Decimal("5.00"))
        self.assertEqual(order.tax_amount, Decimal("1.00"))
        self.assertEqual(order.total_amount, Decimal("21.00"))
        self.assertEqual(self.table_4.status, DiningTable.Status.OCCUPIED)
        self.assertEqual(len(alerts), 2)
        self.assertEqual(
            StockMovement.objects.filter(
                reference_order=order, movement_type=StockMovement.MovementType.ORDER_DEDUCTION
            ).count(),
            2,
        )

    def test_insufficient_inventory_rolls_back_atomically(self):
        with self.assertRaises(ValidationError):
            create_order(
                items_data=[
                    {"menu_item": self.margherita, "quantity": 2},
                    {"menu_item": self.cola, "quantity": 1},  # out of stock!
                ],
                order_type=Order.OrderType.TAKEAWAY,
            )
        self.dough.refresh_from_db()
        self.cheese.refresh_from_db()
        self.assertEqual(self.dough.quantity_in_stock, Decimal("5.000"))
        self.assertEqual(self.cheese.quantity_in_stock, Decimal("1.000"))
        self.assertEqual(Order.objects.count(), 0)

    def test_dine_in_requires_table(self):
        with self.assertRaises(ValidationError):
            create_order(
                items_data=[{"menu_item": self.margherita, "quantity": 1}],
                order_type=Order.OrderType.DINE_IN,
                table=None,
            )

    def test_cancel_order_restores_stock_and_releases_table_and_refunds(self):
        order, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 2}],
            order_type=Order.OrderType.DINE_IN,
            table=self.table_2,
        )
        mark_order_paid(order, payment_method=Order.PaymentMethod.CARD)
        transition_order_status(order, Order.Status.CANCELLED, user=self.staff_user)

        order.refresh_from_db()
        self.dough.refresh_from_db()
        self.cheese.refresh_from_db()
        self.table_2.refresh_from_db()

        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertFalse(order.stock_deducted)
        self.assertEqual(self.dough.quantity_in_stock, Decimal("5.000"))
        self.assertEqual(self.cheese.quantity_in_stock, Decimal("1.000"))
        self.assertEqual(self.table_2.status, DiningTable.Status.AVAILABLE)
        self.assertEqual(
            StockMovement.objects.filter(
                reference_order=order, movement_type=StockMovement.MovementType.ORDER_REFUND
            ).count(),
            2,
        )

    def test_invalid_order_transition_rejected(self):
        order, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        with self.assertRaises(ValidationError):
            transition_order_status(order, Order.Status.COMPLETED)

    def test_inventory_adjustment_prevents_negative_stock(self):
        with self.assertRaises(ValidationError):
            adjust_inventory_stock(
                inventory_item=self.dough,
                quantity_change=Decimal("-99.000"),
                movement_type=StockMovement.MovementType.WASTE,
            )
        updated, mv = adjust_inventory_stock(
            inventory_item=self.dough,
            quantity_change=Decimal("10.000"),
            movement_type=StockMovement.MovementType.RESTOCK,
            note="Morning delivery",
            user=self.staff_user,
        )
        self.assertEqual(updated.quantity_in_stock, Decimal("15.000"))
        self.assertEqual(mv.previous_quantity, Decimal("5.000"))
        self.assertEqual(mv.new_quantity, Decimal("15.000"))

    def test_menu_can_prepare_reflects_live_stock(self):
        self.assertTrue(self.margherita.can_prepare)
        self.assertEqual(self.margherita.max_servings_available, 5)
        self.assertFalse(self.cola.can_prepare)
        self.assertEqual(self.cola.max_servings_available, 0)


class ReservationAndAvailabilityTests(RestaurantBaseTestMixin, TestCase):
    def test_overlap_detection_and_adjacent_slot_allowed(self):
        slot = timezone.now() + timedelta(days=1)
        res = create_reservation(
            customer_name="Alice",
            customer_phone="555-0001",
            party_size=2,
            reservation_time=slot,
            duration_minutes=90,
            table=self.table_2,
        )
        self.assertTrue(res.reservation_code.startswith("RES-"))

        # Partial overlap (30 min into existing slot) -> unavailable
        ok, reason = check_table_availability(self.table_2, slot + timedelta(minutes=30), party_size=2)
        self.assertFalse(ok)
        self.assertIn("already reserved", reason)

        # Back-to-back adjacent slot (starts exactly when previous ends) -> available!
        ok, reason = check_table_availability(self.table_2, slot + timedelta(minutes=90), party_size=2)
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_capacity_and_maintenance_and_auto_assignment(self):
        slot = timezone.now() + timedelta(days=1)

        # Party of 4 cannot sit at 2-top table
        ok, _ = check_table_availability(self.table_2, slot, party_size=4)
        self.assertFalse(ok)

        # Maintenance table is never available
        ok, _ = check_table_availability(self.table_maint, slot, party_size=2)
        self.assertFalse(ok)

        # Auto-assign picks smallest fitting table (T1 for party of 2, T2 for party of 4)
        r1 = create_reservation(
            customer_name="Bob", customer_phone="555-0002", party_size=2, reservation_time=slot
        )
        self.assertEqual(r1.table, self.table_2)

        r2 = create_reservation(
            customer_name="Carol", customer_phone="555-0003", party_size=2, reservation_time=slot
        )
        self.assertEqual(r2.table, self.table_4)

    def test_reservation_status_syncs_table(self):
        slot = timezone.now() + timedelta(hours=4)
        res = create_reservation(
            customer_name="Dan",
            customer_phone="555-0004",
            party_size=2,
            reservation_time=slot,
            table=self.table_2,
        )
        transition_reservation_status(res, Reservation.Status.SEATED)
        self.table_2.refresh_from_db()
        self.assertEqual(self.table_2.status, DiningTable.Status.OCCUPIED)

        transition_reservation_status(res, Reservation.Status.COMPLETED)
        self.table_2.refresh_from_db()
        self.assertEqual(self.table_2.status, DiningTable.Status.AVAILABLE)


class RestAPITests(RestaurantBaseTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def test_public_menu_availability_and_booking_flow(self):
        # Browse menu publicly
        resp = self.client.get("/api/menu/?is_vegetarian=true")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["count"], 3)
        # Public serializer should not expose internal recipe quantities
        self.assertNotIn("recipe_ingredients", resp.data["results"][0])

        # Check table availability publicly
        future = (timezone.now() + timedelta(days=1)).isoformat()
        resp = self.client.get(
            "/api/tables/availability/",
            {"datetime": future, "party_size": 4, "duration_minutes": 90},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["available_count"], 1)
        self.assertEqual(resp.data["tables"][0]["table_number"], "T2")

        # Create reservation publicly
        create_resp = self.client.post(
            "/api/reservations/",
            {
                "customer_name": "Eva",
                "customer_phone": "+1-555-0199",
                "party_size": 4,
                "reservation_time": future,
                "duration_minutes": 90,
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        code = create_resp.data["reservation_code"]

        # Lookup reservation publicly
        lookup_resp = self.client.get(
            "/api/reservations/lookup/",
            {"code": code, "phone": "+1-555-0199"},
        )
        self.assertEqual(lookup_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(lookup_resp.data["table_number"], "T2")

        # Double booking same slot should fail with 400
        dup_resp = self.client.post(
            "/api/reservations/",
            {
                "table": self.table_4.id,
                "customer_name": "Frank",
                "customer_phone": "+1-555-0188",
                "party_size": 4,
                "reservation_time": future,
                "duration_minutes": 90,
            },
            format="json",
        )
        self.assertEqual(dup_resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_staff_permissions_enforced(self):
        # Unauthenticated blocked from inventory, reports, orders list
        self.assertEqual(self.client.get("/api/inventory/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get("/api/reports/daily-sales/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get("/api/orders/").status_code, status.HTTP_401_UNAUTHORIZED)

        # Non-staff user blocked with 403
        self.client.force_authenticate(user=self.customer_user)
        self.assertEqual(self.client.get("/api/inventory/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/reports/stock-alerts/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post("/api/menu/", {"name": "Hack", "category": self.cat_pizza.id, "price": "1.00"}).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_full_order_payment_reporting_and_csv_export(self):
        # Customer places an order via API
        order_resp = self.client.post(
            "/api/orders/",
            {
                "order_type": "dine_in",
                "table": self.table_4.id,
                "customer_name": "Gina",
                "items": [{"menu_item": self.margherita.id, "quantity": 2}],
            },
            format="json",
        )
        self.assertEqual(order_resp.status_code, status.HTTP_201_CREATED)
        order_id = order_resp.data["id"]
        self.assertEqual(order_resp.data["total_amount"], "21.00")
        # Remaining dough 3.0 == reorder 3.0 AND cheese 0.6 == reorder 0.6 -> 2 low stock alerts
        self.assertEqual(len(order_resp.data["low_stock_alerts"]), 2)

        # Staff advances order and pays via API
        self.client.force_authenticate(user=self.staff_user)
        self.assertEqual(
            self.client.post(f"/api/orders/{order_id}/status/", {"status": "preparing"}, format="json").status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.post(f"/api/orders/{order_id}/status/", {"status": "ready"}, format="json").status_code,
            status.HTTP_200_OK,
        )
        pay_resp = self.client.post(
            f"/api/orders/{order_id}/pay/",
            {"payment_method": "card", "mark_completed": True},
            format="json",
        )
        self.assertEqual(pay_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(pay_resp.data["status"], "completed")
        self.assertEqual(pay_resp.data["payment_status"], "paid")

        # Also place & cancel another order to verify cancelled orders are excluded from sales
        cancel_resp = self.client.post(
            "/api/orders/",
            {
                "order_type": "takeaway",
                "items": [{"menu_item": self.pepperoni.id, "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(cancel_resp.status_code, status.HTTP_201_CREATED)
        cid = cancel_resp.data["id"]
        self.assertEqual(
            self.client.post(f"/api/orders/{cid}/cancel/").status_code,
            status.HTTP_200_OK,
        )

        # Daily sales report
        sales = self.client.get("/api/reports/daily-sales/")
        self.assertEqual(sales.status_code, status.HTTP_200_OK)
        self.assertEqual(sales.data["summary"]["total_orders"], 1)
        self.assertEqual(sales.data["summary"]["cancelled_orders"], 1)
        self.assertEqual(sales.data["summary"]["net_revenue"], "21.00")
        self.assertEqual(sales.data["top_selling_items"][0]["name"], "Margherita")

        # CSV export
        csv_resp = self.client.get("/api/reports/daily-sales/export/")
        self.assertEqual(csv_resp.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        self.assertIn("Order Number", csv_resp.content.decode())

        # Stock alerts report (Cola is out of stock, Dough is low stock at 3.0 == 3.0, Cheese is 0.6 == 0.6)
        alerts = self.client.get("/api/reports/stock-alerts/")
        self.assertEqual(alerts.status_code, status.HTTP_200_OK)
        self.assertEqual(alerts.data["summary"]["out_of_stock_count"], 1)
        self.assertEqual(alerts.data["summary"]["low_stock_count"], 2)

        # Inventory adjust endpoint (restock Cola)
        adj_resp = self.client.post(
            f"/api/inventory/{self.soda_can.id}/adjust/",
            {"quantity_change": "20", "movement_type": "restock", "note": "Delivery"},
            format="json",
        )
        self.assertEqual(adj_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(adj_resp.data["item"]["quantity_in_stock"], "20.000")

        # Dashboard summary
        dash = self.client.get("/api/reports/dashboard/")
        self.assertEqual(dash.status_code, status.HTTP_200_OK)
        self.assertEqual(dash.data["today_revenue"], "21.00")
        self.assertEqual(dash.data["stock_alerts"]["out_of_stock_count"], 0)

    def test_jwt_token_auth_and_me_endpoint(self):
        token_resp = self.client.post(
            "/api/auth/token/",
            {"username": "staff", "password": "password123"},
            format="json",
        )
        self.assertEqual(token_resp.status_code, status.HTTP_200_OK)
        access = token_resp.data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        me = self.client.get("/api/auth/me/")
        self.assertEqual(me.status_code, status.HTTP_200_OK)
        self.assertTrue(me.data["is_staff"])


class WebAndAdminSmokeTests(RestaurantBaseTestMixin, TestCase):
    def test_public_and_staff_pages_render(self):
        for path in ("/", "/menu/", "/tables/", "/reservations/", "/admin/login/", "/api/docs/"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Failed for {path}")

        # Staff-only pages redirect anonymous users to admin login
        for staff_path in ("/reports/", "/menu-management/", "/inventory/"):
            self.assertEqual(self.client.get(staff_path).status_code, 302, f"Should redirect {staff_path}")

        # Authenticated staff can access overview, management screens, reports, and Django admin
        self.client.force_login(self.staff_user)
        for path in ("/", "/menu/", "/menu/?tab=orders", "/tables/", "/reservations/", "/menu-management/", "/inventory/", "/reports/", "/admin/"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Failed for staff {path}")

        # Logout redirects cleanly to /
        logout_resp = self.client.post("/logout/")
        self.assertEqual(logout_resp.status_code, 302)


class RoleBasedAccessTests(RestaurantBaseTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group

        for name in ("Admin", "Manager", "Cashier", "Kitchen"):
            Group.objects.get_or_create(name=name)

        self.admin_user = User.objects.create_superuser("boss", "boss@test.local", "pass12345")
        self.admin_user.groups.add(Group.objects.get(name="Admin"))

        self.manager_user = User.objects.create_user("mgr", "mgr@test.local", "pass12345", is_staff=True)
        self.manager_user.groups.add(Group.objects.get(name="Manager"))

        self.cashier_user = User.objects.create_user("cash", "cash@test.local", "pass12345", is_staff=False)
        self.cashier_user.groups.add(Group.objects.get(name="Cashier"))

        self.kitchen_user = User.objects.create_user("cook", "cook@test.local", "pass12345", is_staff=False)
        self.kitchen_user.groups.add(Group.objects.get(name="Kitchen"))

        self.api = APIClient()

    def test_order_and_backoffice_rbac_matrix(self):
        order, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )

        # Kitchen role: can view orders & advance to preparing/ready; CANNOT cancel, pay, manage inventory/reports
        self.api.force_authenticate(user=self.kitchen_user)
        self.assertEqual(self.api.get("/api/orders/").status_code, 200)
        self.assertEqual(self.api.get("/api/inventory/").status_code, 403)
        self.assertEqual(self.api.get("/api/reports/daily-sales/").status_code, 403)
        self.assertEqual(
            self.api.post(f"/api/orders/{order.id}/pay/", {"payment_method": "cash"}, format="json").status_code,
            403,
        )
        self.assertEqual(self.api.post(f"/api/orders/{order.id}/cancel/").status_code, 403)
        self.assertEqual(
            self.api.post(f"/api/orders/{order.id}/status/", {"status": "cancelled"}, format="json").status_code,
            403,
        )
        self.assertEqual(
            self.api.post(f"/api/orders/{order.id}/status/", {"status": "preparing"}, format="json").status_code,
            200,
        )
        self.assertEqual(
            self.api.post(f"/api/orders/{order.id}/status/", {"status": "ready"}, format="json").status_code,
            200,
        )

        # Cashier role: can view orders, manage reservations, pay & cancel; CANNOT set kitchen status 'preparing' or access reports/inventory
        order2, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        self.api.force_authenticate(user=self.cashier_user)
        self.assertEqual(self.api.get("/api/orders/").status_code, 200)
        self.assertEqual(self.api.get("/api/reservations/").status_code, 200)
        self.assertEqual(self.api.get("/api/inventory/").status_code, 403)
        self.assertEqual(self.api.get("/api/reports/daily-sales/").status_code, 403)
        self.assertEqual(
            self.api.post(f"/api/orders/{order2.id}/status/", {"status": "preparing"}, format="json").status_code,
            403,
        )
        self.assertEqual(
            self.api.post(f"/api/orders/{order.id}/pay/", {"payment_method": "upi", "mark_completed": True}, format="json").status_code,
            200,
        )
        self.assertEqual(self.api.post(f"/api/orders/{order2.id}/cancel/").status_code, 200)

        # Manager & Admin: full access to inventory & reports
        for user in (self.manager_user, self.admin_user):
            self.api.force_authenticate(user=user)
            self.assertEqual(self.api.get("/api/inventory/").status_code, 200)
            self.assertEqual(self.api.get("/api/reports/daily-sales/").status_code, 200)

    def test_web_rbac_and_login_redirects(self):
        # Guest redirected to /login/ for KDS
        r_guest = self.client.get("/kds/")
        self.assertEqual(r_guest.status_code, 302)
        self.assertIn("/login/", r_guest["Location"])

        # Kitchen redirects to /kds/ on login, can view /kds/, gets 403 on back office
        login_chef = self.client.post("/login/", {"username": "cook", "password": "pass12345"})
        self.assertRedirects(login_chef, "/kds/")
        self.assertEqual(self.client.get("/kds/").status_code, 200)
        self.assertEqual(self.client.get("/reports/").status_code, 403)
        self.assertEqual(self.client.get("/inventory/").status_code, 403)
        self.client.post("/logout/")

        # Cashier redirects to /menu/ on login, gets 403 on /kds/ and /reports/
        login_cash = self.client.post("/login/", {"username": "cash", "password": "pass12345"})
        self.assertRedirects(login_cash, "/menu/")
        self.assertEqual(self.client.get("/kds/").status_code, 403)
        self.assertEqual(self.client.get("/reports/").status_code, 403)
        self.client.post("/logout/")

        # Manager can access both /kds/ and /reports/
        self.client.force_login(self.manager_user)
        self.assertEqual(self.client.get("/kds/").status_code, 200)
        self.assertEqual(self.client.get("/reports/").status_code, 200)


class RefundAndConflictReportingTests(RestaurantBaseTestMixin, TestCase):
    def test_refunded_orders_excluded_from_revenue_and_not_unpaid(self):
        from .services import get_daily_sales_report, get_sales_range_report

        today = timezone.localdate()

        # Order 1: valid completed paid order ($10.50 with 5% tax)
        o1, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        mark_order_paid(o1, Order.PaymentMethod.CARD)
        transition_order_status(o1, Order.Status.PREPARING)
        transition_order_status(o1, Order.Status.READY)
        transition_order_status(o1, Order.Status.COMPLETED)

        # Order 2: paid then cancelled -> auto-refunded & stock restored
        o2, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.DINE_IN,
            table=self.table_2,
        )
        mark_order_paid(o2, Order.PaymentMethod.UPI)
        transition_order_status(o2, Order.Status.CANCELLED)

        # Order 3: completed then manually refunded after service
        o3, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        mark_order_paid(o3, Order.PaymentMethod.CASH)
        transition_order_status(o3, Order.Status.PREPARING)
        transition_order_status(o3, Order.Status.READY)
        transition_order_status(o3, Order.Status.COMPLETED)
        Order.objects.filter(pk=o3.pk).update(payment_status=Order.PaymentStatus.REFUNDED)

        # Double-cancel does NOT double-restore inventory
        self.dough.refresh_from_db()
        before_double = self.dough.quantity_in_stock
        transition_order_status(o2, Order.Status.CANCELLED)  # idempotent no-op
        self.dough.refresh_from_db()
        self.assertEqual(self.dough.quantity_in_stock, before_double)

        daily = get_daily_sales_report(today)
        self.assertEqual(daily["summary"]["total_orders"], 1)
        self.assertEqual(daily["summary"]["net_revenue"], "10.50")
        self.assertEqual(daily["summary"]["paid_revenue"], "10.50")
        self.assertEqual(daily["summary"]["unpaid_revenue"], "0.00")
        self.assertEqual(daily["summary"]["cancelled_orders"], 1)
        self.assertEqual(daily["summary"]["refunded_orders"], 2)
        self.assertEqual(daily["summary"]["refunded_amount"], "21.00")

        rng = get_sales_range_report(today - timedelta(days=1), today)
        self.assertEqual(rng["summary"]["total_orders"], 1)
        self.assertEqual(rng["summary"]["net_revenue"], "10.50")
        self.assertEqual(rng["summary"]["refunded_orders"], 2)
        self.assertEqual(rng["summary"]["refunded_amount"], "21.00")

    def test_cancelled_reservation_releases_slot_for_rebooking(self):
        slot = timezone.now() + timedelta(days=2)
        r1 = create_reservation(
            customer_name="Priya",
            customer_phone="555-1111",
            party_size=2,
            reservation_time=slot,
            duration_minutes=90,
            table=self.table_2,
        )
        # Overlap while active -> rejected
        with self.assertRaises(ValidationError):
            create_reservation(
                customer_name="Arjun",
                customer_phone="555-2222",
                party_size=2,
                reservation_time=slot + timedelta(minutes=15),
                duration_minutes=90,
                table=self.table_2,
            )
        # Cancel r1 -> exact same slot is now bookable
        transition_reservation_status(r1, Reservation.Status.CANCELLED)
        r2 = create_reservation(
            customer_name="Arjun",
            customer_phone="555-2222",
            party_size=2,
            reservation_time=slot,
            duration_minutes=90,
            table=self.table_2,
        )
        self.assertEqual(r2.table, self.table_2)


class KitchenDisplaySystemTests(RestaurantBaseTestMixin, TestCase):
    def test_kds_shows_only_live_kitchen_tickets(self):
        pending_o, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 2}],
            order_type=Order.OrderType.DINE_IN,
            table=self.table_4,
        )
        done_o, _ = create_order(
            items_data=[{"menu_item": self.pepperoni, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        transition_order_status(done_o, Order.Status.PREPARING)
        transition_order_status(done_o, Order.Status.READY)
        transition_order_status(done_o, Order.Status.COMPLETED)

        self.client.force_login(self.staff_user)
        resp = self.client.get("/kds/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, pending_o.order_number)
        self.assertNotContains(resp, done_o.order_number)


class BackendAuditHardeningTests(RestaurantBaseTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()

    def test_public_caller_cannot_apply_order_discount(self):
        resp = self.api.post(
            "/api/orders/",
            {
                "order_type": "takeaway",
                "discount_amount": "10.00",
                "items": [{"menu_item": self.margherita.id, "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        # Staff/Manager can apply discount cleanly
        self.api.force_authenticate(user=self.staff_user)
        ok_resp = self.api.post(
            "/api/orders/",
            {
                "order_type": "takeaway",
                "discount_amount": "2.00",
                "items": [{"menu_item": self.margherita.id, "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(ok_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok_resp.data["discount_amount"], "2.00")

    def test_inventory_audit_trail_cannot_be_bypassed_on_patch(self):
        self.api.force_authenticate(user=self.staff_user)
        # Direct stock mutation blocked
        bad = self.api.patch(
            f"/api/inventory/{self.dough.id}/",
            {"quantity_in_stock": "999.000"},
            format="json",
        )
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)
        # Non-quantity metadata updates still succeed
        good = self.api.patch(
            f"/api/inventory/{self.dough.id}/",
            {"supplier": "New Artisan Mill"},
            format="json",
        )
        self.assertEqual(good.status_code, status.HTTP_200_OK)
        self.assertEqual(good.data["supplier"], "New Artisan Mill")
        # Creating a new inventory item with opening stock logs RESTOCK movement
        created = self.api.post(
            "/api/inventory/",
            {
                "name": "Cardamom Pods",
                "sku": "TST-CARD",
                "unit": "g",
                "quantity_in_stock": "250.000",
                "reorder_level": "50.000",
                "unit_cost": "0.10",
            },
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            StockMovement.objects.filter(
                inventory_item_id=created.data["id"],
                movement_type=StockMovement.MovementType.RESTOCK,
            ).count(),
            1,
        )

    def test_reservation_patch_enforces_overlap_and_status_readonly(self):
        self.api.force_authenticate(user=self.staff_user)
        slot = timezone.now() + timedelta(days=3)
        r1 = create_reservation(
            customer_name="One",
            customer_phone="555-0011",
            party_size=2,
            reservation_time=slot,
            duration_minutes=90,
            table=self.table_2,
        )
        r2 = create_reservation(
            customer_name="Two",
            customer_phone="555-0022",
            party_size=2,
            reservation_time=slot + timedelta(hours=3),
            duration_minutes=90,
            table=self.table_2,
        )
        # Moving r2 into r1's slot must fail with 400
        conflict_patch = self.api.patch(
            f"/api/reservations/{r2.id}/",
            {"reservation_time": (slot + timedelta(minutes=30)).isoformat()},
            format="json",
        )
        self.assertEqual(conflict_patch.status_code, status.HTTP_400_BAD_REQUEST)

        # Direct status mutation via PATCH is ignored (read-only)
        status_patch = self.api.patch(
            f"/api/reservations/{r1.id}/",
            {"status": "cancelled"},
            format="json",
        )
        self.assertEqual(status_patch.status_code, status.HTTP_200_OK)
        r1.refresh_from_db()
        self.assertEqual(r1.status, Reservation.Status.CONFIRMED)

        # Moving r2 to another free table succeeds cleanly
        ok_patch = self.api.patch(
            f"/api/reservations/{r2.id}/",
            {"table": self.table_4.id, "party_size": 4},
            format="json",
        )
        self.assertEqual(ok_patch.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_patch.data["table"], self.table_4.id)

    def test_double_payment_and_paying_refunded_order_rejected(self):
        order, _ = create_order(
            items_data=[{"menu_item": self.margherita, "quantity": 1}],
            order_type=Order.OrderType.TAKEAWAY,
        )
        mark_order_paid(order, Order.PaymentMethod.CARD)
        with self.assertRaises(ValidationError):
            mark_order_paid(order, Order.PaymentMethod.CASH)

        transition_order_status(order, Order.Status.CANCELLED)
        with self.assertRaises(ValidationError):
            mark_order_paid(order, Order.PaymentMethod.UPI)

    def test_auth_me_includes_resolved_role(self):
        self.api.force_authenticate(user=self.staff_user)
        resp = self.api.get("/api/auth/me/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["role"], "manager")
