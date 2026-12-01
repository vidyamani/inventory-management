import math
import threading
from datetime import datetime, timedelta
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, field_validator
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders, restocking_orders, tasks

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str
    unit_cost: float
    lead_time_days: int

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False
    # The Dashboard toggles its Create PO / View PO button on this id
    purchase_order_id: Optional[str] = None

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str = Field(..., min_length=1, max_length=200)
    quantity: int = Field(..., gt=0, le=1_000_000)
    unit_cost: float = Field(..., ge=0, le=1_000_000, allow_inf_nan=False)
    expected_delivery_date: str
    notes: Optional[str] = Field(None, max_length=2000)

    @field_validator('supplier_name')
    @classmethod
    def supplier_not_blank(cls, value):
        if not value.strip():
            raise ValueError('supplier_name must not be blank')
        return value.strip()

    @field_validator('expected_delivery_date')
    @classmethod
    def delivery_date_is_iso(cls, value):
        # Accept YYYY-MM-DD (what <input type="date"> sends) or a full ISO datetime
        try:
            datetime.fromisoformat(value)
        except ValueError:
            raise ValueError('expected_delivery_date must be an ISO date (YYYY-MM-DD)')
        return value

    @field_validator('unit_cost', mode='before')
    @classmethod
    def stringify_non_finite_cost(cls, value):
        # Same workaround as CreateRestockOrderRequest.budget: FastAPI's 422 handler
        # can't JSON-encode inf/nan, so turn them into strings that fail validation cleanly
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return value

class Task(BaseModel):
    id: str
    title: str
    priority: Literal['high', 'medium', 'low']
    dueDate: str
    status: Literal['pending', 'completed']

class CreateTaskRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    priority: Literal['high', 'medium', 'low'] = 'medium'
    dueDate: str

    @field_validator('title')
    @classmethod
    def title_not_blank(cls, value):
        if not value.strip():
            raise ValueError('title must not be blank')
        return value.strip()

    @field_validator('dueDate')
    @classmethod
    def due_date_is_iso(cls, value):
        try:
            datetime.fromisoformat(value)
        except ValueError:
            raise ValueError('dueDate must be an ISO date (YYYY-MM-DD)')
        return value

class RestockRecommendation(BaseModel):
    item_sku: str
    item_name: str
    trend: str
    current_demand: int
    forecasted_demand: int
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int
    # English summary for API consumers; the UI builds localized text from the structured fields below
    reason: str
    reason_code: str  # 'forecast_gap' or 'min_batch'
    wanted_quantity: int  # full quantity before budget limits; > quantity means a partial fill
    partial: bool

class RestockRecommendationResponse(BaseModel):
    budget: float
    total_cost: float
    remaining_budget: float
    items: List[RestockRecommendation]

# Upper bounds keep a demo client from submitting absurd orders and reject inf/NaN,
# which would otherwise crash the integer math below or bypass the budget check.
MAX_RESTOCK_BUDGET = 1_000_000
MAX_RESTOCK_QUANTITY = 10_000
restocking_orders_lock = threading.Lock()

class RestockOrderItemRequest(BaseModel):
    sku: str
    quantity: int = Field(..., gt=0, le=MAX_RESTOCK_QUANTITY)

class CreateRestockOrderRequest(BaseModel):
    budget: float = Field(..., ge=0, le=MAX_RESTOCK_BUDGET, allow_inf_nan=False)
    items: List[RestockOrderItemRequest] = Field(..., min_length=1)

    @field_validator('budget', mode='before')
    @classmethod
    def stringify_non_finite_budget(cls, value):
        # Python's JSON parser accepts Infinity/NaN. Validation rejects them either way, but
        # FastAPI's 422 response echoes the raw input and crashes (500) serializing a float inf.
        # Passing it on as a string still fails validation, with a JSON-safe error body.
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return value

