"""Standalone pages: structure, safety, stored numbers, Markdown and diagrams.

How the script draws and reacts was checked in a browser; here Node only checks its syntax.
"""

import base64
import hashlib
import json
import re
import shutil
import subprocess
from html import escape
from html.parser import HTMLParser
from importlib.resources import files

import numpy as np
import pytest

from stockflow.analysis import run_sensitivity
from stockflow.charts import THEMES, Panel, Series
from stockflow.compiler import compile_model
from stockflow.errors import ModelError
from stockflow.graph import build_graph
from stockflow.loader import load
from stockflow.results import RunOutput, from_sensitivity, from_simulations
from stockflow.simulate import override_time, run, run_scenarios
from stockflow.standalone import (
    MAX_POINTS,
    StoryPart,
    _nice,
    _number,
    _slider_range,
    _stored_panel,
    diagram,
    markdown,
    model_page,
    story_page,
)

NODE = shutil.which("node")
EVIL = "</script><!--<script>alert(1)</script><img src=x onerror=alert(1)>\"'&\u2028"
VOID = {"meta", "link", "input", "img", "source", "br", "hr"}
SHAPES = {"path", "rect", "circle", "polygon"}


class Page(HTMLParser):
    """Checks that elements are closed in order, and collects what tests ask for."""

    def __init__(self, text):
        super().__init__()
        self.open, self.found, self.scripts, self.styles, self.text = [], [], [], [], ""
        self.feed(text)
        self.close()
        assert not self.open, self.open

    def handle_starttag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        assert self.open.pop() == tag

    def handle_data(self, data):
        if self.open and self.open[-1] == "script":
            self.scripts.append(data)
        elif self.open and self.open[-1] == "style":
            self.styles.append(data)
        else:
            self.text += data

    def all(self, tag):
        return [a for t, a in self.found if t == tag]

    @property
    def data(self):
        return json.loads(self.scripts[0])


@pytest.fixture
def spread(make):
    """Two regions with a date, a map, scenarios and every way to set a constant."""
    return make(
        title="Spread",
        description="Two regions.",
        time={"origin": "2020-03-01", "unit": "day", "stop": 60, "step": 0.5, "method": "rk4"},
        dimensions={"region": ["north", "south"], "goal": ["south", "north"]},
        constants={
            "contacts": {"value": 0.3, "unit": "1/day", "range": [0.1, 0.6, 0.05], "doc": "Doc."},
            "recovery": 0.1,
            "hidden_one": 5,
            "people": {"dims": ["region"], "value": [1000, 500], "unit": "person"},
        },
        stocks={
            "infected": {
                "dims": ["region"],
                "initial": 1,
                "inflows": ["infections"],
                "unit": "person",
                "label": "Infected",
            }
        },
        flows={
            "infections": {
                "dims": ["region"],
                "equation": "(contacts - recovery) * infected[region] "
                "* (1 - infected[region] / people[region])",
                "unit": "person/day",
            }
        },
        auxiliaries={
            "travel": {
                "dims": ["region", "goal"],
                "equation": "0.01 * infected[region]",
                "unit": "person/day",
            },
            "total": {"equation": "sum(infected[:])", "unit": "person"},
        },
        scenarios={"slow": {"title": "Slow recovery", "set": {"recovery": 0.02}}},
        charts=[
            {"title": "By region", "kind": "stacked", "y": ["infected"]},
            {"title": "Phase", "kind": "phase", "x": "total", "y": ["infections[north]"]},
        ],
        sensitivity={
            "s": {
                "runs": 20,
                "parameters": {"contacts": {"min": 0.2, "max": 0.5}},
                "outputs": ["total"],
            }
        },
        maps={
            "m": {
                "title": "Map",
                "dimension": "region",
                "places": {"north": [0, 1], "south": [0, 0]},
                "color": "infected",
                "size": "people",
                "flows": "travel",
            }
        },
    )


@pytest.fixture
def output(spread):
    return from_simulations(spread, run_scenarios(spread))


