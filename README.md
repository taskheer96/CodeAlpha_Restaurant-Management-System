# BistroOps — Restaurant Management System

A full-featured Indian & contemporary restaurant management platform built with **Django 6** and **Django REST Framework**. Includes a food-image-led POS, Kitchen Display System (KDS), live floor plan & table reservations, recipe-linked inventory with automatic deduction/restoration, role-based access control (RBAC), daily sales & stock-alert reporting, CSV export, customized Django Admin, and OpenAPI docs.

## Features

- **Database Models (`restaurant/models.py`)**: `Category`, `MenuItem`, `InventoryItem`, `RecipeIngredient`, `StockMovement` (immutable audit trail), `DiningTable`, `Reservation`, `Order`, and `OrderItem` with `Decimal` precision and database `CheckConstraint` / `UniqueConstraint` rules.
- **Transactional Business Logic (`restaurant/services.py`)**:
  - **Table Availability Check**: Overlap detection across `[reservation_time, reservation_time + duration_minutes)`, party capacity & maintenance checks, active dine-in order conflict check, and auto-assignment of the smallest fitting table.
  - **Order Processing**: Atomic `select_for_update()` row locking (sorted by PK to avoid deadlocks), recipe ingredient aggregation across all items, exact `subtotal`/`tax`/`discount`/`total` calculation, and strict status transition machine (`pending → confirmed → preparing → ready → served → completed`, or `cancelled`).
  - **Inventory Auto-Update & Restoration**: Placing an order deducts ingredients and writes `StockMovement(order_deduction)`; cancelling refunds exact deducted quantities via `StockMovement(order_refund)`, sets `payment_status='refunded'` if paid, and frees the table. Double-cancel is safely idempotent.
  - **Dynamic Table Status Sync**: Automatically updates tables between `available`, `reserved`, and `occupied`.
- **Role-Based Access Control (`restaurant/permissions.py`)**:
  - Zero-migration Django Groups RBAC: **Admin**, **Manager**, **Cashier**, **Kitchen**, and **Customer/Guest**.
  - Branded `/login/` page with role-aware redirects (`Kitchen → /kds/`, `Cashier → /menu/`, `Admin/Manager → /`).
- **Complete Web Portal (`templates/restaurant/`, `DESIGN.md`)**:
  - **Overview (`/`)**: Editorial welcome hero (guests) or live Operations Dashboard (KPIs, 7-day SVG revenue chart, active orders, reservations, stock alerts, naturally sorted floor plan `T1`–`T10`, featured dishes).
  - **POS / Orders (`/menu/`)**: 2-column food-image-led ordering interface covering all **24 photographed menu items** (10 Indian signature dishes + 14 bistro classics), category & dietary pills (Veg/Non-Veg/Spicy), search, sticky cart, order confirmation modal, and Front-Desk active orders queue (`?tab=orders`).
  - **Kitchen Display System (`/kds/`)**: 4-column live ticket board (`New Tickets`, `Confirmed`, `Preparing`, `Ready to Serve`), elapsed timers with urgency indicators, Veg/Non-Veg marks, order-type filters, and 15s auto-refresh.
  - **Tables (`/tables/`)**: Visual floor plan with area/state filters, active order/reservation summaries, quick **Order** / **Reserve** links, and status control.
  - **Reservations (`/reservations/`)**: Live availability checker, table assignment, confirmation, guest lookup, and front-desk reservation ledger.
  - **Menu Management (`/menu-management/`)**: Admin/Manager CRUD with dish thumbnails, live estimated servings, availability toggles, and photo editing modal.
  - **Inventory (`/inventory/`)**: Visual stock-level bars, search/unit/status filters, Restock/Adjustment/Waste modal, movement history modal, and audit trail.
  - **Reports (`/reports/`)**: Date filter, CSV export, SVG 7-day & hourly charts, category bars, stacked service/payment breakdowns, top-selling dishes, explicit `refunded_orders` / `refunded_amount` tracking, and one-click replenishment alerts.
- **Customized Django Admin (`/admin/`)**: Color-coded status badges, inline recipe editor, stock-status filter, bulk restock action, and bulk order cancellation with auto-inventory restoration.
- **OpenAPI / Swagger Docs**: Interactive API docs at `/api/docs/` and `/api/redoc/` (passes `spectacular --validate --fail-on-warn`).

## Quick Start

```powershell
# 1. Install dependencies (if not already installed)
pip install -r requirements.txt

# 2. Apply migrations
python manage.py migrate

# 3. Seed demo data (bistro menu, 10 Indian dishes with photos, recipes, inventory, tables, orders)
python manage.py seed_data
python manage.py seed_indian_dishes

# 4. Create RBAC role groups & demo role accounts
python manage.py setup_roles

# 5. Run the development server
python manage.py runserver
```

### Key URLs
- **Overview**: http://127.0.0.1:8000/
- **Sign In**: http://127.0.0.1:8000/login/
- **POS / Menu**: http://127.0.0.1:8000/menu/
- **Kitchen Display (KDS)**: http://127.0.0.1:8000/kds/
- **Tables / Floor Plan**: http://127.0.0.1:8000/tables/
- **Reservations**: http://127.0.0.1:8000/reservations/
- **Menu Management** (Admin/Manager): http://127.0.0.1:8000/menu-management/
- **Inventory** (Admin/Manager): http://127.0.0.1:8000/inventory/
- **Reports & Stock Alerts** (Admin/Manager): http://127.0.0.1:8000/reports/
- **Django Admin**: http://127.0.0.1:8000/admin/
- **Swagger API Docs**: http://127.0.0.1:8000/api/docs/

### Demo Accounts (Development Only)

| Role | Username | Password | Default Landing |
| :--- | :--- | :--- | :--- |
| Admin (Superuser) | `admin` | `admin123` | `/` |
| Manager | `manager` | `manager123` | `/` |
| Cashier | `cashier` | `cashier123` | `/menu/` |
| Kitchen Staff | `chef` | `chef123` | `/kds/` |

## Running Checks & Tests

```powershell
python manage.py check
python manage.py test
python manage.py spectacular --validate --fail-on-warn --file NUL
```
