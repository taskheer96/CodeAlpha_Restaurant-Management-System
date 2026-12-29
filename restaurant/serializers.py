from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import serializers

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

from .permissions import get_user_role

User = get_user_model()


class UserSummarySerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "is_staff", "is_superuser"]
        read_only_fields = fields

    def get_role(self, obj) -> str:
        return get_user_role(obj)


class CategorySerializer(serializers.ModelSerializer):
    menu_item_count = serializers.IntegerField(source="menu_items.count", read_only=True)

    class Meta:
        model = Category
        fields = ["id", "name", "slug", "description", "display_order", "is_active", "menu_item_count"]
        read_only_fields = ["id", "slug", "menu_item_count"]


class InventoryItemSerializer(serializers.ModelSerializer):
    stock_status = serializers.ReadOnlyField()
    is_low_stock = serializers.ReadOnlyField()
    is_out_of_stock = serializers.ReadOnlyField()
    stock_value = serializers.ReadOnlyField()

    class Meta:
        model = InventoryItem
        fields = [
            "id",
            "name",
            "sku",
            "unit",
            "quantity_in_stock",
            "reorder_level",
            "unit_cost",
            "supplier",
            "is_active",
            "stock_status",
            "is_low_stock",
            "is_out_of_stock",
            "stock_value",
            "updated_at",
        ]
        read_only_fields = ["id", "stock_status", "is_low_stock", "is_out_of_stock", "stock_value", "updated_at"]


class InventoryAdjustSerializer(serializers.Serializer):
    quantity_change = serializers.DecimalField(max_digits=12, decimal_places=3)
    movement_type = serializers.ChoiceField(
        choices=[
            StockMovement.MovementType.RESTOCK,
            StockMovement.MovementType.ADJUSTMENT,
            StockMovement.MovementType.WASTE,
        ],
        default=StockMovement.MovementType.RESTOCK,
    )
    note = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")

    def validate(self, attrs):
        change = attrs["quantity_change"]
        if change == Decimal("0.000"):
            raise serializers.ValidationError({"quantity_change": "Quantity change cannot be zero."})
        if attrs["movement_type"] == StockMovement.MovementType.RESTOCK and change < 0:
            raise serializers.ValidationError(
                {"quantity_change": "Restock quantity_change must be positive."}
            )
        if attrs["movement_type"] == StockMovement.MovementType.WASTE and change > 0:
            # Automatically treat positive waste entries as deductions
            attrs["quantity_change"] = -change
        return attrs


class StockMovementSerializer(serializers.ModelSerializer):
    inventory_item_name = serializers.CharField(source="inventory_item.name", read_only=True)
    unit = serializers.CharField(source="inventory_item.unit", read_only=True)
    reference_order_number = serializers.CharField(
        source="reference_order.order_number", read_only=True, default=None
    )
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, default=None
    )

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "inventory_item",
            "inventory_item_name",
            "unit",
            "movement_type",
            "quantity_change",
            "previous_quantity",
            "new_quantity",
            "reference_order",
            "reference_order_number",
            "note",
            "created_by_username",
            "created_at",
        ]
        read_only_fields = fields


class RecipeIngredientSerializer(serializers.ModelSerializer):
    inventory_item_name = serializers.CharField(source="inventory_item.name", read_only=True)
    unit = serializers.CharField(source="inventory_item.unit", read_only=True)

    class Meta:
        model = RecipeIngredient
        fields = ["id", "inventory_item", "inventory_item_name", "unit", "quantity_required"]


class MenuItemSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    can_prepare = serializers.ReadOnlyField()
    max_servings_available = serializers.ReadOnlyField()
    recipe_ingredients = RecipeIngredientSerializer(many=True, read_only=True)

    class Meta:
        model = MenuItem
        fields = [
            "id",
            "name",
            "slug",
            "category",
            "category_name",
            "description",
            "price",
            "is_available",
            "is_vegetarian",
            "is_spicy",
            "preparation_time_minutes",
            "image_url",
            "can_prepare",
            "max_servings_available",
            "recipe_ingredients",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "slug",
            "category_name",
            "can_prepare",
            "max_servings_available",
            "created_at",
            "updated_at",
        ]