def part(compiled, output, kind, **block):
    return StoryPart({"kind": kind, "run_id": "r", "caption": "", **block}, compiled, output)


def test_page_is_closed_to_the_network(spread, output):
    pages = [
        model_page(spread),
        story_page("T", "D", [part(spread, output, "diagram", caption="Caption")]),
    ]
    for text in pages:
        page = Page(text)
        [policy] = [
            a["content"]
            for a in page.all("meta")
            if a.get("http-equiv") == "Content-Security-Policy"
        ]
        assert policy.startswith("default-src 'none'; ")
        assert "unsafe" not in policy
        for kind, body in (("script", page.scripts[1]), ("style", page.styles[0])):
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            assert f"{kind}-src 'sha256-{digest}'" in policy
        assert not any("src" in a for a in page.all("script"))
        assert [a["href"] for a in page.all("link")] == ["data:,"]
        assert not any("style" in a or any(k.startswith("on") for k in a) for _, a in page.found)
        assert "@import" not in page.styles[0]
        assert "url(" not in page.styles[0]


def test_theme(spread):
    assert "data-theme" not in model_page(spread).split("<head>")[0]
    assert Page(model_page(spread, "dark")).all("html")[0]["data-theme"] == "dark"


def test_controls(spread):
    page = Page(model_page(spread))
    sliders = [a for a in page.all("input") if a["type"] == "range"]
    numbers = [a for a in page.all("input") if a["type"] == "number"]
    # Those with a range or set by a scenario; the others only have a number.
    assert [float(a["value"]) for a in sliders] == [0.3, 0.1]
    assert [float(a["value"]) for a in numbers] == [0.3, 0.1, 5, 1000, 500]
    assert (sliders[0]["min"], sliders[0]["max"], sliders[0]["step"]) == ("0.1", "0.6", "0.05")
    labels = {a["for"] for a in page.all("label")}
    ids = {a.get("id") for _, a in page.found}
    assert {a["id"] for a in numbers} <= labels
    assert {a["aria-labelledby"] for a in sliders} <= ids
    assert {a["aria-describedby"] for a in sliders if "aria-describedby" in a} <= ids
    for word in ("Slow recovery", "Base", "Reset", "Download data (CSV)", "More constants"):
        assert word in page.text
    lab = page.data["labs"][0]
    assert lab["scenarios"][0]["set"] == [["recovery", 0.02]]
    assert lab["charts"][1] == {"kind": "phase", "x": "total", "y": ["infections[north]"]}
    assert lab["maps"][0]["size_unit"] == "person"
    assert len(page.all("figure")) == 3


def test_every_example(examples, tmp_path):
    scripts = []
    for path in [p for p in sorted(examples.iterdir()) if p.suffix != ".md"]:
        compiled = compile_model(load(path))
        if compiled.model.agents or compiled.model.processes:
            with pytest.raises(ModelError, match="no equivalent"):
                model_page(compiled)
            continue
        text = model_page(compiled)
        page = Page(text)
        assert len(text) < 200_000
        assert len(page.data["labs"][0]["constants"]) == len(compiled.constants)
        scripts.append(tmp_path / f"{path.stem}.js")
        scripts[-1].write_text(page.scripts[1], encoding="utf-8")
    assert len(scripts) >= 10
    if NODE:
        for script in scripts[:3]:
            subprocess.run([NODE, "--check", str(script)], check=True, capture_output=True)


