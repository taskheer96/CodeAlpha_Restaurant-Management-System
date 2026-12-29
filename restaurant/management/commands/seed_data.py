from datetime import timedelta
from decimal import Decimal
import random

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from restaurant.models import (
    Category,
    DiningTable,
    InventoryItem,
    MenuItem,
    Order,
    RecipeIngredient,
    Reservation,
    StockMovement,
)
from restaurant.services import (
    create_order,
    mark_order_paid,
    sync_table_status,
    transition_order_status,
)

User = get_user_model()


class Command(BaseCommand):
    help = "Seed realistic restaurant data (users, menu, recipes, inventory, tables, reservations, orders)."

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write("Seeding BistroOps database...")

        # 1. Users (dev/demo defaults)
        admin_user, created = User.objects.get_or_create(
            username="admin",
            defaults={"email": "admin@bistroops.local", "is_staff": True, "is_superuser": True},
        )
        if created:
            admin_user.set_password("admin123")
            admin_user.save()
            self.stdout.write(self.style.SUCCESS("  Created superuser: admin / admin123"))

        manager, created = User.objects.get_or_create(
            username="manager",
            defaults={"email": "manager@bistroops.local", "is_staff": True, "is_superuser": False},
        )
        if created:
            manager.set_password("manager123")
            manager.save()
            self.stdout.write(self.style.SUCCESS("  Created staff user: manager / manager123"))

        # 2. Categories
        categories_data = [
            ("Starters", "Crispy small plates and seasonal soups", 1),
            ("Wood-Fired Pizza", "Hand-stretched sourdough pizzas", 2),
            ("Mains", "Signature entrees cooked fresh to order", 3),
            ("Desserts", "House-made sweet finishes", 4),
            ("Beverages", "Craft mocktails, coffee, and soft drinks", 5),
        ]
        categories = {}
        for name, desc, order_idx in categories_data:
            cat, _ = Category.objects.get_or_create(
                name=name,
                defaults={"description": desc, "display_order": order_idx, "is_active": True},
            )
            categories[name] = cat

        # 3. Inventory Items (intentionally include low-stock & out-of-stock for demo alerts)
        inventory_data = [
            ("Pizza Dough Ball", "INV-DOUGH", "pcs", "45.000", "15.000", "0.85", "Artisan Bakery Co."),
            ("San Marzano Tomato Sauce", "INV-TOMSAUCE", "l", "12.000", "4.000", "4.50", "Italia Imports"),
            ("Fresh Mozzarella", "INV-MOZZ", "kg", "2.200", "3.000", "11.00", "Valley Dairy"),  # LOW STOCK
            ("Basil Leaves", "INV-BASIL", "g", "180.000", "100.000", "0.05", "GreenLeaf Farms"),
            ("Chicken Breast", "INV-CHKN", "kg", "14.000", "5.000", "7.80", "Metro Poultry"),
            ("Atlantic Salmon Fillet", "INV-SALM", "kg", "1.500", "2.500", "19.50", "Harbor Seafood"),  # LOW STOCK
            ("Arborio Rice", "INV-RICE", "kg", "8.000", "3.000", "3.60", "Italia Imports"),
            ("Wild Mushrooms", "INV-MUSH", "kg", "3.500", "2.000", "12.00", "GreenLeaf Farms"),
            ("Beef Burger Patty", "INV-BEEF", "pcs", "30.000", "12.000", "2.90", "Prime Cuts"),
            ("Brioche Bun", "INV-BUN", "pcs", "28.000", "12.000", "0.75", "Artisan Bakery Co."),
            ("Romaine Lettuce", "INV-LETT", "kg", "4.000", "1.500", "2.40", "GreenLeaf Farms"),
            ("Parmesan Cheese", "INV-PARM", "kg", "3.200", "1.500", "16.00", "Valley Dairy"),
            ("Garlic Bread Loaf", "INV-GBREAD", "pcs", "20.000", "8.000", "1.20", "Artisan Bakery Co."),
            ("Mascarpone Cream", "INV-MASC", "kg", "0.000", "1.500", "13.00", "Valley Dairy"),  # OUT OF STOCK
            ("Espresso Beans", "INV-ESPR", "kg", "5.000", "1.500", "18.00", "RoastLab"),
            ("Chocolate Ganache", "INV-CHOC", "kg", "2.800", "1.000", "14.50", "Cocoa Direct"),
            ("Fresh Lemons", "INV-LEMON", "pcs", "40.000", "15.000", "0.35", "GreenLeaf Farms"),
            ("Sparkling Water", "INV-SPWTR", "pcs", "36.000", "12.000", "0.90", "Alpine Springs"),
        ]
        inv_map = {}
        for name, sku, unit, qty, reorder, cost, supplier in inventory_data:
            item, created = InventoryItem.objects.get_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "unit": unit,
                    "quantity_in_stock": Decimal(qty),
                    "reorder_level": Decimal(reorder),
                    "unit_cost": Decimal(cost),
                    "supplier": supplier,
                },
            )
            if created and Decimal(qty) > 0:
                StockMovement.objects.create(
                    inventory_item=item,
                    movement_type=StockMovement.MovementType.RESTOCK,
                    quantity_change=Decimal(qty),
                    previous_quantity=Decimal("0.000"),
                    new_quantity=Decimal(qty),
                    note="Initial opening stock",
                    created_by=admin_user,
                )
            inv_map[sku] = item

        # 4. Menu Items & Recipes
        menu_data = [
            (
                "Roasted Garlic Bread",
                "Starters",
                "Sourdough loaf brushed with garlic herb butter and melted parmesan.",
                "6.50",
                True,
                False,
                10,
                [("INV-GBREAD", "1.000"), ("INV-PARM", "0.030")],
            ),
            (
                "Classic Caesar Salad",
                "Starters",
                "Crisp romaine, shaved parmesan, toasted croutons, house dressing.",
                "9.50",
                True,
                False,
                8,
                [("INV-LETT", "0.180"), ("INV-PARM", "0.040")],
            ),
            (
                "Spicy Chicken Wings",
                "Starters",
                "Glazed crispy wings with chili-lime finish.",
                "11.50",
                False,
                True,
                14,
                [("INV-CHKN", "0.280"), ("INV-LEMON", "0.500")],
            ),
            (
                "Margherita Pizza",
                "Wood-Fired Pizza",
                "San Marzano tomato, fresh mozzarella, fragrant sweet basil.",
                "14.00",
                True,
                False,
                16,
                [("INV-DOUGH", "1.000"), ("INV-TOMSAUCE", "0.150"), ("INV-MOZZ", "0.150"), ("INV-BASIL", "8.000")],
            ),
            (
                "Wild Mushroom Pizza",
                "Wood-Fired Pizza",
                "Truffle-brushed sourdough with roasted mushrooms and parmesan.",
                "16.50",
                True,
                False,
                18,
                [("INV-DOUGH", "1.000"), ("INV-MUSH", "0.160"), ("INV-MOZZ", "0.120"), ("INV-PARM", "0.030")],
            ),
            (
                "Spicy Arrabbiata Chicken Pizza",
                "Wood-Fired Pizza",
                "Fiery tomato sauce, grilled chicken, mozzarella, fresh basil.",
                "17.50",
                False,
                True,
                18,
                [("INV-DOUGH", "1.000"), ("INV-TOMSAUCE", "0.150"), ("INV-CHKN", "0.180"), ("INV-MOZZ", "0.140")],
            ),
            (
                "Pan-Seared Salmon",
                "Mains",
                "Crisp-skinned Atlantic salmon with lemon herb butter and greens.",
                "24.00",
                False,
                False,
                22,
                [("INV-SALM", "0.220"), ("INV-LEMON", "1.000"), ("INV-LETT", "0.080")],
            ),
            (
                "Wild Mushroom Risotto",
                "Mains",
                "Slow-simmered arborio rice with porcini and aged parmesan.",
                "19.00",
                True,
                False,
                24,
                [("INV-RICE", "0.180"), ("INV-MUSH", "0.140"), ("INV-PARM", "0.050")],
            ),
            (
                "Bistro Smash Burger",
                "Mains",
                "Double seared beef patty, melted cheese, lettuce on brioche bun.",
                "15.50",
                False,
                False,
                15,
                [("INV-BEEF", "2.000"), ("INV-BUN", "1.000"), ("INV-LETT", "0.060")],
            ),
            (
                "Grilled Chicken Bowl",
                "Mains",
                "Herb-marinated chicken breast over seasoned arborio rice & greens.",
                "16.00",
                False,
                False,
                16,
                [("INV-CHKN", "0.220"), ("INV-RICE", "0.150"), ("INV-LETT", "0.080")],
            ),
            (
                "Classic Tiramisu",
                "Desserts",
                "Espresso-soaked savoiardi layered with whipped mascarpone.",
                "8.50",
                True,
                False,
                5,
                [("INV-MASC", "0.120"), ("INV-ESPR", "0.020")],
            ),
            (
                "Warm Chocolate Tart",
                "Desserts",
                "Silky dark chocolate ganache tart served warm.",
                "9.00",
                True,
                False,
                8,
                [("INV-CHOC", "0.110")],
            ),
            (
                "Sparkling Citrus Fizz",
                "Beverages",
                "Chilled sparkling water with fresh-pressed lemon juice.",
                "4.50",
                True,
                False,
                3,
                [("INV-SPWTR", "1.000"), ("INV-LEMON", "1.000")],
            ),
            (
                "Double Espresso",
                "Beverages",
                "Rich double shot pulled from house-roasted beans.",
                "4.00",
                True,
                False,
                4,
                [("INV-ESPR", "0.020")],
            ),
        ]
        dish_images = {
            "Roasted Garlic Bread": "/static/images/dishes/roasted-garlic-bread.jpg",
            "Classic Caesar Salad": "/static/images/dishes/classic-caesar-salad.jpg",
            "Spicy Chicken Wings": "/static/images/dishes/spicy-chicken-wings.jpg",
            "Margherita Pizza": "/static/images/dishes/margherita-pizza.jpg",
            "Wild Mushroom Pizza": "/static/images/dishes/wild-mushroom-pizza.jpg",
            "Spicy Arrabbiata Chicken Pizza": "/static/images/dishes/spicy-arrabbiata-pizza.jpg",
            "Pan-Seared Salmon": "/static/images/dishes/pan-seared-salmon.jpg",
            "Wild Mushroom Risotto": "/static/images/dishes/wild-mushroom-risotto.jpg",
            "Bistro Smash Burger": "/static/images/dishes/bistro-smash-burger.jpg",
            "Grilled Chicken Bowl": "/static/images/dishes/grilled-chicken-bowl.jpg",
            "Classic Tiramisu": "/static/images/dishes/classic-tiramisu.jpg",
            "Warm Chocolate Tart": "/static/images/dishes/warm-chocolate-tart.jpg",
            "Sparkling Citrus Fizz": "/static/images/dishes/sparkling-citrus-fizz.jpg",
            "Double Espresso": "/static/images/dishes/double-espresso.jpg",
        }
        menu_map = {}
        for name, cat_name, desc, price, veg, spicy, prep_min, recipe in menu_data:
            img_path = dish_images.get(name, "")
            mi, _ = MenuItem.objects.get_or_create(
                name=name,
                defaults={
                    "category": categories[cat_name],
                    "description": desc,
                    "price": Decimal(price),
                    "is_available": True,
                    "is_vegetarian": veg,
                    "is_spicy": spicy,
                    "preparation_time_minutes": prep_min,
                    "image_url": img_path,
                },
            )
            if img_path and mi.image_url != img_path:
                mi.image_url = img_path
                mi.save(update_fields=["image_url"])
            menu_map[name] = mi
            for inv_sku, req_qty in recipe:
                RecipeIngredient.objects.get_or_create(
                    menu_item=mi,
                    inventory_item=inv_map[inv_sku],
                    defaults={"quantity_required": Decimal(req_qty)},
                )

        # 5. Dining Tables
        tables_data = [
            ("1", 2, "indoor", "Window two-top"),
            ("2", 2, "indoor", "Corner table"),
            ("3", 4, "indoor", "Main dining booth"),
            ("4", 4, "indoor", "Center floor"),
            ("5", 6, "indoor", "Family booth"),
            ("6", 2, "patio", "Garden edge"),
            ("7", 4, "patio", "Under string lights"),
            ("8", 4, "outdoor", "Courtyard terrace"),
            ("9", 8, "private", "Private dining room A"),
            ("10", 6, "indoor", "Chef's counter area"),
        ]
        tables = {}
        for num, cap, loc, notes in tables_data:
            tbl, _ = DiningTable.objects.get_or_create(
                table_number=num,
                defaults={"capacity": cap, "location": loc, "notes": notes},
            )
            tables[num] = tbl

        # 6. Reservations (only seed if empty so re-runs are idempotent)
        if not Reservation.objects.exists():
            now = timezone.now().replace(minute=0, second=0, microsecond=0)
            Reservation.objects.create(
                table=tables["3"],
                customer_name="Elena Vance",
                customer_email="elena@example.com",
                customer_phone="+1 555-0111",
                party_size=4,
                reservation_time=now + timedelta(hours=1),
                duration_minutes=90,
                status=Reservation.Status.CONFIRMED,
                special_requests="Booth seat if possible",
            )
            Reservation.objects.create(
                table=tables["5"],
                customer_name="Marcus Chen",
                customer_email="marcus@example.com",
                customer_phone="+1 555-0122",
                party_size=5,
                reservation_time=now + timedelta(hours=3),
                duration_minutes=120,
                status=Reservation.Status.CONFIRMED,
                special_requests="Anniversary dinner",
            )
            Reservation.objects.create(
                table=tables["9"],
                customer_name="Priya Sharma",
                customer_email="priya@example.com",
                customer_phone="+1 555-0133",
                party_size=7,
                reservation_time=now + timedelta(days=1, hours=2),
                duration_minutes=120,
                status=Reservation.Status.PENDING,
            )

        # 7. Sample Orders across last 7 days (only seed if empty)
        if not Order.objects.exists():
            rng = random.Random(42)
            # Exclude Classic Tiramisu (intentionally out of stock) from seeded orders
            orderable_names = [
                n for n in menu_map.keys() if n not in {"Classic Tiramisu"}
            ]
            payment_methods = [
                Order.PaymentMethod.CARD,
                Order.PaymentMethod.CASH,
                Order.PaymentMethod.UPI,
                Order.PaymentMethod.ONLINE,
            ]
            now = timezone.now()

            # Historical completed orders (past 6 days)
            for days_ago in range(6, 0, -1):
                for idx in range(rng.randint(2, 4)):
                    chosen = rng.sample(orderable_names, k=rng.randint(2, 3))
                    items_data = [
                        {"menu_item": menu_map[name], "quantity": rng.randint(1, 2)}
                        for name in chosen
                    ]
                    o_type = rng.choice([Order.OrderType.DINE_IN, Order.OrderType.TAKEAWAY, Order.OrderType.DELIVERY])
                    tbl = tables[str(rng.randint(1, 5))] if o_type == Order.OrderType.DINE_IN else None
                    try:
                        order, _ = create_order(
                            items_data=items_data,
                            order_type=o_type,
                            table=tbl,
                            customer_name=f"Guest {days_ago}-{idx + 1}",
                            user=manager,
                        )
                        transition_order_status(order, Order.Status.PREPARING, user=manager)
                        transition_order_status(order, Order.Status.READY, user=manager)
                        mark_order_paid(
                            order,
                            payment_method=rng.choice(payment_methods),
                            mark_completed=True,
                            user=manager,
                        )
                        past_dt = now - timedelta(days=days_ago, hours=rng.randint(1, 8))
                        Order.objects.filter(pk=order.pk).update(created_at=past_dt, updated_at=past_dt)
                    except Exception:
                        continue

            # Today's completed orders
            today_completed_specs = [
                ("dine_in", "1", [("Margherita Pizza", 2), ("Sparkling Citrus Fizz", 2)], "card", "Hannah Kim"),
                ("takeaway", None, [("Bistro Smash Burger", 2), ("Double Espresso", 2)], "upi", "David Ross"),
                ("dine_in", "4", [("Wild Mushroom Risotto", 1), ("Roasted Garlic Bread", 1), ("Warm Chocolate Tart", 1)], "cash", "Sofia Patel"),
            ]
            for o_type, tbl_num, item_pairs, method, cust in today_completed_specs:
                try:
                    order, _ = create_order(
                        items_data=[{"menu_item": menu_map[n], "quantity": q} for n, q in item_pairs],
                        order_type=o_type,
                        table=tables[tbl_num] if tbl_num else None,
                        customer_name=cust,
                        user=manager,
                    )
                    transition_order_status(order, Order.Status.PREPARING, user=manager)
                    transition_order_status(order, Order.Status.READY, user=manager)
                    mark_order_paid(order, payment_method=method, mark_completed=True, user=manager)
                except Exception:
                    continue

            # Today's live active orders (visible on floor plan & dashboard!)
            active_specs = [
                ("dine_in", "2", [("Pan-Seared Salmon", 1), ("Classic Caesar Salad", 1)], "preparing", "Liam Brooks"),
                ("dine_in", "7", [("Spicy Arrabbiata Chicken Pizza", 1), ("Sparkling Citrus Fizz", 2)], "pending", "Maya Lin"),
            ]
            for o_type, tbl_num, item_pairs, target_status, cust in active_specs:
                try:
                    order, _ = create_order(
                        items_data=[{"menu_item": menu_map[n], "quantity": q} for n, q in item_pairs],
                        order_type=o_type,
                        table=tables[tbl_num] if tbl_num else None,
                        customer_name=cust,
                        user=manager,
                    )
                    if target_status == "preparing":
                        transition_order_status(order, Order.Status.PREPARING, user=manager)
                except Exception:
                    continue

        # Ensure table statuses match live orders and reservations
        for tbl in DiningTable.objects.all():
            sync_table_status(tbl)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done! Categories: {Category.objects.count()}, "
                f"Inventory: {InventoryItem.objects.count()}, "
                f"Menu items: {MenuItem.objects.count()}, "
                f"Tables: {DiningTable.objects.count()}, "
                f"Reservations: {Reservation.objects.count()}, "
                f"Orders: {Order.objects.count()}."
            )
        )
