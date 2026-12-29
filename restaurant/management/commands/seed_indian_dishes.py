from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from restaurant.models import (
    Category,
    InventoryItem,
    MenuItem,
    RecipeIngredient,
    StockMovement,
)


class Command(BaseCommand):
    help = "Idempotently add authentic Indian cuisine categories, ingredients, recipes, and 10 photographed signature dishes."

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write("Adding Indian signature dishes & photography...")

        indian_categories = [
            ("Tandoor & Starters", "Charcoal-grilled kebabs and crisp street-food classics", 1),
            ("North Indian Curries", "Slow-simmered gravies finished with cream, butter, and warm spices", 2),
            ("Biryani & Rice", "Fragrant saffron basmati layered with spiced herbs", 3),
            ("South Indian", "Golden fermented crepes served with coconut chutney and sambar", 4),
            ("Indian Breads", "Blistered tandoor-baked flatbreads brushed with garlic butter", 5),
            ("Desserts", "House-made sweet finishes", 6),
            ("Beverages", "Lassi, craft mocktails, coffee, and soft drinks", 7),
        ]
        cat_map = {}
        for name, desc, order_idx in indian_categories:
            cat, created = Category.objects.get_or_create(
                name=name,
                defaults={"description": desc, "display_order": order_idx, "is_active": True},
            )
            if not created and cat.display_order != order_idx:
                cat.display_order = order_idx
                cat.save(update_fields=["display_order"])
            cat_map[name] = cat

        # Authentic Indian pantry ingredients
        ingredients = [
            ("Paneer (Cottage Cheese)", "INV-PANEER", "kg", "5.500", "2.000", "9.50", "Amul Fresh Dairy"),
            ("Basmati Rice", "INV-BASMATI", "kg", "18.000", "6.000", "3.20", "India Gate Suppliers"),
            ("Whole Black Urad Dal", "INV-URADDAL", "kg", "7.000", "3.000", "2.80", "Punjab Grain House"),
            ("Refined Flour (Maida)", "INV-MAIDA", "kg", "14.000", "5.000", "1.40", "Royal Mills"),
            ("Dosa Batter", "INV-DOSABAT", "l", "9.000", "3.500", "3.10", "Dakshin Kitchens"),
            ("Spiced Potato Masala", "INV-ALOO", "kg", "6.500", "2.500", "2.20", "Fresh Harvest Co."),
            ("Kashmiri Makhani Gravy", "INV-MAKHANI", "l", "8.500", "3.000", "6.50", "SpiceRoute Commissary"),
            ("Heavy Cream & Butter", "INV-CREAM", "l", "4.000", "2.500", "5.80", "Valley Dairy"),
            ("Hung Curd & Tikka Marinade", "INV-TIKKAMAR", "kg", "6.000", "2.000", "4.90", "SpiceRoute Commissary"),
            ("Alphonso Mango Pulp", "INV-MANGO", "l", "5.500", "2.000", "7.40", "Ratnagiri Farms"),
            ("Khoya & Cardamom Syrup", "INV-KHOYA", "kg", "2.200", "2.500", "10.50", "Heritage Sweets Co."),  # LOW STOCK for realistic alerts
            ("Green & Tamarind Chutney", "INV-CHUTNEY", "l", "3.800", "1.500", "4.10", "Fresh Harvest Co."),
            ("Chicken Breast", "INV-CHKN", "kg", "14.000", "5.000", "7.80", "Metro Poultry"),
            ("Bone-In Chicken Quarters", "INV-CHKNQ", "kg", "9.000", "3.500", "6.40", "Metro Poultry"),
            ("Fresh Lemons", "INV-LEMON", "pcs", "40.000", "15.000", "0.35", "GreenLeaf Farms"),
        ]
        inv_map = {}
        for name, sku, unit, qty, reorder, cost, supplier in ingredients:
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
                    note="Opening stock for Indian kitchen menu",
                )
            inv_map[sku] = item

        indian_dishes = [
            (
                "Butter Chicken",
                "North Indian Curries",
                "Tandoor-roasted chicken simmered in velvety Kashmiri tomato, butter, and fenugreek gravy.",
                "16.50",
                False,
                False,
                18,
                "/static/images/dishes/butter-chicken.jpg",
                [("INV-CHKN", "0.220"), ("INV-MAKHANI", "0.180"), ("INV-CREAM", "0.050")],
            ),
            (
                "Paneer Tikka",
                "Tandoor & Starters",
                "Char-grilled cottage cheese cubes marinated in smoked hung curd, peppers, and red onion.",
                "13.00",
                True,
                True,
                15,
                "/static/images/dishes/paneer-tikka.jpg",
                [("INV-PANEER", "0.200"), ("INV-TIKKAMAR", "0.090"), ("INV-CHUTNEY", "0.040")],
            ),
            (
                "Hyderabadi Chicken Biryani",
                "Biryani & Rice",
                "Slow-sealed saffron basmati layered with spiced chicken, caramelized onions, and fresh mint.",
                "18.00",
                False,
                True,
                25,
                "/static/images/dishes/chicken-biryani.jpg",
                [("INV-BASMATI", "0.200"), ("INV-CHKN", "0.220"), ("INV-TIKKAMAR", "0.080")],
            ),
            (
                "Masala Dosa",
                "South Indian",
                "Crisp golden fermented rice crepe filled with spiced potato masala, coconut chutney, and sambar.",
                "11.50",
                True,
                False,
                12,
                "/static/images/dishes/masala-dosa.jpg",
                [("INV-DOSABAT", "0.180"), ("INV-ALOO", "0.140"), ("INV-CHUTNEY", "0.060")],
            ),
            (
                "Dal Makhani",
                "North Indian Curries",
                "Whole black lentils slow-cooked overnight with cultured butter, tomatoes, and cream swirl.",
                "13.50",
                True,
                False,
                20,
                "/static/images/dishes/dal-makhani.jpg",
                [("INV-URADDAL", "0.160"), ("INV-MAKHANI", "0.100"), ("INV-CREAM", "0.060")],
            ),
            (
                "Garlic Naan",
                "Indian Breads",
                "Hand-stretched tandoor flatbread blistered with roasted garlic, sea salt, and cilantro butter.",
                "4.50",
                True,
                False,
                7,
                "/static/images/dishes/garlic-naan.jpg",
                [("INV-MAIDA", "0.120"), ("INV-CREAM", "0.015")],
            ),
            (
                "Punjabi Samosa",
                "Tandoor & Starters",
                "Three crisp golden pastry parcels stuffed with spiced potatoes and peas, mint & tamarind chutney.",
                "7.50",
                True,
                False,
                10,
                "/static/images/dishes/punjabi-samosa.jpg",
                [("INV-MAIDA", "0.090"), ("INV-ALOO", "0.150"), ("INV-CHUTNEY", "0.050")],
            ),
            (
                "Gulab Jamun",
                "Desserts",
                "Warm khoya milk dumplings soaked in cardamom-saffron syrup, topped with pistachio and rose petals.",
                "6.50",
                True,
                False,
                6,
                "/static/images/dishes/gulab-jamun.jpg",
                [("INV-KHOYA", "0.140")],
            ),
            (
                "Mango Lassi",
                "Beverages",
                "Chilled whipped yogurt smoothie blended with ripe Alphonso mango pulp and crushed cardamom.",
                "5.50",
                True,
                False,
                4,
                "/static/images/dishes/mango-lassi.jpg",
                [("INV-MANGO", "0.150"), ("INV-CREAM", "0.040")],
            ),
            (
                "Tandoori Chicken",
                "Tandoor & Starters",
                "Smoky terracotta-spiced chicken leg quarters charred in the clay oven with pickled onions and lemon.",
                "17.00",
                False,
                True,
                22,
                "/static/images/dishes/tandoori-chicken.jpg",
                [("INV-CHKNQ", "0.380"), ("INV-TIKKAMAR", "0.110"), ("INV-LEMON", "0.500")],
            ),
        ]

        created_count = 0
        updated_count = 0
        for name, cat_name, desc, price, veg, spicy, prep_min, img_path, recipe in indian_dishes:
            mi, created = MenuItem.objects.get_or_create(
                name=name,
                defaults={
                    "category": cat_map[cat_name],
                    "description": desc,
                    "price": Decimal(price),
                    "is_available": True,
                    "is_vegetarian": veg,
                    "is_spicy": spicy,
                    "preparation_time_minutes": prep_min,
                    "image_url": img_path,
                },
            )
            if created:
                created_count += 1
            else:
                changed = False
                if mi.image_url != img_path:
                    mi.image_url = img_path
                    changed = True
                if mi.category_id != cat_map[cat_name].id:
                    mi.category = cat_map[cat_name]
                    changed = True
                if changed:
                    mi.save()
                    updated_count += 1
            for inv_sku, req_qty in recipe:
                RecipeIngredient.objects.get_or_create(
                    menu_item=mi,
                    inventory_item=inv_map[inv_sku],
                    defaults={"quantity_required": Decimal(req_qty)},
                )

        # Ensure Indian categories appear first ahead of legacy demo categories
        Category.objects.filter(name="Starters").update(display_order=10)
        Category.objects.filter(name="Wood-Fired Pizza").update(display_order=11)
        Category.objects.filter(name="Mains").update(display_order=12)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done! Created {created_count} Indian dishes, updated {updated_count}. "
                f"Total MenuItems: {MenuItem.objects.count()}, InventoryItems: {InventoryItem.objects.count()}."
            )
        )
