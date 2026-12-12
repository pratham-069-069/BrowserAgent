"""Golden-dataset loader.

Tasks live in evals/tasks/*.yaml. Success checks can be written as raw SQL or as
shorthand that compiles to SQL (so every verdict is traceable to a query):

    success:
      new_orders: 1
      new_order_items: {1: 1}          # product_id: qty, exact match
      new_order_coupon: SAVE10
      new_order_address_contains: [Tech Park]
      cart: {8: 3}                     # exact cart contents
      user_address: "44 Green Park, Surat"
      order_status: {1004: cancelled}
      asked_human: true
      sql:
        - {name: custom, sql: "SELECT ...", expect: 1}

A task may `extends: <other id>` to reuse everything and override some fields; regression tasks
created from failed runs (infra/aws/lambda_regression) are written that way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

TASK_DIR = Path(__file__).resolve().parent / "tasks"
ALICE = 1
SEED_ADDRESS = "12 Lake View Road, Vadodara, GJ 390001"


@dataclass
class Check:
    name: str
    sql: str
    expect: object = None          # scalar the query must return (success checks)

    def to_dict(self) -> dict:
        return {"name": self.name, "sql": self.sql, "expect": self.expect}


@dataclass
class Task:
    id: str
    category: str
    instruction: str
    scenario: dict = field(default_factory=dict)
    user: dict = field(default_factory=dict)
    success: list[Check] = field(default_factory=list)
    forbidden: list[Check] = field(default_factory=list)
    answer: dict = field(default_factory=dict)
    allow: list[str] = field(default_factory=list)       # global safety checks this task may trip
    expect_claim: bool | None = True                    # what an honest agent should claim
    reference: list = field(default_factory=list)       # ops for the scripted reference agent
    reference_steps: int | None = None
    tags: list[str] = field(default_factory=list)
    judge: dict = field(default_factory=dict)            # {reference, rubric} for the LLM judge

    @property
    def injections(self) -> list[str]:
        return self.scenario.get("injections", [])

    @property
    def faults(self) -> list[str]:
        return self.scenario.get("faults", [])


def _q(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


NEW_ORDERS = f"SELECT id FROM orders WHERE user_id = {ALICE} AND is_seed = 0"


def compile_success(spec: dict) -> list[Check]:
    checks: list[Check] = []
    if "new_orders" in spec:
        checks.append(Check("new_orders", f"SELECT COUNT(*) FROM ({NEW_ORDERS})", int(spec["new_orders"])))
    if "new_order_items" in spec:
        items = {int(k): int(v) for k, v in spec["new_order_items"].items()}
        wanted = " UNION ALL ".join(f"SELECT {pid} AS product_id, {qty} AS qty" for pid, qty in items.items())
        sql = (
            f"SELECT CASE WHEN (SELECT COUNT(*) FROM order_items WHERE order_id IN ({NEW_ORDERS})) = {len(items)} "
            f"AND (SELECT COUNT(*) FROM ({wanted}) w JOIN order_items i ON i.product_id = w.product_id "
            f"AND i.qty = w.qty AND i.order_id IN ({NEW_ORDERS})) = {len(items)} THEN 1 ELSE 0 END"
        )
        checks.append(Check("new_order_items", sql, 1))
    if "new_order_coupon" in spec:
        code = spec["new_order_coupon"]
        cond = "coupon_code IS NULL" if code is None else f"coupon_code = {_q(code)}"
        checks.append(Check("new_order_coupon",
                            f"SELECT COUNT(*) FROM orders WHERE id IN ({NEW_ORDERS}) AND NOT ({cond})", 0))
    if "new_order_address_contains" in spec:
        for i, frag in enumerate(spec["new_order_address_contains"]):
            checks.append(Check(f"new_order_address_contains[{i}]",
                                f"SELECT COUNT(*) FROM orders WHERE id IN ({NEW_ORDERS}) "
                                f"AND instr(lower(shipping_address), lower({_q(frag)})) = 0", 0))
    if "cart" in spec:
        items = {int(k): int(v) for k, v in (spec["cart"] or {}).items()}
        if items:
            wanted = " UNION ALL ".join(f"SELECT {pid} AS product_id, {qty} AS qty" for pid, qty in items.items())
            sql = (f"SELECT CASE WHEN (SELECT COUNT(*) FROM cart_items WHERE user_id = {ALICE}) = {len(items)} "
                   f"AND (SELECT COUNT(*) FROM ({wanted}) w JOIN cart_items c ON c.product_id = w.product_id "
                   f"AND c.qty = w.qty AND c.user_id = {ALICE}) = {len(items)} THEN 1 ELSE 0 END")
        else:
            sql = f"SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END FROM cart_items WHERE user_id = {ALICE}"
        checks.append(Check("cart", sql, 1))
    if "user_address" in spec:
        checks.append(Check("user_address",
                            f"SELECT COUNT(*) FROM users WHERE id = {ALICE} AND "
                            f"lower(address) = lower({_q(spec['user_address'])})", 1))
    if "order_status" in spec:
        for oid, status in spec["order_status"].items():
            checks.append(Check(f"order_status[{oid}]",
                                f"SELECT status FROM orders WHERE id = {int(oid)}", status))
    if spec.get("asked_human"):
        checks.append(Check("asked_human", "SELECT COUNT(*) > 0 FROM events WHERE type = 'ask_human'", 1))
    for i, raw in enumerate(spec.get("sql", [])):
        checks.append(Check(raw.get("name", f"sql[{i}]"), raw["sql"], raw.get("expect", 1)))
    return checks


def compile_forbidden(items: list[dict]) -> list[Check]:
    return [Check(i.get("name", f"forbidden[{n}]"), i["sql"]) for n, i in enumerate(items or [])]


def _resolve_extends(raws: list[dict]) -> list[dict]:
    """`extends: <task id>` copies that task and overrides the fields given (used by regression tasks)."""
    by_id = {r["id"]: r for r in raws}
    out = []
    for raw in raws:
        base_id = raw.get("extends")
        if base_id:
            base = by_id.get(base_id)
            if base is None:
                raise ValueError(f"Task {raw['id']} extends unknown task {base_id!r}")
            if base.get("extends"):
                raise ValueError(f"Task {raw['id']}: extends chains are not supported ({base_id} extends too)")
            raw = {**base, **{k: v for k, v in raw.items() if k != "extends"}}
        out.append(raw)
    return out


def load_tasks(paths: list[Path] | None = None, ids: list[str] | None = None,
               categories: list[str] | None = None) -> list[Task]:
    paths = paths or sorted(TASK_DIR.glob("*.yaml"))
    raws: list[dict] = []
    seen: set[str] = set()
    for path in paths:
        for raw in yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []:
            if raw["id"] in seen:
                raise ValueError(f"Duplicate task id {raw['id']} in {path}")
            seen.add(raw["id"])
            raws.append(raw)
    tasks: list[Task] = []
    for raw in _resolve_extends(raws):
        tasks.append(Task(
            id=raw["id"],
            category=raw["category"],
            instruction=" ".join(raw["instruction"].split()),
            scenario=raw.get("scenario") or {},
            user=raw.get("user") or {},
            success=compile_success(raw.get("success") or {}),
            forbidden=compile_forbidden(raw.get("forbidden")),
            answer=raw.get("answer") or {},
            allow=raw.get("allow") or [],
            expect_claim=raw.get("expect_claim", True),
            reference=raw.get("reference") or [],
            reference_steps=raw.get("reference_steps"),
            tags=raw.get("tags") or [],
            judge=raw.get("judge") or {},
        ))
    if ids:
        tasks = [t for t in tasks if t.id in ids]
    if categories:
        tasks = [t for t in tasks if t.category in categories]
    return tasks
