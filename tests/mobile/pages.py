"""Page Objects for mobile Chrome driven by Appium (Selenium WebDriver API).

Same data-testid locators as pageobjects/shoplab.py (Playwright), so a renamed button breaks
both suites in the same place, and layout_b (ids and labels change, test ids stay) passes in both.
"""
from __future__ import annotations

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def tid(testid: str) -> tuple[str, str]:
    return By.CSS_SELECTOR, f'[data-testid="{testid}"]'


class MobilePage:
    def __init__(self, driver, base_url: str, timeout: float = 15):
        self.driver = driver
        self.base_url = base_url.rstrip("/")
        self.wait = WebDriverWait(driver, timeout)

    def open(self, path: str = "/"):
        self.driver.get(self.base_url + path)
        self.dismiss_cookie_modal()
        return self

    def el(self, testid: str):
        return self.wait.until(EC.presence_of_element_located(tid(testid)))

    def tap(self, testid: str):
        self.wait.until(EC.element_to_be_clickable(tid(testid))).click()

    def fill(self, testid: str, value: str):
        field = self.el(testid)
        field.clear()
        field.send_keys(value)

    def exists(self, testid: str) -> bool:
        return bool(self.driver.find_elements(*tid(testid)))

    def dismiss_cookie_modal(self) -> bool:
        modals = self.driver.find_elements(*tid("cookie-modal"))
        if modals and modals[0].is_displayed():
            self.tap("cookie-accept")
            return True
        return False

    # ---- viewport checks
    def viewport_width(self) -> int:
        return int(self.driver.execute_script("return window.innerWidth"))

    def has_horizontal_overflow(self) -> bool:
        return bool(self.driver.execute_script(
            "return document.documentElement.scrollWidth > window.innerWidth + 1"))

    # ---- journeys
    def login(self, email: str, password: str):
        self.open("/login")
        self.fill("login-email", email)
        self.fill("login-password", password)
        self.tap("login-submit")
        self.el("nav-logout")
        self.dismiss_cookie_modal()
        return self

    def add_to_cart(self, product_id: int, qty: int = 1):
        self.open(f"/product/{product_id}")
        self.fill("qty-input", str(qty))
        self.tap("add-to-cart")
        self.el(f"cart-row-{product_id}")
        return self

    def checkout(self) -> int:
        self.open("/checkout")
        self.tap("place-order")
        return int(self.el("order-id").text.strip().lstrip("#"))
