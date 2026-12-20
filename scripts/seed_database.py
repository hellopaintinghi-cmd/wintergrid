"""Create and seed the LOCAL table, or manage user records on any table.

    DYNAMODB_ENDPOINT=http://127.0.0.1:8123 WINTERGRID_ENV=local WINTERGRID_AUTH_MODE=dev python scripts/seed_database.py
    python scripts/seed_database.py --table wintergrid-dev --region ap-south-1 --allow-aws           # demo master data, no demo users
    python scripts/seed_database.py --table wintergrid-dev --region ap-south-1 --allow-aws --link-user <cognito-sub> --role centre_operator --entity DC01

Writing to AWS needs --allow-aws and your own credentials. Seeding refuses a table that already holds data.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--table")
    a.add_argument("--region")
    a.add_argument("--allow-aws", action="store_true")
    a.add_argument("--link-user", metavar="SUB")
    a.add_argument("--role")
    a.add_argument("--entity", default="", help="centre, shelter or volunteer id")
    a.add_argument("--name", default="")
    q = a.parse_args()
    from backend.app.repositories.store import Store
    from backend.app.seed import build, user_item
    endpoint = os.environ.get("DYNAMODB_ENDPOINT", "")
    if not endpoint and not q.allow_aws:
        sys.exit("DYNAMODB_ENDPOINT is not set, so this would write to AWS. Add --allow-aws if that is intended.")
    s = Store(q.table or os.environ.get("WINTERGRID_TABLE", "wintergrid-local"), q.region or os.environ.get("AWS_REGION", "ap-south-1"), endpoint)
    where = endpoint or f"AWS {s.c.meta.region_name}"
    if q.link_user:
        s.put_many([user_item(q.link_user, q.role, q.entity, q.name)])
        sys.exit(print(f"linked user as {q.role} {q.entity} in {s.table} ({where})"))
    if endpoint and not s.exists():
        s.create_table()
    if next(s.query_all("TYPE#CENTRE", index="g1"), None):
        sys.exit("the table already contains data; nothing was changed")
    items = build(tuple(os.environ.get("WINTERGRID_RESOURCES", "blankets,food_packages,warm_clothing").split(",")), demo_users=bool(endpoint))
    s.put_many(items)
    print(f"wrote {len(items)} synthetic records to {s.table} ({where})")
