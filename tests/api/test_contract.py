"""Contract tests: responses must match the published OpenAPI (Swagger) schema."""
import httpx
import jsonschema
import pytest
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from tests.conftest import login


@pytest.fixture(scope="module")
def spec(server):
    return httpx.get(server.base_url + "/openapi.json").json()


def response_schema(spec: dict, path: str, method: str, status: str) -> dict:
    content = spec["paths"][path][method]["responses"][status]["content"]["application/json"]
    return content["schema"]


def validate(spec: dict, schema: dict, payload) -> None:
    """Validate payload against a schema from the spec, resolving #/components/... refs."""
    registry = Registry().with_resource("urn:spec", Resource(contents=spec, specification=DRAFT202012))

    def fix(node):
        if isinstance(node, dict):
            return {k: ("urn:spec" + v if k == "$ref" and v.startswith("#/") else fix(v)) for k, v in node.items()}
        if isinstance(node, list):
            return [fix(n) for n in node]
        return node

    jsonschema.Draft202012Validator(fix(schema), registry=registry).validate(payload)


def test_spec_lists_all_public_endpoints(spec):
    expected = {
        "/api/login", "/api/me", "/api/me/address", "/api/products", "/api/products/{product_id}",
        "/api/products/{product_id}/reviews", "/api/cart", "/api/cart/items", "/api/cart/items/{product_id}",
        "/api/cart/coupon", "/api/orders", "/api/orders/{order_id}", "/api/orders/{order_id}/cancel",
        "/api/help/search", "/api/help/articles/{slug}", "/api/contact", "/api/health",
    }
    assert expected <= set(spec["paths"])
    assert spec["info"]["title"] == "ShopLab API"


@pytest.mark.parametrize(
    "path,url",
    [
        ("/api/products", "/products"),
        ("/api/products/{product_id}", "/products/4"),
        ("/api/products/{product_id}/reviews", "/products/4/reviews"),
        ("/api/help/search", "/help/search?q=refund"),
        ("/api/help/articles/{slug}", "/help/articles/returns"),
    ],
)
def test_public_get_matches_schema(api, spec, path, url):
    r = api.get(url)
    assert r.status_code == 200
    validate(spec, response_schema(spec, path, "get", "200"), r.json())


@pytest.mark.parametrize(
    "path,url",
    [("/api/me", "/me"), ("/api/cart", "/cart"), ("/api/orders", "/orders"), ("/api/orders/{order_id}", "/orders/1001")],
)
def test_authenticated_get_matches_schema(api, spec, path, url):
    login(api)
    r = api.get(url)
    assert r.status_code == 200
    validate(spec, response_schema(spec, path, "get", "200"), r.json())


def test_error_body_shape(api):
    r = api.get("/products/9999")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "Product not found"}}
