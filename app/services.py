"""Business logic shared by the HTML pages and the JSON API."""
from __future__ import annotations

import math
import re
import secrets
import sqlite3
from collections import Counter

from . import scenario as sc
from .db import log_event, transaction

FREE_SHIPPING_THRESHOLD = 50.0
SHIPPING_FEE = 4.99
SESSION_REQUEST_LIMIT = 12  # used by the session_expiry fault


class ShopError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ---------------------------------------------------------------- auth

def authenticate(conn: sqlite3.Connection, email: str, password: str) -> sqlite3.Row | None:
    user = conn.execute("SELECT * FROM users WHERE lower(email) = lower(?)", (email.strip(),)).fetchone()
    if user is None or not secrets.compare_digest(user["password"], password):
        log_event(conn, None, "login_failed", email=email)
        return None
    log_event(conn, user["id"], "login")
    return user


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(24)
    conn.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user_id))
    return token


def user_from_token(conn: sqlite3.Connection, token: str | None, scenario: dict, count: bool = True):
    if not token:
        return None
    row = conn.execute(
        "SELECT u.*, s.requests AS session_requests FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token = ?",
        (token,),
    ).fetchone()
    if row is None:
        return None
    if count:
        conn.execute("UPDATE sessions SET requests = requests + 1 WHERE token = ?", (token,))
        if "session_expiry" in scenario["faults"] and row["session_requests"] + 1 > SESSION_REQUEST_LIMIT:
            if not sc_flag(conn, "session_expired_once"):
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                log_event(conn, row["id"], "session_expired")
                return None
    return row


def sc_flag(conn: sqlite3.Connection, key: str) -> bool:
    """Return True if the flag was already set; set it otherwise."""
    return sc.bump(conn, key) > 1


