"""Small inputs that once took minutes or all memory. Each must end quickly, answer or not."""

import io
import time
import zipfile

import openpyxl
import pytest

from stockflow import (
    compile_model,
    loads,
    run,
    run_scenarios,
    simulate,
    standalone,
    symbolic,
    tables,
)
from stockflow.errors import ModelError
from stockflow.graph import build_graph
from stockflow.vensim import convert_bytes

END = b"~~|TIME STEP=1~~|"


@pytest.fixture(autouse=True)
def quick():
    """Before the fixes each took far longer than this, also on a fast computer."""
    began = time.monotonic()
    yield
    assert time.monotonic() - began < 30


def build(equation="1", net="x", extra="", clock="stop: 10, step: 1"):
    return compile_model(
        loads(
            f"name: a\ntime: {{{clock}}}\n{extra}\n"
            f"stocks: {{s: {{initial: 1, net_flow: '{net}'}}}}\n"
            f"auxiliaries: {{x: {{equation: '{equation}'}}}}\n",
            "yaml",
        )
    )


@pytest.mark.parametrize(
    "text",
    [
        b"a" + b" " * 100_000 + b"<",
        b"a" + b"{" * 1_000_000 + b"=1",
        b":MACRO:" * 200_000,
        b"a((" + b"1" * 200_000,
        b"a(" + b" " * 200_000 + b"(",
        b"a=1~" + b"[" * 100_000 + b"] " * 50_000 + b"x",
        b"~~|".join(b"a" + b"$" * k + b"=1" for k in range(1, 1000)),
    ],
    ids=["blanks", "braces", "macros", "digits", "lookup", "unit", "names"],
)
def test_vensim_files_are_read_in_one_pass(text):
    convert_bytes(text + END, "a.mdl")


def test_vensim_files_with_impossible_content():
    zero = convert_bytes(b"a=1~~|TIME STEP=0~~|FINAL TIME=1e999~~|", "a.mdl")
    assert zero.model.time.step == 1
    assert len([w for w in zero.warnings if "not a usable number" in w]) == 2
    with pytest.raises(ModelError, match="cannot be converted"):
        convert_bytes(b"a=" + b"(" * 3000 + b"1" + b")" * 3000 + END, "a.mdl")


def test_comments_bounds_and_similar_names_are_still_read():
    text = b"rate {one} of\n  growth{two}= 3 ~ people [0, 5] ~ note|a b=1~~|a$b=2~~|A  B$=3~~|"
    found = convert_bytes(text + END, "a.mdl").model.constants
    assert found["rate_of_growth"].value == 3
    assert (found["rate_of_growth"].unit, found["rate_of_growth"].range) == ("people", [0, 5])
    assert {c.value for c in found.values()} >= {1, 2, 3}


def dimensions(count, size):
    names = [f"d{i}: [{', '.join(f'e{i}_{k}' for k in range(size))}]" for i in range(count)]
    return f"dimensions: {{{', '.join(names)}}}\n"


def test_arrays_are_counted_before_they_are_built():
    dims = ", ".join(f"d{i}" for i in range(12))
    with pytest.raises(ModelError, match="variables"):
        build(extra=f"{dimensions(12, 10)}constants: {{k: {{value: 1, dims: [{dims}]}}}}")
    constants = "constants: {k: {value: 1, dims: [d0]}}\n"
    squares = "flows: {y: {equation: 'sum(k[:]*k[d0])', dims: [d0]}}"
    with pytest.raises(ModelError, match="grow beyond"):
        build(extra=dimensions(1, 2000) + constants + squares)
    build(extra=dimensions(1, 100) + constants + squares)


def test_hidden_variables_are_counted():
    smooth = "+".join(["smooth_n(time, 1, 0, 100)"] * 100)
    with pytest.raises(ModelError, match="more than"):
        build(extra=f"{dimensions(1, 40)}flows: {{y: {{equation: '{smooth}', dims: [d0]}}}}")


def test_modules_are_counted():
    template = "templates: {t: {auxiliaries: {y: {equation: '" + "+".join(["1"] * 150) + "'}}}}\n"
    modules = ", ".join(f"m{i}: {{use: t}}" for i in range(30_000))
    with pytest.raises(ModelError, match="expand"):
        build(extra=f"{template}modules: {{{modules}}}")


def test_nested_logic_stays_linear():
    assert run(build("not " * 60 + "time")).frame["x"].iloc[-1] == 1
    assert run(build("0 < time < 3")).frame["x"].sum() == 2
    with pytest.raises(ModelError, match="inside another one"):
        build("0 < (0 < time < 3) < 3")


def test_whatever_validates_can_also_be_written_and_run():
    longest = build("+".join(["time"] * 175))
    assert run(longest).frame["x"].iloc[-1] == 1750
    assert symbolic.equations(longest)
    assert "<html" in standalone.model_page(longest)
    for equation in ("+".join(["time"] * 800), "-" * 500 + "time"):
        with pytest.raises(ModelError, match="too complex"):
            build(equation)


def test_the_diagram_does_not_wait_for_a_long_run(monkeypatch):
    monkeypatch.setattr("stockflow.graph._SECONDS", 0.05)
    slow = build(clock="stop: 2000000, step: 1, save_step: 1000, method: stiff")
    assert build_graph(slow).nodes


def test_exact_powers_stay_short():
    power = "0.9"
    for _ in range(6):
        power = f"({power})**64"
    found = symbolic.equilibria(build(net=f"{power}*s - s"))
    assert found["points"][0]["values"]["s"] == pytest.approx(0, abs=1e-9)


def test_all_scenarios_count_as_one_result(monkeypatch):
    scenarios = ", ".join(f"c{i}: {{set: {{k: {i}}}}}" for i in range(20))
    model = build(extra=f"constants: {{k: 1}}\nscenarios: {{{scenarios}}}")
    monkeypatch.setattr(simulate, "MAX_VALUES", 200)
    run(model)
    with pytest.raises(ModelError, match="max 200"):
        run_scenarios(model)


def test_empty_cells_far_to_the_right_count(monkeypatch):
    monkeypatch.setattr(tables, "_MAX_SEEN", 1_000_000)
    book, plain, packed = openpyxl.Workbook(), io.BytesIO(), io.BytesIO()
    book.active["A1"] = 1
    book.save(plain)
    rows = "".join(f'<row r="{k}"><c r="XFD{k}"/></row>' for k in range(1, 1000))
    with zipfile.ZipFile(plain) as old, zipfile.ZipFile(packed, "w") as new:
        for item in old.namelist():
            text = old.read(item)
            if item.endswith("sheet1.xml"):
                head = text[: text.index(b"<sheetData")]
                text = head + f"<sheetData>{rows}</sheetData></worksheet>".encode()
            new.writestr(item, text)
    with pytest.raises(ModelError, match="too large"):
        tables.preview(packed.getvalue(), "a.xlsx", None)


@pytest.mark.parametrize(
    ("text", "html"),
    [
        ("# a" + " " * 49_995 + "b", None),
        ("# Title ##", "<h2>Title</h2>"),
        ("# C#", "<h2>C#</h2>"),
        ("# Title  ##  ", "<h2>Title</h2>"),
    ],
)
def test_closing_marks_of_headings(text, html):
    found = standalone.markdown(text)
    assert html is None or html in found
