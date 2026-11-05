import os
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.site import ShopLabServer  # noqa: E402

ALICE = {"email": "alice@example.com", "password": "alice123"}
BOB = {"email": "bob@example.com", "password": "bob-secret-9"}


@pytest.fixture(scope="session")
def server():
    """One ShopLab instance for the whole session; each test resets its data."""
    url = os.environ.get("SHOPLAB_URL")
    if url:  # run the suite against an already-running site (e.g. staging)
        pytest.skip("External SHOPLAB_URL mode is only supported by tests/load and postman")
    with ShopLabServer(slow_delay_s=0.4) as srv:
        yield srv


@pytest.fixture
def shop(server):
    """Fresh seed data and default scenario before every test."""
    server.reset({})
    return server


@pytest.fixture
def api(shop):
    with httpx.Client(base_url=shop.base_url + "/api", timeout=10) as client:
        yield client


def login(client: httpx.Client, creds=ALICE) -> httpx.Client:
    r = client.post("/login", json=creds)
    assert r.status_code == 200, r.text
    client.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return client


@pytest.fixture
def alice(api):
    return login(api, ALICE)
