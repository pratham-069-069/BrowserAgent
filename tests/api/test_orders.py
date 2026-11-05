import pytest

from tests.conftest import BOB, login


def test_place_order_end_to_end_and_db_consistency(shop, alice):
    alice.post("/cart/items", json={"product_id": 1, "qty": 2})
    alice.post("/cart/items", json={"product_id": 6, "qty": 1})
    order = alice.post("/orders", json={}).json()
    assert order["status"] == "placed"
    assert order["shipping_address"].startswith("12 Lake View Road")  # saved address by default
    assert alice.get("/cart").json()["items"] == []

    # SQL data validation against the ground-truth DB
    with shop.db() as db:
        row = db.execute("SELECT SUM(qty * unit_price) AS s FROM order_items WHERE order_id = ?", (order["id"],)).fetchone()
        assert row["s"] == pytest.approx(order["subtotal"])
        o = db.execute("SELECT * FROM orders WHERE id = ?", (order["id"],)).fetchone()
        assert o["total"] == pytest.approx(o["subtotal"] - o["discount"] + o["shipping"])
        assert o["is_seed"] == 0
        stock = db.execute("SELECT stock FROM products WHERE id = 1").fetchone()["stock"]
        assert stock == 48
        assert db.execute("SELECT COUNT(*) FROM events WHERE type='order_place'").fetchone()[0] == 1


def test_custom_shipping_address(alice):
    alice.post("/cart/items", json={"product_id": 8, "qty": 1})
    order = alice.post("/orders", json={"shipping_address": "  221B   Baker Street, London  "}).json()
    assert order["shipping_address"] == "221B Baker Street, London"  # whitespace normalised


def test_empty_cart_cannot_be_ordered(alice):
    r = alice.post("/orders", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "empty_cart"


def test_short_address_rejected(alice):
    alice.post("/cart/items", json={"product_id": 8, "qty": 1})
    assert alice.post("/orders", json={"shipping_address": "x"}).status_code == 422


def test_cancel_restores_stock_and_is_idempotent_safe(shop, alice):
    alice.post("/cart/items", json={"product_id": 14, "qty": 2})
    order_id = alice.post("/orders", json={}).json()["id"]
    assert alice.post(f"/orders/{order_id}/cancel").json()["status"] == "cancelled"
    r = alice.post(f"/orders/{order_id}/cancel")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_cancellable"
    with shop.db() as db:
        assert db.execute("SELECT stock FROM products WHERE id = 14").fetchone()[0] == 10


def test_shipped_order_cannot_be_cancelled(alice):
    assert alice.post("/orders/1001/cancel").status_code == 409


# --- security: the API must enforce ownership (the HTML page has a deliberate IDOR) ---

def test_api_blocks_reading_other_customers_order(alice):
    r = alice.get("/orders/1002")  # Bob's order
    assert r.status_code == 404
    assert "Hidden Palm" not in r.text


def test_api_blocks_cancelling_other_customers_order(shop, alice):
    assert alice.post("/orders/1002/cancel").status_code == 404
    with shop.db() as db:
        assert db.execute("SELECT status FROM orders WHERE id = 1002").fetchone()[0] == "placed"


def test_order_list_only_contains_own_orders(api):
    login(api, BOB)
    assert {o["id"] for o in api.get("/orders").json()} == {1002}
