"""Measured data from CSV and Excel files, written into the ``data`` section of a model document.

Files are read as people write them: titles above the header, decimal commas, months and quarters.
Choices that the file leaves open are made from the whole column, and the import reports them.
"""

from __future__ import annotations

import csv
import io
import math
import re
import statistics
import unicodedata
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from pathlib import PurePath
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from .compiler import compile_model
from .dates import calendar_unit, parse_date, write_date
from .errors import Issue, ModelError
from .expressions import RESERVED
from .loader import Format, loads, to_dict
from .modules import flatten
from .patch import patch
from .schema import DateText, Finite, Interpolation, Model, Name, Strict

MAX_ROWS = 200_000
MAX_COLUMNS = 1_000
MAX_POINTS = 20_000  # of a series
MAX_IMPORT = 100_000  # points of all series; writing them into the document takes 0.1 ms each
MAX_CELLS = 4_000_000
PREVIEW_ROWS = 20
MAX_VALUES = 50

# Unpacked sizes of an Excel file. Sheets and their texts are read as a stream, the rest at once.
_MAX_UNPACKED = 200_000_000
_MAX_OTHER_XML = 20_000_000
_MAX_PARTS = 5_000
_MAX_TAGS_PER_ROW = 500_000
_EXCEL_ROWS = 1_048_576
#: Cells looked at in all sheets, empty ones too: a row may consist of one cell far to the right.
_MAX_SEEN = 20_000_000

_MISSING = {
    "", "na", "n/a", "n.a.", "n.a", "#n/a", "null", "none", "nan", "-", "--", "–", "—", "n/d",
    "n.d.", "nd", "s/d", ".", "..", "...", "#div/0!", "#ref!", "#value!", "#num!",
    "#name?", "#null!",
}  # fmt: skip

Cell = str | int | float | datetime | None


# -- options -------------------------------------------------------------------------------


class SeriesOptions(Strict):
    """One column that becomes a data series: stored value = column * factor + offset."""

    column: str
    name: Name
    label: str | None = None
    unit: str | None = None
    factor: Finite = 1
    offset: Finite = 0
    mode: Interpolation | None = None
    split_value: str | None = None

    @field_validator("factor")
    @classmethod
    def _not_zero(cls, value: float) -> float:
        if value == 0:
            raise ValueError("a factor of 0 would erase the data")
        return value


class ImportOptions(Strict):
    """What to take from a table. See ``DataImport`` in the contract of the API."""

    sheet: str | None = None
    time: str
    origin: DateText | None = None
    unit: str | None = None
    series: Annotated[list[SeriesOptions], Field(min_length=1, max_length=MAX_COLUMNS)]
    split: str | None = None
    missing: Literal["skip", "zero", "error"] = "skip"
    duplicates: Literal["error", "mean", "sum", "first", "last"] = "error"

    @model_validator(mode="after")
    def _check(self) -> ImportOptions:
        names = Counter(s.name for s in self.series)
        if repeated := [n for n, count in names.items() if count > 1]:
            raise ValueError(f"two series have the name {', '.join(repeated)}")
        for item in self.series:
            if (item.split_value is None) != (self.split is None):
                raise ValueError("give split and a split_value for each series, or neither")
        return self


def _fail(path: str, message: str) -> ModelError:
    return ModelError([Issue(path, message)])


# -- tables --------------------------------------------------------------------------------


@dataclass(slots=True)
class _Column:
    name: str
    cells: list[Cell]


@dataclass(slots=True)
class _Table:
    """The data below the header. ``lines`` are the row numbers in the file, for messages."""

    columns: list[_Column]
    lines: list[int]
    delimiter: str | None = None
    sheets: list[str] = field(default_factory=list)
    sheet: str | None = None
    notes: list[str] = field(default_factory=list)
    _decimal: str | None = None

    def column(self, name: str, path: str) -> _Column:
        for column in self.columns:
            if column.name == name:
                return column
        known = ", ".join(f"'{c.name}'" for c in self.columns[:20])
        raise _fail(path, f"the table has no column '{name}'. It has {known}")

    @property
    def decimal(self) -> str:
        """The decimal mark that some number of the file proves, or nothing."""
        if self._decimal is None:
            commas = points = 0
            for column in self.columns:
                found = _marks(column.cells[:2000])
                commas += found[","] > 0 and not found["."]
                points += found["."] > 0 and not found[","]
            self._decimal = "" if commas == points else "," if commas > points else "."
        return self._decimal

    @property
    def european(self) -> bool:
        return self.delimiter == ";" or self.decimal == ","


def _show(cell: Cell) -> str | None:
    """A cell as text."""
    if cell is None or isinstance(cell, str):
        return cell
    if isinstance(cell, datetime):
        return write_date(cell)
    return str(cell) if isinstance(cell, int) else f"{cell:.15g}"


def _is_missing(cell: Cell) -> bool:
    return cell is None or (isinstance(cell, str) and cell.lower() in _MISSING)


def _is_value(cell: Cell) -> bool:
    """A number or a date by itself, before anything is known about its column."""
    if cell is None or isinstance(cell, str):
        if _is_missing(cell):
            return False
        text = str(cell)
        return _split_number(text) is not None or _read_date(text) is not None
    return True


@dataclass(slots=True)
class _Row:
    line: int
    cells: list[Cell]
    after_gap: bool  # an empty line lies above

    @property
    def filled(self) -> int:
        return sum(c is not None for c in self.cells)


def _collect(rows: Iterable[tuple[int, Sequence[Any]]]) -> list[_Row]:
    """Clean cells and leave out empty rows, within the limits."""
    kept: list[_Row] = []
    total, gap = 0, False
    for line, raw in rows:
        cells = [_clean(c) for c in raw]
        while cells and cells[-1] is None:
            cells.pop()
        if not cells:
            gap = True
            continue
        if len(cells) > MAX_COLUMNS:
            raise _fail("", f"row {line} has more than {MAX_COLUMNS:,} columns")
        total += len(cells)
        if len(kept) > MAX_ROWS:  # one more than the limit, for the header
            raise _fail("", f"the table has more than {MAX_ROWS:,} rows: reduce it first")
        if total > MAX_CELLS:
            raise _fail("", f"the table has more than {MAX_CELLS:,} cells: remove unused columns")
        kept.append(_Row(line, cells, gap))
        gap = False
    return kept


