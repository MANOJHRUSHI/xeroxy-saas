from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import math
from pathlib import Path
import re
import shutil
import tempfile
from typing import Optional
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi import HTTPException, UploadFile, status
from pypdf import PdfReader

from app.core.config import get_settings
from app.services.storage_service import get_storage_backend

UPLOAD_CHUNK_SIZE = 64 * 1024  # 64 KB
MAX_DOCX_XML_ENTRY_BYTES = 10 * 1024 * 1024  # 10 MB uncompressed XML cap
MAX_DOCX_TOTAL_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB uncompressed DOCX archive cap
WORDS_PER_DOCX_PAGE = 500
DOCX_STALE_DIFF_THRESHOLD = 0.30
_PAGE_TOKEN_RE = re.compile(r"^\d+(-\d+)?$")
_ALLOWED_RANGE_CHARS_RE = re.compile(r"^[0-9,\-\s]+$")

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
OLE2_DOC_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"

EXT_TO_TYPE = {
    ".pdf": "pdf",
    ".doc": "doc",
    ".docx": "docx",
    ".jpg": "jpg",
    ".jpeg": "jpg",
    ".png": "png",
}

TYPE_CANONICAL_EXT = {
    "pdf": ".pdf",
    "doc": ".doc",
    "docx": ".docx",
    "jpg": ".jpg",
    "png": ".png",
}

TYPE_MEDIA_TYPE = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
PUBLIC_ALLOWED_UPLOAD_TYPES = {"pdf", "docx", "jpg", "png"}


@dataclass(frozen=True)
class SavedUploadInfo:
    original_filename: str
    stored_filename: str
    storage_path: str
    file_size_bytes: int
    sha256_hash: str
    file_type: str
    total_pages: Optional[int]
    page_count_estimated: bool
    expires_at: datetime


def sanitize_filename(name: Optional[str], fallback: str = "document") -> str:
    base = Path(name or fallback).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return cleaned[:200] or fallback


def _read_zip_entry_bounded(zf: zipfile.ZipFile, name: str, max_bytes: int) -> bytes:
    """Decompress a single ZIP entry safely with a strict upper bound on uncompressed bytes."""
    info = zf.getinfo(name)
    if info.file_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DOCX document XML exceeds safe uncompressed size limit.",
        )

    chunks: list[bytes] = []
    total_read = 0
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="DOCX document XML exceeds safe uncompressed size limit.",
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _count_docx_pages(zf: zipfile.ZipFile) -> tuple[int, bool]:
    """
    Read DOCX page count from docProps/app.xml and cross-check against word count (~500 words/page).
    Marks estimated if app.xml is missing or differs from the word estimate by more than 30%.
    """
    doc_bytes = _read_zip_entry_bounded(zf, "word/document.xml", MAX_DOCX_XML_ENTRY_BYTES)
    doc_root = ET.fromstring(doc_bytes)
    text = " ".join(doc_root.itertext())
    word_count = len(text.split())
    word_estimate = max(1, math.ceil(word_count / WORDS_PER_DOCX_PAGE))

    names = set(zf.namelist())
    if "docProps/app.xml" in names:
        try:
            app_bytes = _read_zip_entry_bounded(zf, "docProps/app.xml", MAX_DOCX_XML_ENTRY_BYTES)
            app_root = ET.fromstring(app_bytes)
            for elem in app_root.iter():
                if elem.tag.split("}")[-1] == "Pages" and elem.text:
                    meta_pages = int(elem.text.strip())
                    if meta_pages >= 1:
                        rel_diff = abs(meta_pages - word_estimate) / meta_pages
                        if rel_diff > DOCX_STALE_DIFF_THRESHOLD:
                            return word_estimate, True
                        return meta_pages, False
        except HTTPException:
            raise
        except (ET.ParseError, ValueError):
            pass

    return word_estimate, True


def _verify_file_content(
    file_path: Path,
    expected_type: str,
    header_bytes: bytes,
) -> tuple[Optional[int], bool]:
    """Verify real file signature/structure. Returns (total_pages, page_count_estimated)."""
    if expected_type == "pdf":
        if not header_bytes.startswith(PDF_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file signature. File is not a valid PDF.",
            )
        try:
            reader = PdfReader(str(file_path))
            if reader.is_encrypted:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Password-protected or encrypted PDFs are not supported.",
                )
            total_pages = len(reader.pages)
            if total_pages < 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="PDF contains zero pages.",
                )
            return total_pages, False
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Corrupted or unreadable PDF document.",
            ) from exc

    if expected_type == "png":
        if not header_bytes.startswith(PNG_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file signature. File is not a valid PNG image.",
            )
        return 1, False

    if expected_type == "jpg":
        if not header_bytes.startswith(JPEG_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file signature. File is not a valid JPEG image.",
            )
        return 1, False

    if expected_type == "doc":
        if not header_bytes.startswith(OLE2_DOC_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file signature. File is not a valid DOC document.",
            )
        # Legacy binary .doc page counts cannot be reliably detected without external converters
        return None, True

    if expected_type == "docx":
        if not header_bytes.startswith(ZIP_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid file signature. File is not a valid DOCX document.",
            )
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                infos = zf.infolist()
                if sum(max(0, info.file_size) for info in infos) > MAX_DOCX_TOTAL_UNCOMPRESSED_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="DOCX archive exceeds safe uncompressed size limit.",
                    )
                names = {info.filename for info in infos}
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid DOCX archive structure.",
                    )
                return _count_docx_pages(zf)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Corrupted or unreadable DOCX document.",
            ) from exc

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unsupported file type.",
    )


