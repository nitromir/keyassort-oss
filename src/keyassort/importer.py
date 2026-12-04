"""Keyword list import from CSV and XLSX files.

The importer only parses files; inserting the keywords into a project is done
by :class:`keyassort.kap.KapProject` so that every insert runs inside the
project transaction with the usual invariants.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

__all__ = [
    "ImportFileError",
    "ParamRows",
    "detect_format",
    "inspect_param_file",
    "iter_phrases_csv",
    "iter_phrases_xlsx",
    "normalize_phrases",
    "read_param_rows",
    "read_phrases",
    "resolve_column",
]


class ImportFileError(ValueError):
    """Raised when an import file cannot be parsed."""


class ParamRows(list):
    """Row list from :func:`read_param_rows` plus column metadata.

    ``param_names`` maps ``P_N1`` -> header of the file column, and
    ``param_types`` maps it to ``числовое``/``строковое``.  List equality and
    iteration are unchanged, so callers that need only rows keep working;
    :meth:`keyassort.kap.KapProject.import_param_rows` uses the metadata to
    fill ``ColumnsSettings`` with the original file header.
    """

    def __init__(self, rows: Iterable[dict[str, Any]] = ()) -> None:
        super().__init__(rows)
        self.param_names: dict[str, str] = {}
        self.param_types: dict[str, str] = {}


#: Сколько непустых ячеек смотреть при определении типа колонки.
_TYPE_SAMPLE_ROWS = 50

#: Заголовки, которые предлагаются как столбец фразы.
_PHRASE_HEADERS = frozenset(
    {
        "phrase",
        "phrases",
        "keyword",
        "keywords",
        "key",
        "фраза",
        "фразы",
        "запрос",
        "ключ",
        "ключевое слово",
        "ключевые слова",
        "ключевая фраза",
        "поисковый запрос",
    }
)

#: Заголовки, которые предлагаются как столбец структуры.
_STRUCTURE_HEADERS = frozenset(
    {
        "structure",
        "path",
        "category",
        "group",
        "структура",
        "структура сайта",
        "путь",
        "категория",
        "группа",
    }
)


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
    header: bool | None = None,
) -> Iterator[str]:
    """Yield phrase candidates from a CSV/TSV file, in file order.

    Args:
        path: CSV file path.
        column: Zero-based index or header name of the phrase column.
        delimiter: Field delimiter; sniffed when ``None``.
        encoding: Text encoding, ``utf-8-sig`` by default so BOM files work.
        header: ``True`` — первая строка всегда шапка; ``False`` — никогда;
            ``None`` — старая эвристика по тексту первой строки.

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
                    if header is True or isinstance(column, str) or (
                        header is None and row_number == 0 and _looks_like_header(row)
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
    header: bool | None = None,
) -> Iterator[str]:
    """Yield phrase candidates from an XLSX workbook, in sheet order.

    Args:
        path: Workbook path.
        column: Zero-based index or header name of the phrase column.
        sheet: Sheet name; the active sheet is used when ``None``.
        header: ``True`` — первая строка всегда шапка; ``False`` — никогда;
            ``None`` — старая эвристика по тексту первой строки.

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
                if header is True or isinstance(column, str) or (
                    header is None and row_number == 0 and _looks_like_header(values)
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
    header: bool | None = None,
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
        header: ``True`` — первая строка CSV/XLSX всегда шапка; ``False`` —
            никогда; ``None`` — старая эвристика.

    Returns:
        Phrase strings in file order.
    """
    if fmt is None and Path(path).suffix.lower() in (".txt", ".text"):
        source = Path(path)
        try:
            text = source.read_bytes().decode(encoding)
        except (UnicodeDecodeError, LookupError):
            text = _decode_text_file(source)
        values: list[str] = []
        for line in text.splitlines():
            value = _clean(line)
            if value is not None:
                values.append(value)
        return values
    kind = detect_format(path, fmt)
    if kind == "xlsx":
        return list(iter_phrases_xlsx(path, column=column, sheet=sheet, header=header))
    delimiter = delimiter or ("\t" if kind == "tsv" else None)
    return list(
        iter_phrases_csv(
            path, column=column, delimiter=delimiter, encoding=encoding, header=header
        )
    )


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


# --- Разбор «Файла с параметрами» (столбцы, типы, строки) ------------------


