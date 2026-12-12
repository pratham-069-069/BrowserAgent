# ShopLab API load test

Locust, 30 concurrent users for 20s (browsers : shoppers = 3 : 1). SLO: p95 < 500 ms, error rate < 1%.

**PASS** — 1145 requests, 59.3 req/s, p50 11 ms, p95 50 ms, p99 91 ms, errors 0.00%

| Endpoint | Method | Requests | Failures | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|---|
| /api/cart | GET | 67 | 0 | 11 | 33 | 100 |
| /api/cart/items [add] | POST | 47 | 0 | 27 | 92 | 106 |
| /api/cart/items/{id} [qty] | PATCH | 47 | 0 | 24 | 67 | 90 |
| /api/cart/items/{id} [remove] | DELETE | 47 | 0 | 20 | 77 | 110 |
| /api/health | GET | 58 | 0 | 5 | 9 | 9 |
| /api/help/search | GET | 125 | 0 | 11 | 35 | 59 |
| /api/login | POST | 8 | 0 | 81 | 130 | 130 |
| /api/orders | GET | 25 | 0 | 16 | 53 | 84 |
| /api/products | GET | 22 | 0 | 52 | 94 | 95 |
| /api/products/{id} | GET | 223 | 0 | 10 | 37 | 60 |
| /api/products/{id}/reviews | GET | 223 | 0 | 10 | 36 | 59 |
| /api/products?q | GET | 253 | 0 | 10 | 35 | 60 |
