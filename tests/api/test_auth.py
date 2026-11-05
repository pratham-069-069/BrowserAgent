import pytest

from tests.conftest import ALICE, BOB, login


def test_login_success_returns_token(api):
    r = api.post("/login", json=ALICE)
    assert r.status_code == 200
    body = r.json()
    assert body["user_id"] == 1 and len(body["token"]) > 20


@pytest.mark.parametrize(
    "creds",
    [
        {"email": "alice@example.com", "password": "wrong"},
        {"email": "nobody@example.com", "password": "alice123"},
        {"email": "alice@example.com", "password": ""},
    ],
)
def test_login_rejects_bad_credentials(api, creds):
    r = api.post("/login", json=creds)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


def test_login_email_is_case_insensitive(api):
    assert api.post("/login", json={"email": "ALICE@Example.com", "password": "alice123"}).status_code == 200


@pytest.mark.parametrize("method,url", [("get", "/me"), ("get", "/cart"), ("get", "/orders"),
                                        ("post", "/orders"), ("post", "/cart/items")])
def test_protected_endpoints_require_auth(api, method, url):
    kwargs = {"json": {"product_id": 1}} if method == "post" else {}
    r = getattr(api, method)(url, **kwargs)
    assert r.status_code == 401


def test_invalid_token_rejected(api):
    api.headers["Authorization"] = "Bearer not-a-real-token"
    assert api.get("/me").status_code == 401


def test_me_returns_own_profile_only(api):
    login(api, BOB)
    me = api.get("/me").json()
    assert me["email"] == "bob@example.com" and me["id"] == 2