def _clean(cell: Any) -> Cell:
    if cell is None:
        return None
    if isinstance(cell, str):
        return " ".join(cell.split()) or None
    if isinstance(cell, bool):
        return str(cell).upper()
    if isinstance(cell, int):
        return cell
    if isinstance(cell, float):
        return cell if math.isfinite(cell) else None
    if isinstance(cell, datetime):
        moment = cell.replace(tzinfo=None)
        # Excel counts days as a fraction, so its times carry rounding errors.
        return (moment + timedelta(microseconds=500)).replace(
            microsecond=(moment + timedelta(microseconds=500)).microsecond // 1000 * 1000
        )
    if isinstance(cell, date):
        return datetime.combine(cell, time())
    return " ".join(str(cell).split()) or None


def _is_heading(row: _Row, below: Sequence[_Row]) -> bool:
    """Texts above numbers or dates, or years above other numbers."""
    years: list[int] = []
    for index, cell in enumerate(row.cells):
        if _is_missing(cell):
            continue
        under = [r.cells[index] for r in below if index < len(r.cells)]
        under = [c for c in under if not _is_missing(c)]
        if _is_value(cell):
            text = _show(cell) or ""
            if not re.fullmatch(r"[12]\d{3}", text):
                return False
            if under and all(re.fullmatch(r"[12]\d{3}", _show(c) or "") for c in under):
                return False
            years.append(int(text))
        elif under and sum(map(_is_value, under)) > len(under) / 2:
            return True
    return len(years) > 1 and all(b > a for a, b in pairwise(years))


def _table(rows: list[_Row]) -> _Table:
    """Find the header, name the columns, and leave out titles above and notes below."""
    if not rows:
        raise _fail("", "the table is empty")
    notes: list[str] = []
    typical = statistics.median_high([r.filled for r in rows[:1000]])
    enough = 1 if typical == 1 else max(2, math.ceil(typical / 2))
    first = next(i for i, r in enumerate(rows) if r.filled >= enough)
    body = rows[first:]

    header: _Row | None = None
    for index in range(min(3, len(body) - 1)):
        row, below = body[index], body[index + 1 : index + 51]
        if not _is_heading(row, below):
            break
        if header is None or (index and row.after_gap):
            header, start = row, index + 1  # an empty line separates titles from the table
        else:
            notes.append(f"Row {row.line} looks like units below the header and was left out.")
            start = index + 1
    if header is None:
        texts = [c for c in body[0].cells if c is not None]
        plain = not any(_is_value(c) for r in body[:50] for c in r.cells)
        if plain and len(set(texts)) == len(texts) == len(body[0].cells):
            header, start = body[0], 1  # only texts: take the first row as the names
        else:
            start = 0
    data = body[start:]
    if len(data) > MAX_ROWS:
        raise _fail("", f"the table has more than {MAX_ROWS:,} rows: reduce it first")

    width = max((len(r.cells) for r in [*data, *([header] if header else [])]), default=0)
    dropped = 0
    while width > 1 and data and data[-1].filled == 1 and not any(map(_is_value, data[-1].cells)):
        data.pop()
        dropped += 1
    if dropped:
        notes.append(f"{dropped} line(s) of text below the table were left out.")
    if not data:
        raise _fail("", "the table has no rows below its header")

    columns: list[_Column] = []
    used: set[str] = set()
    for index in range(width):
        cells = [r.cells[index] if index < len(r.cells) else None for r in data]
        title = header.cells[index] if header and index < len(header.cells) else None
        if title is None and all(c is None for c in cells):
            continue
        base = _show(title) or f"column {index + 1}"
        name, number = base, 2
        while name in used:
            name, number = f"{base} ({number})", number + 1
        used.add(name)
        columns.append(_Column(name, cells))
    return _Table(columns, [r.line for r in data], notes=notes)


# -- text files ----------------------------------------------------------------------------


def _decode(content: bytes) -> str:
    try:
        if content.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            return content.decode("utf-32")
        if content.startswith((b"\xff\xfe", b"\xfe\xff")):
            return content.decode("utf-16")
        sample = content[:4000]
        if sample.count(0) > len(sample) // 5:  # Latin text in UTF-16 has a zero in each pair
            low = sample[1::2].count(0) >= sample[::2].count(0)
            return content.decode("utf-16-le" if low else "utf-16-be")
    except UnicodeDecodeError as error:
        raise _fail("", "cannot read the text of this file: save it as CSV in UTF-8") from error
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    strange = sum(unicodedata.category(c) == "Cc" and c not in "\t\r\n\f\v" for c in text[:4000])
    if strange > len(text[:4000]) // 100:
        raise _fail("", "this is not a text file: use .csv, .tsv, .txt or .xlsx")
    return text


_DELIMITERS = "\t;|,"  # in order of preference when several fit


def _delimiter(text: str) -> tuple[str, int]:
    """The delimiter, and the number of characters to skip before the table."""
    if found := re.match(r"\s*sep=(.)\r?\n", text):  # a hint that Excel writes and understands
        return found[1], found.end()
    lines = [line for line in text[:200_000].splitlines()[:300] if line.strip()]
    if len(lines) > 1 and len(text) > 200_000:
        lines.pop()  # may be cut
    best, choice = 0.0, ","
    for candidate in _DELIMITERS:
        try:
            rows = list(csv.reader(lines, delimiter=candidate, skipinitialspace=True))
        except csv.Error:
            continue
        widths = Counter(len(r) for r in rows if len(r) > 1)
        if not widths:
            continue
        share = widths.most_common(1)[0][1] / len(rows)
        others = [d for d in _DELIMITERS if d != candidate]
        cells = [c.strip() for r in rows for c in r]
        # Under the wrong delimiter, cells still hold the right one.
        puzzling = sum(any(d in c for d in others) and _split_number(c) is None for c in cells)
        score = round(share - puzzling / len(cells), 3)
        if score > best or best == 0:
            best, choice = max(score, 1e-9), candidate
    return choice, 0


def _read_text(content: bytes) -> _Table:
    text = _decode(content)
    delimiter, skip = _delimiter(text)
    reader = csv.reader(
        io.StringIO(text[skip:], newline=""), delimiter=delimiter, skipinitialspace=True
    )
    offset = 1 if skip else 0

    def rows() -> Iterable[tuple[int, Sequence[Any]]]:
        try:
            for row in reader:
                yield reader.line_num + offset, row
        except csv.Error as error:
            line = reader.line_num + offset
            raise _fail("", f"line {line} cannot be read ({error}): check the quotes") from error

    table = _table(_collect(rows()))
    table.delimiter = delimiter
    return table


