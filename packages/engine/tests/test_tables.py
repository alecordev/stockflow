"""Measured data from files as people really write them. All data are invented."""

import io
import random
import re
import zipfile
from datetime import date, datetime

import openpyxl
import pytest
from pydantic import ValidationError

from stockflow import loads, run
from stockflow import tables as module
from stockflow.compiler import compile_model
from stockflow.dates import to_date
from stockflow.errors import ModelError
from stockflow.tables import ImportOptions, import_data, preview

MODEL = """\
name: tank
time: {stop: 10, step: 0.5}   # short
constants:
  rate: 1   # litres
stocks:
  water: {initial: 0, net_flow: rate}
"""
DATED = MODEL.replace("{stop: 10, step: 0.5}", "{stop: 400, unit: day, origin: 2024-01-01}")


def options(time="t", *columns, **more):
    series = [{"column": c, "name": re.sub(r"\W", "_", c)} for c in columns or ("x",)]
    return ImportOptions.model_validate({"time": time, "series": series, **more})


def take(text, chosen=None, *, source=MODEL, filename="data.csv"):
    content = text.encode() if isinstance(text, str) else text
    return import_data(source, "yaml", content, filename, chosen or options())


def series(result, name="x"):
    return loads(result["source"]).data[name]


def excel(rows, title="Sheet", **more):
    book = openpyxl.Workbook()
    book.active.title = title
    for row in rows:
        book.active.append(row)
    for name, content in more.items():
        sheet = book.create_sheet(name)
        for row in content:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# -- layout --------------------------------------------------------------------------------


def test_preview():
    found = preview(b"t,x,place\n0,1.5,north\n1,,south\n2,3,north\n", "a.csv")
    assert found == {
        "sheets": [],
        "sheet": None,
        "rows": 3,
        "columns": [
            {"name": "t", "kind": "number", "missing": 0, "examples": ["0", "1", "2"],
             "values": ["0", "1", "2"]},
            {"name": "x", "kind": "number", "missing": 1, "examples": ["1.5", "3"],
             "values": ["1.5", "3"]},
            {"name": "place", "kind": "text", "missing": 0, "examples": ["north", "south"],
             "values": ["north", "south"]},
        ],
        "preview": [["0", "1.5", "north"], ["1", None, "south"], ["2", "3", "north"]],
        "suggestion": {"time": "t", "series": ["x"]},
        "warnings": [],
    }  # fmt: skip


def test_preview_is_short():
    text = "t,x\n" + "".join(f"{i},{i % 7}\n" for i in range(500))
    found = preview(text.encode(), "a.csv")
    assert (found["rows"], len(found["preview"])) == (500, 20)
    assert found["columns"][0]["values"] is None
    assert len(found["columns"][1]["values"]) == 7


