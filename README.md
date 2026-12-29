# BistroOps — Restaurant Management System

**CodeAlpha Backend Development Internship — Task 3**

A Django 6 and Django REST Framework backend and operations portal for managing restaurant menus, recipe-linked inventory, dining tables, time-window reservations, order processing, Kitchen Display System (KDS), role-based access control (RBAC), daily sales reporting, stock alerts, and Django Admin.

Repository: https://github.com/taskheer96/CodeAlpha_Restaurant-Management-System

---

## CodeAlpha Task 3 Requirements Mapping

| Task 3 Requirement | Status | How BistroOps Implements It |
| :--- | :---: | :--- |
| **Set up backend** using Django or Express.js to handle restaurant operations (orders, tables, inventory). | Done | Django 6.x + Django REST Framework project (`config/`, `restaurant/`) handling orders, tables, reservations, menu, and inventory with SQLite for local development. |
| **Design database models** for menu items, orders, tables, reservations, and inventory. | Done | 9 normalized models in `restaurant/models.py`: `Category`, `MenuItem`, `InventoryItem`, `RecipeIngredient`, `StockMovement`, `DiningTable`, `Reservation`, `Order`, and `OrderItem` with `Decimal` precision, indexes, `CheckConstraint`, and `UniqueConstraint` rules. |
| **Create APIs** for placing orders, reserving tables, updating inventory, and viewing menu. | Done | Full REST API in `restaurant/views.py` & `restaurant/serializers.py` (`GET /api/menu/`, `POST /api/orders/`, `GET /api/tables/availability/`, `POST /api/reservations/`, `PATCH /api/reservations/{id}/`, `POST /api/inventory/{id}/adjust/`, `GET /api/inventory/{id}/movements/`, etc.) with OpenAPI Swagger UI & ReDoc. |
| **Implement logic** for order processing, table availability check, and inventory auto-update. | Done | Transactional service layer in `restaurant/services.py`: atomic `select_for_update()` locking, `[start, start + duration)` overlap checks, capacity & maintenance exclusion, auto table assignment, dynamic table-status sync, automatic ingredient deduction on order, exact refund restoration on cancellation, double-pay/refund guards, and audit-trail enforcement. |
| **Optional:** Add reporting features (daily sales, stock alerts) and admin access panel. | Done | Daily sales report (`/api/reports/daily-sales/`), CSV export (`/api/reports/daily-sales/export/`), date-range sales summary (`/api/reports/sales-summary/`), refunded-order tracking, stock alerts with affected dishes & restock estimates (`/api/reports/stock-alerts/`), dashboard KPIs (`/api/reports/dashboard/`), and customized Django Admin (`/admin/`). |

### Beyond the Core Requirements
- **Role-Based Access Control (RBAC)**: Django Groups (`Admin`, `Manager`, `Cashier`, `Kitchen`) enforced across APIs, views, and branded `/login/` redirects.
- **Kitchen Display System (`/kds/`)**: 4-column live ticket board (`New Tickets`, `Confirmed`, `Preparing`, `Ready to Serve`) with elapsed urgency timers, order-type filters, and 15s auto-refresh.
- **Complete Web Portal**: Operations Overview, food-image-led POS (`/menu/`) covering all **24 locally stored dish photos** (10 Indian signature dishes + 14 bistro classics), Floor Plan (`/tables/`), Reservations (`/reservations/`), Menu Management (`/menu-management/`), Inventory (`/inventory/`), and Reports (`/reports/`).

---

## Database Schema Overview

```mermaid
erDiagram
    Category ||--o{ MenuItem : contains
    MenuItem ||--o{ RecipeIngredient : requires
    InventoryItem ||--o{ RecipeIngredient : "used in"
    InventoryItem ||--o{ StockMovement : tracks
    DiningTable ||--o{ Reservation : books
    DiningTable ||--o{ Order : serves
    Order ||--|{ OrderItem : includes
    MenuItem ||--o{ OrderItem : ordered
    Order ||--o{ StockMovement : "deducts / refunds"
```

---

## Core Business Logic (`restaurant/services.py`)

- **Order Processing (`create_order`, `transition_order_status`, `mark_order_paid`)**:
  - Validates menu availability and dine-in table rules.
  - Aggregates shared recipe ingredients across all line items in an order.
  - Locks `InventoryItem` rows in ascending PK order to prevent deadlocks, deducts stock atomically, and writes `StockMovement(order_deduction)` entries (skipping inactive inventory items consistently with `MenuItem.max_servings_available`).
  - Rolls back the entire transaction if any ingredient is insufficient and returns triggered `low_stock_alerts` on success.
  - Computes `subtotal`, `discount_amount` (restricted to Cashier/Manager/Admin), `tax_amount`, and `total_amount` using `Decimal` (`ROUND_HALF_UP`).
  - Enforces a strict state machine (`pending → confirmed → preparing → ready → served → completed`, or `cancelled`) and rejects paying already-`paid`, `refunded`, or `cancelled` orders.
  - Cancelling restores exact previously deducted stock (`order_refund`), refunds paid orders, and frees the table; double-cancel is idempotent.