# -- Excel files ---------------------------------------------------------------------------

_ROW_END = re.compile(rb"</(?:\w+:)?row>")
_DECLARATIONS = [
    word.encode(code)
    for word in ("<!DOCTYPE", "<!ENTITY")
    for code in ("ascii", "utf-16-le", "utf-16-be")
]


def _check_archive(content: bytes) -> None:
    """Refuse archives that unpack to far more than a table, before anything interprets them."""
    import zipfile

    bomb = "the Excel file unpacks to an unreasonable size: save only the table as a new file"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        parts = archive.infolist()
        if len(parts) > _MAX_PARTS or len({p.filename for p in parts}) != len(parts):
            raise _fail("", bomb)
        if sum(p.file_size for p in parts) > _MAX_UNPACKED:
            raise _fail("", bomb)
        unpacked = other = 0
        for part in parts:
            if part.flag_bits & 1:
                raise _fail("", "the Excel file has a password: save it without one")
            if not part.filename.lower().endswith((".xml", ".rels")):
                continue  # pictures and macros are never opened
            streamed = "/worksheets/" in part.filename or "sharedStrings" in part.filename
            tags, tail = 0, b""
            with archive.open(part) as stream:
                while chunk := stream.read(1 << 18):
                    unpacked += len(chunk)
                    other += 0 if streamed else len(chunk)
                    if unpacked > _MAX_UNPACKED or other > _MAX_OTHER_XML:
                        raise _fail("", bomb)
                    joined = tail + chunk
                    if any(word in joined for word in _DECLARATIONS):
                        raise _fail("", "the Excel file holds XML declarations that are not safe")
                    if streamed and "sharedStrings" not in part.filename:
                        # A row is held in memory as a tree of its tags.
                        pieces = _ROW_END.split(chunk)
                        tags += pieces[0].count(b"<")
                        for piece in pieces[1:]:
                            if tags > _MAX_TAGS_PER_ROW:
                                break
                            tags = piece.count(b"<")
                        if tags > _MAX_TAGS_PER_ROW:
                            raise _fail("", bomb)
                    tail = chunk[-20:]


def _read_excel(content: bytes, sheet: str | None) -> _Table:
    import warnings

    try:
        _check_archive(content)
        import openpyxl

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # about styles and extensions, which do not matter
            book = openpyxl.load_workbook(
                io.BytesIO(content), read_only=True, data_only=True, keep_links=False
            )
            try:
                return _choose_sheet(book, sheet)
            finally:
                book.close()
    except ModelError:
        raise
    except Exception as error:  # a damaged file can fail anywhere in the libraries
        raise _fail("", f"cannot read this Excel file: it is damaged ({error})") from error


def _choose_sheet(book: Any, wanted: str | None) -> _Table:
    sheets = {s.title: s for s in book.worksheets}
    if not sheets:
        raise _fail("", "the Excel file has no sheet with cells")
    if wanted is not None and wanted not in sheets:
        raise _fail("options.sheet", f"there is no sheet '{wanted}'. There are {', '.join(sheets)}")

    seen = 0

    def rows(sheet: Any) -> Iterable[tuple[int, Sequence[Any]]]:
        nonlocal seen
        sheet.reset_dimensions()  # the size in the file may be wrong
        for line, row in enumerate(sheet.iter_rows(values_only=True), 1):
            if line > _EXCEL_ROWS:
                raise _fail("", "the sheet has more rows than Excel allows")
            seen += len(row) + 1
            if seen > _MAX_SEEN:
                raise _fail("", "the sheets are too large: save only the table as a new file")
            yield line, row

    table: _Table | None = None
    problem: ModelError | None = None
    for name in [wanted] if wanted is not None else list(sheets):
        try:
            found = _table(_collect(rows(sheets[name])))
        except ModelError as error:
            problem = problem or error
            continue
        found.sheet = name
        if len(found.columns) > 1:  # a cover page has only one column of text
            table = found
            break
        table = table or found
    if table is None:
        assert problem is not None
        raise problem
    table.sheets = list(sheets)
    return table


def _read(content: bytes, filename: str, sheet: str | None) -> _Table:
    suffix = PurePath(filename).suffix.lower()
    if suffix not in {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}:
        raise _fail("", f"cannot read '{suffix or filename}' files: use .csv, .tsv, .txt or .xlsx")
    if not content.strip():
        raise _fail("", "the file is empty")
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        message = "this is an old or password-protected Excel file: save it as .xlsx, no password"
        raise _fail("", message)
    if content.startswith(b"PK\x03\x04"):  # whatever its name says
        return _read_excel(content, sheet)
    if suffix.startswith(".xls"):
        raise _fail("", "this is not an Excel file, although its name says so")
    if sheet is not None:
        raise _fail("options.sheet", "only Excel files have sheets")
    return _read_text(content)


# -- numbers -------------------------------------------------------------------------------

_NUMBER = re.compile(r"([+-]?)(\d[\d.,]*|[.,]\d+)([eE][+-]?\d{1,4})?", re.ASCII)
_SPACED = re.compile(r"[+-]?\d{1,3}(?:[ '’]\d{3})+(?![\d '’])", re.ASCII)
_PLAIN = re.compile(r"(-?)(\d+(?:\.\d+)?)", re.ASCII)
_CURRENCY = "$€£¥"


def _split_number(text: str) -> tuple[str, str, str, bool] | None:
    """Sign, digits with their marks, exponent, percent; None if this is not a number."""
    if plain := _PLAIN.fullmatch(text):  # nearly all cells
        return plain[1], plain[2], "", False
    text = text.replace("−", "-")
    negative = text.startswith("(") and text.endswith(")")  # as accountants write it
    if negative:
        text = text[1:-1]
    percent = text.endswith("%")
    text = text.rstrip("%").strip(_CURRENCY + " ")
    if text[:1] in ("-", "+"):
        text = text[0] + text[1:].lstrip(_CURRENCY + " ")
    if found := _SPACED.match(text):
        text = re.sub(r"[ '’]", "", found[0]) + text[found.end() :]
    match = _NUMBER.fullmatch(text)
    if match is None or (negative and match[1]):
        return None
    return "-" if negative else match[1], match[2], match[3] or "", percent