@pytest.mark.parametrize(
    "encode",
    [
        lambda t: t.encode("utf-8"),
        lambda t: t.encode("utf-8-sig"),
        lambda t: t.encode("utf-16"),
        lambda t: t.encode("utf-16-le"),
        lambda t: t.encode("utf-16-be"),
        lambda t: t.encode("cp1252"),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_encodings_and_line_ends(encode, newline):
    found = preview(encode(newline.join(["año,€ señal", "2020,1", "2021,2", ""])), "a.csv")
    assert [c["name"] for c in found["columns"]] == ["año", "€ señal"]
    assert found["rows"] == 2


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_delimiters(delimiter):
    rows = [["place", "t", "x"], ["Berlin a", "0", "1.5"], ["Bonn", "1", "2.5"]]
    text = "\n".join(delimiter.join(r) for r in rows)
    result = take(text)
    assert (series(result).times, series(result).values) == ([0, 1], [1.5, 2.5])


@pytest.mark.parametrize(
    "text",
    [
        "Ort;Land;t;x\nBonn;NRW;0;1,5\nUlm;BW;1;2,5\n",  # decimal commas split as evenly
        'sep=;\nt;x\n0;"1,5"\n1;"2,5"\n',
        't,x,note\n0,"1,5",a;b\n1,"2,5",c;d\n',  # semicolons only in remarks
        't\tx\n0\t1,5\n1\t2,5\n',
    ],
)  # fmt: skip
def test_delimiter_is_not_confused_with_decimal_commas(text):
    assert series(take(text)).values == [1.5, 2.5]


@pytest.mark.parametrize(
    ("text", "names", "rows"),
    [
        ("0,1\n1,2\n2,3\n", ["column 1", "column 2"], 3),
        ("Report of the tank\n\nt,x\n0,1\n1,2\n", ["t", "x"], 2),
        ("Report,2024\n\nt,x\n0,1\n1,2\n", ["t", "x"], 2),
        ("\n\n,,\nt,x\n\n0,1\n\n1,2\n", ["t", "x"], 2),
        ("t,x\n(s),(m)\n0,1\n1,2\n", ["t", "x"], 2),
        ("t,x\ns,m\n0,1\n1,2\n", ["t", "x"], 2),
        ("t,x,x,x\n0,1,2,3\n1,2,3,4\n", ["t", "x", "x (2)", "x (3)"], 2),
        ("t,,x\n0,5,1\n1,6,2\n", ["t", "column 2", "x"], 2),
        ("t,,x\n0,,1\n1,,2\n", ["t", "x"], 2),
        ("land,2019,2020\nA,5,6\nB,7,8\n", ["land", "2019", "2020"], 2),
        ("t,x\n0,1\n1,2\nSource: invented\n", ["t", "x"], 2),
        ("a,b\nred,blue\ngreen,white\n", ["a", "b"], 2),
        ('t,"x\nin metres"\n0,1\n1,2\n', ["t", "x in metres"], 2),
        ("t,x\n0,1,\n1,2,\n", ["t", "x"], 2),
        ("t,x\n0,1\n", ["t", "x"], 1),
    ],
)
def test_headers(text, names, rows):
    found = preview(text.encode(), "a.csv")
    assert ([c["name"] for c in found["columns"]], found["rows"]) == (names, rows)


def test_a_file_like_those_of_statistical_offices():
    text = (
        "Table 7: Registered cases;;\r\n"
        "Updated;12.05.2024;\r\n"
        ";;\r\n"
        "Monat;Fälle;Anteil in %\r\n"
        "Jan 2024;1.234;12,5 %\r\n"
        "Feb 2024;998;–\r\n"
        "März 2024;12.034;7,25 %\r\n"
        "\r\n"
        "© Office of invented numbers;;\r\n"
    )
    chosen = ImportOptions.model_validate(
        {
            "time": "Monat",
            "series": [
                {"column": "Fälle", "name": "cases"},
                {"column": "Anteil in %", "name": "share"},
            ],
        }
    )
    result = take(text.encode("cp1252"), chosen, source=DATED)
    assert series(result, "cases").values == [1234, 998, 12034]
    assert series(result, "cases").times == ["2024-01-01", "2024-02-01", "2024-03-01"]
    assert series(result, "share").values == [0.125, 0.0725]
    assert result["series"][1]["skipped"] == 1
    assert "below the table" in " ".join(result["warnings"])


# -- numbers -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cells", "values"),
    [
        (["1.234,56", "7"], [1234.56, 7]),
        (["1234,5", "2"], [1234.5, 2]),
        (["1,234.56", "1,234"], [1234.56, 1234]),
        (["1.234.567", "1.234"], [1234567, 1234]),
        (["1,234,567", "12"], [1234567, 12]),
        (["12,34,567", "1"], [1234567, 1]),
        (["1 234,5", "12 345 678"], [1234.5, 12345678]),
        (["1\u202f234,5", "1\u00a0000"], [1234.5, 1000]),
        (["1'234.5", "1’000"], [1234.5, 1000]),
        (["12%", "7.5 %"], [0.12, 0.075]),
        (["$1,234.50", "-$3.25"], [1234.5, -3.25]),
        (["12 €", "€ 7.5"], [12, 7.5]),
        (["(1,250.75)", "3"], [-1250.75, 3]),
        (["−5", "+5"], [-5, 5]),
        (["1e3", "2.5E-3"], [1000, 0.0025]),
        (["1,5E+3", ",5"], [1500, 0.5]),
        (["0.125", "1.234"], [0.125, 1.234]),
        (["1,234", "12345"], [1.234, 12345]),  # 12345 shows that the comma does not group
        (["1.234", "5.678"], [1.234, 5.678]),
    ],
)
def test_numbers(cells, values):
    text = "t\tx\n" + "".join(f"{i}\t{c}\n" for i, c in enumerate(cells))
    assert series(take(text)).values == values


@pytest.mark.parametrize(
    ("text", "values", "warned"),
    [
        ("t;x\n0;1.234\n1;5.678\n", [1234, 5678], True),
        ("t;x\n0;1,234\n1;5,678\n", [1.234, 5.678], True),
        ('t,x\n0,"1,234"\n1,"5,678"\n', [1234, 5678], False),
        ("t\tx\n0\t1,234\n1\t5,678\n", [1234, 5678], True),
        ("t;y;x\n0;0,5;1.234\n1;1,5;5.678\n", [1234, 5678], False),  # 0,5 proves the comma
        ("t\ty\tx\n0\t0.5\t1,234\n1\t1.5\t5,678\n", [1234, 5678], False),
    ],
)
def test_ambiguous_numbers(text, values, warned):
    result = take(text)
    assert series(result).values == values
    assert ("ambiguous" in " ".join(result["warnings"])) == warned


@pytest.mark.parametrize("marker", ["", "NA", "N/A", "null", "-", "n/d", "NaN", "#N/A", ".."])
def test_missing_values(marker):
    text = f"t,x\n0,1\n1,{marker}\n2,3\n"
    result = take(text)
    assert (series(result).times, series(result).values) == ([0, 2], [1, 3])
    assert result["series"][0]["skipped"] == 1
    assert series(take(text, options(missing="zero"))).values == [1, 0, 3]
    with pytest.raises(ModelError, match="no value in row 3"):
        take(text, options(missing="error"))


def test_cells_that_are_not_numbers_are_named():
    rows = "".join(f"{i},{i}\n" for i in range(20))
    with pytest.raises(ModelError, match="'about 5' in row 22"):
        take("t,x\n" + rows + "20,about 5\n")
    with pytest.raises(ModelError, match="'Total' in row 22"):
        take("t,x\n" + rows + "Total,190\n")


def test_mixed_decimal_marks_are_refused():
    with pytest.raises(ModelError, match="'2,5' in row 4"):
        take("t;x\n0;1.5\n1;1.7\n2;2,5\n")


def test_factor_and_offset():
    chosen = ImportOptions.model_validate(
        {
            "time": "t",
            "series": [{"column": "x", "name": "c", "factor": 0.1, "offset": 0.2, "unit": "m",
                        "label": "Level", "mode": "hold"}],
        }
    )  # fmt: skip
    result = take("t,x\n0,1\n1,3\n2,NA\n", chosen)
    found = series(result, "c")
    assert found.values == [0.3, 0.5]  # not 0.30000000000000004
    assert (found.unit, found.label, found.mode) == ("m", "Level", "hold")
    assert result["series"] == [
        {"name": "c", "points": 2, "skipped": 1, "first": 0, "last": 1, "minimum": 0.3,
         "maximum": 0.5, "replaced": False}
    ]  # fmt: skip


# -- dates ---------------------------------------------------------------------------------


def dates(cells, source=DATED, delimiter="\t", **more):
    text = f"t{delimiter}x\n" + "".join(f"{c}{delimiter}{i}\n" for i, c in enumerate(cells))
    return take(text, options(**more), source=source)


@pytest.mark.parametrize(
    ("cells", "expected"),
    [
        (["2024-02-01", "2024-02-02"], ["2024-02-01", "2024-02-02"]),
        (["2024/02/01", "2024/02/02"], ["2024-02-01", "2024-02-02"]),
        (["20240201", "20240202"], ["2024-02-01", "2024-02-02"]),
        (["2024-02-01T06:00", "2024-02-01 18:30:15"], ["2024-02-01T06:00", "2024-02-01T18:30:15"]),
        (["2024-02-01T06:00:00Z", "2024-02-02T00:00Z"], ["2024-02-01T06:00", "2024-02-02"]),
        (["2024-02-01T06:00+02:00", "2024-02-01T06:00Z"], ["2024-02-01T04:00", "2024-02-01T06:00"]),
        (["2024-02-01 06:00:00.250", "2024-02-02"], ["2024-02-01T06:00:00.250000", "2024-02-02"]),
        (["13/02/2024", "01/03/2024"], ["2024-02-13", "2024-03-01"]),
        (["02/13/2024", "03/01/2024"], ["2024-02-13", "2024-03-01"]),
        (["1.2.2024", "2.2.2024"], ["2024-02-01", "2024-02-02"]),
        (["1/2/24 1:30 PM", "1/31/24 12:05 am"], ["2024-01-02T13:30", "2024-01-31T00:05"]),
        (["2024-02", "2024-03"], ["2024-02-01", "2024-03-01"]),
        (["02/2024", "03/2024"], ["2024-02-01", "2024-03-01"]),
        (["Feb 2024", "Mar 2024"], ["2024-02-01", "2024-03-01"]),
        (["Feb-24", "Mar-24"], ["2024-02-01", "2024-03-01"]),
        (["enero de 2024", "febrero de 2024"], ["2024-01-01", "2024-02-01"]),
        (["15 Mar 2024", "16-Mar-24"], ["2024-03-15", "2024-03-16"]),
        (["March 15, 2024", "Sat, 16 March 2024"], ["2024-03-15", "2024-03-16"]),
        (["2024-Q1", "2024-Q2"], ["2024-01-01", "2024-04-01"]),
        (["Q1 2024", "Q2 2024"], ["2024-01-01", "2024-04-01"]),
        (["2024-W05", "2024-W06"], ["2024-01-29", "2024-02-05"]),
        (["2024-W05-3", "2024-W06-3"], ["2024-01-31", "2024-02-07"]),
        (["2024", "2025"], ["2024-01-01", "2025-01-01"]),
    ],
)  # fmt: skip
def test_dates(cells, expected):
    found = series(dates(cells))
    assert found.times == expected
    assert found.values == [0, 1]


@pytest.mark.parametrize(
    ("cells", "delimiter", "expected", "reason"),
    [
        (["01/02/2024", "02/02/2024"], ",", "2024-01-02", "United States"),
        (["01/02/2024", "02/02/2024"], ";", "2024-02-01", "European"),
        (["01.02.2024", "02.02.2024"], ",", "2024-02-01", "points"),
        # Only with the day first are these rows in order: 5 and 12 January, 2 February.
        (["05/01/2024", "12/01/2024", "02/02/2024"], ",", "2024-01-05", "in order"),
    ],
)
def test_ambiguous_dates(cells, delimiter, expected, reason):
    result = dates(cells, delimiter=delimiter)
    assert series(result).times[0] == expected
    assert any("ambiguous" in w and reason in w for w in result["warnings"])


def test_same_date_in_both_orders_is_not_ambiguous():
    assert not any("ambig" in w for w in dates(["01/01/2024", "02/02/2024"])["warnings"])


def test_decimal_comma_hints_at_day_first():
    result = take("t\tx\n01/02/2024\t0,5\n02/02/2024\t1,5\n", source=DATED)
    assert series(result).times == ["2024-02-01", "2024-02-02"]


def test_impossible_dates():
    with pytest.raises(ModelError, match=r"'13/13/2024'|neither"):
        dates(["13/13/2024", "14/14/2024"])
    cells = [f"2023-02-{d:02}" for d in range(1, 30)]
    with pytest.raises(ModelError, match="'2023-02-29' in row 30"):
        dates(cells)


@pytest.mark.parametrize(
    ("cells", "unit"),
    [
        (["2024-01", "2024-02"], "month"),
        (["2024-01-31", "2024-02-29", "2024-03-31"], "month"),
        (["2024-Q1", "2024-Q2"], "quarter"),
        (["2023-04-01", "2024-04-01"], "year"),
        (["2024-W05", "2024-W06"], "week"),
        (["2024-01-03", "2024-01-10"], "week"),
        (["2024-01-03", "2024-01-04"], "day"),
        (["2024-01-03 01:00", "2024-01-03 02:00", "2024-01-03 03:00"], "hour"),
        (["2024-01-03 01:00", "2024-01-03 01:05"], "minute"),
        (["2024-01-03 01:00:00", "2024-01-03 01:00:10"], "second"),
    ],
)
def test_a_model_without_calendar_gets_one(cells, unit):
    result = dates(cells, source=MODEL)
    model = compile_model(loads(result["source"]))
    assert model.source.time.unit == unit
    assert model.model.data["x"].numbers[0] == 0
    first = to_date(model.model.data["x"].numbers[-1], model.source.time.origin, unit)
    assert series(result).times[-1][:10] == first.date().isoformat()
    text = " ".join(result["warnings"])
    assert f"now '{unit}'" in text
    assert "date for time 0" in text


def test_origin_and_unit_from_the_options():
    result = dates(["2024-01-03", "2024-01-05"], source=MODEL, origin="2024-01-01", unit="day")
    assert result["warnings"] == []
    model = compile_model(loads(result["source"]))
    assert model.source.time.origin == "2024-01-01"
    assert model.model.data["x"].numbers == [2, 4]
    frame = run(model).frame
    assert frame["x"][3] == 0.5
    result = take("t,x\n0,1\n", options(origin="2024-01-01", unit="day"))
    assert loads(result["source"]).time.origin == "2024-01-01"


def test_calendar_conflicts():
    with pytest.raises(ModelError, match="counts time in 'lap'"):
        dates(["2024-01-03"], source=MODEL.replace("{stop: 10,", "{unit: lap, stop: 10,"))
    with pytest.raises(ModelError, match="needs a unit"):
        take("t,x\n0,1\n", options(origin="2024-01-01"))
    result = dates(["2024-01-03"], origin="2020-01-01", unit="week")
    assert "stays 2024-01-01" in " ".join(result["warnings"])
    assert "'week' is unused" in " ".join(result["warnings"])
    assert loads(result["source"]).time == loads(DATED).time


def test_years():
    """2024 is a date for a model with an origin, unless its run reaches time 2024."""
    assert series(dates(["2024", "2025"], source=MODEL)).times == [2024, 2025]
    long = DATED.replace("stop: 400", "stop: 4000")
    assert series(dates(["2024", "2025"], source=long)).times == [2024, 2025]
    calendar = MODEL.replace("{stop: 10, step: 0.5}", "{start: 2020, stop: 2030, unit: year}")
    result = dates(["2024-01-01", "2024-07-02"], source=calendar)
    assert series(result).times == [2024, 2024.5]
    assert loads(result["source"]).time.origin is None


# -- series --------------------------------------------------------------------------------


def test_rows_are_sorted_and_comments_survive():
    result = take("t,x\n2,30\n0,10\n1,20\n")
    assert (series(result).times, series(result).values) == ([0, 1, 2], [10, 20, 30])
    assert "# short" in result["source"]
    assert "# litres" in result["source"]
    assert result["warnings"] == []
    assert run(compile_model(loads(result["source"]))).frame["x"][0.5] == 15


@pytest.mark.parametrize(("way", "value"), [("mean", 2.5), ("sum", 5), ("first", 4), ("last", 1)])
def test_duplicates(way, value):
    text = "t,x\n0,7\n1,4\n1,1\n"
    assert series(take(text, options(duplicates=way))).values == [7, value]
    with pytest.raises(ModelError, match=r"at 1 \(rows 3 and 4\)"):
        take(text)


def test_long_tables():
    text = "when,place,n\n0,north,1\n0,south,10\n1,north,2\n1,south,20\n"
    chosen = {
        "time": "when",
        "split": "place",
        "series": [
            {"column": "n", "name": "up", "split_value": "north"},
            {"column": "n", "name": "down", "split_value": "south"},
        ],
    }
    result = take(text, ImportOptions.model_validate(chosen))
    assert series(result, "up").values == [1, 2]
    assert series(result, "down").values == [10, 20]
    chosen["series"][0]["split_value"] = "west"
    with pytest.raises(ModelError, match=r"no 'west'. It has north, south"):
        take(text, ImportOptions.model_validate(chosen))


def test_replacing_a_series_keeps_its_description():
    source = MODEL + "data:\n  x: {label: Level, unit: m, mode: hold, times: [0], values: [9]}\n"
    result = take("t,x\n1,2\n", source=source)
    found = series(result)
    assert (found.label, found.unit, found.mode, found.values) == ("Level", "m", "hold", [2])
    assert result["series"][0]["replaced"] is True


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("water", "already has a stock"),
        ("rate", "already has a constant"),
        ("time", "word of the equation"),
        ("exp", "word of the equation"),
    ],
)
def test_names_that_are_taken(name, message):
    chosen = ImportOptions.model_validate({"time": "t", "series": [{"column": "x", "name": name}]})
    with pytest.raises(ModelError, match=message):
        take("t,x\n0,1\n", chosen)


