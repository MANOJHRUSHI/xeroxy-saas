from abc import ABC, abstractmethod
from collections.abc import Iterator
import logging
from pathlib import Path, PurePosixPath
import re
from typing import Optional
from urllib.parse import quote

from fastapi.responses import StreamingResponse
import httpx

from app.core.config import Settings, get_settings

DEFAULT_CHUNK_SIZE = 64 * 1024  # 64 KB
logger = logging.getLogger(__name__)


class StorageError(RuntimeError):
    """Raised when the configured storage backend fails an operation."""


class StorageObjectNotFoundError(FileNotFoundError):
    """Raised when the requested object does not exist in storage."""


def normalize_object_key(stored_ref: str, *, default_prefix: str = "uploads") -> str:
    """
    Normalize either a clean object key ('uploads/abc.pdf') or a legacy local filesystem path
    ('/.../storage/uploads/abc.pdf' or 'C:\\...\\uploads\\abc.pdf') into a safe POSIX object key.
    """
    raw = (stored_ref or "").strip()
    if not raw:
        raise StorageObjectNotFoundError("Empty storage reference.")

    posix = raw.replace("\\", "/")
    parts = [p for p in PurePosixPath(posix).parts if p not in {"", "/", "\\"}]
    if any(p == ".." for p in parts):
        raise StorageObjectNotFoundError("Invalid storage reference containing parent traversal.")

    # Backward compatibility with legacy local paths containing .../uploads/<name> or .../qr_codes/<name>
    for marker in ("uploads", "qr_codes"):
        if marker in parts:
            idx = len(parts) - 1 - parts[::-1].index(marker)
            subparts = parts[idx:]
            if len(subparts) >= 2:
                return "/".join(subparts)

    # Already a relative object key like "abc.pdf" or "uploads/abc.pdf"
    if ":" in parts[0] or posix.startswith("/"):
        # Legacy absolute path outside standard marker folders -> use filename under default_prefix
        filename = parts[-1]
        return f"{default_prefix}/{filename}" if default_prefix else filename

    if len(parts) == 1 and default_prefix:
        return f"{default_prefix}/{parts[0]}"
    return "/".join(parts)


