from datetime import date, timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Category,
    DiningTable,
    InventoryItem,
    MenuItem,
    Order,
    Reservation,
    StockMovement,
)
from .permissions import (
    FRONT_DESK_ROLES,
    IsCashierOrManager,
    IsFrontDeskOrCreateOnly,
    IsOrderStatusOperator,
    IsOrderViewer,
    IsStaff,
    IsStaffOrReadOnly,
    IsTableOperatorOrReadOnly,
    can_role_set_order_status,
    has_role,
)
from .serializers import (
    CategorySerializer,
    DiningTableSerializer,
    InventoryAdjustSerializer,
    InventoryItemSerializer,
    MenuItemPublicSerializer,
    MenuItemSerializer,
    OrderCreateSerializer,
    OrderPaySerializer,
    OrderSerializer,
    OrderStatusSerializer,
    ReservationCreateSerializer,
    ReservationSerializer,
    ReservationStatusSerializer,
    StockMovementSerializer,
    TableAvailabilityQuerySerializer,
    UserSummarySerializer,
)
from .services import (
    adjust_inventory_stock,
    create_order,
    create_reservation,
    export_daily_sales_csv,
    find_available_tables,
    get_daily_sales_report,
    get_dashboard_summary,
    get_sales_range_report,
    get_stock_alerts_report,
    mark_order_paid,
    transition_order_status,
    transition_reservation_status,
    update_reservation,
)


def _validation_error_response(exc: DjangoValidationError) -> Response:
    payload = exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages}
    return Response(payload, status=status.HTTP_400_BAD_REQUEST)


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=UserSummarySerializer)
    def get(self, request):
        return Response(UserSummarySerializer(request.user).data)


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [IsStaffOrReadOnly]
    filterset_fields = ["is_active"]
    search_fields = ["name", "description"]
    ordering_fields = ["display_order", "name"]


class MenuItemViewSet(viewsets.ModelViewSet):
    queryset = MenuItem.objects.select_related("category").prefetch_related(
        "recipe_ingredients__inventory_item"
    )
    permission_classes = [IsStaffOrReadOnly]
    filterset_fields = ["category", "is_available", "is_vegetarian", "is_spicy"]
    search_fields = ["name", "description", "category__name"]
    ordering_fields = ["price", "name", "preparation_time_minutes", "category__display_order"]

    def get_serializer_class(self):
        user = getattr(self.request, "user", None)
        if user and user.is_authenticated and user.is_staff:
            return MenuItemSerializer
        return MenuItemPublicSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        category_slug = self.request.query_params.get("category_slug")
        if category_slug:
            qs = qs.filter(category__slug=category_slug)
        return qs


