"""Register infra/aws/athena/queries.sql as Athena named queries (single source of truth for the SQL).

  python -m infra.aws.athena.register_queries --workgroup agentprobe --dry-run
  python -m infra.aws.athena.register_queries --workgroup agentprobe
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

QUERIES = Path(__file__).resolve().parent / "queries.sql"


def parse(sql: str) -> list[dict]:
    """Split on `-- name: x` headers; the comment lines right after the header become the description."""
    out = []
    for block in re.split(r"^-- name:\s*", sql, flags=re.M)[1:]:
        name, _, rest = block.partition("\n")
        desc, body = [], []
        for line in rest.splitlines():
            if line.startswith("--") and not body:
                desc.append(line.lstrip("- ").strip())
            elif line.strip() or body:
                body.append(line)
        query = "\n".join(body).strip()
        out.append({"name": name.strip(), "description": " ".join(desc)[:1024], "query": query.rstrip(";") + ";"})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workgroup", default="agentprobe")
    ap.add_argument("--database", default="agentprobe")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    queries = parse(QUERIES.read_text(encoding="utf-8"))
    if args.dry_run:
        for q in queries:
            print(f"{q['name']}: {q['description']}")
        return 0
    import boto3

    athena = boto3.client("athena")
    existing = set()
    for page in athena.get_paginator("list_named_queries").paginate(WorkGroup=args.workgroup):
        ids = page["NamedQueryIds"]
        if ids:
            existing |= {q["Name"] for q in athena.batch_get_named_query(NamedQueryIds=ids)["NamedQueries"]}
    for q in queries:
        if q["name"] in existing:
            print("exists:", q["name"])
            continue
        athena.create_named_query(Name=q["name"], Description=q["description"], Database=args.database,
                                  QueryString=q["query"], WorkGroup=args.workgroup)
        print("created:", q["name"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
