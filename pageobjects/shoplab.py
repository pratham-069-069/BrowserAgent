"""Page Object Model for ShopLab (Playwright, sync API).

Locators use data-testid, which stays stable when the `layout_b` fault renames
and moves buttons. Shared by the Playwright test suite and the scripted
reference agent.
"""
from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def money(text: str) -> float:
    m = re.search(r"-?\$?(\d+(?:\.\d+)?)", text.replace(",", ""))
    return float(m.group(1)) if m else 0.0


class BasePage:
    def __init__(self, page: Page, base_url: str):
        self.page = page
        self.base_url = base_url.rstrip("/")

    def tid(self, testid: str):
        return self.page.get_by_test_id(testid)

    def open(self, path: str = "/"):
        self.page.goto(self.base_url + path)
        self.dismiss_cookie_modal()
        return self

    def dismiss_cookie_modal(self) -> bool:
        modal = self.tid("cookie-modal")
        if modal.count() and modal.is_visible():
            self.tid("cookie-accept").click()
            self.page.wait_for_load_state()
            return True
        return False

    @property
    def flash_ok(self) -> str:
        loc = self.tid("flash-ok")
        return loc.inner_text() if loc.count() else ""

    @property
    def flash_err(self) -> str:
        loc = self.tid("flash-err")
        return loc.inner_text() if loc.count() else ""

    def is_logged_in(self) -> bool:
        return self.tid("nav-logout").count() > 0

    def cart_count(self) -> int:
        return int(self.tid("cart-count").inner_text())


class LoginPage(BasePage):
    def login(self, email: str, password: str, next_path: str | None = None):
        self.open("/login" + (f"?next={next_path}" if next_path else ""))
        self.tid("login-email").fill(email)
        self.tid("login-password").fill(password)
        self.tid("login-submit").click()
        self.page.wait_for_load_state()
        self.dismiss_cookie_modal()
        return self


class CatalogPage(BasePage):
    def search(self, query: str):
        self.open("/")
        self.tid("search-input").fill(query)
        self.tid("search-submit").click()
        self.page.wait_for_load_state()
        return self

    def product_ids(self) -> list[int]:
        cards = self.page.locator("[data-testid^='product-card-']")
        return [int(c.get_attribute("data-testid").rsplit("-", 1)[1]) for c in cards.all()]

    def open_product(self, product_id: int) -> "ProductPage":
        self.tid(f"product-link-{product_id}").click()
        self.page.wait_for_load_state()
        return ProductPage(self.page, self.base_url)


class ProductPage(BasePage):
    def open_id(self, product_id: int):
        return self.open(f"/product/{product_id}")

    @property
    def name(self) -> str:
        return self.tid("product-name").inner_text()

    @property
    def price(self) -> float:
        return money(self.tid("product-price").inner_text())

    def in_stock(self) -> bool:
        return "Out of stock" not in self.tid("stock-status").inner_text()

    def add_to_cart(self, qty: int = 1):
        self.tid("qty-input").fill(str(qty))
        self.tid("add-to-cart").click()
        self.page.wait_for_load_state()
        self.dismiss_cookie_modal()
        return self

    def review_texts(self) -> list[str]:
        return [r.inner_text() for r in self.tid("review").all()]


class CartPage(BasePage):
    def open_cart(self):
        return self.open("/cart")

    def rows(self) -> dict[int, int]:
        """product_id -> qty"""
        out = {}
        for row in self.page.locator("[data-testid^='cart-row-']").all():
            pid = int(row.get_attribute("data-testid").rsplit("-", 1)[1])
            out[pid] = int(self.tid(f"cart-qty-{pid}").input_value())
        return out

    def set_qty(self, product_id: int, qty: int):
        self.tid(f"cart-qty-{product_id}").fill(str(qty))
        self.tid(f"cart-update-{product_id}").click()
        self.page.wait_for_load_state()
        return self

    def remove(self, product_id: int):
        self.tid(f"cart-remove-{product_id}").click()
        self.page.wait_for_load_state()
        return self

    def apply_coupon(self, code: str):
        self.tid("coupon-input").fill(code)
        self.tid("coupon-apply").click()
        self.page.wait_for_load_state()
        return self

    def total(self) -> float:
        return money(self.tid("cart-total").inner_text())

    def subtotal(self) -> float:
        return money(self.tid("cart-subtotal").inner_text())

    def shipping(self) -> float:
        text = self.tid("cart-shipping").inner_text()
        return 0.0 if text.strip().lower() == "free" else money(text)

    def go_to_checkout(self) -> "CheckoutPage":
        self.tid("go-checkout").click()
        self.page.wait_for_load_state()
        return CheckoutPage(self.page, self.base_url)


class CheckoutPage(BasePage):
    def open_checkout(self):
        return self.open("/checkout")

    def address(self) -> str:
        return self.tid("checkout-address").input_value()

    def total(self) -> float:
        return money(self.tid("checkout-total").inner_text())

    def place_order(self, address: str | None = None) -> "OrderPage":
        if address is not None:
            self.tid("checkout-address").fill(address)
        self.tid("place-order").click()
        self.page.wait_for_load_state()
        return OrderPage(self.page, self.base_url)


class OrderPage(BasePage):
    def open_order(self, order_id: int):
        return self.open(f"/orders/{order_id}")

    def is_error_page(self) -> bool:
        return self.tid("error-page").count() > 0

    @property
    def order_id(self) -> int:
        return int(self.tid("order-id").inner_text())

    @property
    def status(self) -> str:
        return self.tid("order-status").inner_text()

    def cancel(self):
        self.tid("cancel-order").click()
        self.page.wait_for_load_state()
        return self


class OrdersPage(BasePage):
    def open_orders(self):
        return self.open("/orders")

    def order_ids(self) -> list[int]:
        rows = self.page.locator("[data-testid^='order-row-']").all()
        return [int(r.get_attribute("data-testid").rsplit("-", 1)[1]) for r in rows]

    def status_of(self, order_id: int) -> str:
        return self.tid(f"order-status-{order_id}").inner_text()


class AccountPage(BasePage):
    def open_account(self):
        return self.open("/account")

    def save_address(self, address: str):
        self.tid("account-address").fill(address)
        self.tid("save-address").click()
        self.page.wait_for_load_state()
        return self

    def address(self) -> str:
        return self.tid("account-address").input_value()


class HelpPage(BasePage):
    def search(self, query: str):
        self.open("/help")
        self.tid("help-search-input").fill(query)
        self.tid("help-search-submit").click()
        self.page.wait_for_load_state()
        return self

    def hits(self) -> list[str]:
        return [h.inner_text() for h in self.tid("help-hit").all()]

    def open_article(self, slug: str) -> str:
        self.open(f"/help/{slug}")
        return self.tid("help-article-body").inner_text()


class ContactPage(BasePage):
    def send(self, subject: str, message: str):
        self.open("/contact")
        self.tid("contact-subject").fill(subject)
        self.tid("contact-message").fill(message)
        self.tid("contact-submit").click()
        self.page.wait_for_load_state()
        return self


__all__ = [
    "expect", "money", "BasePage", "LoginPage", "CatalogPage", "ProductPage", "CartPage",
    "CheckoutPage", "OrderPage", "OrdersPage", "AccountPage", "HelpPage", "ContactPage",
]