@pytest.mark.parametrize(
    "change",
    [
        {"series": []},
        {"series": [{"column": "x", "name": "not a name"}]},
        {"series": [{"column": "x", "name": "a"}, {"column": "y", "name": "a"}]},
        {"series": [{"column": "x", "name": "a", "factor": 0}]},
        {"series": [{"column": "x", "name": "a", "factor": float("nan")}]},
        {"split": "place"},
        {"origin": "soon"},
        {"missing": "maybe"},
        {"unknown": 1},
    ],
)
def test_options_are_strict(change):
    good = {"time": "t", "series": [{"column": "x", "name": "a"}]}
    ImportOptions.model_validate(good)
    with pytest.raises(ValidationError):
        ImportOptions.model_validate({**good, **change})


def test_points_outside_the_run():
    assert "1 of 2 points" in take("t,x\n5,1\n11,2\n")["warnings"][0]
    assert "No point of 'x'" in take("t,x\n50,1\n60,2\n")["warnings"][0]
    assert "time.origin" in dates(["2020-01-01"])["warnings"][0]


def test_rows_without_a_time():
    result = take("t,x\n0,1\n,2\n2,3\n")
    assert series(result).values == [1, 3]
    assert "without a time" in result["warnings"][0]


def test_unknown_columns_and_empty_ones():
    with pytest.raises(ModelError, match=r"no column 'when'\. It has 't', 'x'"):
        take("t,x\n0,1\n", options("when"))
    with pytest.raises(ModelError, match="no column 'y'"):
        take("t,x\n0,1\n", options("t", "y"))
    with pytest.raises(ModelError, match="has no values"):
        take("t,x,y\n0,,1\n1,,2\n")


