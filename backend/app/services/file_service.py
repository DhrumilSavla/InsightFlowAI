"""Upload validation and safe file storage.

* Extension allowlist plus content sniffing (magic bytes) – the extension alone is never trusted.
* Files are stored under generated names inside a per-user directory; user-supplied names are only
  kept as metadata, so path traversal through filenames is impossible.
* Every path read back from the database is re-resolved and checked to be inside its base directory.
"""

import io
import os
import re
import uuid
import zipfile
from pathlib import Path

from app.core.config import settings
from app.core.exceptions import AppError, PayloadTooLarge, ValidationFailed

ALLOWED_EXTENSIONS = {".csv": "csv", ".xlsx": "xlsx", ".xls": "xls"}
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"


def safe_display_name(filename: str | None) -> str:
    """Strip any path components and control characters from a client-supplied filename."""
    name = (filename or "upload").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".") or "upload"
    return name[:200]


def detect_file_type(filename: str, head: bytes, data_for_zip: bytes | None = None) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationFailed(
            f"Unsupported file type '{ext or 'none'}'. Upload a CSV, XLS or XLSX file.", code="unsupported_file_type"
        )
    ftype = ALLOWED_EXTENSIONS[ext]
    if ftype == "xlsx":
        if not head.startswith(ZIP_MAGIC):
            raise ValidationFailed("The file content is not a valid XLSX workbook.", code="invalid_file_content")
        if data_for_zip is not None:
            try:
                with zipfile.ZipFile(io.BytesIO(data_for_zip)) as zf:
                    names = set(zf.namelist())
            except zipfile.BadZipFile:
                raise ValidationFailed("The XLSX file is corrupted.", code="invalid_file_content") from None
            if "[Content_Types].xml" not in names or not any(n.startswith("xl/") for n in names):
                raise ValidationFailed("The file content is not a valid XLSX workbook.", code="invalid_file_content")
    elif ftype == "xls":
        if not head.startswith(OLE2_MAGIC):
            raise ValidationFailed("The file content is not a valid XLS workbook.", code="invalid_file_content")
    else:  # csv: must look like text
        is_utf16 = head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff")
        binary_magic = head.startswith(ZIP_MAGIC) or head.startswith(OLE2_MAGIC) or head.startswith(b"%PDF")
        if binary_magic or (b"\x00" in head and not is_utf16):
            raise ValidationFailed("The file content is not a valid CSV text file.", code="invalid_file_content")
    return ftype


def user_dir(base: Path, user_id: int) -> Path:
    d = (base / str(int(user_id))).resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_inside(base: Path, path: str | os.PathLike) -> Path:
    """Resolve a stored path and ensure it stays within `base` (defence against tampered paths)."""
    base_r = base.resolve()
    p = Path(path)
    p = (p if p.is_absolute() else base_r / p).resolve()
    if base_r != p and base_r not in p.parents:
        raise AppError("Invalid storage path.", code="invalid_path", status_code=400)
    return p


def save_upload(user_id: int, filename: str, data: bytes) -> tuple[str, str, int]:
    """Validate and persist an uploaded file. Returns (relative storage path, file type, size)."""
    size = len(data)
    if size == 0:
        raise ValidationFailed("The uploaded file is empty.", code="empty_file")
    if size > settings.max_upload_bytes:
        raise PayloadTooLarge(f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.")
    ftype = detect_file_type(filename, data[:8192], data if Path(filename).suffix.lower() == ".xlsx" else None)
    target_dir = user_dir(settings.UPLOAD_DIR, user_id)
    stored = target_dir / f"{uuid.uuid4().hex}.{ftype}"
    tmp = stored.with_suffix(stored.suffix + ".part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, stored)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return stored.relative_to(settings.UPLOAD_DIR.resolve()).as_posix(), ftype, size


def upload_path(relative: str) -> Path:
    return resolve_inside(settings.UPLOAD_DIR, relative)


def derived_path(user_id: int, suffix: str) -> tuple[str, Path]:
    """Allocate a new path for a derived artefact (parsed/cleaned parquet) in the user's upload dir."""
    d = user_dir(settings.UPLOAD_DIR, user_id)
    p = d / f"{uuid.uuid4().hex}{suffix}"
    return p.relative_to(settings.UPLOAD_DIR.resolve()).as_posix(), p


def report_target(user_id: int, ext: str) -> tuple[str, Path]:
    d = user_dir(settings.REPORT_DIR, user_id)
    p = d / f"{uuid.uuid4().hex}.{ext}"
    return p.relative_to(settings.REPORT_DIR.resolve()).as_posix(), p


def report_path(relative: str) -> Path:
    return resolve_inside(settings.REPORT_DIR, relative)


def delete_quietly(base: Path, relative: str | None) -> None:
    if not relative:
        return
    try:
        p = resolve_inside(base, relative)
        p.unlink(missing_ok=True)
    except (AppError, OSError):
        pass
