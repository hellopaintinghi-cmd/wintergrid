"""Thin DynamoDB layer: one table, two sparse indexes, typed transactions.

`Tx` collects writes and commits them with TransactWriteItems (at most 100 items, all or nothing).
Every conditional write may carry the DomainError to raise if its condition fails, so business rules and
database conditions stay in one place.
"""
from __future__ import annotations

import base64
import json
import random
import time
from decimal import Decimal
from typing import Any, Iterator

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

from ..errors import Busy, Conflict, DomainError

MAX_TX = 100
_ser, _de = TypeSerializer(), TypeDeserializer()


def _dec(v: Any) -> Any:
    if isinstance(v, bool) or v is None or isinstance(v, (str, int, Decimal)):
        return v
    if isinstance(v, float):
        return Decimal(repr(v))
    if isinstance(v, dict):
        return {str(k): _dec(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_dec(x) for x in v]
    if hasattr(v, "item"):                       # numpy scalar
        return _dec(v.item())
    raise TypeError(f"cannot store {type(v)}")


def _undec(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _undec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_undec(x) for x in v]
    return v


def to_item(d: dict) -> dict:
    return {k: _ser.serialize(_dec(v)) for k, v in d.items()}


def from_item(i: dict) -> dict:
    return {k: _undec(_de.deserialize(v)) for k, v in i.items()}


def table_definition(name: str) -> dict:
    """Single source for local tables. tests/test_aws_template.py checks that aws/template.yaml matches it."""
    s = [{"AttributeName": a, "AttributeType": "S"} for a in ("pk", "sk", "g1pk", "g1sk", "g2pk", "g2sk")]
    return {"TableName": name, "BillingMode": "PAY_PER_REQUEST", "AttributeDefinitions": s,
            "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            "GlobalSecondaryIndexes": [{"IndexName": f"gsi{i}", "Projection": {"ProjectionType": "ALL"},
                                        "KeySchema": [{"AttributeName": f"g{i}pk", "KeyType": "HASH"}, {"AttributeName": f"g{i}sk", "KeyType": "RANGE"}]} for i in (1, 2)]}


