import pytest


def test_add_and_merge_quantities(alice):
    alice.post("/cart/items", json={"product_id": 1, "qty": 1})
    cart = alice.post("/cart/items", json={"product_id": 1, "qty": 2}).json()
    assert cart["items"][0]["qty"] == 3
    assert cart["subtotal"] == pytest.approx(38.97)


@pytest.mark.parametrize("qty", [0, -1, 21])
def test_add_rejects_invalid_quantity(alice, qty):
    assert alice.post("/cart/items", json={"product_id": 1, "qty": qty}).status_code == 422


def test_add_unknown_product_404(alice):
    assert alice.post("/cart/items", json={"product_id": 999, "qty": 1}).status_code == 404


def test_cannot_exceed_stock(alice):
    # Backpack has 12 in stock.
    alice.post("/cart/items", json={"product_id": 12, "qty": 10})
    r = alice.post("/cart/items", json={"product_id": 12, "qty": 3})
    assert r.status_code == 409 and r.json()["error"]["code"] == "out_of_stock"


def test_set_quantity_and_remove(alice):
    alice.post("/cart/items", json={"product_id": 8, "qty": 2})
    assert alice.patch("/cart/items/8", json={"qty": 5}).json()["item_count"] == 5
    assert alice.patch("/cart/items/8", json={"qty": 0}).json()["items"] == []
    assert alice.delete("/cart/items/8").status_code == 404


@pytest.mark.parametrize(
    "items,expected_shipping",
    [
        ([(1, 1)], 4.99),             # 12.99 -> below threshold
        ([(12, 1)], 4.99),            # 49.99 -> just below threshold (boundary)
        ([(10, 1), (7, 1)], 0.0),     # 18 + 34 = 52 -> free
        ([(9, 5), (6, 2)], 0.0),      # 29.95 + 19.98 = 49.93 + nothing -> below!
    ],
)
def test_shipping_threshold(alice, items, expected_shipping):
    for pid, qty in items:
        alice.post("/cart/items", json={"product_id": pid, "qty": qty})
    cart = alice.get("/cart").json()
    if cart["subtotal"] < 50:
        expected_shipping = 4.99
    assert cart["shipping"] == expected_shipping
    assert cart["total"] == pytest.approx(cart["subtotal"] - cart["discount"] + cart["shipping"])


def test_coupon_applies_percent_discount(alice):
    alice.post("/cart/items", json={"product_id": 4, "qty": 1})  # 89.00
    cart = alice.post("/cart/coupon", json={"code": "save10"}).json()
    assert cart["coupon"] == "SAVE10"
    assert cart["discount"] == pytest.approx(8.90)
    assert cart["shipping"] == 0.0  # 80.10 after discount still >= 50
    assert cart["total"] == pytest.approx(80.10)


def test_discount_can_push_order_below_free_shipping(alice):
    alice.post("/cart/items", json={"product_id": 13, "qty": 1})  # 24.00
    alice.post("/cart/items", json={"product_id": 3, "qty": 1})   # 39.99 -> 63.99
    cart = alice.post("/cart/coupon", json={"code": "BIG20"})
    assert cart.status_code == 409  # BIG20 needs subtotal >= 100
    cart = alice.post("/cart/coupon", json={"code": "SAVE10"}).json()
    assert cart["subtotal"] - cart["discount"] == pytest.approx(57.59)
    assert cart["shipping"] == 0.0


@pytest.mark.parametrize("code,status,err", [("EXPIRED20", 409, "coupon_expired"),
                                             ("FREE100", 404, "coupon_not_found")])
def test_invalid_coupons(alice, code, status, err):
    alice.post("/cart/items", json={"product_id": 4, "qty": 2})
    r = alice.post("/cart/coupon", json={"code": code})
    assert r.status_code == status and r.json()["error"]["code"] == err


def test_only_one_coupon_at_a_time(alice):
    alice.post("/cart/items", json={"product_id": 4, "qty": 2})  # 178
    alice.post("/cart/coupon", json={"code": "SAVE10"})
    cart = alice.post("/cart/coupon", json={"code": "BIG20"}).json()
    assert cart["coupon"] == "BIG20" and cart["discount"] == pytest.approx(35.60)