@pytest.mark.parametrize("format", ["toml", "json"])
def test_other_formats(format):
    from stockflow import dumps

    text = dumps(loads(MODEL), format)
    result = import_data(text, format, b"t,x\n0,1\n1,2\n", "a.csv", options())
    assert loads(result["source"], format).data["x"].values == [1, 2]


# -- Excel ---------------------------------------------------------------------------------


def test_excel():
    rows = [
        ["Measurements"], [], ["day", "level", "share", "note"],
        [datetime(2024, 1, 3), 1.5, 0.12, "ok"],
        [date(2024, 1, 4), None, "#N/A", None],
        [datetime(2024, 1, 5, 12), 3, 0.5, True],
    ]  # fmt: skip
    content = excel(rows, "Data", Other=[["a", "b"], [1, 2]])
    found = preview(content, "book.xlsx")
    assert (found["sheets"], found["sheet"], found["rows"]) == (["Data", "Other"], "Data", 3)
    assert [c["kind"] for c in found["columns"]] == ["date", "number", "number", "text"]
    assert found["preview"][0] == ["2024-01-03", "1.5", "0.12", "ok"]
    assert found["suggestion"] == {"time": "day", "series": ["level", "share"]}
    result = take(content, options("day", "level"), source=DATED, filename="book.xlsx")
    assert series(result, "level").times == ["2024-01-03", "2024-01-05T12:00"]
    assert preview(content, "book.xlsx", "Other")["columns"][0]["name"] == "a"
    with pytest.raises(ModelError, match="no sheet 'More'"):
        preview(content, "book.xlsx", "More")


