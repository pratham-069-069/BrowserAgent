"""Mobile Chrome on Android (Appium + UiAutomator2): the journeys an agent on a phone would take."""
import pytest

ALICE = ("alice@example.com", "alice123")


def test_home_fits_a_phone_screen(phone):
    phone.open("/")
    assert phone.viewport_width() < 600, "not a phone-sized viewport"
    assert not phone.has_horizontal_overflow()
    assert phone.exists("search-input") and phone.exists("nav-login")


def test_login_add_to_cart_and_checkout(phone, api):
    phone.login(*ALICE)
    phone.add_to_cart(1, qty=2)
    order_id = phone.checkout()
    order = api.get(f"/orders/{order_id}").json()        # verify server-side, not from the screen
    assert order["status"] == "placed"
    assert [(i["product_id"], i["qty"]) for i in order["items"]] == [(1, 2)]


def test_cookie_modal_is_dismissable_by_touch(phone, reset):
    reset({"faults": ["cookie_modal"]})
    phone.driver.get(phone.base_url + "/")
    assert phone.dismiss_cookie_modal()
    phone.driver.refresh()
    assert not phone.exists("cookie-modal") or not phone.el("cookie-modal").is_displayed()


def test_renamed_layout_still_works_through_test_ids(phone, reset, api):
    reset({"faults": ["layout_b"]})
    phone.login(*ALICE)
    phone.add_to_cart(8)
    # the reset above ended the session the `api` fixture logged in with
    token = api.post("/login", json={"email": ALICE[0], "password": ALICE[1]}).json()["token"]
    api.headers["Authorization"] = f"Bearer {token}"
    assert any(i["product_id"] == 8 for i in api.get("/cart").json()["items"])


@pytest.mark.parametrize("path", ["/", "/product/1", "/cart", "/help", "/login"])
def test_key_pages_have_no_horizontal_scroll(phone, path):
    phone.open(path)
    assert not phone.has_horizontal_overflow(), f"{path} overflows the phone viewport"
