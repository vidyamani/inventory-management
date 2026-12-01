"""
Tests for task endpoints (/api/tasks) and purchase order endpoints (/api/purchase-orders).
"""
from concurrent.futures import ThreadPoolExecutor

import pytest

import main


@pytest.fixture(autouse=True)
def reset_in_memory_state():
    """Tasks and purchase orders live in module-level lists; clear them between tests."""
    main.tasks.clear()
    main.purchase_orders.clear()
    yield
    main.tasks.clear()
    main.purchase_orders.clear()


def make_task(client, **overrides):
    payload = {"title": "Check stock", "priority": "high", "dueDate": "2026-12-10", **overrides}
    response = client.post("/api/tasks", json=payload)
    assert response.status_code == 201, response.json()
    return response.json()


def po_payload(**overrides):
    return {
        "backlog_item_id": "1",
        "supplier_name": "Acme Supply",
        "quantity": 350,
        "unit_cost": 18.75,
        "expected_delivery_date": "2026-12-15",
        "notes": "Rush",
        **overrides,
    }


class TestTaskEndpoints:
    """Test suite for /api/tasks."""

    def test_get_tasks_initially_empty(self, client):
        """Test that the task list starts empty."""
        response = client.get("/api/tasks")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_task(self, client):
        """Test creating a task returns it with a string id and pending status."""
        task = make_task(client)
        assert isinstance(task["id"], str)
        assert task["id"].startswith("task-")
        assert task["title"] == "Check stock"
        assert task["priority"] == "high"
        assert task["dueDate"] == "2026-12-10"
        assert task["status"] == "pending"

    def test_created_tasks_listed_newest_first(self, client):
        """Test that GET returns created tasks, newest first."""
        first = make_task(client, title="First")
        second = make_task(client, title="Second")
        listed = client.get("/api/tasks").json()
        assert [t["id"] for t in listed] == [second["id"], first["id"]]

    def test_toggle_task(self, client):
        """Test that PATCH flips status pending -> completed -> pending."""
        task = make_task(client)
        response = client.patch(f"/api/tasks/{task['id']}")
        assert response.status_code == 200
        assert response.json()["status"] == "completed"
        assert client.patch(f"/api/tasks/{task['id']}").json()["status"] == "pending"

    def test_delete_task(self, client):
        """Test that DELETE removes the task."""
        task = make_task(client)
        response = client.delete(f"/api/tasks/{task['id']}")
        assert response.status_code == 200
        assert client.get("/api/tasks").json() == []

    def test_ids_not_reused_after_delete(self, client):
        """Test that deleting a task never causes a later task to reuse its id."""
        first = make_task(client)
        second = make_task(client)
        client.delete(f"/api/tasks/{first['id']}")
        third = make_task(client)
        assert third["id"] not in {first["id"], second["id"]}

    @pytest.mark.parametrize("method", ["patch", "delete"])
    def test_nonexistent_task(self, client, method):
        """Test that toggling or deleting an unknown task is a 404."""
        response = getattr(client, method)("/api/tasks/task-999")
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    @pytest.mark.parametrize("payload", [
        {"title": "", "priority": "high", "dueDate": "2026-12-10"},
        {"title": "   ", "priority": "high", "dueDate": "2026-12-10"},
        {"title": "x", "priority": "urgent", "dueDate": "2026-12-10"},
        {"title": "x", "priority": "low", "dueDate": "next week"},
        {"title": "x", "priority": "low"},
        {"priority": "low", "dueDate": "2026-12-10"},
    ])
    def test_create_task_invalid_payload(self, client, payload):
        """Test validation errors for blank titles, bad priorities and bad dates."""
        response = client.post("/api/tasks", json=payload)
        assert response.status_code == 422
        assert client.get("/api/tasks").json() == []

    def test_concurrent_creates_get_unique_ids(self, client):
        """Test that concurrent task creation never produces duplicate ids."""
        payload = {"title": "t", "priority": "low", "dueDate": "2026-12-10"}
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(lambda _: client.post("/api/tasks", json=payload), range(20)))
        assert all(r.status_code == 201 for r in responses)
        assert len({r.json()["id"] for r in responses}) == 20


class TestPurchaseOrderEndpoints:
    """Test suite for /api/purchase-orders."""

    def test_create_purchase_order(self, client):
        """Test creating a PO for a backlog item."""
        response = client.post("/api/purchase-orders", json=po_payload())
        assert response.status_code == 201

        po = response.json()
        for field in ["id", "backlog_item_id", "supplier_name", "quantity", "unit_cost",
                      "expected_delivery_date", "status", "created_date", "notes"]:
            assert field in po
        assert po["backlog_item_id"] == "1"
        assert po["quantity"] == 350
        assert po["status"] == "Pending"

    def test_get_purchase_order_by_backlog_item(self, client):
        """Test fetching a created PO by its backlog item id."""
        created = client.post("/api/purchase-orders", json=po_payload()).json()
        response = client.get("/api/purchase-orders/1")
        assert response.status_code == 200
        assert response.json() == created

    def test_get_missing_purchase_order(self, client):
        """Test that a backlog item without a PO returns 404."""
        response = client.get("/api/purchase-orders/1")
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_backlog_reflects_purchase_order(self, client):
        """Test that /api/backlog exposes has_purchase_order and purchase_order_id."""
        before = {b["id"]: b for b in client.get("/api/backlog").json()}
        assert before["1"]["has_purchase_order"] is False
        assert before["1"]["purchase_order_id"] is None

        po = client.post("/api/purchase-orders", json=po_payload()).json()
        after = {b["id"]: b for b in client.get("/api/backlog").json()}
        assert after["1"]["has_purchase_order"] is True
        assert after["1"]["purchase_order_id"] == po["id"]
        assert after["2"]["purchase_order_id"] is None

    def test_unknown_backlog_item(self, client):
        """Test that a PO for an unknown backlog item is a 404 and not stored."""
        response = client.post("/api/purchase-orders", json=po_payload(backlog_item_id="999"))
        assert response.status_code == 404
        assert main.purchase_orders == []

    def test_duplicate_purchase_order_rejected(self, client):
        """Test that a second PO for the same backlog item is a 409."""
        assert client.post("/api/purchase-orders", json=po_payload()).status_code == 201
        response = client.post("/api/purchase-orders", json=po_payload())
        assert response.status_code == 409
        assert len(main.purchase_orders) == 1

    def test_concurrent_duplicate_purchase_orders(self, client):
        """Test that racing creates for one backlog item yield exactly one PO."""
        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(
                lambda _: client.post("/api/purchase-orders", json=po_payload()), range(10)))
        codes = sorted(r.status_code for r in responses)
        assert codes.count(201) == 1
        assert codes.count(409) == 9

    @pytest.mark.parametrize("overrides", [
        {"supplier_name": ""},
        {"supplier_name": "   "},
        {"quantity": 0},
        {"quantity": -1},
        {"unit_cost": -1},
        {"expected_delivery_date": "soon"},
    ])
    def test_create_purchase_order_invalid_payload(self, client, overrides):
        """Test validation errors for bad supplier, quantity, cost and date."""
        response = client.post("/api/purchase-orders", json=po_payload(**overrides))
        assert response.status_code == 422
        assert main.purchase_orders == []

    def test_non_finite_unit_cost_rejected(self, client):
        """Test that an Infinity unit cost is a 422, not a 500."""
        response = client.post(
            "/api/purchase-orders",
            content='{"backlog_item_id": "1", "supplier_name": "A", "quantity": 1, '
                    '"unit_cost": Infinity, "expected_delivery_date": "2026-12-15"}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422
