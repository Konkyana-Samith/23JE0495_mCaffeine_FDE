"""Object storage for original PO PDFs.

Production: Supabase Storage, private bucket, short-lived signed URLs.
Tests only: an in-memory backend (refused by config when APP_ENV=production).
Nothing is ever written to the application server's disk.
"""
import logging
import uuid
from urllib.parse import quote

import httpx

from app.core.config import settings

log = logging.getLogger("app.storage")

SIGNED_URL_SECONDS = 300


class StorageError(Exception):
    pass


def new_key(filename: str) -> str:
    return f"pos/{uuid.uuid4().hex}.pdf"


class SupabaseStorage:
    def __init__(self, url: str, key: str, bucket: str):
        self.base = f"{url}/storage/v1"
        self.bucket = bucket
        # New sb_secret_... keys are not JWTs: send them on `apikey` only.
        # Legacy service_role keys are JWTs and also go in Authorization.
        self.headers = {"apikey": key}
        if key.startswith("eyJ"):
            self.headers["Authorization"] = f"Bearer {key}"

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=20.0, headers=self.headers)

    def ensure_bucket(self) -> None:
        with self._client() as c:
            r = c.get(f"{self.base}/bucket/{self.bucket}")
            if r.status_code == 200:
                if r.json().get("public"):
                    log.warning("Bucket %s is PUBLIC; it should be private", self.bucket)
                return
            r = c.post(f"{self.base}/bucket", json={
                "id": self.bucket, "name": self.bucket, "public": False,
                "file_size_limit": settings.max_upload_bytes,
                "allowed_mime_types": ["application/pdf"]})
            if r.status_code not in (200, 201):
                raise StorageError(f"create bucket failed: HTTP {r.status_code} {r.text[:200]}")
            log.info("Created private bucket %s", self.bucket)

    def upload(self, key: str, data: bytes) -> None:
        with self._client() as c:
            r = c.post(f"{self.base}/object/{self.bucket}/{quote(key)}", content=data,
                       headers={"Content-Type": "application/pdf", "x-upsert": "false"})
        if r.status_code not in (200, 201):
            log.error("Storage upload failed key=%s status=%s body=%s", key, r.status_code, r.text[:300])
            raise StorageError("upload failed")

    def signed_url(self, key: str) -> str:
        with self._client() as c:
            r = c.post(f"{self.base}/object/sign/{self.bucket}/{quote(key)}",
                       json={"expiresIn": SIGNED_URL_SECONDS})
        if r.status_code != 200:
            log.error("Storage sign failed key=%s status=%s body=%s", key, r.status_code, r.text[:300])
            raise StorageError("could not create signed URL")
        path = r.json().get("signedURL") or r.json().get("signedUrl")
        return f"{self.base}{path}" if path.startswith("/") else path


class MemoryStorage:
    """Test double. Never used in production (enforced in config.py)."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def ensure_bucket(self) -> None:
        pass

    def upload(self, key: str, data: bytes) -> None:
        self.objects[key] = data

    def signed_url(self, key: str) -> str:
        if key not in self.objects:
            raise StorageError("missing object")
        return f"/_test_storage/{key}"


def _make():
    if settings.storage_backend == "memory":
        return MemoryStorage()
    return SupabaseStorage(settings.supabase_url, settings.supabase_service_key, settings.supabase_bucket)


storage = _make()
