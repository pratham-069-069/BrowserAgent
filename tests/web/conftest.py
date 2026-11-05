import os

import pytest
from playwright.sync_api import sync_playwright

from pageobjects.shoplab import LoginPage

ARTIFACTS = os.path.join(os.path.dirname(__file__), "..", "..", "reports", "web-failures")


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(headless=os.environ.get("HEADED") != "1")
        yield b
        b.close()


@pytest.fixture
def page(browser, shop, request):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.set_default_timeout(5000)
    pg = context.new_page()
    yield pg
    # Screenshot on failure, for CI artifacts.
    rep = getattr(request.node, "rep_call", None)
    if rep is not None and rep.failed:
        os.makedirs(ARTIFACTS, exist_ok=True)
        pg.screenshot(path=os.path.join(ARTIFACTS, f"{request.node.name}.png"), full_page=True)
    context.close()


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


@pytest.fixture
def base_url(shop):
    return shop.base_url


@pytest.fixture
def logged_in(page, base_url):
    LoginPage(page, base_url).login("alice@example.com", "alice123")
    return page