def _cell_value(value: Any) -> Any:
    """Ячейка -> None/str/int/float; пробелы и пустые строки -> None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else float(value)
    text = str(value).replace("\u00a0", " ").strip()
    return text or None


def _number(value: Any) -> float | None:
    """Число из ячейки; текст, который не парсится, -> None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace("\u00a0", " ").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (как в Excel)."""
    letter = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letter = chr(ord("A") + remainder) + letter
    return letter


def _trim_rows(rows: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """Убрать пустые хвостовые ячейки в каждой строке."""
    result: list[list[Any]] = []
    for row in rows:
        values = list(row)
        while values and _cell_value(values[-1]) is None:
            values.pop()
        result.append(values)
    return result


def _is_empty_row(row: Sequence[Any]) -> bool:
    return all(_cell_value(value) is None for value in row)


def _read_csv_param_table(
    path: Path, delimiter: str | None, encoding: str
) -> list[list[Any]]:
    if delimiter is None:
        with path.open("r", encoding=encoding, newline="") as handle:
            sample = handle.read(8192)
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ";"
    try:
        with path.open("r", encoding=encoding, newline="") as handle:
            return [list(row) for row in csv.reader(handle, delimiter=delimiter)]
    except UnicodeDecodeError as exc:
        raise ImportFileError(f"cannot decode {path} as {encoding}: {exc}") from exc


def _read_xlsx_param_table(path: Path) -> tuple[str, list[list[Any]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ImportFileError("openpyxl is required to import XLSX files") from exc

    try:
        workbook = load_workbook(filename=path, read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises a variety of exception types
        raise ImportFileError(f"cannot read workbook {path}: {exc}") from exc
    try:
        worksheet = workbook.worksheets[0]  # оракул читает только первый лист
        return worksheet.title, [list(row) for row in worksheet.iter_rows(values_only=True)]
    finally:
        workbook.close()


def _read_param_table(
    path: str | Path, fmt: str | None, delimiter: str | None, encoding: str
) -> tuple[str | None, list[list[Any]]]:
    kind = detect_format(path, fmt)
    if kind == "xlsx":
        return _read_xlsx_param_table(Path(path))
    return None, _read_csv_param_table(Path(path), delimiter, encoding)


def _split_table(
    rows: Sequence[Sequence[Any]], header: bool
) -> tuple[list[Any], list[list[Any]]]:
    """Отделить шапку от данных и выкинуть пустые строки данных."""
    if not rows:
        return [], []
    header_row = list(rows[0]) if header else []
    data_rows = [list(row) for row in (rows[1:] if header else rows)]
    return header_row, [row for row in data_rows if not _is_empty_row(row)]


def _table_width(header_row: Sequence[Any], data_rows: Sequence[Sequence[Any]]) -> int:
    return max((len(row) for row in [header_row, *data_rows]), default=0)


def _column_names(header_row: Sequence[Any], width: int) -> list[str]:
    """Имена колонок; пустая ячейка шапки -> ColumnN."""
    names: list[str] = []
    for index in range(width):
        value = _cell_value(header_row[index]) if index < len(header_row) else None
        names.append(str(value) if value is not None else f"Column{index + 1}")
    return names


def _detect_types(data_rows: Sequence[Sequence[Any]], width: int) -> list[str]:
    """Тип колонки по первым 50 непустым значениям: NUM или STR."""
    types: list[str] = []
    for index in range(width):
        samples: list[Any] = []
        for row in data_rows:
            if index >= len(row):
                continue
            value = _cell_value(row[index])
            if value is None:
                continue
            samples.append(value)
            if len(samples) >= _TYPE_SAMPLE_ROWS:
                break
        types.append("NUM" if samples and all(_number(v) is not None for v in samples) else "STR")
    return types


def _suggest_column(headers: Sequence[str], candidates: frozenset[str], default: int | None) -> int | None:
    for index, name in enumerate(headers):
        if name.strip().casefold() in candidates:
            return index
    return default


def _typed_value(value: Any, detected_type: str) -> Any:
    """Значение по типу колонки: NUM -> int/float, STR -> str, пусто -> None."""
    cell = _cell_value(value)
    if cell is None:
        return None
    if detected_type == "NUM":
        number = _number(cell)
        if number is None:
            return None
        return int(number) if number.is_integer() else number
    return str(cell)


def inspect_param_file(
    path: str | Path,
    *,
    fmt: str | None = None,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
    header: bool = True,
) -> dict[str, Any]:
    """Прочитать «Файл с параметрами» без записи в БД.

    Args:
        path: CSV или XLSX.
        fmt: ``csv``/``xlsx``; ``None`` — по расширению.
        delimiter: Разделитель CSV; ``";"`` по умолчанию, sniff только при
            ``None``.
        encoding: Кодировка CSV (``utf-8-sig``, ``cp1251``, ``utf-16``).
        header: ``True`` — первая строка шапка; ``False`` — шапки нет,
            имена колонок ``Column1..N``.

    Returns:
        ``columns`` (index/letter/header/sample/detected_type), ``rows``
        (данные с типами), ``suggested_phrase_column``,
        ``suggested_structure_column``, ``sheet`` (имя листа XLSX).
    """
    sheet, raw_rows = _read_param_table(path, fmt, delimiter, encoding)
    header_row, data_rows = _split_table(_trim_rows(raw_rows), header)
    width = _table_width(header_row, data_rows)
    headers = _column_names(header_row, width)
    types = _detect_types(data_rows, width)

    columns: list[dict[str, Any]] = []
    for index in range(width):
        sample = None
        for row in data_rows:
            if index < len(row) and _cell_value(row[index]) is not None:
                sample = _typed_value(row[index], types[index])
                break
        columns.append(
            {
                "index": index,
                "letter": _column_letter(index),
                "header": headers[index],
                "sample": sample,
                "detected_type": types[index],
            }
        )

    preview = [
        [_typed_value(row[i], types[i]) if i < len(row) else None for i in range(width)]
        for row in data_rows
    ]
    return {
        "columns": columns,
        "rows": preview,
        "suggested_phrase_column": _suggest_column(
            headers, _PHRASE_HEADERS, 0 if width else None
        ),
        "suggested_structure_column": _suggest_column(headers, _STRUCTURE_HEADERS, None),
        "sheet": sheet,
    }


def read_param_rows(
    path: str | Path,
    *,
    phrase_column: str | int,
    param_columns: Mapping[int, str],
    header: bool = True,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
    fmt: str | None = None,
) -> list[dict[str, Any]]:
    """Прочитать фразы и параметры файла без записи в БД.

    Args:
        path: CSV или XLSX.
        phrase_column: Индекс (или имя при ``header=True``) столбца фразы.
        param_columns: ``{индекс столбца файла: имя P_S#/P_N#}``.
        header: ``True`` — первая строка шапка; ``False`` — шапки нет.
        delimiter: Разделитель CSV; ``";"`` по умолчанию.
        encoding: Кодировка CSV.
        fmt: ``csv``/``xlsx``; ``None`` — по расширению.

    Returns:
        Список ``{"phrase": str, "params": {P_*: str | float | None}}``.
        Строки с пустой фразой пропускаются.

    Raises:
        ImportFileError: Если столбца нет в файле или файл пуст.
    """
    for index in param_columns:
        if not isinstance(index, int) or index < 0:
            raise ImportFileError(f"column index must be >= 0, got {index!r}")

    _sheet, raw_rows = _read_param_table(path, fmt, delimiter, encoding)
    header_row, data_rows = _split_table(_trim_rows(raw_rows), header)
    width = _table_width(header_row, data_rows)
    headers = _column_names(header_row, width)

    if isinstance(phrase_column, int):
        if phrase_column < 0 or phrase_column >= width:
            raise ImportFileError(
                f"phrase column {phrase_column} is outside the file ({width} columns)"
            )
        phrase_index = phrase_column
    else:
        phrase_index = resolve_column(phrase_column, headers)
    for source in param_columns:
        if source >= width:
            raise ImportFileError(
                f"parameter column {source} is outside the file ({width} columns)"
            )

    types = _detect_types(data_rows, width)
    result = ParamRows()
    result.param_names = {target: headers[source] for source, target in param_columns.items()}
    result.param_types = {
        target: "числовое" if types[source] == "NUM" else "строковое"
        for source, target in param_columns.items()
    }
    for row in data_rows:
        if phrase_index >= len(row):
            continue
        phrase = _cell_value(row[phrase_index])
        if phrase is None:
            continue
        params: dict[str, Any] = {}
        for source, target in param_columns.items():
            value = _typed_value(row[source], types[source]) if source < len(row) else None
            if types[source] == "NUM":
                params[target] = _number(value)
            else:
                params[target] = value
        result.append({"phrase": str(phrase), "params": params})
    return result
