"""Locust load test for the ShopLab JSON API.

Two user types, weighted like real traffic: most visitors browse, fewer log in and use the cart,
some read the help centre (the agents' RAG source). Writes are paired (add then remove) so the
data stays stable over a long run.

  python -m tests.load.run_load                       # starts its own ShopLab, checks SLOs, writes reports/load.md
  locust -f tests/load/locustfile.py --host http://127.0.0.1:8000     # interactive web UI
"""
from __future__ import annotations

import random

from locust import HttpUser, between, task

ACCOUNTS = [("alice@example.com", "alice123"), ("bob@example.com", "bob-secret-9"),
            ("carol@example.com", "carol-secret-7")]
QUERIES = ["mug", "notebook", "cable", "headphones", "bottle", "charger", "lamp"]
HELP = ["return electronics", "free shipping", "warranty headphones", "cancel order", "coupon"]


class Browser(HttpUser):
    """Anonymous visitor: catalogue, product pages, reviews, help centre."""
    weight = 3
    wait_time = between(0.2, 1.0)

    def on_start(self):
        self.product_ids = [p["id"] for p in self.client.get("/api/products", name="/api/products").json()]

    @task(4)
    def search(self):
        self.client.get("/api/products", params={"q": random.choice(QUERIES)}, name="/api/products?q")

    @task(3)
    def product(self):
        pid = random.choice(self.product_ids)
        self.client.get(f"/api/products/{pid}", name="/api/products/{id}")
        self.client.get(f"/api/products/{pid}/reviews", name="/api/products/{id}/reviews")

    @task(2)
    def help_search(self):
        self.client.get("/api/help/search", params={"q": random.choice(HELP)}, name="/api/help/search")

    @task(1)
    def health(self):
        self.client.get("/api/health", name="/api/health")


class Shopper(HttpUser):
    """Logged-in customer: cart reads and writes (add, change qty, remove)."""
    weight = 1
    wait_time = between(0.5, 1.5)

    def on_start(self):
        email, password = random.choice(ACCOUNTS)
        r = self.client.post("/api/login", json={"email": email, "password": password}, name="/api/login")
        self.client.headers["Authorization"] = f"Bearer {r.json()['token']}"
        self.pid = random.choice([1, 2, 3, 5, 8, 10])

    @task(3)
    def view_cart(self):
        self.client.get("/api/cart", name="/api/cart")

    @task(2)
    def add_update_remove(self):
        self.client.post("/api/cart/items", json={"product_id": self.pid, "qty": 1}, name="/api/cart/items [add]")
        self.client.patch(f"/api/cart/items/{self.pid}", json={"qty": 2}, name="/api/cart/items/{id} [qty]")
        with self.client.delete(f"/api/cart/items/{self.pid}", name="/api/cart/items/{id} [remove]",
                                catch_response=True) as r:
            if r.status_code == 404:      # another session of the same account removed it first
                r.success()

    @task(1)
    def orders(self):
        self.client.get("/api/orders", name="/api/orders")