class RestockOrderItem(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int

class RestockOrder(BaseModel):
    id: str
    order_number: str
    status: str
    order_date: str
    expected_delivery: str
    lead_time_days: int
    budget: float
    total_cost: float
    items: List[RestockOrderItem]

# Restocking recommendation tuning.
# Lower rank = restocked first: rising demand is the most urgent, falling demand is never restocked.
TREND_PRIORITY = {'increasing': 0, 'stable': 1}
# Stable items often forecast a gap of only 1-2 units; a minimum batch keeps orders practical.
MIN_RESTOCK_BATCH = 50

def to_cents(amount: float) -> int:
    """Convert dollars to integer cents. Money math is done in cents so float rounding
    can never make a recommendation exceed its budget (or fail its own submission)."""
    return int(round(amount * 100))

def compute_restock_recommendations(budget: float) -> dict:
    """Greedily fill the budget with forecast items, most urgent first."""
    # Items whose trend isn't in TREND_PRIORITY (i.e. 'decreasing') are skipped entirely.
    candidates = [f for f in demand_forecasts if f['trend'] in TREND_PRIORITY]
    # Sort by trend urgency, then by the largest forecast gap within the same trend.
    candidates.sort(key=lambda f: (TREND_PRIORITY[f['trend']],
                                   -(f['forecasted_demand'] - f['current_demand'])))

    budget_cents = to_cents(budget)
    remaining_cents = budget_cents
    items = []
    for f in candidates:
        gap = f['forecasted_demand'] - f['current_demand']
        wanted = max(gap, MIN_RESTOCK_BATCH)
        unit_cents = to_cents(f['unit_cost'])
        # If the full quantity doesn't fit, buy as many units as the leftover budget allows.
        # We keep iterating afterwards so cheaper, lower-priority items can use the remainder.
        quantity = min(wanted, remaining_cents // unit_cents)
        if quantity <= 0:
            continue
        line_cents = quantity * unit_cents
        remaining_cents -= line_cents
        line_total = line_cents / 100
        reason_code = 'forecast_gap' if gap >= MIN_RESTOCK_BATCH else 'min_batch'
        reason = f"Forecast up {gap} units ({f['trend']})" if reason_code == 'forecast_gap' \
            else f"Minimum batch of {MIN_RESTOCK_BATCH} ({f['trend']} demand)"
        if quantity < wanted:
            reason += f"; partial, {quantity} of {wanted} within budget"
        items.append({
            'item_sku': f['item_sku'],
            'item_name': f['item_name'],
            'trend': f['trend'],
            'current_demand': f['current_demand'],
            'forecasted_demand': f['forecasted_demand'],
            'quantity': quantity,
            'unit_cost': f['unit_cost'],
            'line_total': line_total,
            'lead_time_days': f['lead_time_days'],
            'reason': reason,
            'reason_code': reason_code,
            'wanted_quantity': wanted,
            'partial': quantity < wanted,
        })

    return {
        'budget': budget,
        'total_cost': (budget_cents - remaining_cents) / 100,
        'remaining_budget': remaining_cents / 100,
        'items': items,
    }

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        po = next((po for po in purchase_orders if po["backlog_item_id"] == item["id"]), None)
        item_dict["has_purchase_order"] = po is not None
        item_dict["purchase_order_id"] = po["id"] if po else None
        result.append(item_dict)
    return result

# Sync endpoints run in a threadpool, so guard id generation + duplicate checks
purchase_orders_lock = threading.Lock()
tasks_lock = threading.Lock()
# Monotonic counter (not len(tasks)+1) so ids are never reused after a delete
task_id_counter = 0

@app.post("/api/purchase-orders", response_model=PurchaseOrder, status_code=201)
def create_purchase_order(request: CreatePurchaseOrderRequest):
    """Create a purchase order for a backlog item (one PO per backlog item)"""
    if not any(item["id"] == request.backlog_item_id for item in backlog_items):
        raise HTTPException(status_code=404, detail="Backlog item not found")

    with purchase_orders_lock:
        if any(po["backlog_item_id"] == request.backlog_item_id for po in purchase_orders):
            raise HTTPException(status_code=409, detail="A purchase order already exists for this backlog item")
        po = {
            "id": f"po-{len(purchase_orders) + 1}",
            "backlog_item_id": request.backlog_item_id,
            "supplier_name": request.supplier_name,
            "quantity": request.quantity,
            "unit_cost": request.unit_cost,
            "expected_delivery_date": request.expected_delivery_date,
            "status": "Pending",
            "created_date": datetime.now().replace(microsecond=0).isoformat(),
            "notes": request.notes,
        }
        purchase_orders.append(po)
    return po

@app.get("/api/purchase-orders/{backlog_item_id}", response_model=PurchaseOrder)
def get_purchase_order_by_backlog_item(backlog_item_id: str):
    """Get the purchase order for a backlog item"""
    po = next((po for po in purchase_orders if po["backlog_item_id"] == backlog_item_id), None)
    if not po:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return po

@app.get("/api/tasks", response_model=List[Task])
def get_tasks():
    """Get tasks created via the API, newest first"""
    return list(reversed(tasks))

@app.post("/api/tasks", response_model=Task, status_code=201)
def create_task(request: CreateTaskRequest):
    """Create a task"""
    global task_id_counter
    with tasks_lock:
        task_id_counter += 1
        # String ids ("task-N") can't collide with the client's numeric demo-task ids,
        # which App.vue uses to decide whether a task lives on the server
        task = {
            "id": f"task-{task_id_counter}",
            "title": request.title,
            "priority": request.priority,
            "dueDate": request.dueDate,
            "status": "pending",
        }
        tasks.append(task)
    return task

@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    """Delete a task"""
    with tasks_lock:
        index = next((i for i, t in enumerate(tasks) if t["id"] == task_id), None)
        if index is None:
            raise HTTPException(status_code=404, detail="Task not found")
        tasks.pop(index)
    return {"message": "Task deleted", "id": task_id}

@app.patch("/api/tasks/{task_id}", response_model=Task)
def toggle_task(task_id: str):
    """Toggle a task between pending and completed"""
    with tasks_lock:
        task = next((t for t in tasks if t["id"] == task_id), None)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        task["status"] = "completed" if task["status"] == "pending" else "pending"
        return dict(task)

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

@app.get("/api/restocking/recommendations", response_model=RestockRecommendationResponse)
def get_restock_recommendations(
    budget: float = Query(..., ge=0, le=MAX_RESTOCK_BUDGET, allow_inf_nan=False)
):
    """Recommend forecast items to restock within the given budget (USD)"""
    return compute_restock_recommendations(budget)

@app.post("/api/restocking/orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """Submit a restocking order. Prices and lead times come from server data, not the client."""
    forecasts_by_sku = {f['item_sku']: f for f in demand_forecasts}

    # Each SKU may appear once; duplicates would render as clashing rows in the Orders UI.
    skus = [i.sku for i in request.items]
    duplicates = sorted({s for s in skus if skus.count(s) > 1})
    if duplicates:
        raise HTTPException(status_code=400, detail=f"Duplicate SKUs: {', '.join(duplicates)}")

    items = []
    for req_item in request.items:
        forecast = forecasts_by_sku.get(req_item.sku)
        if not forecast:
            raise HTTPException(status_code=400, detail=f"Unknown SKU: {req_item.sku}")
        items.append({
            'sku': req_item.sku,
            'name': forecast['item_name'],
            'quantity': req_item.quantity,
            'unit_cost': forecast['unit_cost'],
            'line_total': req_item.quantity * to_cents(forecast['unit_cost']) / 100,
            'lead_time_days': forecast['lead_time_days'],
        })

    # Compare in integer cents, matching compute_restock_recommendations, so a recommendation
    # submitted as-is can never be rejected by float rounding.
    total_cents = sum(i['quantity'] * to_cents(i['unit_cost']) for i in items)
    total_cost = total_cents / 100
    if total_cents > to_cents(request.budget):
        raise HTTPException(status_code=400,
                            detail=f"Order total {total_cost} exceeds budget {request.budget}")

    # The order arrives only when its slowest item arrives, so lead time is the max across items.
    lead_time_days = max(i['lead_time_days'] for i in items)
    order_date = datetime.now().replace(microsecond=0)
    expected_delivery = order_date + timedelta(days=lead_time_days)

    # Sync endpoints run in a threadpool; the lock stops concurrent POSTs from reading the
    # same list length and issuing duplicate order ids/numbers.
    with restocking_orders_lock:
        order_seq = len(restocking_orders) + 1
        order = {
            'id': f"rst-{order_seq}",
            'order_number': f"RST-{order_date.year}-{order_seq:04d}",
            'status': 'Submitted',
            'order_date': order_date.isoformat(),
            'expected_delivery': expected_delivery.isoformat(),
            'lead_time_days': lead_time_days,
            'budget': request.budget,
            'total_cost': total_cost,
            'items': items,
        }
        restocking_orders.append(order)
    return order

@app.get("/api/restocking/orders", response_model=List[RestockOrder])
def get_restock_orders():
    """List submitted restocking orders, newest first"""
    return list(reversed(restocking_orders))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