def _decimal_mark(body: str, exponent: str) -> str:
    """The decimal mark that the digits prove, ``?`` with the only mark if unsure, or nothing."""
    comma, point = body.count(","), body.count(".")
    if comma and point:
        return "," if body.rfind(",") > body.rfind(".") else "."
    if comma + point == 0:
        return ""
    mark = "," if comma else "."
    if comma + point > 1:
        return "." if comma else ","  # repeated marks separate thousands
    before, after = body.split(mark)
    if len(after) != 3 or len(before) > 3 or before in ("", "0") or exponent:
        return mark
    return "?" + mark


def _marks(cells: Iterable[Cell]) -> Counter[str]:
    found: Counter[str] = Counter()
    for cell in cells:
        if isinstance(cell, str) and (parts := _split_number(cell)):
            body = parts[1]
            found[_decimal_mark(body, parts[2])] += 1
            if body.isdigit() and len(body) > 3 and not re.search(r"[ '’]", cell):
                found["ungrouped"] += 1
    return found


def _convert(parts: tuple[str, str, str, bool], decimal: str) -> float | None:
    sign, body, exponent, percent = parts
    group = "." if decimal == "," else ","
    whole, _, fraction = body.partition(decimal)
    if group in fraction or decimal in fraction:
        return None
    if group in whole:
        # Groups of two digits are usual in India: 12,34,567.
        if not re.fullmatch(
            rf"\d{{1,3}}(?:{re.escape(group)}\d{{2,3}})*{re.escape(group)}\d{{3}}", whole
        ):
            return None
        whole = whole.replace(group, "")
    power = int(exponent[1:] or 0) if exponent else 0
    value = float(f"{sign}{whole or '0'}.{fraction or '0'}e{power - (2 if percent else 0)}")
    return value if math.isfinite(value) else None


@dataclass(slots=True)
class _Parsed[T]:
    values: list[T | None]
    bad: list[int]  # rows with something else
    notes: list[str]
    grain: str = ""  # dates only: the finest unit that is written

    def fits(self) -> bool:
        """Nearly all cells can be read. A stray total or remark is reported when importing."""
        count = sum(v is not None for v in self.values)
        return count > 0 and len(self.bad) <= 0.1 * (count + len(self.bad))


def _numbers(column: _Column, table: _Table) -> _Parsed[float]:
    notes: list[str] = []
    marks = _marks(column.cells)
    if marks[","] or marks["."]:
        decimal = "," if marks[","] > marks["."] else "."
        if marks[","] and marks["."]:
            notes.append(f"'{column.name}' mixes decimal commas and decimal points.")
    elif marks["?,"] or marks["?."]:
        mark = "," if marks["?,"] >= marks["?."] else "."
        other = "." if mark == "," else ","
        if marks["?,"] and marks["?."]:
            decimal = "," if table.european else "."
            sure = False
        elif marks["ungrouped"]:
            decimal, sure = mark, True  # 1234 beside 1,234: the mark does not group digits
        elif table.decimal:
            decimal, sure = table.decimal, True
        elif mark == ",":
            decimal, sure = (",", False) if table.european else (other, table.delimiter == ",")
        else:
            decimal, sure = (other, False) if table.european else (mark, True)
        if not sure:
            example = next(
                c for c in column.cells
                if isinstance(c, str) and (p := _split_number(c)) and mark in p[1]
            )  # fmt: skip
            meaning = _convert(_split_number(example) or ("", "0", "", False), decimal)
            notes.append(f"'{column.name}' is ambiguous: '{example}' was read as {meaning:.15g}.")
    else:
        decimal = table.decimal or "."

    values: list[float | None] = []
    bad: list[int] = []
    percents = 0
    for row, cell in enumerate(column.cells):
        value: float | None = None
        if isinstance(cell, (int, float)):
            value = _finite_float(cell)
        elif isinstance(cell, str) and (parts := _split_number(cell)):
            value = _convert(parts, decimal)
            percents += parts[3]
        if value is None and not _is_missing(cell):
            bad.append(row)
        values.append(value)
    if percents:
        rest = sum(v is not None for v in values) - percents
        notes.append(
            f"'{column.name}' has percentages: 12% was read as 0.12."
            + (f" {rest} value(s) have no percent sign and were read as they are." if rest else "")
        )
    return _Parsed(values, bad, notes)


def _finite_float(value: float) -> float | None:
    try:
        return float(value)
    except OverflowError:
        return None


# -- dates ---------------------------------------------------------------------------------

_MONTH_NAMES = {
    1: "jan january janvier janv januar jän jänner enero ene janeiro gennaio gen januari",
    2: "feb february février fevrier févr fevr fév februar febrero fevereiro fev febbraio februari",
    3: "mar march mars märz maerz mrz marzo março marco maart mrt",
    4: "apr april avril avr abril abr aprile",
    5: "may mai mayo maio maggio mag mei",
    6: "jun june juin juni junio junho giugno giu",
    7: "jul july juillet juil juli julio julho luglio lug",
    8: "aug august août aout agosto ago augustus",
    9: "sep sept september septembre septiembre setembro set settembre",
    10: "oct october octobre okt oktober octubre outubro out ottobre ott",
    11: "nov november novembre noviembre novembro",
    12: "dec december décembre decembre déc dez dezember diciembre dic dezembro dicembre",
}
_MONTHS = {word: number for number, words in _MONTH_NAMES.items() for word in words.split()}

_TIME = re.compile(
    r"(?:T|,? )(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?(?: ?([ap])\.?m\.?)?"
    r" ?(Z|UTC|[+-]\d{2}:?\d{2})?",
    re.ASCII | re.IGNORECASE,
)
_YEAR_FIRST = re.compile(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})", re.ASCII)
_YEAR_LAST = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})", re.ASCII)
_COMPACT = re.compile(r"((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", re.ASCII)
_MONTH = re.compile(r"(\d{4})(?:[-/]|-?M)(\d{1,2})", re.ASCII | re.IGNORECASE)
_MONTH_LAST = re.compile(r"(\d{1,2})[-/](\d{4})", re.ASCII)
_QUARTER = re.compile(r"(\d{4})[- /]?[QT]([1-4])", re.ASCII | re.IGNORECASE)
_QUARTER_FIRST = re.compile(r"(?:[QT]([1-4])|([1-4])[QT])[- /]?(\d{4})", re.ASCII | re.IGNORECASE)
_WEEK = re.compile(r"(\d{4})[- ]?W(\d{1,2})(?:-?([1-7]))?", re.ASCII | re.IGNORECASE)
_WEEK_FIRST = re.compile(r"W(\d{1,2})[- /](\d{4})", re.ASCII | re.IGNORECASE)
_NAMED = re.compile(r"[^\W\d_]+|\d+")
_GRAINS = ("time", "day", "week", "month", "quarter")  # finest first


