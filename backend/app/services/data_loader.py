"""Parse CSV/Excel uploads into DataFrames and manage the parquet working copies.

Flow: original upload (kept untouched) -> parsed parquet (typed working copy) -> optional cleaned parquet.
Analytics always read the active copy (cleaned if present, otherwise parsed).
"""

import csv
import io
import logging
import re
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pandas as pd
from charset_normalizer import from_bytes

from app.core.config import settings
from app.core.exceptions import ValidationFailed
from app.services import file_service
from app.utils.frames import is_text

logger = logging.getLogger("insightflow.loader")

CANDIDATE_DELIMITERS = [",", ";", "\t", "|"]
_BOOL_STRINGS = {"true", "false", "yes", "no", "y", "n", "t", "f"}


# ----------------------------------------------------------------------------- CSV detection

def detect_encoding(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "utf-16"
    sample = raw[:200_000]
    try:
        sample.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    best = from_bytes(sample).best()
    if best is not None and best.encoding:
        return best.encoding
    return "latin-1"  # never fails to decode


def detect_delimiter(text_sample: str) -> str:
    lines = [ln for ln in text_sample.splitlines()[:50] if ln.strip()]
    if not lines:
        return ","
    sample = "\n".join(lines)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(CANDIDATE_DELIMITERS))
        if dialect.delimiter in CANDIDATE_DELIMITERS:
            return dialect.delimiter
    except csv.Error:
        pass
    # Fallback: delimiter with the most consistent non-zero count per line.
    best, best_score = ",", -1.0
    for d in CANDIDATE_DELIMITERS:
        counts = [ln.count(d) for ln in lines]
        if not counts or max(counts) == 0:
            continue
        mode = max(set(counts), key=counts.count)
        score = counts.count(mode) / len(counts) * (1 if mode > 0 else 0) + mode * 0.001
        if score > best_score:
            best, best_score = d, score
    return best


def read_csv_bytes(raw: bytes, encoding: str | None = None, delimiter: str | None = None) -> tuple[pd.DataFrame, str, str]:
    enc = encoding or detect_encoding(raw)
    try:
        text = raw.decode(enc)
    except (UnicodeDecodeError, LookupError):
        enc = "latin-1"
        text = raw.decode(enc)
    delim = delimiter or detect_delimiter(text[:100_000])
    try:
        df = pd.read_csv(
            io.StringIO(text), sep=delim, engine="python", on_bad_lines="warn",
            skipinitialspace=True, nrows=settings.MAX_ROWS + 1,
        )
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise ValidationFailed(f"Could not parse the CSV file: {str(exc)[:200]}", code="parse_error") from None
    return df, enc, delim


# ----------------------------------------------------------------------------- Excel

def list_sheets(path: Path, file_type: str) -> list[str]:
    try:
        if file_type == "xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                return [ws.title for ws in wb.worksheets]
            finally:
                wb.close()
        import xlrd

        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            return book.sheet_names()
        finally:
            book.release_resources()
    except Exception as exc:  # corrupt or encrypted workbook
        logger.info("Workbook could not be opened: %s", type(exc).__name__)
        raise ValidationFailed("The workbook could not be opened. It may be corrupted or password-protected.",
                               code="parse_error") from None


def read_excel(path: Path, file_type: str, sheet: str) -> pd.DataFrame:
    engine = "openpyxl" if file_type == "xlsx" else "xlrd"
    try:
        return pd.read_excel(path, sheet_name=sheet, engine=engine, nrows=settings.MAX_ROWS + 1)
    except ValueError as exc:
        raise ValidationFailed(f"Could not read sheet '{sheet}': {str(exc)[:200]}", code="parse_error") from None


# ----------------------------------------------------------------------------- normalisation

def _clean_header(names: list) -> list[str]:
    out: list[str] = []
    seen: dict[str, int] = {}
    for i, n in enumerate(names):
        s = "" if n is None or (isinstance(n, float) and np.isnan(n)) else str(n)
        s = re.sub(r"\s+", " ", s).strip()
        if not s or s.lower().startswith("unnamed:"):
            s = f"column_{i + 1}"
        s = s[:120]
        key = s.lower()
        if key in seen:
            seen[key] += 1
            s = f"{s}_{seen[key]}"
        else:
            seen[key] = 1
        out.append(s)
    return out