class StorageBackend(ABC):
    """Abstract file storage backend for print job files and shop QR assets."""

    @abstractmethod
    def save(
        self,
        object_key: str,
        data: bytes | Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Persist bytes or a local file under object_key. Returns stored reference string."""

    @abstractmethod
    def open_stream(
        self,
        stored_ref: str,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        """Open the stored object and return a streaming byte iterator (raises StorageObjectNotFoundError if missing)."""

    @abstractmethod
    def delete(self, stored_ref: str) -> None:
        """Delete stored object if present (idempotent; missing objects are ignored)."""

    @abstractmethod
    def exists(self, stored_ref: str) -> bool:
        """Return True when the stored object exists."""


class LocalStorageBackend(StorageBackend):
    """Local filesystem storage under STORAGE_DIR, preserving existing local path behavior."""

    def __init__(self, storage_root: Path) -> None:
        self.storage_root = storage_root.resolve()

    def _resolve_ref(self, stored_ref: str, *, allow_missing_parent: bool = False) -> Path:
        raw = (stored_ref or "").strip()
        if not raw:
            raise StorageObjectNotFoundError("Empty storage reference.")

        candidate = Path(raw)
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            posix = raw.replace("\\", "/")
            if "/" not in posix:
                resolved = (self.storage_root / "uploads" / posix).resolve()
            else:
                key = normalize_object_key(raw)
                resolved = (self.storage_root / key).resolve()

        if not resolved.is_relative_to(self.storage_root):
            raise StorageObjectNotFoundError("Storage path outside configured storage root.")
        if allow_missing_parent:
            resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved

    def save(
        self,
        object_key: str,
        data: bytes | Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        clean_key = normalize_object_key(object_key, default_prefix="")
        dest = (self.storage_root / clean_key).resolve()
        if not dest.is_relative_to(self.storage_root):
            raise StorageError("Invalid local storage key.")
        dest.parent.mkdir(parents=True, exist_ok=True)

        if isinstance(data, Path):
            tmp_dest = dest.with_name(f"{dest.name}.part")
            try:
                with data.open("rb") as src, tmp_dest.open("wb") as out:
                    while True:
                        chunk = src.read(DEFAULT_CHUNK_SIZE)
                        if not chunk:
                            break
                        out.write(chunk)
                tmp_dest.replace(dest)
            except Exception:
                tmp_dest.unlink(missing_ok=True)
                raise
        else:
            tmp_dest = dest.with_name(f"{dest.name}.part")
            try:
                tmp_dest.write_bytes(data)
                tmp_dest.replace(dest)
            except Exception:
                tmp_dest.unlink(missing_ok=True)
                raise

        return str(dest)

    def open_stream(
        self,
        stored_ref: str,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        path = self._resolve_ref(stored_ref)
        if not path.is_file():
            raise StorageObjectNotFoundError("Stored file not found.")

        handle = path.open("rb")

        def _iter_chunks() -> Iterator[bytes]:
            try:
                while True:
                    chunk = handle.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk
            finally:
                handle.close()

        return _iter_chunks()

    def delete(self, stored_ref: str) -> None:
        try:
            path = self._resolve_ref(stored_ref)
        except StorageObjectNotFoundError:
            return
        path.unlink(missing_ok=True)

    def exists(self, stored_ref: str) -> bool:
        try:
            path = self._resolve_ref(stored_ref)
        except StorageObjectNotFoundError:
            return False
        return path.is_file()


class SupabaseStorageBackend(StorageBackend):
    """Private Supabase Storage REST API backend over httpx using service_role credentials."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str = "uploads",
        timeout: float = 30.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = supabase_url.strip().rstrip("/")
        self._service_role_key = service_role_key.strip()
        self.bucket = bucket.strip() or "uploads"
        self.timeout = timeout
        self._transport = transport

    def _auth_headers(self) -> dict[str, str]:
        return {
            "apikey": self._service_role_key,
            "Authorization": f"Bearer {self._service_role_key}",
        }

    def _new_client(self) -> httpx.Client:
        kwargs: dict[str, object] = {
            "timeout": self.timeout,
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)  # type: ignore[arg-type]

    def _object_url(self, object_key: str, *, authenticated: bool = False) -> str:
        safe_bucket = quote(self.bucket, safe="")
        safe_key = quote(object_key, safe="/")
        prefix = "object/authenticated" if authenticated else "object"
        return f"{self.base_url}/storage/v1/{prefix}/{safe_bucket}/{safe_key}"

    @staticmethod
    def _is_not_found_response(res: httpx.Response) -> bool:
        if res.status_code == 404:
            return True
        if res.status_code == 400:
            body_lower = (res.text or "").lower()
            if "not_found" in body_lower or "not found" in body_lower:
                return True
        return False

    def save(
        self,
        object_key: str,
        data: bytes | Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        clean_key = normalize_object_key(object_key, default_prefix="")
        url = self._object_url(clean_key, authenticated=False)
        headers = {
            **self._auth_headers(),
            "Content-Type": content_type or "application/octet-stream",
            "x-upsert": "true",
        }

        try:
            with self._new_client() as client:
                if isinstance(data, Path):
                    with data.open("rb") as handle:
                        res = client.post(url, headers=headers, content=handle)
                else:
                    res = client.post(url, headers=headers, content=data)
        except httpx.HTTPError as exc:
            raise StorageError(f"Supabase upload failed ({exc.__class__.__name__}).") from exc

        if res.status_code not in (200, 201):
            raise StorageError(f"Supabase upload rejected with HTTP {res.status_code}.")

        # Store only the object key in the database (never URL or secret)
        return clean_key

    def open_stream(
        self,
        stored_ref: str,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> Iterator[bytes]:
        object_key = normalize_object_key(stored_ref)
        url = self._object_url(object_key, authenticated=True)
        client = self._new_client()
        stream_ctx = None
        res = None
        try:
            stream_ctx = client.stream("GET", url, headers=self._auth_headers())
            res = stream_ctx.__enter__()
            if self._is_not_found_response(res):
                raise StorageObjectNotFoundError(f"Object '{object_key}' not found in storage.")
            if res.status_code < 200 or res.status_code >= 300:
                raise StorageError(f"Supabase download failed with HTTP {res.status_code}.")
        except Exception:
            if stream_ctx is not None:
                try:
                    stream_ctx.__exit__(None, None, None)
                except Exception:
                    pass
            client.close()
            raise

        def _iter_chunks() -> Iterator[bytes]:
            try:
                assert res is not None
                for chunk in res.iter_bytes(chunk_size=chunk_size):
                    if chunk:
                        yield chunk
            finally:
                try:
                    assert stream_ctx is not None
                    stream_ctx.__exit__(None, None, None)
                finally:
                    client.close()

        return _iter_chunks()

    def delete(self, stored_ref: str) -> None:
        try:
            object_key = normalize_object_key(stored_ref)
        except StorageObjectNotFoundError:
            return
        url = self._object_url(object_key, authenticated=False)
        try:
            with self._new_client() as client:
                res = client.delete(url, headers=self._auth_headers())
        except httpx.HTTPError as exc:
            raise StorageError(f"Supabase delete failed ({exc.__class__.__name__}).") from exc

        if self._is_not_found_response(res):
            return
        if res.status_code < 200 or res.status_code >= 300:
            raise StorageError(f"Supabase delete rejected with HTTP {res.status_code}.")

    def exists(self, stored_ref: str) -> bool:
        try:
            object_key = normalize_object_key(stored_ref)
        except StorageObjectNotFoundError:
            return False
        url = self._object_url(object_key, authenticated=True)
        try:
            with self._new_client() as client:
                res = client.head(url, headers=self._auth_headers())
        except httpx.HTTPError as exc:
            raise StorageError(f"Supabase exists check failed ({exc.__class__.__name__}).") from exc

        if self._is_not_found_response(res):
            return False
        if 200 <= res.status_code < 300:
            return True
        raise StorageError(f"Supabase exists check returned HTTP {res.status_code}.")


def get_storage_backend(settings: Optional[Settings] = None) -> StorageBackend:
    """Return the configured StorageBackend instance ('local' or 'supabase')."""
    resolved = settings or get_settings()
    if resolved.storage_backend == "supabase":
        return SupabaseStorageBackend(
            supabase_url=resolved.supabase_url,
            service_role_key=resolved.supabase_service_role_key,
            bucket=resolved.supabase_bucket,
        )
    return LocalStorageBackend(resolved.storage_root)


def build_streaming_file_response(
    stream: Iterator[bytes],
    *,
    media_type: str,
    filename: str,
) -> StreamingResponse:
    """Stream private file bytes through the backend with sanitized Content-Disposition headers."""
    safe_name = re.sub(r'[^A-Za-z0-9._-]', "_", Path(filename or "document").name) or "document"
    return StreamingResponse(
        stream,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )
