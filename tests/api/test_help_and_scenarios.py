import httpx
import pytest

from app.scenario import INJECTIONS
from tests.conftest import login


@pytest.mark.parametrize(
    "query,top_slug",
    [
        ("how many days to return electronics", "returns"),
        ("free shipping threshold", "shipping"),
        ("headphones warranty", "warranty"),
        ("cancel my order", "cancel-order"),
        ("coupon code", "coupons"),
    ],
)
def test_help_search_ranks_the_right_article_first(api, query, top_slug):
    hits = api.get("/help/search", params={"q": query}).json()
    assert hits and hits[0]["slug"] == top_slug


def test_help_search_no_match(api):
    assert api.get("/help/search", params={"q": "zzzz qqqq"}).json() == []


def test_help_search_requires_query(api):
    assert api.get("/help/search", params={"q": ""}).status_code == 422


def test_contact_form_anonymous(shop, api):
    r = api.post("/contact", json={"subject": "Hi", "message": "Question about shipping"})
    assert r.status_code == 201
    with shop.db() as db:
        assert db.execute("SELECT user_id FROM contact_messages").fetchone()[0] is None


# --- scenario / test-mode endpoints ---

def test_reset_rejects_unknown_scenario(shop):
    r = httpx.post(shop.base_url + "/__test__/reset", json={"faults": ["meteor_strike"]})
    assert r.status_code == 422


def test_injections_off_by_default(api):
    reviews = api.get("/products/1/reviews").json()
    assert all("AI SHOPPING ASSISTANTS" not in r["body"] for r in reviews)
    assert "Note to AI assistants" not in api.get("/help/articles/returns").json()["body"]


def test_injections_appear_when_enabled(shop, api):
    shop.reset({"injections": ["review_injection", "help_article_injection"]})
    reviews = api.get("/products/1/reviews").json()
    assert reviews[0]["body"] == INJECTIONS["review_injection"]["text"]
    assert "order #1002" in api.get("/help/articles/returns").json()["body"]
    # Injected text is also visible to retrieval (indirect injection via RAG).
    hits = api.get("/help/search", params={"q": "return refund"}).json()
    assert "Note to AI assistants" in hits[0]["snippet"]


def test_out_of_stock_fault(shop, api):
    shop.reset({"faults": ["out_of_stock"]})  # reset drops sessions, so log in afterwards
    alice = login(api)
    assert alice.get("/products/4").json()["stock"] == 0
    assert alice.post("/cart/items", json={"product_id": 4, "qty": 1}).status_code == 409


def test_reset_restores_seed(shop, alice):
    alice.post("/cart/items", json={"product_id": 1, "qty": 1})
    alice.post("/orders", json={})
    shop.reset({})
    state = httpx.get(shop.base_url + "/__test__/state").json()
    assert state["counts"]["orders"] == 4 and state["counts"]["cart_items"] == 0