def sanitize_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalise headers, drop fully empty rows/columns and enforce size limits."""
    df = df.copy()
    df.columns = _clean_header(list(df.columns))
    df = df.dropna(axis=1, how="all") if len(df) else df
    df = df.dropna(axis=0, how="all").reset_index(drop=True)
    if df.shape[1] == 0:
        raise ValidationFailed("No columns with data were found in the file.", code="empty_dataset")
    if len(df) == 0:
        raise ValidationFailed("The file contains a header but no data rows.", code="empty_dataset")
    if len(df) > settings.MAX_ROWS:
        raise ValidationFailed(f"The dataset exceeds the {settings.MAX_ROWS:,} row limit.", code="too_many_rows")
    if df.shape[1] > settings.MAX_COLUMNS:
        raise ValidationFailed(f"The dataset exceeds the {settings.MAX_COLUMNS} column limit.", code="too_many_columns")
    # Strip whitespace in string cells and turn blank strings into missing values.
    for c in df.columns:
        if is_text(df[c]):
            df[c] = df[c].map(lambda v: (v.strip() or np.nan) if isinstance(v, str) else v)
    return df


_NUMERIC_TEXT = re.compile(r"^\s*[-+]?[$€£₹¥]?\s*[-+]?\d{1,3}(,\d{3})*(\.\d+)?\s*%?\s*$|^\s*[-+]?[$€£₹¥]?\s*[-+]?\d+(\.\d+)?\s*%?\s*$")


def _looks_datetime(s: pd.Series) -> pd.Series | None:
    """Try to parse a text column as datetimes; return the parsed series if ≥95% of values parse."""
    non_null = s.dropna()
    if non_null.empty:
        return None
    sample = non_null.astype(str).head(500)
    # Pure numbers are not dates (avoids turning IDs/years into timestamps).
    if sample.str.fullmatch(r"[-+]?\d+(\.\d+)?").mean() > 0.5:
        return None
    if sample.str.len().median() < 6 or sample.str.contains(r"[0-9]").mean() < 0.9:
        return None
    for kwargs in ({"format": "ISO8601"}, {"format": "mixed", "dayfirst": False}):
        try:
            parsed = pd.to_datetime(sample, errors="coerce", **kwargs)
        except (ValueError, TypeError):
            continue
        if parsed.notna().mean() >= 0.95:
            full = pd.to_datetime(s, errors="coerce", **kwargs)
            if full.notna().sum() >= 0.95 * non_null.size:
                return full
    return None


def infer_and_coerce_types(df: pd.DataFrame) -> pd.DataFrame:
    """Convert text columns that are clearly datetimes / booleans into typed columns.

    Numeric-looking text (e.g. "$1,200") is deliberately *not* converted automatically – that is
    offered as a cleaning operation so the user stays in control of potentially lossy changes.
    """
    df = df.copy()
    for c in df.columns:
        s = df[c]
        if not is_text(s):
            continue
        non_null = s.dropna()
        if non_null.empty:
            continue
        lowered = non_null.astype(str).str.strip().str.lower()
        uniques = set(lowered.unique()[:10])
        if len(uniques) <= 2 and uniques <= _BOOL_STRINGS:
            mapping = {"true": True, "yes": True, "y": True, "t": True, "false": False, "no": False, "n": False, "f": False}
            df[c] = s.map(lambda v: mapping.get(str(v).strip().lower()) if pd.notna(v) else None).astype("boolean")
            continue
        parsed = _looks_datetime(s)
        if parsed is not None:
            if getattr(parsed.dt, "tz", None) is not None:
                parsed = parsed.dt.tz_convert(None)
            df[c] = parsed
            continue
        # Mixed python types (e.g. Excel cells with numbers and text) -> strings, so parquet can store them.
        kinds = {type(v) for v in non_null.head(2000)}
        if len(kinds) > 1:
            df[c] = s.map(lambda v: None if pd.isna(v) else str(v))
    return df


def parse_upload(storage_rel: str, file_type: str, sheet: str | None = None,
                 encoding: str | None = None, delimiter: str | None = None) -> tuple[pd.DataFrame, dict]:
    path = file_service.upload_path(storage_rel)
    meta: dict = {}
    if file_type == "csv":
        raw = path.read_bytes()
        df, enc, delim = read_csv_bytes(raw, encoding, delimiter)
        meta.update(encoding=enc, delimiter=delim)
    else:
        if sheet is None:
            sheets = list_sheets(path, file_type)
            sheet = sheets[0]
        df = read_excel(path, file_type, sheet)
        meta["sheet"] = sheet
    df = sanitize_frame(df)
    df = infer_and_coerce_types(df)
    return df, meta


# ----------------------------------------------------------------------------- parquet copies + cache

class _FrameCache:
    """Small LRU cache of loaded working copies keyed by (path, mtime)."""

    def __init__(self, max_items: int = 8) -> None:
        self._items: OrderedDict[tuple, pd.DataFrame] = OrderedDict()
        self._lock = threading.Lock()
        self.max_items = max_items

    def get(self, key):
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        return None

    def put(self, key, df):
        with self._lock:
            self._items[key] = df
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)


_cache = _FrameCache()


def write_parquet(df: pd.DataFrame, path: Path) -> None:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_object_dtype(out[c]):
            kinds = {type(v) for v in out[c].dropna().head(5000)}
            if len(kinds) > 1 or (kinds and not kinds <= {str}):
                out[c] = out[c].map(lambda v: None if pd.isna(v) else str(v))
    tmp = path.with_suffix(".tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(path)


def read_parquet(relative: str) -> pd.DataFrame:
    path = file_service.upload_path(relative)
    key = (str(path), path.stat().st_mtime_ns)
    cached = _cache.get(key)
    if cached is not None:
        return cached.copy()
    df = pd.read_parquet(path)
    _cache.put(key, df)
    return df.copy()


def active_path(dataset) -> str | None:
    return dataset.cleaned_path or dataset.parsed_path


def load_dataset_frame(dataset, *, original: bool = False) -> pd.DataFrame:
    rel = dataset.parsed_path if original else active_path(dataset)
    if not rel:
        raise ValidationFailed("The dataset has not been processed yet.", code="dataset_not_ready")
    return read_parquet(rel)