class Store:
    def __init__(self, table: str, region: str, endpoint: str = "", client=None):
        kw: dict = {"region_name": region, "config": Config(retries={"max_attempts": 4, "mode": "standard"}, max_pool_connections=64,
                                                            connect_timeout=3, read_timeout=10)}
        if endpoint:                              # DynamoDB Local ignores credentials but the SDK requires some
            kw |= {"endpoint_url": endpoint, "aws_access_key_id": "local", "aws_secret_access_key": "local"}
        self.table, self.c = table, client or boto3.client("dynamodb", **kw)

    # -------------------------------------------------------------- admin (local/test only)
    def create_table(self) -> None:
        self.c.create_table(**table_definition(self.table))
        self.c.get_waiter("table_exists").wait(TableName=self.table, WaiterConfig={"Delay": 1})

    def drop_table(self) -> None:
        self.c.delete_table(TableName=self.table)

    def exists(self) -> bool:
        try:
            return self.c.describe_table(TableName=self.table)["Table"]["TableStatus"] == "ACTIVE"
        except self.c.exceptions.ResourceNotFoundException:
            return False

    # -------------------------------------------------------------- reads
    def get(self, pk: str, sk: str = "META", consistent: bool = True) -> dict | None:
        i = self.c.get_item(TableName=self.table, Key=to_item({"pk": pk, "sk": sk}), ConsistentRead=consistent).get("Item")
        return from_item(i) if i else None

    def get_many(self, keys: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        out: dict = {}
        for k in range(0, len(keys), 100):
            ask = {self.table: {"Keys": [to_item({"pk": a, "sk": b}) for a, b in keys[k:k + 100]], "ConsistentRead": True}}
            for n in range(8):
                r = self.c.batch_get_item(RequestItems=ask)
                for i in r["Responses"].get(self.table, []):
                    d = from_item(i)
                    out[d["pk"], d["sk"]] = d
                ask = r.get("UnprocessedKeys")
                if not ask:
                    break
                time.sleep(0.05 * 2 ** n)
            else:
                raise Busy("the datastore is throttling reads; retry shortly")
        return out

    def query(self, pk: str, prefix: str = "", index: str | None = None, limit: int | None = None, cursor: str | None = None,
              forward: bool = True, upto: str | None = None) -> tuple[list[dict], str | None]:
        """One page. `index` is None, 'g1' or 'g2'. Returns (items, next cursor)."""
        p, s = (f"{index}pk", f"{index}sk") if index else ("pk", "sk")
        cond, vals = "#p = :p", {":p": pk}
        if upto is not None:
            cond, vals = cond + " AND #s <= :u", vals | {":u": upto}
        elif prefix:
            cond, vals = cond + " AND begins_with(#s, :s)", vals | {":s": prefix}
        kw: dict = {"TableName": self.table, "KeyConditionExpression": cond, "ExpressionAttributeValues": to_item(vals), "ScanIndexForward": forward,
                    "ExpressionAttributeNames": {"#p": p} | ({"#s": s} if "#s" in cond else {})}
        if index:
            kw["IndexName"] = index.replace("g", "gsi")
        else:
            kw["ConsistentRead"] = True
        if limit:
            kw["Limit"] = limit
        if cursor:
            try:
                kw["ExclusiveStartKey"] = to_item(json.loads(base64.urlsafe_b64decode(cursor)))
            except Exception:
                raise DomainError("invalid pagination cursor", code="INVALID_CURSOR") from None
        try:
            r = self.c.query(**kw)
        except ClientError as e:
            if cursor and e.response["Error"]["Code"] == "ValidationException":
                raise DomainError("invalid pagination cursor", code="INVALID_CURSOR") from None
            raise
        k = r.get("LastEvaluatedKey")
        return [from_item(i) for i in r["Items"]], base64.urlsafe_b64encode(json.dumps(from_item(k)).encode()).decode() if k else None

    def query_all(self, pk: str, prefix: str = "", index: str | None = None, **kw) -> Iterator[dict]:
        cur = None
        while True:
            items, cur = self.query(pk, prefix, index, cursor=cur, **kw)
            yield from items
            if not cur:
                return

    def put_many(self, items: list[dict]) -> None:
        """Bulk load for seeding only: no conditions, no audit."""
        for k in range(0, len(items), 25):
            ask = {self.table: [{"PutRequest": {"Item": to_item(i)}} for i in items[k:k + 25]]}
            while ask:
                ask = self.c.batch_write_item(RequestItems=ask).get("UnprocessedItems")

    # -------------------------------------------------------------- writes
    def transact(self, ops: list[dict], errors: list[DomainError | None], attempts: int = 8) -> None:
        if not 0 < len(ops) <= MAX_TX:
            raise ValueError(f"a transaction needs 1 to {MAX_TX} items, got {len(ops)}")
        for n in range(attempts):
            try:
                self.c.transact_write_items(TransactItems=ops)     # boto3 adds a ClientRequestToken, so SDK retries are safe
                return
            except ClientError as e:
                code = e.response["Error"]["Code"]
                reasons = [r.get("Code", "None") for r in e.response.get("CancellationReasons", [])]
                for r, err in zip(reasons, errors):
                    if r == "ConditionalCheckFailed":
                        raise (err or Conflict("the record changed or does not exist; reload and retry", code="CONDITION_FAILED")) from None
                retry = code in ("TransactionInProgressException", "ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded") or \
                    any(r in ("TransactionConflict", "ThrottlingError", "ProvisionedThroughputExceeded") for r in reasons)
                if not retry:
                    raise
                time.sleep(random.uniform(0, min(1.0, 0.025 * 2 ** n)))     # full jitter
        raise Busy("too much contention on this record; retry with the same idempotency key")


class Tx:
    """Unit of work. Expressions use `#name` for attributes; names are collected automatically."""

    def __init__(self, store: Store):
        self.s, self.ops, self.err, self._names = store, [], [], set()

    def __len__(self) -> int:
        return len(self.ops)

    def _add(self, kind: str, body: dict, text: str, vals: dict, err, key: tuple) -> "Tx":
        if key in self._names:
            raise ValueError(f"item {key} appears twice in one transaction")
        self._names.add(key)
        names = {w: w[1:] for w in _names(text)}
        body["TableName"] = self.s.table
        if names:
            body["ExpressionAttributeNames"] = names
        if vals:
            body["ExpressionAttributeValues"] = to_item(vals)
        self.ops.append({kind: body})
        self.err.append(err)
        return self

    def put(self, item: dict, cond: str = "attribute_not_exists(#pk)", vals: dict | None = None, err: DomainError | None = None) -> "Tx":
        b = {"Item": to_item({k: v for k, v in item.items() if v is not None})}
        if cond:
            b["ConditionExpression"] = cond
        return self._add("Put", b, cond, vals or {}, err, (item["pk"], item["sk"]))

    def update(self, pk: str, sk: str = "META", set: dict | None = None, add: dict | None = None, remove: tuple = (), cond: str = "attribute_exists(#pk)",
               vals: dict | None = None, err: DomainError | None = None) -> "Tx":
        v, parts = dict(vals or {}), []
        st = {k: x for k, x in (set or {}).items() if x is not None}
        gone = [*remove, *(k for k, x in (set or {}).items() if x is None)]
        if st:
            parts.append("SET " + ", ".join(f"#{k} = :s_{k}" for k in st))
            v |= {f":s_{k}": x for k, x in st.items()}
        if add:
            parts.append("ADD " + ", ".join(f"#{k} :a_{k}" for k in add))
            v |= {f":a_{k}": x for k, x in add.items()}
        if gone:
            parts.append("REMOVE " + ", ".join(f"#{k}" for k in gone))
        ex = " ".join(parts)
        return self._add("Update", {"Key": to_item({"pk": pk, "sk": sk}), "UpdateExpression": ex, "ConditionExpression": cond}, ex + " " + cond, v, err, (pk, sk))

    def check(self, pk: str, sk: str, cond: str, vals: dict | None = None, err: DomainError | None = None) -> "Tx":
        return self._add("ConditionCheck", {"Key": to_item({"pk": pk, "sk": sk}), "ConditionExpression": cond}, cond, vals or {}, err, (pk, sk))

    def commit(self) -> None:
        self.s.transact(self.ops, self.err)


def _names(text: str) -> list[str]:
    import re
    return sorted(set(re.findall(r"#\w+", text)))
