from datetime import datetime, timedelta
from decimal import Decimal
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


def generate_code(prefix: str) -> str:
    date_part = timezone.localdate().strftime("%Y%m%d")
    random_part = secrets.token_hex(3).upper()
    return f"{prefix}-{date_part}-{random_part}"


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["display_order", "name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name


class InventoryItem(models.Model):
    class Unit(models.TextChoices):
        KG = "kg", "Kilograms (kg)"
        G = "g", "Grams (g)"
        L = "l", "Liters (l)"
        ML = "ml", "Milliliters (ml)"
        PCS = "pcs", "Pieces (pcs)"
        PACK = "pack", "Packs"

    name = models.CharField(max_length=120, unique=True)
    sku = models.CharField(max_length=40, unique=True, help_text="Stock Keeping Unit code")
    unit = models.CharField(max_length=10, choices=Unit.choices, default=Unit.PCS)
    quantity_in_stock = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0.000"))],
    )
    reorder_level = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("10.000"),
        validators=[MinValueValidator(Decimal("0.000"))],
        help_text="Alert triggers when quantity_in_stock <= reorder_level",
    )
    unit_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    supplier = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity_in_stock__gte=Decimal("0.000")),
                name="inventory_quantity_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(reorder_level__gte=Decimal("0.000")),
                name="inventory_reorder_non_negative",
            ),
        ]

    @property
    def is_out_of_stock(self) -> bool:
        return self.quantity_in_stock <= Decimal("0.000")

    @property
    def is_low_stock(self) -> bool:
        return Decimal("0.000") < self.quantity_in_stock <= self.reorder_level

    @property
    def stock_status(self) -> str:
        if self.is_out_of_stock:
            return "out_of_stock"
        if self.is_low_stock:
            return "low_stock"
        return "in_stock"

    @property
    def stock_value(self) -> Decimal:
        return (self.quantity_in_stock * self.unit_cost).quantize(Decimal("0.01"))

    def __str__(self) -> str:
        return f"{self.name} ({self.quantity_in_stock} {self.unit})"


class MenuItem(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="menu_items",
    )
    description = models.TextField(blank=True)
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    is_available = models.BooleanField(default=True)
    is_vegetarian = models.BooleanField(default=False)
    is_spicy = models.BooleanField(default=False)
    preparation_time_minutes = models.PositiveIntegerField(default=15)
    image_url = models.CharField(
        max_length=500,
        blank=True,
        help_text="Static path (e.g. /static/images/dishes/butter-chicken.jpg) or full image URL",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category__display_order", "name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gt=Decimal("0.00")),
                name="menu_item_price_positive",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    @property
    def max_servings_available(self):
        """Returns the maximum servings producible from current inventory, or None if no recipe links exist."""
        ingredients = list(self.recipe_ingredients.select_related("inventory_item").all())
        if not ingredients:
            return None
        limits = []
        for req in ingredients:
            if not req.inventory_item.is_active or req.quantity_required <= 0:
                continue
            limits.append(int(req.inventory_item.quantity_in_stock // req.quantity_required))
        return min(limits) if limits else None

    @property
    def can_prepare(self) -> bool:
        if not self.is_available:
            return False
        max_servings = self.max_servings_available
        if max_servings is None:
            return True
        return max_servings >= 1

    def __str__(self) -> str:
        return f"{self.name} ({settings.RESTAURANT_CURRENCY}{self.price})"


class RecipeIngredient(models.Model):
    menu_item = models.ForeignKey(
        MenuItem,
        on_delete=models.CASCADE,
        related_name="recipe_ingredients",
    )
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.PROTECT,
        related_name="used_in_recipes",
    )
    quantity_required = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
        help_text="Amount deducted from inventory per 1 serving ordered",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["menu_item", "inventory_item"],
                name="unique_recipe_ingredient",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity_required__gt=Decimal("0.000")),
                name="recipe_quantity_positive",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.menu_item.name}: {self.quantity_required} "
            f"{self.inventory_item.unit} {self.inventory_item.name}"
        )


