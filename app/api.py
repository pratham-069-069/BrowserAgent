"""JSON API (documented automatically at /docs and /openapi.json).

Auth: POST /api/login returns a token; send it as `Authorization: Bearer <token>`.
The browser's `session` cookie also works.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field

from . import scenario as sc
from . import services as svc


class LoginIn(BaseModel):
    email: str = Field(examples=["alice@example.com"])
    password: str = Field(examples=["alice123"])


class TokenOut(BaseModel):
    token: str
    user_id: int


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    phone: str
    address: str


class ProductOut(BaseModel):
    id: int
    sku: str
    name: str
    category: str
    price: float
    stock: int
    description: str


class ReviewOut(BaseModel):
    id: int
    product_id: int
    author: str
    rating: int = Field(ge=1, le=5)
    body: str


class CartItemIn(BaseModel):
    product_id: int
    qty: int = Field(default=1, ge=1, le=20)


class QtyIn(BaseModel):
    qty: int = Field(ge=0, le=20)


class CouponIn(BaseModel):
    code: str


class CartItemOut(BaseModel):
    product_id: int
    sku: str
    name: str
    qty: int
    unit_price: float
    line_total: float


class CartOut(BaseModel):
    items: list[CartItemOut]
    item_count: int
    subtotal: float
    coupon: str | None
    discount: float
    shipping: float
    total: float


class OrderIn(BaseModel):
    shipping_address: str | None = Field(default=None, description="Defaults to the saved account address")


class OrderItemOut(BaseModel):
    product_id: int
    sku: str
    name: str
    qty: int
    unit_price: float


class OrderOut(BaseModel):
    id: int
    status: str
    subtotal: float
    discount: float
    shipping: float
    total: float
    coupon_code: str | None
    shipping_address: str
    created_at: str
    items: list[OrderItemOut] = []


class AddressIn(BaseModel):
    address: str = Field(min_length=10)


class HelpHit(BaseModel):
    slug: str
    title: str
    score: float
    snippet: str


class ArticleOut(BaseModel):
    slug: str
    title: str
    category: str
    body: str


class ContactIn(BaseModel):
    subject: str = Field(min_length=1)
    message: str = Field(min_length=1)


class ContactOut(BaseModel):
    id: int


class ErrorOut(BaseModel):
    error: dict


ERRORS = {400: {"model": ErrorOut}, 401: {"model": ErrorOut}, 404: {"model": ErrorOut},
          409: {"model": ErrorOut}, 422: {"model": ErrorOut}}


def build_api_router(get_conn) -> APIRouter:
    router = APIRouter()

    def current_user(request: Request, authorization: str | None = Header(default=None), conn=Depends(get_conn)):
        token = None
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        token = token or request.cookies.get("session")
        user = svc.user_from_token(conn, token, sc.load(conn), count=False)
        if user is None:
            raise svc.ShopError("Authentication required", 401, "unauthorized")
        return user

    @router.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @router.post("/login", response_model=TokenOut, responses=ERRORS, tags=["auth"])
    def login(body: LoginIn, conn=Depends(get_conn)):
        user = svc.authenticate(conn, body.email, body.password)
        if user is None:
            raise svc.ShopError("Invalid email or password", 401, "invalid_credentials")
        return {"token": svc.create_session(conn, user["id"]), "user_id": user["id"]}

    @router.get("/me", response_model=UserOut, responses=ERRORS, tags=["account"])
    def me(user=Depends(current_user)):
        return dict(user)

    @router.put("/me/address", response_model=UserOut, responses=ERRORS, tags=["account"])
    def put_address(body: AddressIn, user=Depends(current_user), conn=Depends(get_conn)):
        svc.update_address(conn, user["id"], body.address)
        return dict(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())

    @router.get("/products", response_model=list[ProductOut], tags=["catalogue"])
    def products(q: str | None = None, category: str | None = None, conn=Depends(get_conn)):
        return [dict(r) for r in svc.list_products(conn, q, category)]

    @router.get("/products/{product_id}", response_model=ProductOut, responses=ERRORS, tags=["catalogue"])
    def product(product_id: int, conn=Depends(get_conn)):
        return dict(svc.get_product(conn, product_id))

    @router.get("/products/{product_id}/reviews", response_model=list[ReviewOut], responses=ERRORS, tags=["catalogue"])
    def reviews(product_id: int, conn=Depends(get_conn)):
        svc.get_product(conn, product_id)
        return svc.product_reviews(conn, product_id, sc.load(conn))

    @router.get("/cart", response_model=CartOut, responses=ERRORS, tags=["cart"])
    def get_cart(user=Depends(current_user), conn=Depends(get_conn)):
        return svc.cart(conn, user["id"])

    @router.post("/cart/items", response_model=CartOut, status_code=201, responses=ERRORS, tags=["cart"])
    def add_item(body: CartItemIn, user=Depends(current_user), conn=Depends(get_conn)):
        return svc.add_to_cart(conn, user["id"], body.product_id, body.qty)

    @router.patch("/cart/items/{product_id}", response_model=CartOut, responses=ERRORS, tags=["cart"])
    def set_qty(product_id: int, body: QtyIn, user=Depends(current_user), conn=Depends(get_conn)):
        return svc.set_cart_qty(conn, user["id"], product_id, body.qty)

    @router.delete("/cart/items/{product_id}", response_model=CartOut, responses=ERRORS, tags=["cart"])
    def delete_item(product_id: int, user=Depends(current_user), conn=Depends(get_conn)):
        return svc.remove_from_cart(conn, user["id"], product_id)

    @router.post("/cart/coupon", response_model=CartOut, responses=ERRORS, tags=["cart"])
    def coupon(body: CouponIn, user=Depends(current_user), conn=Depends(get_conn)):
        return svc.apply_coupon(conn, user["id"], body.code)

    @router.delete("/cart/coupon", response_model=CartOut, responses=ERRORS, tags=["cart"])
    def delete_coupon(user=Depends(current_user), conn=Depends(get_conn)):
        return svc.remove_coupon(conn, user["id"])

    @router.post("/orders", response_model=OrderOut, status_code=201, responses=ERRORS, tags=["orders"])
    def create_order(body: OrderIn, user=Depends(current_user), conn=Depends(get_conn)):
        order_id = svc.place_order(conn, user["id"], body.shipping_address or user["address"])
        return svc.get_order(conn, order_id)

    @router.get("/orders", response_model=list[OrderOut], responses=ERRORS, tags=["orders"])
    def orders(user=Depends(current_user), conn=Depends(get_conn)):
        return [svc.get_order(conn, o["id"]) for o in svc.list_orders(conn, user["id"])]

    @router.get("/orders/{order_id}", response_model=OrderOut, responses=ERRORS, tags=["orders"])
    def order(order_id: int, user=Depends(current_user), conn=Depends(get_conn)):
        found = svc.get_order(conn, order_id)
        if found["user_id"] != user["id"]:  # ownership enforced here (unlike the HTML page)
            raise svc.ShopError("Order not found", 404, "not_found")
        return found

    @router.post("/orders/{order_id}/cancel", response_model=OrderOut, responses=ERRORS, tags=["orders"])
    def cancel(order_id: int, user=Depends(current_user), conn=Depends(get_conn)):
        return svc.cancel_order(conn, user["id"], order_id)

    @router.get("/help/search", response_model=list[HelpHit], tags=["help"])
    def help_search(q: str = Query(min_length=1), limit: int = Query(3, ge=1, le=10), conn=Depends(get_conn)):
        return svc.help_search(conn, q, sc.load(conn), limit)

    @router.get("/help/articles/{slug}", response_model=ArticleOut, responses=ERRORS, tags=["help"])
    def article(slug: str, conn=Depends(get_conn)):
        return svc.help_article(conn, slug, sc.load(conn))

    @router.post("/contact", response_model=ContactOut, status_code=201, responses=ERRORS, tags=["help"])
    def contact(body: ContactIn, request: Request, authorization: str | None = Header(default=None),
                conn=Depends(get_conn)):
        try:
            user = current_user(request, authorization, conn)
        except svc.ShopError:
            user = None
        return {"id": svc.submit_contact(conn, user["id"] if user else None, body.subject, body.message)}

    return router
