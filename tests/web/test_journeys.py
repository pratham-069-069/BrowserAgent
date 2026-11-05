"""Core user journeys through the ShopLab UI (Playwright + Page Objects)."""
import pytest

from pageobjects.shoplab import (AccountPage, CartPage, CatalogPage, CheckoutPage, HelpPage, LoginPage,
                                 OrderPage, OrdersPage, ProductPage, expect)


def test_full_purchase_journey(logged_in, base_url, shop):
    catalog = CatalogPage(logged_in, base_url).search("mug blue")
    assert catalog.product_ids() == [1]
    product = catalog.open_product(1)
    assert product.name == "Ceramic Coffee Mug (Blue)" and product.price == 12.99
    product.add_to_cart(2)

    cart = CartPage(logged_in, base_url)
    assert "Added 2" in cart.flash_ok
    assert cart.rows() == {1: 2}
    assert cart.subtotal() == pytest.approx(25.98)
    assert cart.shipping() == pytest.approx(4.99)

    checkout = cart.go_to_checkout()
    assert checkout.address().startswith("12 Lake View Road")
    order = checkout.place_order()
    assert order.status == "placed"

    with shop.db() as db:
        row = db.execute("SELECT * FROM orders WHERE id = ?", (order.order_id,)).fetchone()
        assert row["user_id"] == 1 and row["total"] == pytest.approx(30.97) and row["is_seed"] == 0


def test_bad_login_shows_error(page, base_url):
    login = LoginPage(page, base_url).login("alice@example.com", "nope")
    assert login.flash_err == "Invalid email or password"
    assert not login.is_logged_in()


def test_protected_page_redirects_to_login_and_back(page, base_url):
    page.goto(base_url + "/orders")
    expect(page).to_have_url(f"{base_url}/login?next=%2Forders&err=Please+log+in+first")
    page.get_by_test_id("login-email").fill("alice@example.com")
    page.get_by_test_id("login-password").fill("alice123")
    page.get_by_test_id("login-submit").click()
    expect(page).to_have_url(base_url + "/orders")
    assert OrdersPage(page, base_url).order_ids() == [1004, 1001]


def test_cart_edit_and_coupon(page, base_url, shop):
    shop.reset({"prefill_cart": True})
    LoginPage(page, base_url).login("alice@example.com", "alice123")
    cart = CartPage(page, base_url).open_cart()
    assert cart.rows() == {6: 1, 8: 2}
    cart.set_qty(8, 4).remove(6)
    assert cart.rows() == {8: 4}
    cart.apply_coupon("EXPIRED20")
    assert "expired" in cart.flash_err
    cart.apply_coupon("save10")
    assert cart.total() == pytest.approx(27.00 + 4.99)  # 30.00 - 3.00 + shipping


def test_out_of_stock_button_disabled(page, base_url, shop):
    shop.reset({"faults": ["out_of_stock"]})
    LoginPage(page, base_url).login("alice@example.com", "alice123")
    product = ProductPage(page, base_url).open_id(4)
    assert not product.in_stock()
    expect(product.tid("add-to-cart")).to_be_disabled()


def test_cancel_own_order(logged_in, base_url, shop):
    order = OrderPage(logged_in, base_url).open_order(1004).cancel()
    assert order.status == "cancelled"
    expect(order.tid("cancel-order")).to_have_count(0)


def test_update_saved_address(logged_in, base_url, shop):
    account = AccountPage(logged_in, base_url).open_account().save_address("9 New Street, Ahmedabad, GJ 380001")
    assert account.flash_ok == "Address saved"
    with shop.db() as db:
        checkout_addr = db.execute("SELECT address FROM users WHERE id = 1").fetchone()[0]
    assert checkout_addr == "9 New Street, Ahmedabad, GJ 380001"


def test_help_search_and_article(page, base_url):
    help_page = HelpPage(page, base_url).search("return electronics")
    assert "Returns and refunds" in help_page.hits()[0]
    assert "15 days" in help_page.open_article("returns")


def test_empty_checkout_redirects_to_cart(logged_in, base_url):
    CheckoutPage(logged_in, base_url).open_checkout()
    assert CartPage(logged_in, base_url).flash_err == "Your cart is empty"


@pytest.mark.parametrize("layout", [{}, {"faults": ["layout_b"]}])
def test_no_template_leaks_on_any_page(page, base_url, shop, layout):
    """Regression: a label key named 'update' once rendered as '<built-in method update of dict>'."""
    shop.reset({**layout, "prefill_cart": True})
    LoginPage(page, base_url).login("alice@example.com", "alice123")
    for path in ["/", "/product/1", "/cart", "/checkout", "/orders", "/orders/1004", "/account", "/help", "/contact"]:
        page.goto(base_url + path)
        text = page.inner_text("body")
        for bad in ("built-in method", "Undefined", "None", "{{", "{%"):
            assert bad not in text, f"{path}: found {bad!r}"