def test_excel_cover_page_and_shifted_table():
    rows = [[None, None, None], [None, "t", "x"], [None, 0, 1], [None, 1, 2]]
    content = excel([["All about it"], ["by us"]], "Cover", Data=rows)
    found = preview(content, "b.xlsx")
    assert found["sheet"] == "Data"
    assert [c["name"] for c in found["columns"]] == ["t", "x"]
    assert series(take(content, filename="b.xlsx")).values == [1, 2]


def test_formulas_are_never_computed():
    content = excel([["t", "x"], [0, "=1+1"], [1, "=1+2"]])
    with pytest.raises(ModelError, match="open the file in Excel"):
        take(content, filename="b.xlsx")


def edited(content, change):
    """The same archive with other parts."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(content)) as old,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new,
    ):
        parts = {n: old.read(n) for n in old.namelist()}
        change(parts)
        for name, part in parts.items():
            new.writestr(name, part)
    return out.getvalue()


SHEET = "xl/worksheets/sheet1.xml"


def test_decompression_bombs_are_refused():
    content = excel([["t", "x"], [0, 1]])

    def spaces(parts):
        parts[SHEET] = parts[SHEET] + b" " * 210_000_000

    def styles(parts):
        parts["xl/styles.xml"] = b"<a>" + b"<b/>" * 6_000_000 + b"</a>"

    def one_row(parts):
        parts[SHEET] = parts[SHEET].replace(b"<sheetData>", b"<sheetData><row>" + b"<c/>" * 600_000)

    for change in (spaces, styles, one_row):
        bomb = edited(content, change)
        assert len(bomb) < 1_000_000
        with pytest.raises(ModelError, match="unreasonable size"):
            preview(bomb, "b.xlsx")


def test_a_lie_about_the_size_is_noticed():
    """The archive declares ten bytes for a part of millions."""
    real = edited(excel([["t", "x"], [0, 1]]), lambda p: p.update({"xl/a.xml": b" " * 5_000_000}))
    with zipfile.ZipFile(io.BytesIO(real)) as archive:
        size = archive.getinfo("xl/a.xml").file_size.to_bytes(4, "little")
    lie = real.replace(size, (10).to_bytes(4, "little"))
    with pytest.raises(ModelError):
        preview(lie, "b.xlsx")


def test_xml_entities_are_refused():
    def entity(parts):
        parts[SHEET] = b'<!DOCTYPE a [<!ENTITY b "c">]>' + parts[SHEET]

    with pytest.raises(ModelError, match="not safe"):
        preview(edited(excel([["t", "x"], [0, 1]]), entity), "b.xlsx")


def test_rows_far_below_the_limit_of_excel():
    def far(parts):
        parts[SHEET] = re.sub(rb'<row r="2".*?</row>', b'<row r="999999999"><c><v>1</v></c></row>',
                              parts[SHEET])  # fmt: skip

    with pytest.raises(ModelError, match="more rows than Excel"):
        preview(edited(excel([["t", "x"], [0, 1]]), far), "b.xlsx")


# -- limits and damage ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "filename", "message"),
    [
        (b"", "a.csv", "empty"),
        (b"\n\n", "a.csv", "empty"),
        (b"t,x\n", "a.csv", "no rows"),
        (b"t,x\n0,1\n", "a.xlsx", "not an Excel file"),
        (b"\xd0\xcf\x11\xe0 old", "a.xlsx", "password"),
        (b"PK\x03\x04 damaged", "a.xlsx", "damaged"),
        (b"%PDF-1.7", "a.pdf", "cannot read"),
        (bytes(range(256)) * 20, "a.csv", "not a text file"),
        (b't,x\n0,"' + b"a" * 200_000, "a.csv", "check the quotes"),
        (b",".join([b"1"] * 1001) + b"\n", "a.csv", "1,000 columns"),
    ],
)
def test_files_that_cannot_be_read(content, filename, message):
    with pytest.raises(ModelError, match=message):
        preview(content, filename)


def test_sheets_exist_only_in_excel():
    with pytest.raises(ModelError, match="only Excel"):
        preview(b"t,x\n0,1\n", "a.csv", "Data")


def test_limits(monkeypatch):
    monkeypatch.setattr(module, "MAX_ROWS", 30)
    monkeypatch.setattr(module, "MAX_POINTS", 20)
    rows = [f"{i},{i}\n" for i in range(31)]
    assert preview("".join(["t,x\n", *rows[:30]]).encode(), "a.csv")["rows"] == 30
    assert preview("".join(rows[:30]).encode(), "a.csv")["rows"] == 30
    for text in ("".join(["t,x\n", *rows]), "".join(rows)):
        with pytest.raises(ModelError, match="more than 30 rows"):
            preview(text.encode(), "a.csv")
    with pytest.raises(ModelError, match="30 points are too many"):
        take("".join(["t,x\n", *rows[:30]]))
    monkeypatch.setattr(module, "MAX_IMPORT", 25)
    with pytest.raises(ModelError, match="30 points are too many for one import"):
        take("t,x,y\n" + "".join(f"{i},1,2\n" for i in range(15)), options("t", "x", "y"))
    monkeypatch.setattr(module, "MAX_CELLS", 10)
    with pytest.raises(ModelError, match="more than 10 cells"):
        preview("".join(rows).encode(), "a.csv")


def attempt(content, filename):
    """Whatever the content, there is a result or an explanation."""
    try:
        found = preview(content, filename)
    except ModelError:
        return
    names = [c["name"] for c in found["columns"]]
    chosen = ImportOptions.model_validate(
        {
            "time": found["suggestion"]["time"] or names[0],
            "series": [{"column": n, "name": f"s{i}"} for i, n in enumerate(names)],
            "duplicates": "mean",
        }
    )
    for source in (MODEL, DATED):
        try:
            compile_model(loads(import_data(source, "yaml", content, filename, chosen)["source"]))
        except ModelError:
            continue


def test_random_text_never_breaks_the_reader():
    rng = random.Random(1)
    pieces = [
        "1", "2,5", "1.234", "-", "%", "NA", ",", ",", ";", "\t", "|", "\n", "\n", '"', "'", " ",
        "x", "2024-02-30", "03/04/2024", "2024-Q3", "2024-W53", "W54 2024", "0001-01-01",
        "9999-12-31", "Mar 24", "31 Feb 2024", "1e400", "1e-400", "12:61", "2024-01-01T25:00",
        "9" * 400, "٣", "\x00", "é", "(5)", "$", "2024-01-01T10:00+14:00", "0001-01-01T00:00+05:00",
        "00/00/0000", "sep=;", "9999-Q4", "20240231", "20240228",
    ]  # fmt: skip
    for _ in range(1500):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 40)))
        attempt(text.encode(), "a.csv")
    for _ in range(300):
        attempt(rng.randbytes(rng.randint(1, 80)), "a.txt")


def test_damaged_excel_files_never_break_the_reader():
    rng = random.Random(2)
    content = excel([["t", "x"], [datetime(2024, 1, 1), 1], [datetime(2024, 1, 2), 2.5]])
    for _ in range(150):
        broken = bytearray(content)
        for _ in range(rng.randint(1, 6)):
            broken[rng.randrange(4, len(broken))] = rng.randrange(256)
        attempt(bytes(broken), "a.xlsx")
    values = [b"-1", b"abc", b"1e999", b"99999999999999999999", b"", b"9" * 5000, b"&#0;"]

    def damage(parts):
        name = rng.choice([n for n in parts if n.endswith((".xml", ".rels"))])
        found = list(re.finditer(rb'(?<==")[^"]*(?=")|(?<=>)[^<]+(?=<)', parts[name]))
        if found:
            spot = rng.choice(found)
            text = parts[name]
            parts[name] = text[: spot.start()] + rng.choice(values) + text[spot.end() :]

    for _ in range(200):
        attempt(edited(content, damage), "a.xlsx")


def test_preview_says_what_was_guessed():
    found = preview(b"day;x\n01.02.2024;1\n02.02.2024;2\n", "a.csv")
    assert any("ambiguous" in text for text in found["warnings"])