def test_hostile_text(make):
    compiled = make(
        title=EVIL,
        description=EVIL,
        time={"unit": EVIL},
        constants={"__proto__": {"value": 3, "label": EVIL, "unit": EVIL, "doc": EVIL}},
        scenarios={EVIL: {"title": EVIL, "description": EVIL, "set": {"__proto__": 4}}},
        auxiliaries={"y": {"equation": "__proto__ * time", "label": EVIL, "unit": EVIL}},
        charts=[{"title": EVIL, "y": ["y"]}],
    )
    stored = from_simulations(compiled, [run(compiled)])
    blocks = [
        part(None, None, "text", markdown=f"# {EVIL}\n\n{EVIL}\n\n- {EVIL}\n\n`{EVIL}`"),
        part(compiled, stored, "chart", chart="chart-1", variables=[], caption=EVIL),
        part(compiled, stored, "numbers", variables=["y"], dataset="base", caption=EVIL),
        part(compiled, stored, "sliders", constants=["__proto__"], variables=["y"], caption=EVIL),
        part(compiled, stored, "diagram", caption=EVIL),
    ]
    for text in (model_page(compiled), story_page(EVIL, EVIL, blocks)):
        page = Page(text)  # a script that ends early would leave elements in the wrong order
        assert len(page.scripts) == 2
        assert not page.all("img")
        assert escape(EVIL) in text
        assert json.dumps(EVIL)[1:20] not in page.scripts[0]
        page.data  # noqa: B018  must be JSON


def test_stored_charts_keep_the_numbers(spread, output):
    blocks = [
        part(spread, output, "chart", chart=None, variables=["total"], datasets=[], caption="C"),
        part(spread, output, "chart", chart="chart-1", variables=[], datasets=["slow"]),
        part(spread, output, "chart", chart="chart-2", variables=[], datasets=["base"]),
    ]
    page = Page(story_page("T", "", blocks))
    assert not page.all("img")
    [compare], stacked, [phase] = page.data["charts"]
    assert [s["label"] for s in compare["series"]] == ["Base", "Slow recovery"]
    assert compare["dated"]
    assert compare["x_label"] == "Date"
    assert compare["x"][0][:3] == ["2020-03-01", "2020-03-01T12:00", "2020-03-02"]
    # Logistic growth from 1 to the number of people, at the rate contacts - recovery.
    t = np.arange(0, 60.1, 0.5)
    exact = sum(k / (1 + (k - 1) * np.exp(-0.2 * t)) for k in (1000, 500))
    assert compare["series"][0]["y"] == pytest.approx(exact, rel=1e-5)
    assert [p["kind"] for p in stacked] == ["stacked"]
    assert len(stacked[0]["series"]) == 2
    assert phase["kind"] == "phase"
    assert not phase["dated"]
    assert "C" in page.text


def test_long_runs_are_reduced(make):
    compiled = make(time={"stop": 20_000}, auxiliaries={"x": "pulse(777, 1)", "y": "time"})
    stored = from_simulations(compiled, [run(compiled)])
    block = part(compiled, stored, "chart", chart=None, variables=["x"], datasets=[])
    text = story_page("T", "", [block])
    [panel] = Page(text).data["charts"][0]
    assert len(panel["x"][0]) == len(panel["series"][0]["y"]) <= MAX_POINTS
    assert max(panel["series"][0]["y"]) == 1  # the pulse survived


def test_other_kinds_of_runs(spread):
    stored = from_sensitivity(spread, run_sensitivity(spread, spread.model.sensitivity["s"]))
    blocks = [
        part(spread, stored, "chart", chart="chart-1", variables=[], datasets=[]),
        part(spread, stored, "chart", chart=None, variables=["total"], datasets=[]),
        part(spread, stored, "chart", chart="influence-1", variables=[], datasets=[]),
    ]
    page = Page(story_page("T", "", blocks))
    [first], [second] = page.data["charts"]
    assert first == second
    assert len(first["bands"]) == 2
    low, high = first["bands"][0]["low"], first["bands"][0]["high"]
    assert all(a <= b for a, b in zip(low, high, strict=True))
    # Bars are pictures: one for each theme, chosen by the reader's system.
    assert len(page.all("img")) == len(page.all("source")) == 1
    assert not Page(story_page("T", "", blocks, "light")).all("source")
    with pytest.raises(ModelError, match="no single curves"):
        story_page("T", "", [part(spread, stored, "numbers", variables=["total"], dataset="base")])


