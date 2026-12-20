"""Large documents (plans, snapshots, GeoJSON): S3 on AWS, a folder locally. DynamoDB keeps only the key."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config


class LocalBlobs:
    kind = "local_folder"

    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _p(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root):
            raise ValueError("invalid blob key")
        return p

    def put(self, key: str, obj: Any) -> str:
        p = self._p(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps(obj, allow_nan=False).encode(), 5))
        tmp.replace(p)
        return key

    def get(self, key: str) -> Any:
        return json.loads(gzip.decompress(self._p(key).read_bytes()))

    def url(self, key: str) -> str | None:
        return None


class S3Blobs:
    kind = "s3"

    def __init__(self, bucket: str, region: str, client=None):
        self.b, self.c = bucket, client or boto3.client("s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com", config=Config(signature_version="s3v4"))

    def put(self, key: str, obj: Any) -> str:
        self.c.put_object(Bucket=self.b, Key=key, Body=gzip.compress(json.dumps(obj, allow_nan=False).encode(), 5),
                          ContentType="application/json", ContentEncoding="gzip")
        return key

    def get(self, key: str) -> Any:
        return json.loads(gzip.decompress(self.c.get_object(Bucket=self.b, Key=key)["Body"].read()))

    def url(self, key: str) -> str | None:
        """Short-lived link, so large maps bypass Lambda's 6 MB response limit."""
        return self.c.generate_presigned_url("get_object", Params={"Bucket": self.b, "Key": key}, ExpiresIn=300)