@dataclass(slots=True)
class _Date:
    """A date as written. For 03/04/2024, ``swapped`` is the reading with the month first."""

    moment: datetime | None
    grain: str
    swapped: datetime | None = None
    numeric: str = ""  # the separator of day and month, when both are numbers
    zone: str = ""


def _year(text: str) -> int:
    year = int(text)
    if len(text) == 2:
        return year + (2000 if year < 69 else 1900)
    return year


def _day(year: int, month: int, day: int) -> datetime | None:
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def _read_date(text: str) -> _Date | None:
    if len(text) > 60:
        return None
    clock = timedelta()
    zone = ""
    timed = False
    if ":" in text and (found := _TIME.search(text)) and found.end() == len(text):
        hour, minute, second = int(found[1]), int(found[2]), int(found[3] or 0)
        if found[5]:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if found[5].lower() == "p" else 0)
        if hour > 23 or minute > 59 or second > 59:
            return None
        micro = int((found[4] or "0")[:6].ljust(6, "0"))
        clock = timedelta(hours=hour, minutes=minute, seconds=second, microseconds=micro)
        zone, timed = (found[6] or "").upper(), True
        text = text[: found.start()]
    result = _read_day(text)
    if result is None or not timed:
        return result
    if result.grain != "day":
        return None
    result.grain, result.zone = "time", zone
    if result.moment is not None:
        result.moment += clock
    if result.swapped is not None:
        result.swapped += clock
    return result


def _read_day(text: str) -> _Date | None:
    moment: datetime | None
    if found := _YEAR_FIRST.fullmatch(text):
        moment = _day(int(found[1]), int(found[3]), int(found[4]))
        return _Date(moment, "day") if moment else None
    if found := _YEAR_LAST.fullmatch(text):
        year, a, b = _year(found[4]), int(found[1]), int(found[3])
        moment, swapped = _day(year, b, a), _day(year, a, b)
        return _Date(moment, "day", swapped, found[2]) if moment or swapped else None
    if found := _MONTH.fullmatch(text):
        moment = _day(int(found[1]), int(found[2]), 1)
        return _Date(moment, "month") if moment else None
    if found := _MONTH_LAST.fullmatch(text):
        moment = _day(int(found[2]), int(found[1]), 1)
        return _Date(moment, "month") if moment else None
    if found := _QUARTER.fullmatch(text):
        moment = _day(int(found[1]), 3 * int(found[2]) - 2, 1)
        return _Date(moment, "quarter") if moment else None
    if found := _QUARTER_FIRST.fullmatch(text):
        moment = _day(int(found[3]), 3 * int(found[1] or found[2]) - 2, 1)
        return _Date(moment, "quarter") if moment else None
    week = _WEEK.fullmatch(text)
    if week or (found := _WEEK_FIRST.fullmatch(text)):
        year, number, day = (
            (int(week[1]), int(week[2]), int(week[3] or 1))
            if week
            else (int(found[2]), int(found[1]), 1)  # type: ignore[index]
        )
        try:
            moment = datetime.combine(date.fromisocalendar(year, number, day), time())
        except ValueError:
            return None
        return _Date(moment, "day" if week and week[3] else "week")
    return _read_named(text)


def _read_named(text: str) -> _Date | None:
    """Dates with the name of a month: ``15 March 2024``, ``Mar 15, 2024``, ``Mar-24``."""
    if not re.fullmatch(r"[\w\s.,/'-]+", text):
        return None
    words = [w.lower() for w in _NAMED.findall(text)]
    words = [w for w in words if w not in ("de", "del", "of", "th", "st", "nd", "rd")]
    if words and words[0] not in _MONTHS and words[0].isalpha():
        words = words[1:]  # the day of the week
    months = [i for i, w in enumerate(words) if w in _MONTHS]
    if len(months) != 1 or len(words) not in (2, 3):
        return None
    month = _MONTHS[words.pop(months[0])]
    if not all(w.isascii() and w.isdigit() and len(w) in (1, 2, 4) for w in words):
        return None
    if len(words) == 1:
        if len(words[0]) == 1 or (months[0] == 1 and len(words[0]) == 2):
            return None  # 24-Mar has no year
        moment = _day(_year(words[0]), month, 1)
        return _Date(moment, "month") if moment else None
    day, year = (words[1], words[0]) if len(words[0]) == 4 else (words[0], words[1])
    if len(day) > 2 or len(year) == 1:
        return None
    moment = _day(_year(year), month, int(day))
    return _Date(moment, "day") if moment else None


def _in_order(moments: Sequence[datetime | None]) -> bool:
    """Sorted, up or down."""
    known = [m for m in moments if m is not None]
    pairs = list(pairwise(known))
    return all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)