def test_vertical_marks_and_axes_that_are_no_times():
    x = np.array([0.0, 10, 20])
    panel = Panel("", "Time (day)", "y", "line", [Series("a", x, x)], marks=[("Cutoff", 10)])
    panel.calendar = ("2020-03-01", "day")
    stored = _stored_panel(panel)
    assert stored["x"] == [["2020-03-01", "2020-03-11", "2020-03-21"]]
    assert stored["marks"] == [["Cutoff", "2020-03-11"]]
    panel.calendar = None
    stored = _stored_panel(panel)
    assert (stored["dated"], stored["x"], stored["marks"]) == (
        False,
        [[0, 10, 20]],
        [["Cutoff", 10]],
    )


def test_numbers(spread, output):
    block = part(
        spread, output, "numbers", variables=["infected"], dataset="slow", caption="At end"
    )
    page = Page(story_page("T", "", [block]))
    final = output.meta["datasets"][1]["summary"]["infected[north]"]["final"]
    assert "Infected[north]" in page.text
    assert _number(final) in page.text
    assert "person" in page.text


def test_sliders_start_from_the_run(spread):
    time = override_time(spread.model.time, {"stop": 30, "save_step": 1})
    stored = from_simulations(spread, [run(spread, {"contacts": 0.45}, time=time)])
    block = part(
        spread, stored, "sliders", constants=["contacts", "people"], variables=["infected"]
    )
    page = Page(story_page("T", "", [block, block]))
    lab = page.data["labs"][0]
    assert lab["constants"][0] == {
        "id": "contacts", "value": 0.45, "model": 0.3, "low": 0.1, "high": 0.6,
    }  # fmt: skip
    assert lab["options"] == {"start": 0, "stop": 30, "save_step": 1}
    assert lab["charts"][0]["y"] == ["infected[north]", "infected[south]"]
    assert len([a for a in page.all("input") if a["type"] == "range"]) == 6
    assert page.scripts[1].count("const stockflow = (() =>") == 1  # one program for both
    changed = from_simulations(
        spread, [run(spread), run(spread, {"contacts": 0.5}, name="custom", title="Custom")]
    )
    block = part(spread, changed, "sliders", constants=["contacts"], variables=["infected"])
    lab = Page(story_page("T", "", [block])).data["labs"][0]
    assert lab["constants"][0]["value"] == 0.5
    same = from_simulations(spread, [run(spread)])
    page = Page(story_page("T", "", [part(spread, same, "sliders", constants=[], variables=[])]))
    assert page.data["labs"][0]["options"] == {}


def test_sliders_of_a_model_that_cannot_be_translated(make):
    compiled = make(agents={"person": {"count": 10}}, auxiliaries={"x": "person.count"})
    stored = from_simulations(compiled, [run(compiled)])
    block = part(compiled, stored, "sliders", constants=[], variables=["x"])
    page = Page(story_page("T", "", [block]))
    assert "cannot run inside a page" in page.text
    assert page.data["labs"] == []
    assert page.data["charts"][0][0]["series"][0]["y"][-1] == 10


def test_map(spread, output):
    page = Page(story_page("T", "", [part(spread, output, "map", map="m", dataset="base")]))
    [shown] = page.data["maps"]
    series = shown["result"]["series"]
    assert series["people[south]"] == [500] * len(shown["result"]["time"])  # a constant
    last = output.meta["datasets"][0]["summary"]["infected[north]"]["final"]
    assert series["infected[north]"][-1] == pytest.approx(last, rel=1e-6)
    assert shown["result"]["dates"][-1] == "2020-04-30"
    assert "travel[north,south]" in series


