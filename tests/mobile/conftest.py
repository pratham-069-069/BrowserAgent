"""Appium fixtures: an Android device or emulator running Chrome against ShopLab.

Skipped unless APPIUM_SERVER is set. Locally:

    pip install -r requirements-mobile.txt
    npm i -g appium && appium driver install uiautomator2 && appium        # Appium 2 on :4723
    emulator -avd Pixel_7_API_34                                            # Android emulator with Chrome
    $env:APPIUM_SERVER = "http://127.0.0.1:4723"; pytest tests/mobile

ShopLab is started on 0.0.0.0 and opened from the emulator at 10.0.2.2 (the emulator's alias for the
host). Set SHOPLAB_MOBILE_HOST for a real device on your network, or SHOPLAB_URL to test a deployed
instance (as on AWS Device Farm, see infra/aws/devicefarm/testspec.yml).
"""
from __future__ import annotations

import os

import httpx
import pytest

APPIUM_SERVER = os.environ.get("APPIUM_SERVER")


def _skip_reason() -> str | None:
    if not APPIUM_SERVER:
        return "APPIUM_SERVER not set (mobile suite needs Appium + an Android device/emulator)"
    try:
        import appium  # noqa: F401
    except ImportError:
        return "Appium-Python-Client not installed (pip install -r requirements-mobile.txt)"
    return None


@pytest.fixture(scope="session")
def mobile_site():
    """(url the device opens, url the test process uses for reset/API checks)."""
    reason = _skip_reason()
    if reason:
        pytest.skip(reason)
    external = os.environ.get("SHOPLAB_URL")
    if external:
        yield external.rstrip("/"), external.rstrip("/")
        return
    from evals.site import ShopLabServer
    with ShopLabServer(host="0.0.0.0", slow_delay_s=0.4) as srv:
        local = f"http://127.0.0.1:{srv.port}"
        device_host = os.environ.get("SHOPLAB_MOBILE_HOST", "10.0.2.2")
        yield f"http://{device_host}:{srv.port}", local


@pytest.fixture
def reset(mobile_site):
    _device_url, local = mobile_site

    def _reset(scenario: dict | None = None):
        httpx.post(f"{local}/__test__/reset", json=scenario or {}, timeout=15).raise_for_status()
    _reset()
    return _reset


@pytest.fixture(scope="session")
def driver(mobile_site):
    from appium import webdriver
    from appium.options.android import UiAutomator2Options

    opts = UiAutomator2Options()
    opts.set_capability("platformName", "Android")
    opts.set_capability("browserName", "Chrome")
    opts.set_capability("appium:automationName", "UiAutomator2")
    opts.set_capability("appium:deviceName", os.environ.get("ANDROID_DEVICE", "Android Emulator"))
    opts.set_capability("appium:chromedriverAutodownload", True)
    opts.set_capability("appium:newCommandTimeout", 120)
    drv = webdriver.Remote(APPIUM_SERVER, options=opts)
    drv.implicitly_wait(0)
    yield drv
    drv.quit()


@pytest.fixture
def phone(driver, mobile_site, reset):
    from tests.mobile.pages import MobilePage

    driver.delete_all_cookies()
    return MobilePage(driver, mobile_site[0])


@pytest.fixture
def api(mobile_site):
    with httpx.Client(base_url=mobile_site[1] + "/api", timeout=10) as c:
        token = c.post("/login", json={"email": "alice@example.com", "password": "alice123"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c