- **Table Availability & Reservations (`check_table_availability`, `create_reservation`, `update_reservation`)**:
  - Checks active status, maintenance state, party capacity, active dine-in orders (for immediate windows), and time-window overlaps (`24h` lookback) across `[reservation_time, reservation_time + duration_minutes)`.
  - Auto-assigns the smallest fitting open table when `table` is omitted.
  - Enforces overlap, capacity, and table-status sync on both `POST` and `PUT`/`PATCH` updates (with `status` read-only on `PATCH` so transitions go through `/status/` or `/cancel/`).
- **Inventory Audit Protection (`adjust_inventory_stock`, `InventoryItemViewSet`)**:
  - Blocks negative stock and direct `quantity_in_stock` edits on `PUT`/`PATCH` (directing callers to `POST /api/inventory/{id}/adjust/`).
  - Logs opening `RESTOCK` movements when creating items with initial stock `> 0`.
- **Reporting & Alerts (`get_daily_sales_report`, `get_sales_range_report`, `get_stock_alerts_report`)**:
  - Excludes both `cancelled` and `refunded` orders from `net_revenue` and `unpaid_revenue`, while explicitly reporting `cancelled_orders`, `refunded_orders`, and `refunded_amount`.
  - Exports daily order records to CSV and lists low/out-of-stock ingredients with affected dishes, suggested reorder quantities, and estimated restock cost.

---

## Key REST API Endpoints

| Method | Endpoint | Access | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/auth/token/` | Public | Obtain JWT access & refresh tokens |
| `POST` | `/api/auth/token/refresh/` | Public | Refresh JWT access token |
| `GET` | `/api/auth/me/` | Authenticated | Current user profile & resolved RBAC `role` |
| `GET` | `/api/categories/` | Public | Browse menu categories |
| `GET` | `/api/menu/` | Public | Browse menu (`?category=`, `?is_vegetarian=`, `?search=`) |
| `POST` / `PATCH` | `/api/menu/` | Admin / Manager | Create or update menu items |
| `GET` | `/api/tables/` | Public | List dining tables & live status |
| `GET` | `/api/tables/availability/` | Public | Check available tables (`?datetime=&party_size=&duration_minutes=`) |
| `PATCH` | `/api/tables/{id}/` | Front Desk+ | Update table status |
| `POST` | `/api/reservations/` | Public | Create reservation (auto-assigns if `table` omitted) |
| `GET` | `/api/reservations/lookup/` | Public | Look up reservation (`?code=&phone=`) |
| `GET` / `PATCH` | `/api/reservations/` | Front Desk+ | List or update reservations (enforces overlap & capacity checks) |
| `POST` | `/api/reservations/{id}/status/` | Front Desk+ | Transition reservation status |
| `POST` | `/api/reservations/{id}/cancel/` | Front Desk+ | Cancel reservation & reopen slot |
| `POST` | `/api/orders/` | Public* | Place order (*discounts restricted to Front Desk+) |
| `GET` | `/api/orders/` | Staff / Kitchen | List & filter orders |
| `POST` | `/api/orders/{id}/status/` | Role-checked | Advance order status (`Kitchen`: `confirmed`/`preparing`/`ready`/`served`) |
| `POST` | `/api/orders/{id}/pay/` | Front Desk+ | Record payment (`cash`/`card`/`upi`/`online`) |
| `POST` | `/api/orders/{id}/cancel/` | Front Desk+ | Cancel order, auto-refund if paid & restore stock |
| `GET` / `POST` | `/api/inventory/` | Admin / Manager | List (`?stock_status=alerts\|low_stock\|out_of_stock`) or create items |
| `POST` | `/api/inventory/{id}/adjust/` | Admin / Manager | Restock, adjust, or log waste (audited) |
| `GET` | `/api/inventory/{id}/movements/` | Admin / Manager | Item stock movement history |
| `GET` | `/api/reports/daily-sales/` | Admin / Manager | Daily sales report (`?date=YYYY-MM-DD`) |
| `GET` | `/api/reports/daily-sales/export/` | Admin / Manager | Export daily sales CSV |
| `GET` | `/api/reports/sales-summary/` | Admin / Manager | Date-range sales trend (`?start_date=&end_date=`) |
| `GET` | `/api/reports/stock-alerts/` | Admin / Manager | Out-of-stock & low-stock alerts report |
| `GET` | `/api/reports/dashboard/` | Admin / Manager | Live dashboard KPIs |

**Interactive API Docs** (when running locally):
- Swagger UI: `http://127.0.0.1:8000/api/docs/`
- ReDoc: `http://127.0.0.1:8000/api/redoc/`
- OpenAPI Schema: `http://127.0.0.1:8000/api/schema/`