@pytest.mark.parametrize(
    ("kind", "block", "message"),
    [
        ("poem", {}, "unknown kind"),
        ("chart", {"chart": "chart-9", "variables": []}, "no chart 'chart-9'"),
        ("chart", {"chart": None, "variables": ["q"]}, "unknown variable 'q'"),
        ("chart", {"chart": None, "variables": []}, "at least one variable"),
        ("chart", {"chart": "chart-1", "datasets": ["q"]}, "unknown dataset"),
        ("numbers", {"variables": ["total"], "dataset": "q"}, "unknown dataset"),
        ("map", {"map": "q", "dataset": "base"}, "unknown map"),
        ("sliders", {"constants": ["q"], "variables": ["total"]}, "unknown variable 'q'"),
    ],
)
def test_wrong_blocks_name_their_place(spread, output, kind, block, message):
    text = part(None, None, "text", markdown="x")
    with pytest.raises(ModelError, match=message) as caught:
        story_page("T", "", [text, part(spread, output, kind, **block)])
    assert caught.value.issues[0].path.startswith("blocks.1")


def test_missing_run():
    page = Page(story_page("T", "", [part(None, None, "chart", chart="chart-1")]))
    assert "no longer available" in page.text


def test_stored_output_survives_a_folder(spread, output, tmp_path):
    loaded = RunOutput.load(output.save(tmp_path))
    block = {"chart": "chart-1", "variables": [], "datasets": []}
    texts = [story_page("T", "", [part(spread, o, "chart", **block)]) for o in (output, loaded)]
    assert texts[0] == texts[1]


def test_palette_is_that_of_the_charts():
    style = files("stockflow").joinpath("assets/page.css").read_text(encoding="utf-8")
    for index in range(8):
        light, dark = (THEMES[t].series[index] for t in ("light", "dark"))
        assert f"--s{index}: light-dark({light}, {dark});" in style


def test_slider_ranges():
    assert _slider_range([0, 1, 0.1], [5]) == [0, 1, 0.1]
    assert _slider_range([0, 50], [5]) == [0, 50, 0.1]
    assert _slider_range(None, [3]) == [0, 10, 0.1]
    assert _slider_range(None, [0]) == [0, 1, 0.01]
    assert _slider_range(None, [-4]) == [-10, 0, 0.1]
    assert _slider_range(None, [-4, 40]) == [-10, 100, 1]
    assert [_nice(v) for v in (0.12, 1, 2.1, 70)] == [0.2, 1, 5, 100]


def test_numbers_are_readable():
    cases = {0: "0", 1234.5: "1,234", 0.012345: "0.01235", -2: "−2", 1e20: "1e20", 3e-7: "3e−7"}
    assert {k: _number(k) for k in cases} == cases
    assert _number(float("nan")) == "–"


# -- diagram -------------------------------------------------------------------------------


def test_diagrams_of_all_examples(examples):
    for path in [p for p in sorted(examples.iterdir()) if p.suffix != ".md"]:
        graph = build_graph(compile_model(load(path)))
        drawing = Page(diagram(graph, "Title"))
        assert drawing.all("svg")[0]["aria-label"] == "Title"
        numbers = re.findall(r"nan|inf\b", " ".join(a.get("d", "") for a in drawing.all("path")))
        assert not numbers
        for node in graph.nodes:
            assert node.label.split()[0][:15] in drawing.text


def test_diagram_places(make):
    compiled = make(
        constants={"rate": 0.1},
        stocks={
            "a": {"initial": 9, "outflows": ["move"]},
            "b": {"inflows": ["move"], "outflows": ["leave"]},
        },
        flows={"move": "a * rate", "leave": "b * rate"},
        layout={"a": [100, 50]},
    )
    drawing = Page(diagram(build_graph(compiled), "T"))
    stocks = [a for a in drawing.all("rect") if a["class"] == "shape"]
    left, right = ((float(a["x"]) + 64, float(a["y"]) + 31) for a in stocks)
    assert left == (100, 50)  # as the author placed it
    assert right == (440, 50)  # one flow further along the chain
    assert sum(a["class"] == "pipe" for a in drawing.all("path")) == 4  # one ends in a cloud
    signs = "".join(re.findall(r"[+−]", drawing.text))
    assert signs == "++++"