class InventoryItemViewSet(viewsets.ModelViewSet):
    queryset = InventoryItem.objects.all()
    serializer_class = InventoryItemSerializer
    permission_classes = [IsStaff]
    filterset_fields = ["unit", "is_active"]
    search_fields = ["name", "sku", "supplier"]
    ordering_fields = ["name", "quantity_in_stock", "reorder_level", "updated_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        stock_status = self.request.query_params.get("stock_status")
        if stock_status == "out_of_stock":
            qs = qs.filter(quantity_in_stock__lte=0)
        elif stock_status == "low_stock":
            from django.db.models import F

            qs = qs.filter(quantity_in_stock__gt=0, quantity_in_stock__lte=F("reorder_level"))
        elif stock_status == "alerts":
            from django.db.models import F

            qs = qs.filter(quantity_in_stock__lte=F("reorder_level"))
        elif stock_status == "in_stock":
            from django.db.models import F

            qs = qs.filter(quantity_in_stock__gt=F("reorder_level"))
        return qs

    def perform_create(self, serializer):
        item = serializer.save()
        if item.quantity_in_stock > 0:
            StockMovement.objects.create(
                inventory_item=item,
                movement_type=StockMovement.MovementType.RESTOCK,
                quantity_change=item.quantity_in_stock,
                previous_quantity=0,
                new_quantity=item.quantity_in_stock,
                note="Opening stock on item creation",
                created_by=self.request.user if self.request.user.is_authenticated else None,
            )

    def update(self, request, *args, **kwargs):
        if "quantity_in_stock" in request.data:
            return Response(
                {
                    "quantity_in_stock": (
                        "Direct stock edits are disabled to preserve the audit trail. "
                        "Use POST /api/inventory/{id}/adjust/ instead."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().update(request, *args, **kwargs)

    @extend_schema(request=InventoryAdjustSerializer, responses={200: InventoryItemSerializer})
    @action(detail=True, methods=["post"])
    def adjust(self, request, pk=None):
        item = self.get_object()
        serializer = InventoryAdjustSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated, movement = adjust_inventory_stock(
                inventory_item=item,
                quantity_change=serializer.validated_data["quantity_change"],
                movement_type=serializer.validated_data["movement_type"],
                note=serializer.validated_data.get("note", ""),
                user=request.user,
            )
        except DjangoValidationError as exc:
            return _validation_error_response(exc)

        return Response(
            {
                "item": InventoryItemSerializer(updated).data,
                "movement": StockMovementSerializer(movement).data,
            }
        )

    @action(detail=True, methods=["get"])
    def movements(self, request, pk=None):
        item = self.get_object()
        qs = item.movements.select_related("reference_order", "created_by")
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = StockMovementSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(StockMovementSerializer(qs, many=True).data)


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = StockMovement.objects.select_related("inventory_item", "reference_order", "created_by")
    serializer_class = StockMovementSerializer
    permission_classes = [IsStaff]
    filterset_fields = ["inventory_item", "movement_type", "reference_order"]
    ordering_fields = ["created_at"]


class DiningTableViewSet(viewsets.ModelViewSet):
    queryset = DiningTable.objects.all()
    serializer_class = DiningTableSerializer
    permission_classes = [IsTableOperatorOrReadOnly]
    filterset_fields = ["status", "location", "is_active", "capacity"]
    search_fields = ["table_number", "notes"]
    ordering_fields = ["table_number", "capacity"]

    @extend_schema(
        parameters=[
            OpenApiParameter("datetime", str, required=True, description="ISO 8601 datetime"),
            OpenApiParameter("party_size", int, required=True),
            OpenApiParameter("duration_minutes", int, required=False),
            OpenApiParameter("location", str, required=False),
        ]
    )
    @action(detail=False, methods=["get"], permission_classes=[AllowAny])
    def availability(self, request):
        serializer = TableAvailabilityQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        params = serializer.validated_data
        tables = find_available_tables(
            reservation_time=params["datetime"],
            party_size=params["party_size"],
            duration_minutes=params.get("duration_minutes"),
            location=params.get("location"),
        )
        return Response(
            {
                "datetime": params["datetime"].isoformat(),
                "party_size": params["party_size"],
                "duration_minutes": params.get("duration_minutes", 90),
                "available_count": len(tables),
                "tables": DiningTableSerializer(tables, many=True).data,
            }
        )


class ReservationViewSet(viewsets.ModelViewSet):
    queryset = Reservation.objects.select_related("table")
    permission_classes = [IsFrontDeskOrCreateOnly]
    filterset_fields = ["status", "table", "party_size"]
    search_fields = ["reservation_code", "customer_name", "customer_phone", "customer_email"]
    ordering_fields = ["reservation_time", "created_at", "party_size"]

    def get_serializer_class(self):
        if self.action == "create":
            return ReservationCreateSerializer
        return ReservationSerializer

    @extend_schema(request=ReservationCreateSerializer, responses={201: ReservationSerializer})
    def create(self, request, *args, **kwargs):
        serializer = ReservationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            reservation = create_reservation(**serializer.validated_data)
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(
            ReservationSerializer(reservation).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        try:
            updated = update_reservation(instance, **serializer.validated_data)
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(ReservationSerializer(updated).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("code", str, required=True),
            OpenApiParameter("phone", str, required=True),
        ]
    )
    @action(detail=False, methods=["get"], permission_classes=[AllowAny])
    def lookup(self, request):
        code = (request.query_params.get("code") or "").strip().upper()
        phone = (request.query_params.get("phone") or "").strip()
        if not code or not phone:
            return Response(
                {"detail": "Both 'code' and 'phone' query parameters are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reservation = Reservation.objects.select_related("table").filter(
            reservation_code__iexact=code,
            customer_phone=phone,
        ).first()
        if not reservation:
            return Response(
                {"detail": "Reservation not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(ReservationSerializer(reservation).data)

    @extend_schema(request=ReservationStatusSerializer, responses={200: ReservationSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsCashierOrManager], url_path="status")
    def update_status(self, request, pk=None):
        reservation = self.get_object()
        serializer = ReservationStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated = transition_reservation_status(reservation, serializer.validated_data["status"])
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(ReservationSerializer(updated).data)

    @action(detail=True, methods=["post"], permission_classes=[IsCashierOrManager])
    def cancel(self, request, pk=None):
        reservation = self.get_object()
        try:
            updated = transition_reservation_status(reservation, Reservation.Status.CANCELLED)
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(ReservationSerializer(updated).data)


class OrderViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Order.objects.select_related("table", "created_by").prefetch_related(
        "items__menu_item"
    )
    permission_classes = [IsOrderViewer]
    filterset_fields = ["status", "order_type", "payment_status", "table"]
    search_fields = ["order_number", "customer_name", "customer_phone", "table__table_number"]
    ordering_fields = ["created_at", "total_amount", "status"]

    def get_permissions(self):
        if self.action == "create":
            return [AllowAny()]
        if self.action == "update_status":
            return [IsOrderStatusOperator()]
        if self.action in {"pay", "cancel"}:
            return [IsCashierOrManager()]
        return [IsOrderViewer()]

    def get_serializer_class(self):
        if self.action == "create":
            return OrderCreateSerializer
        return OrderSerializer

    @extend_schema(request=OrderCreateSerializer, responses={201: OrderSerializer})
    def create(self, request, *args, **kwargs):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        discount_amount = data.get("discount_amount", 0)
        if discount_amount and discount_amount > 0 and not has_role(request.user, FRONT_DESK_ROLES):
            return Response(
                {"discount_amount": "Only Cashier, Manager, or Admin roles can apply discounts."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            order, stock_alerts = create_order(
                items_data=data["items"],
                order_type=data["order_type"],
                table=data.get("table"),
                customer_name=data.get("customer_name", ""),
                customer_phone=data.get("customer_phone", ""),
                discount_amount=discount_amount,
                notes=data.get("notes", ""),
                user=request.user,
            )
        except DjangoValidationError as exc:
            return _validation_error_response(exc)

        response_data = OrderSerializer(order).data
        response_data["low_stock_alerts"] = stock_alerts
        return Response(response_data, status=status.HTTP_201_CREATED)

    @extend_schema(request=OrderStatusSerializer, responses={200: OrderSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsOrderStatusOperator], url_path="status")
    def update_status(self, request, pk=None):
        order = self.get_object()
        serializer = OrderStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        new_status = serializer.validated_data["status"]
        if not can_role_set_order_status(request.user, new_status):
            return Response(
                {"detail": f"Your role is not permitted to transition orders to '{new_status}'."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            updated = transition_order_status(
                order, new_status, user=request.user
            )
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(OrderSerializer(updated).data)

    @extend_schema(request=OrderPaySerializer, responses={200: OrderSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsCashierOrManager])
    def pay(self, request, pk=None):
        order = self.get_object()
        serializer = OrderPaySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated = mark_order_paid(
                order,
                payment_method=serializer.validated_data["payment_method"],
                mark_completed=serializer.validated_data.get("mark_completed", False),
                user=request.user,
            )
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(OrderSerializer(updated).data)

    @action(detail=True, methods=["post"], permission_classes=[IsCashierOrManager])
    def cancel(self, request, pk=None):
        order = self.get_object()
        try:
            updated = transition_order_status(order, Order.Status.CANCELLED, user=request.user)
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(OrderSerializer(updated).data)


# ---------------------------------------------------------------------------
# Reporting API Views (Staff Only)
# ---------------------------------------------------------------------------


def _parse_iso_date(raw: str | None, fallback: date) -> date:
    if not raw:
        return fallback
    return date.fromisoformat(raw.strip())


class DailySalesReportView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        parameters=[OpenApiParameter("date", str, required=False, description="YYYY-MM-DD")],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        try:
            target = _parse_iso_date(request.query_params.get("date"), timezone.localdate())
        except ValueError:
            return Response(
                {"date": "Invalid date format. Expected YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(get_daily_sales_report(target))


class DailySalesExportCSVView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        parameters=[OpenApiParameter("date", str, required=False, description="YYYY-MM-DD")],
        responses=OpenApiTypes.BINARY,
    )
    def get(self, request):
        try:
            target = _parse_iso_date(request.query_params.get("date"), timezone.localdate())
        except ValueError:
            return Response(
                {"date": "Invalid date format. Expected YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        filename, content = export_daily_sales_csv(target)
        response = HttpResponse(content, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class SalesSummaryReportView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(
        parameters=[
            OpenApiParameter("start_date", str, required=False, description="YYYY-MM-DD"),
            OpenApiParameter("end_date", str, required=False, description="YYYY-MM-DD"),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        today = timezone.localdate()
        try:
            start_d = _parse_iso_date(request.query_params.get("start_date"), today - timedelta(days=6))
            end_d = _parse_iso_date(request.query_params.get("end_date"), today)
            report = get_sales_range_report(start_d, end_d)
        except ValueError:
            return Response(
                {"detail": "Invalid date format. Expected YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except DjangoValidationError as exc:
            return _validation_error_response(exc)
        return Response(report)


class StockAlertsReportView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(get_stock_alerts_report())


class DashboardSummaryView(APIView):
    permission_classes = [IsStaff]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response(get_dashboard_summary())