class MenuItemPublicSerializer(MenuItemSerializer):
    """Public menu serializer without exposing internal inventory quantities."""

    class Meta(MenuItemSerializer.Meta):
        fields = [
            "id",
            "name",
            "slug",
            "category",
            "category_name",
            "description",
            "price",
            "is_available",
            "is_vegetarian",
            "is_spicy",
            "preparation_time_minutes",
            "image_url",
            "can_prepare",
        ]


class DiningTableSerializer(serializers.ModelSerializer):
    class Meta:
        model = DiningTable
        fields = ["id", "table_number", "capacity", "location", "status", "notes", "is_active"]
        read_only_fields = ["id"]


class TableAvailabilityQuerySerializer(serializers.Serializer):
    datetime = serializers.DateTimeField()
    party_size = serializers.IntegerField(min_value=1, max_value=50)
    duration_minutes = serializers.IntegerField(min_value=15, max_value=360, required=False, default=90)
    location = serializers.ChoiceField(choices=DiningTable.Location.choices, required=False)


class ReservationSerializer(serializers.ModelSerializer):
    table_number = serializers.CharField(source="table.table_number", read_only=True)
    table_capacity = serializers.IntegerField(source="table.capacity", read_only=True)
    table_location = serializers.CharField(source="table.location", read_only=True)
    end_time = serializers.ReadOnlyField()

    class Meta:
        model = Reservation
        fields = [
            "id",
            "reservation_code",
            "table",
            "table_number",
            "table_capacity",
            "table_location",
            "customer_name",
            "customer_email",
            "customer_phone",
            "party_size",
            "reservation_time",
            "duration_minutes",
            "end_time",
            "status",
            "special_requests",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "reservation_code",
            "table_number",
            "table_capacity",
            "table_location",
            "end_time",
            "status",
            "created_at",
            "updated_at",
        ]


class ReservationCreateSerializer(serializers.Serializer):
    table = serializers.PrimaryKeyRelatedField(
        queryset=DiningTable.objects.all(), required=False, allow_null=True
    )
    location = serializers.ChoiceField(choices=DiningTable.Location.choices, required=False)
    customer_name = serializers.CharField(max_length=120)
    customer_email = serializers.EmailField(required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=32)
    party_size = serializers.IntegerField(min_value=1, max_value=50)
    reservation_time = serializers.DateTimeField()
    duration_minutes = serializers.IntegerField(min_value=15, max_value=360, required=False, default=90)
    special_requests = serializers.CharField(required=False, allow_blank=True, default="")


class ReservationStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Reservation.Status.choices)


class OrderItemSerializer(serializers.ModelSerializer):
    menu_item_name = serializers.CharField(source="menu_item.name", read_only=True)

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "menu_item",
            "menu_item_name",
            "quantity",
            "unit_price",
            "line_total",
            "special_instructions",
        ]
        read_only_fields = ["id", "menu_item_name", "unit_price", "line_total"]


class OrderItemCreateSerializer(serializers.Serializer):
    menu_item = serializers.PrimaryKeyRelatedField(queryset=MenuItem.objects.all())
    quantity = serializers.IntegerField(min_value=1, max_value=100)
    special_instructions = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    table_number = serializers.CharField(source="table.table_number", read_only=True, default=None)
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, default=None
    )

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "table",
            "table_number",
            "order_type",
            "status",
            "customer_name",
            "customer_phone",
            "subtotal",
            "tax_rate",
            "tax_amount",
            "discount_amount",
            "total_amount",
            "payment_status",
            "payment_method",
            "notes",
            "stock_deducted",
            "items",
            "created_by_username",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class OrderCreateSerializer(serializers.Serializer):
    table = serializers.PrimaryKeyRelatedField(
        queryset=DiningTable.objects.all(), required=False, allow_null=True
    )
    order_type = serializers.ChoiceField(choices=Order.OrderType.choices, default=Order.OrderType.DINE_IN)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    discount_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, default=Decimal("0.00"), min_value=Decimal("0.00")
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = OrderItemCreateSerializer(many=True, allow_empty=False)


class OrderStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Order.Status.choices)


class OrderPaySerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=Order.PaymentMethod.choices)
    mark_completed = serializers.BooleanField(required=False, default=False)