# -- Markdown ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("# A\n## B ##\n###### C", "<h2>A</h2><h3>B</h3><h6>C</h6>"),
        ("a\nb\n\nc", "<p>a\nb</p><p>c</p>"),
        ("a  \nb\\\nc", "<p>a  <br>\nb<br>\nc</p>"),
        ("*a* _b_ **c** __d__", "<p><em>a</em> <em>b</em> <strong>c</strong> "
         "<strong>d</strong></p>"),
        ("***a***", "<p><strong><em>a</em></strong></p>"),
        ("**a *b* c**", "<p><strong>a <em>b</em> c</strong></p>"),
        ("net_flow_rate 2 * 3 * 4 *open", "<p>net_flow_rate 2 * 3 * 4 *open</p>"),
        (r"\*a\* \<b\> \q", "<p>*a* &lt;b&gt; \\q</p>"),
        ("`a < *b*` ``x`y``  `open", "<p><code>a &lt; *b*</code> <code>x`y</code>  `open</p>"),
        ("```py\n<a>\n\n# b\n```\nc", "<pre><code>&lt;a&gt;\n\n# b</code></pre><p>c</p>"),
        ("- a\n- b", "<ul><li>a</li><li>b</li></ul>"),
        ("- a\n  - b\n- c", "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>"),
        ("3. a\n4. b\n\ntext", '<ol start="3"><li>a</li><li>b</li></ol><p>text</p>'),
        ("- a\n\n- b", "<ul><li><p>a</p></li><li><p>b</p></li></ul>"),
        ("- a\n1. b", "<ul><li>a</li></ul><ol><li>b</li></ol>"),
        ("> a\n> - b", "<blockquote><p>a</p><ul><li>b</li></ul></blockquote>"),
        ("a\n\n---\n* * *", "<p>a</p><hr><hr>"),
        (
            "[a *b*](https://e.org/x_(y)?a=1&b=2 \"t\")",
            '<p><a href="https://e.org/x_(y)?a=1&amp;b=2" rel="noopener noreferrer" title="t">'
            "a <em>b</em></a></p>",
        ),
        ("[m](mailto:a@e.org)", '<p><a href="mailto:a@e.org" rel="noopener noreferrer">m</a></p>'),
        ("<https://e.org>",
         '<p><a href="https://e.org" rel="noopener noreferrer">https://e.org</a></p>'),
        ("![plot](https://e.org/a.png)",
         '<p><a href="https://e.org/a.png" rel="noopener noreferrer">plot</a></p>'),
        ("a <b>c</b> & d", "<p>a &lt;b&gt;c&lt;/b&gt; &amp; d</p>"),
        ("", ""),
    ],
)  # fmt: skip
def test_markdown(text, expected):
    assert markdown(text) == expected


def test_markdown_table():
    found = markdown("| A | B |\n|---|--:|\n| x \\| y | **2** |\n| only |\n\nend")
    assert found == (
        '<div class="scroll"><table><thead><tr><th>A</th><th class="right">B</th></tr></thead>'
        '<tbody><tr><td>x | y</td><td class="right"><strong>2</strong></td></tr>'
        '<tr><td>only</td><td class="right"></td></tr></tbody></table></div><p>end</p>'
    )


@pytest.mark.parametrize(
    "address",
    ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "//e.org", "/a",
     "vbscript:x", "&#106;avascript:x", "file:///etc", "java\u0001script:x", "\\javascript:x"],
)  # fmt: skip
def test_markdown_drops_other_links(address):
    found = Page(markdown(f"[label]({address}) <{address}>"))
    assert not found.all("a")
    assert "label" in found.text


@pytest.mark.parametrize(
    "piece",
    ["**a ", "`" * 3 + "a`", "[a](", "[", "> ", "- ", "*", "\n", "|a", "a\n\n- ", "_a_*", "\\",
     "<", "![x]("],
)  # fmt: skip
def test_markdown_survives_hostile_text(piece):
    """Quadratic time would take minutes here."""
    Page(markdown(piece * 30_000))
    nested = "\n".join("  " * i + "- x" for i in range(300)) + "\n" + ">" * 5000
    Page(markdown(nested))