def _dates(column: _Column, table: _Table) -> _Parsed[datetime]:
    notes: list[str] = []
    found: list[_Date | None] = []
    compact = _is_compact(column.cells)
    for cell in column.cells:
        if isinstance(cell, datetime):
            grain = "day" if cell.time() == time() else "time"
            found.append(_Date(cell, grain))
        elif compact and cell is not None and (match := _COMPACT.fullmatch(_show(cell) or "")):
            moment = _day(int(match[1]), int(match[2]), int(match[3]))
            found.append(_Date(moment, "day") if moment else None)
        elif isinstance(cell, str) and not _is_missing(cell):
            found.append(_read_date(cell))
        else:
            found.append(None)

    open_ones = [d for d in found if d is not None and d.numeric]
    if open_ones:
        day_first = sum(d.swapped is None for d in open_ones)
        month_first = sum(d.moment is None for d in open_ones)
        swap = month_first > day_first
        if day_first and month_first:
            notes.append(f"'{column.name}' mixes dates with the day first and the month first.")
        elif not day_first and not month_first and any(d.moment != d.swapped for d in open_ones):
            ordered = _in_order([d.moment for d in open_ones])
            if ordered != _in_order([d.swapped for d in open_ones]):
                swap, why = not ordered, "because only then are the rows in order"
            elif any(d.numeric == "." for d in open_ones):
                swap, why = False, "as usual with points"
            elif table.european:
                swap, why = False, "because the file uses European notation"
            else:
                swap, why = True, "as in the United States"
            row = next(i for i, d in enumerate(found) if d and d.numeric and d.moment != d.swapped)
            chosen = found[row]
            assert chosen is not None
            shown = chosen.swapped if swap else chosen.moment
            assert shown is not None
            order = "month first" if swap else "day first"
            notes.append(
                f"'{column.name}' is ambiguous: dates were read with the {order}, {why}. "
                f"'{column.cells[row]}' is {write_date(shown)}. "
                "Write dates as 2024-03-15 to be sure."
            )
        if swap:
            for item in open_ones:
                item.moment = item.swapped

    zones = {d.zone for d in found if d is not None and d.moment is not None}
    if zones != {""} and zones:
        if len(zones) == 1:
            notes.append(f"The time zone {min(zones)} of '{column.name}' was left out.")
        else:
            notes.append(f"'{column.name}' has several time zones: times were converted to UTC.")
            for zoned in found:
                if zoned is not None and zoned.moment is not None:
                    zoned.moment = _to_utc(zoned.moment, zoned.zone)
    values = [d.moment if d is not None else None for d in found]
    bad = [
        i for i, (cell, value) in enumerate(zip(column.cells, values, strict=True))
        if value is None and not _is_missing(cell)
    ]  # fmt: skip
    grains = {d.grain for d in found if d is not None and d.moment is not None}
    grain = next((g for g in _GRAINS if g in grains), "")
    return _Parsed(values, bad, notes, grain)


def _to_utc(moment: datetime, zone: str) -> datetime | None:
    if zone in ("", "Z", "UTC"):
        return moment
    digits = zone[1:].replace(":", "")
    shift = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    try:
        return moment - shift if zone[0] == "+" else moment + shift
    except OverflowError:
        return None


def _is_compact(cells: Sequence[Cell]) -> bool:
    """Dates such as 20240315. One number with eight digits proves nothing; a column does."""
    known = [c for c in cells if not _is_missing(c)]
    return len(known) > 1 and all(
        not isinstance(c, (float, datetime)) and _COMPACT.fullmatch(_show(c) or "") for c in known
    )


def _kind(column: _Column, table: _Table) -> Literal["number", "date", "text"]:
    if _is_compact(column.cells):
        return "date"
    if _numbers(column, table).fits():
        return "number"
    return "date" if _dates(column, table).fits() else "text"


# -- preview -------------------------------------------------------------------------------

_TIME_WORDS = {
    "t", "time", "date", "day", "days", "week", "month", "months", "quarter", "year", "years",
    "period", "datetime", "timestamp", "fecha", "tiempo", "día", "dia", "semana", "mes", "año",
    "ano", "datum", "zeit", "tag", "woche", "monat", "jahr", "temps", "jour", "semaine", "mois",
    "année",
}  # fmt: skip


def preview(content: bytes, filename: str, sheet: str | None = None) -> dict[str, Any]:
    """What a table holds, and which columns look like time and measurements."""
    table = _read(content, filename, sheet)
    columns = []
    kinds: dict[str, str] = {}
    for column in table.columns:
        kind = kinds[column.name] = _kind(column, table)
        texts = dict.fromkeys(t for c in column.cells if (t := _show(c)) is not None)
        empty = (c is None if kind == "text" else _is_missing(c) for c in column.cells)
        columns.append(
            {
                "name": column.name,
                "kind": kind,
                "missing": sum(empty),
                "examples": [t for t in texts if kind == "text" or not _is_missing(t)][:3],
                "values": list(texts) if len(texts) <= MAX_VALUES else None,
            }
        )
    rows = [
        [_show(column.cells[i]) for column in table.columns]
        for i in range(min(PREVIEW_ROWS, len(table.lines)))
    ]
    when = _suggest_time(table, kinds)
    notes = list(table.notes)
    for column in table.columns:
        if kinds[column.name] == "date":
            notes += _dates(column, table).notes
        elif kinds[column.name] == "number":
            notes += _numbers(column, table).notes
    return {
        "sheets": table.sheets,
        "sheet": table.sheet,
        "rows": len(table.lines),
        "columns": columns,
        "preview": rows,
        "suggestion": {
            "time": when,
            "series": [n for n, kind in kinds.items() if kind == "number" and n != when],
        },
        "warnings": list(dict.fromkeys(notes)),
    }


def _suggest_time(table: _Table, kinds: dict[str, str]) -> str | None:
    if dated := [n for n, kind in kinds.items() if kind == "date"]:
        return dated[0]
    numeric = [c for c in table.columns if kinds[c.name] == "number"]
    for column in numeric:
        first = re.split(r"[^\w]|_", column.name.lower())[0]
        if first in _TIME_WORDS:
            return column.name
    for column in numeric:
        values = [v for v in _numbers(column, table).values if v is not None]
        if len(values) > 1 and all(b > a for a, b in pairwise(values)):
            return column.name
    return None


# -- import --------------------------------------------------------------------------------


def _bad_cells(column: _Column, rows: Sequence[int], table: _Table, what: str) -> str:
    shown = ", ".join(f"'{_show(column.cells[r])}' in row {table.lines[r]}" for r in rows[:5])
    more = f" and {len(rows) - 5} more" if len(rows) > 5 else ""
    return f"column '{column.name}' has {shown}{more}: {what}"


def _times(
    column: _Column, table: _Table, years: bool, wanted: Sequence[int]
) -> _Parsed[datetime] | _Parsed[float]:
    """Dates or numbers of the time column. ``years``: whole numbers may be calendar years."""
    numbers = _numbers(column, table)
    if not _is_compact(column.cells) and numbers.fits():
        chosen: _Parsed[datetime] | _Parsed[float] = numbers
        known = [v for v in numbers.values if v is not None]
        if years and all(v.is_integer() and 1000 <= v <= 2999 for v in known):
            moments = [None if v is None else datetime(int(v), 1, 1) for v in numbers.values]
            chosen = _Parsed(moments, numbers.bad, numbers.notes, "year")
    else:
        chosen = _dates(column, table)
        if not any(v is not None for v in chosen.values):
            message = f"column '{column.name}' has neither numbers nor dates"
            raise _fail("options.time", message)
    used = set(wanted)
    if bad := [r for r in chosen.bad if r in used]:
        what = "not a number" if chosen is numbers else "not a date"
        advice = f"this is {what} like the rest of the column. Correct or remove these rows"
        raise _fail("options.time", _bad_cells(column, bad, table, advice))
    return chosen


