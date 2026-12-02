"""Export of groups and phrases to CSV and XLSX.

The exporter is deliberately dumb: it receives already rendered rows as
dictionaries and writes them out.  :class:`keyassort.kap.KapProject` builds the
rows, so decryption and joins stay in one place.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "EXPORT_COLUMNS",
    "ExportError",
    "export_format",
    "write_csv",
    "write_rows",
    "write_xlsx",
]

#: ``(key, header)`` pairs describing the exported layout.
EXPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("group_id", "group_id"),
    ("group_path", "group_path"),
    ("group_name", "group_name"),
    ("phrase", "phrase"),
    ("language", "language"),
    ("region", "region"),
    ("intent", "intent"),
    ("topic", "topic"),
    ("volume", "volume"),
    ("phrase_id", "phrase_id"),
    ("sort_order", "sort_order"),
)

_FORMAT_ALIASES = {"csv": "csv", "txt": "csv", "xlsx": "xlsx", "xlsm": "xlsx", "excel": "xlsx"}


class ExportError(ValueError):
    """Raised when the export target cannot be written."""


def export_format(path: str | Path, fmt: str | None = None) -> str:
    """Return ``"csv"`` or ``"xlsx"`` for ``path``.

    Args:
        path: Destination path.
        fmt: Explicit format; inferred from the suffix when ``None``.

    Raises:
        ExportError: If the format is unknown.
    """
    if fmt and fmt.lower() not in ("auto", ""):
        key = fmt.lower()
        if key not in _FORMAT_ALIASES:
            raise ExportError(f"unsupported export format: {fmt!r}")
        return _FORMAT_ALIASES[key]
    suffix = Path(path).suffix.lower().lstrip(".")
    if suffix in _FORMAT_ALIASES:
        return _FORMAT_ALIASES[suffix]
    raise ExportError(f"cannot detect export format of {path!r}; pass fmt='csv' or fmt='xlsx'")


def _columns(columns: Sequence[tuple[str, str]] | None) -> list[tuple[str, str]]:
    return list(columns or EXPORT_COLUMNS)


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float, str)):
        return value
    return str(value)


def write_csv(
    path: str | Path,
    rows: Iterable[Mapping[str, Any]],
    columns: Sequence[tuple[str, str]] | None = None,
    delimiter: str = ",",
) -> int:
    """Write ``rows`` to a UTF-8 CSV file.

    Args:
        path: Destination file.
        rows: Row dictionaries keyed by the first element of ``columns``.
        columns: ``(key, header)`` pairs; defaults to :data:`EXPORT_COLUMNS`.
        delimiter: Field delimiter.

    Returns:
        Number of data rows written.

    Raises:
        ExportError: If the file cannot be written.
    """
    layout = _columns(columns)
    target = Path(path)
    count = 0
    try:
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, delimiter=delimiter)
            writer.writerow([header for _, header in layout])
            for row in rows:
                writer.writerow([_cell(row.get(key)) for key, _ in layout])
                count += 1
    except OSError as exc:
        raise ExportError(f"cannot write {target}: {exc}") from exc
    return count


def write_xlsx(
    path: str | Path,
    rows: Iterable[Mapping[str, Any]],
    columns: Sequence[tuple[str, str]] | None = None,
    sheet_title: str = "keywords",
) -> int:
    """Write ``rows`` to an XLSX workbook with a styled header row.

    The workbook is created in openpyxl's ``write_only`` mode: rows are
    serialised to the sheet as they arrive instead of being kept in memory,
    which keeps a 500k-row export inside a few tens of megabytes instead of
    several gigabytes (``docs/audit/stack-fit.md`` §5.5).

    Args:
        path: Destination file.
        rows: Row dictionaries keyed by the first element of ``columns``.
        columns: ``(key, header)`` pairs; defaults to :data:`EXPORT_COLUMNS`.
        sheet_title: Worksheet title.

    Returns:
        Number of data rows written.

    Raises:
        ExportError: If openpyxl is unavailable or the file cannot be written.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ExportError("openpyxl is required to export XLSX files") from exc

    layout = _columns(columns)
    target = Path(path)
    workbook = Workbook(write_only=True)
    worksheet = workbook.create_sheet(sheet_title[:31] or "keywords")

    # Write-only worksheets serialise their sheet header at the first
    # ``append``, so layout properties must be set before any row is added.
    worksheet.freeze_panes = "A2"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_row = []
    for column_index, (_, title) in enumerate(layout, start=1):
        cell = WriteOnlyCell(worksheet, value=title)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        header_row.append(cell)
        width = max(12, min(60, len(title) + 6))
        worksheet.column_dimensions[get_column_letter(column_index)].width = width
    worksheet.append(header_row)

    count = 0
    for row in rows:
        worksheet.append([_cell(row.get(key)) for key, _ in layout])
        count += 1

    if count:
        worksheet.auto_filter.ref = f"A1:{get_column_letter(len(layout))}{count + 1}"
    try:
        workbook.save(target)
    except OSError as exc:
        raise ExportError(f"cannot write {target}: {exc}") from exc
    return count


def write_rows(
    path: str | Path,
    rows: Iterable[Mapping[str, Any]],
    fmt: str | None = None,
    columns: Sequence[tuple[str, str]] | None = None,
) -> int:
    """Write ``rows`` using the format implied by ``path`` or ``fmt``.

    Returns:
        Number of data rows written.
    """
    kind = export_format(path, fmt)
    if kind == "xlsx":
        return write_xlsx(path, rows, columns)
    return write_csv(path, rows, columns)
