"""
Tests for restocking API endpoints (recommendations and submitted orders).
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def reset_restocking_orders():
    """Submitted orders live in a module-level list, so clear it to keep tests independent."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


def get_forecasts(client):
    return {f["item_sku"]: f for f in client.get("/api/demand").json()}


class TestRestockRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_get_recommendations_structure(self, client):
        """Test the response structure for a typical budget."""
        response = client.get("/api/restocking/recommendations?budget=15000")
        assert response.status_code == 200

        data = response.json()
        for field in ["budget", "total_cost", "remaining_budget", "items"]:
            assert field in data
        assert len(data["items"]) > 0

        for item in data["items"]:
            for field in ["item_sku", "item_name", "trend", "current_demand", "forecasted_demand",
                          "quantity", "unit_cost", "line_total", "lead_time_days", "reason"]:
                assert field in item
            assert isinstance(item["quantity"], int)
            assert item["quantity"] > 0
            assert abs(item["line_total"] - item["quantity"] * item["unit_cost"]) < 0.01

    @pytest.mark.parametrize("budget", [0, 500, 1000, 15000, 42000, 60000, 1_000_000])
    def test_recommendations_within_budget(self, client, budget):
        """Test that recommended totals never exceed the budget and add up correctly."""
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()

        line_sum = sum(item["line_total"] for item in data["items"])
        assert data["total_cost"] <= budget
        assert abs(data["total_cost"] - line_sum) < 0.01
        assert abs(data["remaining_budget"] - (budget - data["total_cost"])) < 0.01

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget is a validation error."""
        response = client.get("/api/restocking/recommendations?budget=-100")
        assert response.status_code == 422

    def test_missing_budget_rejected(self, client):
        """Test that budget is required."""
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 422

    def test_decreasing_trend_never_recommended(self, client):
        """Test that items with falling demand are excluded even with unlimited budget."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert len(data["items"]) > 0
        for item in data["items"]:
            assert item["trend"] != "decreasing"

    def test_increasing_items_ranked_first(self, client):
        """Test that all increasing-trend items come before stable ones."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        trends = [item["trend"] for item in data["items"]]
        assert "increasing" in trends and "stable" in trends
        last_increasing = max(i for i, t in enumerate(trends) if t == "increasing")
        first_stable = min(i for i, t in enumerate(trends) if t == "stable")
        assert last_increasing < first_stable

    def test_unlimited_budget_buys_full_quantities(self, client):
        """Test that with ample budget every item gets max(gap, minimum batch)."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        for item in data["items"]:
            gap = item["forecasted_demand"] - item["current_demand"]
            assert item["quantity"] == max(gap, main.MIN_RESTOCK_BATCH)

    def test_partial_quantity_when_budget_runs_out(self, client):
        """Test that the top item is partially filled when the budget can't cover it."""
        full = client.get("/api/restocking/recommendations?budget=1000000").json()["items"][0]
        # Budget covers only part of the top-priority item
        budget = full["line_total"] / 2
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()

        top = data["items"][0]
        assert top["item_sku"] == full["item_sku"]
        assert 0 < top["quantity"] < full["quantity"]
        assert "partial" in top["reason"].lower()

    @pytest.mark.parametrize("budget", ["inf", "nan", "-inf", "1000001"])
    def test_non_finite_or_oversized_budget_rejected(self, client, budget):
        """Test that inf/NaN and budgets above the cap are validation errors, not 500s."""
        response = client.get(f"/api/restocking/recommendations?budget={budget}")
        assert response.status_code == 422

    def test_structured_reason_fields(self, client):
        """Test the structured fields the UI uses to build localized reasons."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        for item in data["items"]:
            gap = item["forecasted_demand"] - item["current_demand"]
            expected_code = "forecast_gap" if gap >= main.MIN_RESTOCK_BATCH else "min_batch"
            assert item["reason_code"] == expected_code
            assert item["wanted_quantity"] == max(gap, main.MIN_RESTOCK_BATCH)
            assert item["partial"] is False

    def test_recommendations_submit_at_odd_cent_budgets(self, client):
        """Test that recommendations are always accepted by POST, even at budgets with
        awkward cent values where float rounding could otherwise overshoot by a cent."""
        for cents in range(100_001, 4_300_000, 97_531):
            budget = cents / 100
            rec = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert rec["total_cost"] <= budget
            if not rec["items"]:
                continue
            response = client.post("/api/restocking/orders", json={
                "budget": budget,
                "items": [{"sku": i["item_sku"], "quantity": i["quantity"]} for i in rec["items"]],
            })
            assert response.status_code == 201, (budget, response.json())


class TestRestockOrders:
    """Test suite for POST/GET /api/restocking/orders."""

    def test_get_orders_initially_empty(self, client):
        """Test that no orders exist before any are submitted."""
        response = client.get("/api/restocking/orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_order(self, client):
        """Test submitting an order computes totals and lead time from server data."""
        forecasts = get_forecasts(client)
        payload = {
            "budget": 10000,
            "items": [{"sku": "WDG-001", "quantity": 10}, {"sku": "GSK-203", "quantity": 20}],
        }
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert len(order["items"]) == 2

        expected_total = 10 * forecasts["WDG-001"]["unit_cost"] + 20 * forecasts["GSK-203"]["unit_cost"]
        assert abs(order["total_cost"] - expected_total) < 0.01

        # Order lead time is the slowest item's lead time
        expected_lead = max(forecasts["WDG-001"]["lead_time_days"], forecasts["GSK-203"]["lead_time_days"])
        assert order["lead_time_days"] == expected_lead

        order_date = datetime.fromisoformat(order["order_date"])
        expected_delivery = datetime.fromisoformat(order["expected_delivery"])
        assert expected_delivery - order_date == timedelta(days=expected_lead)

    def test_created_order_is_listed_newest_first(self, client):
        """Test that submitted orders appear in the list, newest first."""
        first = client.post("/api/restocking/orders",
                            json={"budget": 5000, "items": [{"sku": "WDG-001", "quantity": 1}]}).json()
        second = client.post("/api/restocking/orders",
                             json={"budget": 5000, "items": [{"sku": "GSK-203", "quantity": 1}]}).json()

        listed = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in listed] == [second["id"], first["id"]]
        assert first["order_number"] != second["order_number"]

    def test_recommendations_can_be_submitted(self, client):
        """Test the end-to-end flow: recommendations at a budget are accepted as an order."""
        rec = client.get("/api/restocking/recommendations?budget=15000").json()
        payload = {
            "budget": 15000,
            "items": [{"sku": i["item_sku"], "quantity": i["quantity"]} for i in rec["items"]],
        }
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 201
        assert abs(response.json()["total_cost"] - rec["total_cost"]) < 0.01

    def test_create_order_unknown_sku(self, client):
        """Test that an unknown SKU is rejected."""
        response = client.post("/api/restocking/orders",
                               json={"budget": 1000, "items": [{"sku": "NOPE-999", "quantity": 1}]})
        assert response.status_code == 400
        assert "NOPE-999" in response.json()["detail"]
        assert client.get("/api/restocking/orders").json() == []

    def test_create_order_over_budget(self, client):
        """Test that an order costing more than the budget is rejected and not stored."""
        response = client.post("/api/restocking/orders",
                               json={"budget": 10, "items": [{"sku": "CTL-330", "quantity": 5}]})
        assert response.status_code == 400
        assert "exceeds budget" in response.json()["detail"]
        assert client.get("/api/restocking/orders").json() == []

    def test_create_order_ignores_client_prices(self, client):
        """Test that extra client-supplied price fields don't affect the total."""
        forecasts = get_forecasts(client)
        response = client.post("/api/restocking/orders", json={
            "budget": 10000,
            "items": [{"sku": "WDG-001", "quantity": 2, "unit_cost": 0.01}],
        })
        assert response.status_code == 201
        assert abs(response.json()["total_cost"] - 2 * forecasts["WDG-001"]["unit_cost"]) < 0.01

    @pytest.mark.parametrize("payload", [
        {"budget": 1000, "items": []},
        {"budget": 1000, "items": [{"sku": "WDG-001", "quantity": 0}]},
        {"budget": 1000, "items": [{"sku": "WDG-001", "quantity": -5}]},
        {"budget": -1, "items": [{"sku": "WDG-001", "quantity": 1}]},
        {"items": [{"sku": "WDG-001", "quantity": 1}]},
        {"budget": 1000, "items": [{"sku": "WDG-001", "quantity": 10_001}]},
        {"budget": 1_000_001, "items": [{"sku": "WDG-001", "quantity": 1}]},
    ])
    def test_create_order_invalid_payload(self, client, payload):
        """Test validation errors for empty items, non-positive quantities, and bad budgets."""
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 422

    def test_create_order_non_finite_budget_rejected(self, client):
        """Test that an Infinity budget can't bypass the budget check."""
        response = client.post(
            "/api/restocking/orders",
            content='{"budget": Infinity, "items": [{"sku": "CTL-330", "quantity": 100}]}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422

    def test_create_order_duplicate_skus_rejected(self, client):
        """Test that the same SKU can't appear twice in one order."""
        response = client.post("/api/restocking/orders", json={
            "budget": 1000,
            "items": [{"sku": "WDG-001", "quantity": 1}, {"sku": "WDG-001", "quantity": 2}],
        })
        assert response.status_code == 400
        assert "WDG-001" in response.json()["detail"]
        assert client.get("/api/restocking/orders").json() == []

    def test_concurrent_orders_get_unique_numbers(self, client):
        """Test that concurrent submissions never share an id or order number."""
        payload = {"budget": 1000, "items": [{"sku": "GSK-203", "quantity": 1}]}
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(
                lambda _: client.post("/api/restocking/orders", json=payload), range(20)))

        assert all(r.status_code == 201 for r in responses)
        orders = [r.json() for r in responses]
        assert len({o["id"] for o in orders}) == 20
        assert len({o["order_number"] for o in orders}) == 20