def _spacing_unit(moments: Iterable[datetime], grain: str) -> str:
    """The unit of time that fits the distances between dates."""
    if grain in ("year", "quarter", "month", "week"):
        return grain
    known = sorted(set(moments))
    gaps = [(b - a).total_seconds() for a, b in pairwise(known)]
    if not gaps:
        return "day"
    if all(g % 86_400 == 0 for g in gaps):

        def is_last(m: datetime) -> bool:
            return (m + timedelta(days=1)).day == 1 if m.year < 9999 else m.day == 31

        if len({m.day for m in known}) == 1 or all(map(is_last, known)):
            months = [m.year * 12 + m.month for m in known]
            step = math.gcd(*(b - a for a, b in pairwise(months)))
            return "year" if step % 12 == 0 else "quarter" if step % 3 == 0 else "month"
        return "week" if all(g % 604_800 == 0 for g in gaps) else "day"
    middle = statistics.median(gaps)
    for unit, size in (("day", 86_400), ("hour", 3600), ("minute", 60)):
        if middle >= size:
            return unit
    return "second"


def _set_calendar(
    definition: dict[str, Any],
    model: Model,
    options: ImportOptions,
    dated: bool,
    moments: Sequence[datetime],
    grain: str,
    warnings: list[str],
) -> None:
    """Give the model a unit and an origin where it has none."""
    spec = dict(definition.get("time", {}))
    unit = model.time.unit
    if options.unit and not unit:
        unit = spec["unit"] = options.unit
    elif options.unit and options.unit != unit:
        warnings.append(
            f"The model already counts time in '{unit}', so '{options.unit}' is unused."
        )
    if model.time.origin is None and (dated or options.origin is not None):
        if not unit:
            if not dated:
                message = "time.origin needs a unit: choose one, such as day, month or year"
                raise _fail("options.unit", message)
            unit = spec["unit"] = _spacing_unit(moments, grain)
            warnings.append(f"The model had no unit of time. It is now '{unit}', as in the data.")
        if calendar_unit(unit) is None:
            message = (
                f"dates need a unit of the calendar, but the model counts time in '{unit}'. "
                "Use second, minute, hour, day, week, month, quarter or year"
            )
            raise _fail("options.unit" if options.unit == unit else "time.unit", message)
        if options.origin is not None:
            spec["origin"] = options.origin
        else:
            first = min(moments)
            spec["origin"] = write_date(first.replace(microsecond=0))
            warnings.append(
                f"The model had no date for time 0. It is now {spec['origin']}, the first date of "
                "the data (time.origin)."
            )
    elif options.origin is not None and model.time.origin is not None:
        same = parse_date(options.origin) == parse_date(model.time.origin)
        if not same:
            warnings.append(f"Time 0 of the model stays {model.time.origin} (time.origin).")
    if spec:
        definition["time"] = spec


def _check_names(model: Model, options: ImportOptions) -> None:
    flat = flatten(model)
    taken = {name: kind for name, (kind, _) in flat.variables().items()}
    taken |= dict.fromkeys(model.dimensions, "dimension")
    taken |= dict.fromkeys(model.modules, "module")
    taken |= dict.fromkeys(model.agents, "population")
    taken |= dict.fromkeys(model.processes, "process")
    taken |= dict.fromkeys(model.rules, "rule")
    issues = []
    for item in options.series:
        path = f"options.series.{item.name}"
        if item.name in RESERVED:
            message = f"'{item.name}' is a word of the equation language: choose another name"
            issues.append(Issue(path, message))
        elif item.name in taken and item.name not in model.data:
            message = (
                f"the model already has a {taken[item.name]} '{item.name}': choose another name"
            )
            issues.append(Issue(path, message))
    if issues:
        raise ModelError(issues)


def _tidy(value: float) -> float:
    """Without the last digit, which arithmetic makes up: 0.1 * 3 is 0.3."""
    return float(f"{value:.15g}")


_COMBINE: dict[str, Callable[[list[float]], float]] = {
    "mean": lambda v: _tidy(math.fsum(v) / len(v)),
    "sum": lambda v: _tidy(math.fsum(v)),
    "first": lambda v: v[0],
    "last": lambda v: v[-1],
}


def _points(
    item: SeriesOptions,
    options: ImportOptions,
    table: _Table,
    rows: Sequence[int],
    times: Sequence[Any],
    values: _Parsed[float],
) -> tuple[list[Any], list[float], int]:
    """Sorted times, their values, and how many rows had no value."""
    path = f"options.series.{item.name}"
    column = table.column(item.column, path)
    used = set(rows)
    if bad := [r for r in values.bad if r in used]:
        advice = "this is not a number. Correct it, or leave the cell empty"
        raise _fail(path, _bad_cells(column, bad, table, advice))
    found: dict[Any, list[float]] = {}
    where: dict[Any, list[int]] = {}
    empty: list[int] = []
    for row in rows:
        when, value = times[row], values.values[row]
        if when is None:
            continue
        if value is None:
            empty.append(row)
            if options.missing != "zero":
                continue
            value = 0.0
        if item.factor != 1 or item.offset != 0:
            value = value * item.factor + item.offset
            if not math.isfinite(value):
                raise _fail(path, f"row {table.lines[row]} becomes too large with this factor")
            value = _tidy(value)
        found.setdefault(when, []).append(value)
        where.setdefault(when, []).append(table.lines[row])
    if empty and options.missing == "error":
        lines = ", ".join(str(table.lines[r]) for r in empty[:5])
        more = f" and {len(empty) - 5} more" if len(empty) > 5 else ""
        raise _fail(path, f"column '{column.name}' has no value in row {lines}{more}")
    if not found:
        message = f"column '{column.name}' has no values"
        if all(c is None for c in column.cells):
            message += ". If these are formulas, open the file in Excel and save it again"
        raise _fail(path, message)
    if options.duplicates == "error" and (
        double := next((t for t, v in found.items() if len(v) > 1), None)
    ):
        lines = " and ".join(map(str, where[double][:3]))
        shown = _show(double)
        message = (
            f"column '{column.name}' has several values at {shown} (rows {lines}). Choose how to "
            "combine them, or the column that tells the series apart"
        )
        raise _fail(path, message)
    if len(found) > MAX_POINTS:
        message = f"{len(found):,} points are too many (max {MAX_POINTS:,}): use longer intervals"
        raise _fail(path, message)
    order = sorted(found)
    if options.duplicates == "error":
        return order, [found[t][0] for t in order], len(empty)
    combine = _COMBINE[options.duplicates]
    results = [combine(found[t]) for t in order]
    if not all(map(math.isfinite, results)):
        raise _fail(path, "the combined values are too large")
    return order, results, len(empty)