async def validate_and_store_upload(
    upload: UploadFile,
    *,
    page_range: Optional[str] = None,
    allowed_types: Optional[set[str]] = None,
) -> SavedUploadInfo:
    """Validate extension, page_range compatibility, size, real content signature, and max pages."""
    settings = get_settings()
    max_bytes = settings.max_upload_bytes

    raw_ext = Path(upload.filename or "").suffix.lower()
    expected_type = EXT_TO_TYPE.get(raw_ext)
    permitted = allowed_types if allowed_types is not None else set(TYPE_CANONICAL_EXT.keys())
    if not expected_type or expected_type not in permitted:
        allowed_label = ", ".join(ext.upper() for ext in sorted(permitted))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type. Only {allowed_label} are allowed.",
        )

    cleaned_range = (page_range or "").strip()
    if cleaned_range and cleaned_range.upper() != "ALL" and expected_type != "pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page range selection needs a PDF file and is not supported for DOCX, DOC, or image uploads.",
        )

    reported_size = getattr(upload, "size", None)
    if isinstance(reported_size, int) and reported_size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {settings.max_upload_mb} MB.",
        )

    canonical_ext = TYPE_CANONICAL_EXT[expected_type]
    stored_filename = f"{uuid.uuid4().hex}{canonical_ext}"
    object_key = f"uploads/{stored_filename}"
    media_type = TYPE_MEDIA_TYPE.get(canonical_ext, "application/octet-stream")
    temp_dir = Path(tempfile.mkdtemp(prefix="xeroxy_upload_"))
    temp_path = temp_dir / f"{stored_filename}.part"

    size = 0
    hasher = hashlib.sha256()
    header_buf = bytearray()

    try:
        with temp_path.open("wb") as out_file:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"File exceeds maximum allowed size of {settings.max_upload_mb} MB.",
                    )
                if len(header_buf) < 16:
                    needed = 16 - len(header_buf)
                    header_buf.extend(chunk[:needed])
                out_file.write(chunk)
                hasher.update(chunk)

        if size == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )

        total_pages, page_count_estimated = _verify_file_content(
            temp_path,
            expected_type,
            bytes(header_buf),
        )
        if total_pages is not None and total_pages > settings.max_pages_per_job:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Document exceeds maximum allowed pages per job ({settings.max_pages_per_job}).",
            )

        storage = get_storage_backend(settings)
        storage_ref = storage.save(object_key, temp_path, content_type=media_type)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.file_retention_hours)
    return SavedUploadInfo(
        original_filename=sanitize_filename(upload.filename, fallback=f"document{canonical_ext}"),
        stored_filename=stored_filename,
        storage_path=storage_ref,
        file_size_bytes=size,
        sha256_hash=hasher.hexdigest(),
        file_type=expected_type,
        total_pages=total_pages,
        page_count_estimated=page_count_estimated,
        expires_at=expires_at,
    )


def parse_page_range(spec: str, total_pages: int) -> list[int]:
    """
    Parse and validate 1-indexed page range spec ('ALL' or '1-5,8,10-12').
    Allows only digits, commas, dashes (plus optional whitespace), rejects empty segments,
    reversed ranges, and out-of-bounds pages, and deduplicates overlapping ranges.
    """
    cleaned = (spec or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Page range cannot be empty.",
        )
    if cleaned.upper() == "ALL":
        return list(range(1, total_pages + 1))

    if not _ALLOWED_RANGE_CHARS_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid page range. Only digits, commas, and dashes are allowed.",
        )

    selected: set[int] = set()
    raw_parts = cleaned.split(",")
    for raw_part in raw_parts:
        part = raw_part.strip()
        if not part or not _PAGE_TOKEN_RE.match(part):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid page range segment '{part}'. Use numbers or ranges like '1-5,8,10-12'.",
            )
        if "-" in part:
            start_str, end_str = part.split("-", 1)
            start, end = int(start_str), int(end_str)
            if start < 1 or end < 1 or start > end or end > total_pages:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Page range '{part}' is out of bounds or reversed for {total_pages}-page document.",
                )
            selected.update(range(start, end + 1))
        else:
            page = int(part)
            if page < 1 or page > total_pages:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Page {page} is out of bounds for {total_pages}-page document.",
                )
            selected.add(page)

    if not selected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one page must be selected.",
        )
    return sorted(selected)