class DiningTable(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        OCCUPIED = "occupied", "Occupied"
        RESERVED = "reserved", "Reserved"
        MAINTENANCE = "maintenance", "Maintenance"

    class Location(models.TextChoices):
        INDOOR = "indoor", "Indoor"
        PATIO = "patio", "Patio"
        OUTDOOR = "outdoor", "Outdoor"
        PRIVATE = "private", "Private Dining"

    table_number = models.CharField(max_length=16, unique=True)
    capacity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    location = models.CharField(
        max_length=20,
        choices=Location.choices,
        default=Location.INDOOR,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.AVAILABLE,
        db_index=True,
    )
    notes = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["table_number"]

    def __str__(self) -> str:
        return f"Table {self.table_number} ({self.capacity} seats, {self.get_location_display()})"


class Reservation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        SEATED = "seated", "Seated"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        NO_SHOW = "no_show", "No Show"

    ACTIVE_STATUSES = (Status.PENDING, Status.CONFIRMED, Status.SEATED)

    reservation_code = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    table = models.ForeignKey(
        DiningTable,
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    customer_name = models.CharField(max_length=120)
    customer_email = models.EmailField(blank=True)
    customer_phone = models.CharField(max_length=32)
    party_size = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    reservation_time = models.DateTimeField(db_index=True)
    duration_minutes = models.PositiveIntegerField(
        default=90,
        validators=[MinValueValidator(15)],
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CONFIRMED,
        db_index=True,
    )
    special_requests = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["reservation_time"]
        indexes = [
            models.Index(fields=["table", "reservation_time", "status"]),
        ]

    @property
    def end_time(self) -> datetime:
        return self.reservation_time + timedelta(minutes=self.duration_minutes)

    def clean(self):
        if self.table_id and self.party_size and self.party_size > self.table.capacity:
            raise ValidationError(
                {
                    "party_size": (
                        f"Party size ({self.party_size}) exceeds Table "
                        f"{self.table.table_number} capacity ({self.table.capacity})."
                    )
                }
            )

    def save(self, *args, **kwargs):
        if not self.reservation_code:
            code = generate_code("RES")
            while Reservation.objects.filter(reservation_code=code).exists():
                code = generate_code("RES")
            self.reservation_code = code
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.reservation_code} — {self.customer_name} (Table {self.table.table_number})"


class Order(models.Model):
    class OrderType(models.TextChoices):
        DINE_IN = "dine_in", "Dine-In"
        TAKEAWAY = "takeaway", "Takeaway"
        DELIVERY = "delivery", "Delivery"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        PREPARING = "preparing", "Preparing"
        READY = "ready", "Ready"
        SERVED = "served", "Served"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"
        REFUNDED = "refunded", "Refunded"

    class PaymentMethod(models.TextChoices):
        CASH = "cash", "Cash"
        CARD = "card", "Card"
        UPI = "upi", "UPI"
        ONLINE = "online", "Online"

    ACTIVE_STATUSES = (Status.PENDING, Status.CONFIRMED, Status.PREPARING, Status.READY, Status.SERVED)

    order_number = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    table = models.ForeignKey(
        DiningTable,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    order_type = models.CharField(
        max_length=16,
        choices=OrderType.choices,
        default=OrderType.DINE_IN,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    customer_name = models.CharField(max_length=120, blank=True)
    customer_phone = models.CharField(max_length=32, blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_rate = models.DecimalField(max_digits=5, decimal_places=4, default=Decimal("0.0500"))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    payment_status = models.CharField(
        max_length=16,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        db_index=True,
    )
    payment_method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        blank=True,
    )
    notes = models.TextField(blank=True)
    stock_deducted = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_orders",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_at", "status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.order_number:
            code = generate_code("ORD")
            while Order.objects.filter(order_number=code).exists():
                code = generate_code("ORD")
            self.order_number = code
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.order_number} ({self.get_status_display()}) — {settings.RESTAURANT_CURRENCY}{self.total_amount}"


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="items",
    )
    menu_item = models.ForeignKey(
        MenuItem,
        on_delete=models.PROTECT,
        related_name="order_items",
    )
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    special_instructions = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1),
                name="order_item_quantity_positive",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.unit_price is None and self.menu_item_id:
            self.unit_price = self.menu_item.price
        self.line_total = (Decimal(self.quantity) * self.unit_price).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.quantity}x {self.menu_item.name}"


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        RESTOCK = "restock", "Restock"
        ORDER_DEDUCTION = "order_deduction", "Order Deduction"
        ORDER_REFUND = "order_refund", "Order Cancellation Refund"
        ADJUSTMENT = "adjustment", "Manual Adjustment"
        WASTE = "waste", "Waste / Spoilage"

    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.CASCADE,
        related_name="movements",
    )
    movement_type = models.CharField(max_length=24, choices=MovementType.choices, db_index=True)
    quantity_change = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        help_text="Positive for additions, negative for deductions",
    )
    previous_quantity = models.DecimalField(max_digits=12, decimal_places=3)
    new_quantity = models.DecimalField(max_digits=12, decimal_places=3)
    reference_order = models.ForeignKey(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        sign = "+" if self.quantity_change > 0 else ""
        return f"{self.inventory_item.name}: {sign}{self.quantity_change} ({self.get_movement_type_display()})"