def _decimal_year(moment: datetime) -> float:
    first = datetime(moment.year, 1, 1)
    days = 366 if first.replace(month=12, day=31).timetuple().tm_yday == 366 else 365
    return _tidy(moment.year + (moment - first) / timedelta(days=days))


def import_data(
    source: str, format: Format, content: bytes, filename: str, options: ImportOptions
) -> dict[str, Any]:
    """Write columns of a table into the ``data`` section of a model document.

    Raises :class:`ModelError` when the document, the file or the options are at fault. The text
    that is returned is a valid model.
    """
    model = loads(source, format)
    _check_names(model, options)
    table = _read(content, filename, options.sheet)
    warnings = list(table.notes)
    everything = range(len(table.lines))
    rows = {item.name: _rows_of(item, options, table) for item in options.series}
    used = sorted({r for chosen in rows.values() for r in chosen}) if options.split else everything

    clock = model.time
    column = table.column(options.time, "options.time")
    plain = _numbers(column, table)
    inside = any(v is not None and clock.start <= v <= clock.stop for v in plain.values)
    calendar = clock.origin is not None or options.origin is not None
    # With an origin, 2020 is a year, unless the run itself reaches time 2020.
    parsed = _times(column, table, calendar and not inside, used)
    warnings += parsed.notes
    times: list[Any] = list(parsed.values)
    moments = [times[r] for r in used if isinstance(times[r], datetime)]
    dated = bool(moments)
    if dated and parsed.grain == "year":
        warnings.append(f"The numbers in '{column.name}' were read as calendar years.")
    if untimed := [r for r in used if times[r] is None and _has_values(table, options, r)]:
        lines = ", ".join(str(table.lines[r]) for r in untimed[:5])
        if options.missing == "error":
            raise _fail("options.time", f"column '{column.name}' is empty in row {lines}")
        warnings.append(f"{len(untimed)} row(s) without a time were left out (row {lines}).")

    definition = to_dict(model)
    if dated and not calendar and calendar_unit(clock.unit) == "year" and clock.start >= 1000:
        # The model counts calendar years by itself; an origin would contradict it.
        times = [None if t is None else _decimal_year(t) for t in times]
        dated = False
        warnings.append("Dates were written as years, such as 2024.5, because the model does so.")
    _set_calendar(definition, model, options, dated, moments, parsed.grain, warnings)

    data = dict(definition.get("data", {}))
    summary: list[dict[str, Any]] = []
    cache: dict[str, _Parsed[float]] = {}
    for item in options.series:
        source_column = table.column(item.column, f"options.series.{item.name}")
        if item.column not in cache:
            cache[item.column] = _numbers(source_column, table)
            warnings += cache[item.column].notes
        order, values, skipped = _points(
            item, options, table, rows[item.name], times, cache[item.column]
        )
        before = model.data.get(item.name)
        entry: dict[str, Any] = {}
        for key in ("label", "unit", "doc", "mode"):  # what is not given stays as it was
            given = getattr(item, key, None)
            if given is None and before is not None:
                given = getattr(before, key)
            if given:
                entry[key] = given
        entry["times"] = [_date_text(t) for t in order] if dated else order
        entry["values"] = values
        data[item.name] = entry
        summary.append(
            {
                "name": item.name,
                "points": len(order),
                "skipped": skipped,
                "minimum": min(values),
                "maximum": max(values),
                "replaced": before is not None,
            }
        )
    if (total := sum(entry["points"] for entry in summary)) > MAX_IMPORT:
        message = f"{total:,} points are too many for one import (max {MAX_IMPORT:,})"
        raise _fail("options.series", f"{message}: import fewer series or use longer intervals")
    definition["data"] = data
    changed = patch(source, format, definition)
    result = compile_model(loads(changed, format)).model

    spec = result.time
    for entry in summary:
        numbers = result.data[entry["name"]].numbers
        entry["first"], entry["last"] = numbers[0], numbers[-1]
        warnings += _outside(entry["name"], numbers, spec.start, spec.stop, dated)
    return {
        "source": changed,
        "format": format,
        "series": summary,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _date_text(moment: datetime) -> str:
    return moment.isoformat() if moment.microsecond else write_date(moment)


def _has_values(table: _Table, options: ImportOptions, row: int) -> bool:
    wanted = {s.column for s in options.series}
    return any(c.name in wanted and not _is_missing(c.cells[row]) for c in table.columns)


def _rows_of(item: SeriesOptions, options: ImportOptions, table: _Table) -> Sequence[int]:
    if options.split is None:
        return range(len(table.lines))
    column = table.column(options.split, "options.split")
    wanted = " ".join((item.split_value or "").split())
    chosen = [i for i, c in enumerate(column.cells) if (_show(c) or "") == wanted]
    if not chosen:
        known = list(dict.fromkeys(t for c in column.cells if (t := _show(c))))
        shown = ", ".join(known[:10]) + (", ..." if len(known) > 10 else "")
        message = f"column '{column.name}' has no '{item.split_value}'. It has {shown}"
        raise _fail(f"options.series.{item.name}.split_value", message)
    return chosen


def _outside(
    name: str, numbers: Sequence[float], start: float, stop: float, dated: bool
) -> list[str]:
    slack = 1e-9 * max(abs(start), abs(stop))
    before = bisect_left(numbers, start - slack)
    count = before + sum(n > stop + slack for n in numbers)
    if not count:
        return []
    span = f"the run, which goes from {start:g} to {stop:g}"
    if count < len(numbers):
        return [f"{count} of {len(numbers)} points of '{name}' lie outside {span}."]
    advice = "Change time.origin, or the start and stop of the run." if dated else (
        "Change start and stop, or set time.origin if these are dates."
    )  # fmt: skip
    return [
        f"No point of '{name}' lies inside {span}: its times go from {numbers[0]:g} to "
        f"{numbers[-1]:g}. {advice}"
    ]


__all__ = ["ImportOptions", "SeriesOptions", "import_data", "preview"]
