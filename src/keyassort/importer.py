"""Keyword list import from CSV and XLSX files.

The importer only parses files; inserting the keywords into a project is done
by :class:`keyassort.kap.KapProject` so that every insert runs inside the
project transaction with the usual invariants.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Iterable, Iterator, Sequence

__all__ = [
    "ImportFileError",
    "detect_format",
    "iter_phrases_csv",
    "iter_phrases_xlsx",
    "normalize_phrases",
    "read_phrases",
    "resolve_column",
]


class ImportFileError(ValueError):
    """Raised when an import file cannot be parsed."""


_FORMAT_ALIASES = {
    "csv": "csv",
    "tsv": "tsv",
    "txt": "csv",
    "text": "csv",
    "xlsx": "xlsx",
    "xlsm": "xlsx",
    "excel": "xlsx",
}


def detect_format(path: str | Path, fmt: str | None = None) -> str:
    """Return the import format for ``path``.

    Args:
        path: File to inspect.
        fmt: Explicit format (``csv``, ``tsv`` or ``xlsx``); ``None`` or
            ``"auto"`` infers it from the suffix.

    Raises:
        ImportFileError: If the format is unknown.
    """
    if fmt and fmt.lower() not in ("auto", ""):
        key = fmt.lower()
        if key not in _FORMAT_ALIASES:
            raise ImportFileError(f"unsupported import format: {fmt!r}")
        return _FORMAT_ALIASES[key]
    suffix = Path(path).suffix.lower().lstrip(".")
    if suffix in _FORMAT_ALIASES:
        return _FORMAT_ALIASES[suffix]
    raise ImportFileError(f"cannot detect format of {path!r}; pass fmt='csv' or fmt='xlsx'")


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).replace("\u00a0", " ").strip()
    if not text:
        return None
    return text


def resolve_column(column: str | int, header: Sequence[str] | None) -> int:
    """Resolve a column selector to a zero-based index.

    Args:
        column: Integer index or a header name.
        header: Header row of the file, when available.

    Raises:
        ImportFileError: If a header name is requested but not present.
    """
    if isinstance(column, int):
        if column < 0:
            raise ImportFileError(f"column index must be >= 0, got {column}")
        return column
    if not header:
        raise ImportFileError(f"column {column!r} requires a header row")
    wanted = str(column).strip().casefold()
    for index, name in enumerate(header):
        if str(name).strip().casefold() == wanted:
            return index
    available = ", ".join(repr(str(name)) for name in header)
    raise ImportFileError(f"column {column!r} not found; available columns: {available}")


def _looks_like_header(row: Sequence[str]) -> bool:
    if not row:
        return False
    first = str(row[0]).strip().casefold()
    return first in {"phrase", "phrases", "keyword", "keywords", "key", "фраза", "фразы", "запрос", "ключ"}


def iter_phrases_csv(
    path: str | Path,
    column: str | int = 0,
    delimiter: str | None = None,
    encoding: str = "utf-8-sig",
) -> Iterator[str]:
    """Yield phrase candidates from a CSV/TSV file, in file order.

    Args:
        path: CSV file path.
        column: Zero-based index or header name of the phrase column.
        delimiter: Field delimiter; sniffed when ``None``.
        encoding: Text encoding, ``utf-8-sig`` by default so BOM files work.

    Yields:
        Non-empty, stripped phrase strings (duplicates are not removed here).

    Raises:
        ImportFileError: If the file cannot be decoded or the column is missing.
    """
    file_path = Path(path)
    try:
        with file_path.open("r", encoding=encoding, newline="") as handle:
            sample = handle.read(8192)
            handle.seek(0)
            if delimiter is None:
                try:
                    delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
                except csv.Error:
                    delimiter = ","
            reader = csv.reader(handle, delimiter=delimiter)
            index: int | None = None
            for row_number, row in enumerate(reader):
                if not row:
                    continue
                if index is None:
                    index = resolve_column(column, row)
                    if isinstance(column, str) or (
                        row_number == 0 and _looks_like_header(row)
                    ):
                        continue  # the row we resolved against is the header
                if index >= len(row):
                    continue
                value = _clean(row[index])
                if value is not None:
                    yield value
    except UnicodeDecodeError as exc:
        raise ImportFileError(f"cannot decode {file_path} as {encoding}: {exc}") from exc


def iter_phrases_xlsx(
    path: str | Path,
    column: str | int = 0,
    sheet: str | None = None,
) -> Iterator[str]:
    """Yield phrase candidates from an XLSX workbook, in sheet order.

    Args:
        path: Workbook path.
        column: Zero-based index or header name of the phrase column.
        sheet: Sheet name; the active sheet is used when ``None``.

    Yields:
        Non-empty, stripped phrase strings.

    Raises:
        ImportFileError: If openpyxl is missing or the workbook cannot be read.
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ImportFileError("openpyxl is required to import XLSX files") from exc

    file_path = Path(path)
    try:
        workbook = load_workbook(filename=file_path, read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises a variety of exception types
        raise ImportFileError(f"cannot read workbook {file_path}: {exc}") from exc
    try:
        worksheet = workbook[sheet] if sheet else workbook.active
        index: int | None = None
        for row_number, row in enumerate(worksheet.iter_rows(values_only=True)):
            if not row:
                continue
            values = ["" if cell is None else str(cell) for cell in row]
            if index is None:
                index = resolve_column(column, values)
                if isinstance(column, str) or (
                    row_number == 0 and _looks_like_header(values)
                ):
                    continue  # the row we resolved against is the header
            if index >= len(row):
                continue
            value = _clean(row[index])
            if value is not None:
                yield value
    finally:
        workbook.close()


def _decode_text_file(path: Path) -> str:
    """Decode a plain-text phrase list (UTF-8/UTF-16 BOM, then CP1251)."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig")
    for encoding in ("utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_phrases(
    path: str | Path,
    column: str | int = 0,
    fmt: str | None = None,
    sheet: str | None = None,
    delimiter: str | None = None,
    encoding: str = "utf-8-sig",
) -> list[str]:
    """Read phrase candidates from a CSV, TXT or XLSX file.

    ``*.txt`` is the vendor «Список фраз» format: one phrase per line, so the
    file is never split on a sniffed delimiter (a phrase containing a comma
    stays one phrase).  The column argument is ignored for TXT.

    Args:
        path: Input file.
        column: Zero-based index or header name of the phrase column.
        fmt: ``csv``, ``tsv``, ``xlsx`` or ``None`` to infer from the suffix.
        sheet: Sheet name for XLSX input.
        delimiter: CSV delimiter override.
        encoding: CSV encoding.

    Returns:
        Phrase strings in file order.
    """
    if fmt is None and Path(path).suffix.lower() in (".txt", ".text"):
        values: list[str] = []
        for line in _decode_text_file(Path(path)).splitlines():
            value = _clean(line)
            if value is not None:
                values.append(value)
        return values
    kind = detect_format(path, fmt)
    if kind == "xlsx":
        return list(iter_phrases_xlsx(path, column=column, sheet=sheet))
    delimiter = delimiter or ("\t" if kind == "tsv" else None)
    return list(iter_phrases_csv(path, column=column, delimiter=delimiter, encoding=encoding))


def normalize_phrases(phrases: Iterable[str], *, case_insensitive: bool = False) -> list[str]:
    """Strip, drop empty values and remove duplicates, keeping file order.

    Args:
        phrases: Raw phrase candidates.
        case_insensitive: Treat ``"CRM"`` and ``"crm"`` as duplicates when
            ``True``.

    Returns:
        The filtered list.
    """
    seen: set[str] = set()
    result: list[str] = []
    for phrase in phrases:
        value = _clean(phrase)
        if value is None:
            continue
        key = value.casefold() if case_insensitive else value
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def read_csv_bytes(data: bytes, column: str | int = 0, encoding: str = "utf-8-sig") -> list[str]:
    """Parse CSV content already loaded in memory (used by the web UI)."""
    text = data.decode(encoding)
    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if row]
    if not rows:
        return []
    header = rows[0]
    index = resolve_column(column, header)
    start = 1 if isinstance(column, str) or _looks_like_header(header) else 0
    values = [row[index] for row in rows[start:] if index < len(row)]
    return normalize_phrases(values)