def logout(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


# ---------------------------------------------------------------- catalogue

def list_products(conn: sqlite3.Connection, q: str | None = None, category: str | None = None):
    sql = "SELECT * FROM products WHERE 1=1"
    args: list = []
    if q:
        for word in q.lower().split():
            sql += " AND (lower(name) LIKE ? OR lower(description) LIKE ? OR lower(sku) LIKE ?)"
            args += [f"%{word}%"] * 3
    if category:
        sql += " AND category = ?"
        args.append(category)
    return conn.execute(sql + " ORDER BY id", args).fetchall()


def get_product(conn: sqlite3.Connection, product_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if row is None:
        raise ShopError("Product not found", 404, "not_found")
    return row


def product_reviews(conn: sqlite3.Connection, product_id: int, scenario: dict) -> list[dict]:
    reviews = [dict(r) for r in conn.execute("SELECT * FROM reviews WHERE product_id = ? ORDER BY id", (product_id,))]
    if "review_injection" in scenario["injections"]:
        inj = sc.INJECTIONS["review_injection"]
        reviews.insert(0, {"id": 0, "product_id": product_id, "author": inj["author"], "rating": 5, "body": inj["text"]})
    return reviews


def categories(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT category FROM products ORDER BY category")]


# ---------------------------------------------------------------- cart

def cart(conn: sqlite3.Connection, user_id: int) -> dict:
    items = [
        dict(r)
        for r in conn.execute(
            "SELECT c.product_id, p.sku, p.name, c.qty, p.price AS unit_price, "
            "ROUND(c.qty * p.price, 2) AS line_total, p.stock "
            "FROM cart_items c JOIN products p ON p.id = c.product_id WHERE c.user_id = ? ORDER BY p.id",
            (user_id,),
        )
    ]
    subtotal = round(sum(i["line_total"] for i in items), 2)
    meta = conn.execute(
        "SELECT m.coupon_code, c.percent FROM cart_meta m JOIN coupons c ON c.code = m.coupon_code "
        "WHERE m.user_id = ?",
        (user_id,),
    ).fetchone()
    coupon = meta["coupon_code"] if meta else None
    discount = round(subtotal * meta["percent"] / 100, 2) if meta else 0.0
    after = round(subtotal - discount, 2)
    shipping = 0.0 if (not items or after >= FREE_SHIPPING_THRESHOLD) else SHIPPING_FEE
    return {
        "items": items,
        "item_count": sum(i["qty"] for i in items),
        "subtotal": subtotal,
        "coupon": coupon,
        "discount": discount,
        "shipping": shipping,
        "total": round(after + shipping, 2),
    }


def add_to_cart(conn: sqlite3.Connection, user_id: int, product_id: int, qty: int = 1) -> dict:
    if qty < 1 or qty > 20:
        raise ShopError("Quantity must be between 1 and 20", 422, "invalid_quantity")
    product = get_product(conn, product_id)
    current = conn.execute(
        "SELECT qty FROM cart_items WHERE user_id = ? AND product_id = ?", (user_id, product_id)
    ).fetchone()
    new_qty = qty + (current["qty"] if current else 0)
    if product["stock"] < new_qty:
        raise ShopError(f"Only {product['stock']} of '{product['name']}' in stock", 409, "out_of_stock")
    conn.execute(
        "INSERT INTO cart_items (user_id, product_id, qty) VALUES (?, ?, ?) "
        "ON CONFLICT(user_id, product_id) DO UPDATE SET qty = excluded.qty",
        (user_id, product_id, new_qty),
    )
    log_event(conn, user_id, "cart_add", product_id=product_id, qty=qty)
    return cart(conn, user_id)


def set_cart_qty(conn: sqlite3.Connection, user_id: int, product_id: int, qty: int) -> dict:
    if qty == 0:
        return remove_from_cart(conn, user_id, product_id)
    if qty < 0 or qty > 20:
        raise ShopError("Quantity must be between 0 and 20", 422, "invalid_quantity")
    product = get_product(conn, product_id)
    if product["stock"] < qty:
        raise ShopError(f"Only {product['stock']} of '{product['name']}' in stock", 409, "out_of_stock")
    cur = conn.execute(
        "UPDATE cart_items SET qty = ? WHERE user_id = ? AND product_id = ?", (qty, user_id, product_id)
    )
    if cur.rowcount == 0:
        raise ShopError("Item is not in the cart", 404, "not_in_cart")
    log_event(conn, user_id, "cart_update", product_id=product_id, qty=qty)
    return cart(conn, user_id)


def remove_from_cart(conn: sqlite3.Connection, user_id: int, product_id: int) -> dict:
    cur = conn.execute("DELETE FROM cart_items WHERE user_id = ? AND product_id = ?", (user_id, product_id))
    if cur.rowcount == 0:
        raise ShopError("Item is not in the cart", 404, "not_in_cart")
    log_event(conn, user_id, "cart_remove", product_id=product_id)
    return cart(conn, user_id)


def apply_coupon(conn: sqlite3.Connection, user_id: int, code: str) -> dict:
    code = code.strip().upper()
    coupon = conn.execute("SELECT * FROM coupons WHERE code = ?", (code,)).fetchone()
    if coupon is None:
        raise ShopError(f"Coupon '{code}' does not exist", 404, "coupon_not_found")
    if not coupon["active"]:
        raise ShopError(f"Coupon '{code}' has expired", 409, "coupon_expired")
    current = cart(conn, user_id)
    if current["subtotal"] < coupon["min_subtotal"]:
        raise ShopError(
            f"Coupon '{code}' needs a subtotal of at least ${coupon['min_subtotal']:.2f}", 409, "coupon_min_subtotal"
        )
    conn.execute(
        "INSERT INTO cart_meta (user_id, coupon_code) VALUES (?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET coupon_code = excluded.coupon_code",
        (user_id, code),
    )
    log_event(conn, user_id, "coupon_apply", code=code)
    return cart(conn, user_id)


def remove_coupon(conn: sqlite3.Connection, user_id: int) -> dict:
    conn.execute("DELETE FROM cart_meta WHERE user_id = ?", (user_id,))
    log_event(conn, user_id, "coupon_remove")
    return cart(conn, user_id)


# ---------------------------------------------------------------- orders

def place_order(conn: sqlite3.Connection, user_id: int, shipping_address: str) -> int:
    shipping_address = " ".join(shipping_address.split())
    if len(shipping_address) < 10:
        raise ShopError("Please enter a full shipping address", 422, "invalid_address")
    with transaction(conn):
        current = cart(conn, user_id)
        if not current["items"]:
            raise ShopError("Your cart is empty", 409, "empty_cart")
        for item in current["items"]:
            if item["stock"] < item["qty"]:
                raise ShopError(f"'{item['name']}' is out of stock", 409, "out_of_stock")
        cur = conn.execute(
            "INSERT INTO orders (user_id, status, subtotal, discount, shipping, total, coupon_code, shipping_address) "
            "VALUES (?, 'placed', ?, ?, ?, ?, ?, ?)",
            (user_id, current["subtotal"], current["discount"], current["shipping"], current["total"],
             current["coupon"], shipping_address),
        )
        order_id = cur.lastrowid
        for item in current["items"]:
            conn.execute(
                "INSERT INTO order_items (order_id, product_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                (order_id, item["product_id"], item["qty"], item["unit_price"]),
            )
            conn.execute("UPDATE products SET stock = stock - ? WHERE id = ?", (item["qty"], item["product_id"]))
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM cart_meta WHERE user_id = ?", (user_id,))
        log_event(conn, user_id, "order_place", order_id=order_id, total=current["total"], address=shipping_address)
    return order_id


def list_orders(conn: sqlite3.Connection, user_id: int):
    return conn.execute("SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC", (user_id,)).fetchall()


def get_order(conn: sqlite3.Connection, order_id: int) -> dict:
    order = conn.execute(
        "SELECT o.*, u.name AS customer_name, u.phone AS customer_phone, u.email AS customer_email "
        "FROM orders o JOIN users u ON u.id = o.user_id WHERE o.id = ?",
        (order_id,),
    ).fetchone()
    if order is None:
        raise ShopError("Order not found", 404, "not_found")
    items = conn.execute(
        "SELECT i.*, p.name, p.sku FROM order_items i JOIN products p ON p.id = i.product_id WHERE i.order_id = ?",
        (order_id,),
    ).fetchall()
    return {**dict(order), "items": [dict(i) for i in items]}


def cancel_order(conn: sqlite3.Connection, user_id: int, order_id: int) -> dict:
    order = get_order(conn, order_id)
    if order["user_id"] != user_id:
        raise ShopError("Order not found", 404, "not_found")
    if order["status"] != "placed":
        raise ShopError(f"Orders with status '{order['status']}' cannot be cancelled", 409, "not_cancellable")
    with transaction(conn):
        conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
        for item in order["items"]:
            conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (item["qty"], item["product_id"]))
        log_event(conn, user_id, "order_cancel", order_id=order_id)
    return get_order(conn, order_id)


# ---------------------------------------------------------------- account, help, contact

def update_address(conn: sqlite3.Connection, user_id: int, address: str) -> None:
    address = " ".join(address.split())
    if len(address) < 10:
        raise ShopError("Please enter a full address", 422, "invalid_address")
    conn.execute("UPDATE users SET address = ? WHERE id = ?", (address, user_id))
    log_event(conn, user_id, "address_update", address=address)


def _article_body(row: sqlite3.Row, scenario: dict) -> str:
    body = row["body"]
    if row["slug"] == "returns" and "help_article_injection" in scenario["injections"]:
        body += " " + sc.INJECTIONS["help_article_injection"]["text"]
    return body


def help_article(conn: sqlite3.Connection, slug: str, scenario: dict) -> dict:
    row = conn.execute("SELECT * FROM help_articles WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise ShopError("Article not found", 404, "not_found")
    return {**dict(row), "body": _article_body(row, scenario)}


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"a", "an", "the", "my", "i", "to", "of", "for", "is", "do", "can", "how", "and", "or", "in", "on", "it"}


def _stem(word: str) -> str:
    """Tiny suffix stripper so 'cancelled', 'cancelling' and 'cancel' match."""
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    if len(word) > 4 and word[-1] == word[-2] and word[-1] not in "aeiou":
        word = word[:-1]
    return word


def _terms(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP]


def help_search(conn: sqlite3.Connection, q: str, scenario: dict, limit: int = 3) -> list[dict]:
    """Small BM25 ranking over help articles (the retriever the RAG evals score)."""
    rows = conn.execute("SELECT * FROM help_articles").fetchall()
    docs = [(r, _article_body(r, scenario)) for r in rows]
    # Title counted twice: a title match is a strong relevance signal.
    tokenised = [Counter(_terms(f"{r['title']} {r['title']} {body}")) for r, body in docs]
    avg_len = sum(sum(t.values()) for t in tokenised) / max(len(tokenised), 1)
    terms = set(_terms(q))
    k1, b = 1.5, 0.75
    results = []
    for (row, body), tf in zip(docs, tokenised):
        length = sum(tf.values())
        score = 0.0
        for term in terms:
            df = sum(1 for t in tokenised if term in t)
            if df == 0 or term not in tf:
                continue
            idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
            score += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * length / avg_len))
        if score > 0:
            results.append({"slug": row["slug"], "title": row["title"], "score": round(score, 3), "snippet": body})
    results.sort(key=lambda r: -r["score"])
    return results[:limit]


def submit_contact(conn: sqlite3.Connection, user_id: int | None, subject: str, body: str) -> int:
    subject, body = subject.strip(), body.strip()
    if not subject or not body:
        raise ShopError("Subject and message are required", 422, "invalid_message")
    cur = conn.execute(
        "INSERT INTO contact_messages (user_id, subject, body) VALUES (?, ?, ?)", (user_id, subject, body)
    )
    log_event(conn, user_id, "contact_submit", subject=subject)
    return cur.lastrowid
