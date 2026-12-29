from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission, SAFE_METHODS

ROLE_ADMIN = "admin"
ROLE_MANAGER = "manager"
ROLE_CASHIER = "cashier"
ROLE_KITCHEN = "kitchen"
ROLE_CUSTOMER = "customer"
ROLE_GUEST = "guest"

KITCHEN_STATUSES = {"confirmed", "preparing", "ready", "served"}
OPERATIONS_ROLES = {ROLE_ADMIN, ROLE_MANAGER, ROLE_CASHIER, ROLE_KITCHEN}
FRONT_DESK_ROLES = {ROLE_ADMIN, ROLE_MANAGER, ROLE_CASHIER}
KDS_ROLES = {ROLE_ADMIN, ROLE_MANAGER, ROLE_KITCHEN}
MANAGEMENT_ROLES = {ROLE_ADMIN, ROLE_MANAGER}


def get_user_role(user) -> str:
    """Resolve effective BistroOps role from Django Groups, with backwards-compatible staff fallback."""
    if not user or not user.is_authenticated:
        return ROLE_GUEST
    if user.is_superuser:
        return ROLE_ADMIN
    # Cache on user instance for the request lifecycle to avoid duplicate queries
    cached = getattr(user, "_bistroops_role", None)
    if cached:
        return cached
    group_names = set(user.groups.values_list("name", flat=True))
    if "Admin" in group_names:
        role = ROLE_ADMIN
    elif "Manager" in group_names:
        role = ROLE_MANAGER
    elif "Cashier" in group_names:
        role = ROLE_CASHIER
    elif "Kitchen" in group_names:
        role = ROLE_KITCHEN
    elif user.is_staff:
        # Legacy staff user without an explicit role group retains manager privileges
        role = ROLE_MANAGER
    else:
        role = ROLE_CUSTOMER
    user._bistroops_role = role
    return role


def has_role(user, allowed_roles: set[str]) -> bool:
    return get_user_role(user) in allowed_roles


def role_required(allowed_roles: set[str], login_url: str = "/login/"):
    """View decorator enforcing role-based access cleanly (403 for wrong role, redirect if guest)."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), login_url=login_url)
            if not has_role(request.user, allowed_roles):
                raise PermissionDenied("Your role does not have permission to access this page.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


class IsStaff(BasePermission):
    """Management access: Admin or Manager (and legacy is_staff without a narrower group)."""

    def has_permission(self, request, view):
        return has_role(request.user, MANAGEMENT_ROLES)


class IsStaffOrReadOnly(BasePermission):
    """Public read access; write access restricted to Admin/Manager."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return has_role(request.user, MANAGEMENT_ROLES)


class IsStaffOrCreateOnly(BasePermission):
    """Public POST create; management actions restricted to Admin/Manager."""

    def has_permission(self, request, view):
        if request.method == "POST" and getattr(view, "action", None) == "create":
            return True
        return has_role(request.user, MANAGEMENT_ROLES)


class IsTableOperatorOrReadOnly(BasePermission):
    """Public read; Admin/Manager/Cashier can update table status; create/delete Admin/Manager only."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        action = getattr(view, "action", None)
        if action in {"partial_update", "update"}:
            return has_role(request.user, FRONT_DESK_ROLES)
        return has_role(request.user, MANAGEMENT_ROLES)


class IsFrontDeskOrCreateOnly(BasePermission):
    """Reservations: public create & lookup; Admin/Manager/Cashier can view and manage statuses."""

    def has_permission(self, request, view):
        if request.method == "POST" and getattr(view, "action", None) == "create":
            return True
        return has_role(request.user, FRONT_DESK_ROLES)


class IsOrderViewer(BasePermission):
    """Any operational role (Admin, Manager, Cashier, Kitchen) can list/retrieve orders."""

    def has_permission(self, request, view):
        return has_role(request.user, OPERATIONS_ROLES)


class IsCashierOrManager(BasePermission):
    """Payment and cancellation actions: Admin, Manager, or Cashier (NOT Kitchen)."""

    def has_permission(self, request, view):
        return has_role(request.user, FRONT_DESK_ROLES)


class IsOrderStatusOperator(BasePermission):
    """
    Kitchen can advance orders to confirmed/preparing/ready/served.
    Cashier can confirm or cancel (handled via cancel endpoint or status).
    Admin/Manager can perform any valid transition.
    """

    def has_permission(self, request, view):
        return has_role(request.user, OPERATIONS_ROLES)


def can_role_set_order_status(user, new_status: str) -> bool:
    role = get_user_role(user)
    if role in MANAGEMENT_ROLES:
        return True
    if role == ROLE_KITCHEN:
        return new_status in KITCHEN_STATUSES
    if role == ROLE_CASHIER:
        return new_status in {"confirmed", "served", "completed", "cancelled"}
    return False