---

## Local Setup

### 1. Clone the repository
```bash
git clone https://github.com/taskheer96/CodeAlpha_Restaurant-Management-System.git
cd CodeAlpha_Restaurant-Management-System
```

### 2. Windows PowerShell
```powershell
# Create and activate a virtual environment
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# Copy environment template
Copy-Item .env.example .env

# Run migrations
python manage.py migrate

# Seed sample data & RBAC roles (idempotent)
python manage.py seed_data
python manage.py seed_indian_dishes
python manage.py setup_roles

# Start the server
python manage.py runserver
```

### 3. macOS / Linux
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip && pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py seed_data && python manage.py seed_indian_dishes && python manage.py setup_roles
python manage.py runserver
```

---

## Quick API Walkthrough (How It Works)

Once the server is running on `http://127.0.0.1:8000`:

```bash
# 1. Obtain a JWT access token (Manager/Admin demo account)
curl -X POST http://127.0.0.1:8000/api/auth/token/ \
  -H "Content-Type: application/json" \
  -d '{"username":"manager","password":"manager123"}'

# 2. Check open tables for 4 guests
curl "http://127.0.0.1:8000/api/tables/availability/?datetime=2026-12-30T19:00:00Z&party_size=4&duration_minutes=90"

# 3. Place a takeaway order (auto-deducts recipe ingredients & returns any low-stock alerts)
curl -X POST http://127.0.0.1:8000/api/orders/ \
  -H "Content-Type: application/json" \
  -d '{"order_type":"takeaway","customer_name":"Riya","items":[{"menu_item":15,"quantity":1}]}'
```

Use `Authorization: Bearer <access_token>` for protected endpoints like `/api/inventory/`, `/api/reports/daily-sales/`, and `/api/reports/stock-alerts/`. You can also test every endpoint interactively at `http://127.0.0.1:8000/api/docs/`.

### Web Routes
`/` (Overview) · `/login/` (Sign In) · `/menu/` (POS & Orders) · `/kds/` (Kitchen Display) · `/tables/` (Floor Plan) · `/reservations/` (Bookings) · `/menu-management/` (Menu CRUD) · `/inventory/` (Stock & Audit) · `/reports/` (Analytics & Alerts) · `/admin/` (Django Admin)

### Demo Accounts (Local Evaluation Only)

| Role | Username | Password | Default Landing |
| :--- | :--- | :--- | :--- |
| Admin | `admin` | `admin123` | `/` |
| Manager | `manager` | `manager123` | `/` |
| Cashier | `cashier` | `cashier123` | `/menu/` |
| Kitchen | `chef` | `chef123` | `/kds/` |

> **Security note:** Change or remove all demo passwords before any public deployment.

---

## Checks, Tests & Validation

```powershell
python manage.py check
python manage.py test
python manage.py spectacular --validate --fail-on-warn --file NUL
```

Latest verified results:
- **`python manage.py check`**: `System check identified no issues (0 silenced).`
- **`python manage.py test`**: **25 / 25 tests passing** (models, order transactions, inventory auto-deduction/restoration, reservation conflicts & updates, refunds & reporting accuracy, RBAC matrix, KDS, discount authorization, audit-trail protection, double-pay guards, JWT auth, and web smoke tests).
- **`python manage.py spectacular --validate --fail-on-warn --file NUL`**: **0 errors, 0 warnings**.

---

## Project Structure

```text
config/                 Django project settings, root URLs, WSGI/ASGI
restaurant/             Models, serializers, views, services, permissions, admin, tests
restaurant/migrations/  Database migrations
restaurant/management/  Idempotent seed_data, seed_indian_dishes, and setup_roles commands
templates/restaurant/   Django templates (dashboard, POS, KDS, floor plan, reports, login)
static/css/             BistroOps design system stylesheet
static/js/              Shared frontend helpers
static/images/dishes/   24 local 4:3 menu photographs
DESIGN.md               UI/UX design system reference
manage.py
requirements.txt
.env.example
```

---

## Known Limitations & Production Notes

- **No dedicated `/api/recipes/` CRUD endpoint**: Recipe links are managed via Django Admin inline editing and exposed read-only in `MenuItemSerializer`.
- **No multipart image upload**: `MenuItem.image_url` stores static paths or external URLs rather than an `ImageField` (`MEDIA_ROOT`).
- **Local dev configuration**: Before public deployment, set a strong `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, explicit `DJANGO_ALLOWED_HOSTS`, HTTPS/CSRF settings, switch SQLite to PostgreSQL (for true row-level `select_for_update()` locking), rotate demo credentials, and serve static files via WhiteNoise or a reverse proxy.
