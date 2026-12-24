"""Models and stories as one HTML file that needs no server and no network.

The model travels as the JavaScript program of :mod:`stockflow.exporters`, so sliders really
simulate. Python writes all texts and controls; ``assets/page.js`` runs the model and draws.
A strict content policy allows only the scripts and styles of the page itself, by their hashes.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from html import escape
from importlib.resources import files
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from .compiler import CompiledModel
from .dates import labels as date_labels
from .errors import Issue, ModelError
from .exporters import export_model
from .expressions import base_name
from .graph import CausalGraph, build_graph
from .results import (
    RunOutput,
    chart_specs,
    expand_names,
    map_specs,
    select_points,
    variable_info,
)

if TYPE_CHECKING:
    from .charts import Figure, Panel

Theme = Literal["light", "dark"]
MAX_POINTS = 800  # of a stored series in a story
MAX_MOMENTS = 200  # of a stored map
DRAWN = {"line", "area", "stacked", "phase"}  # panels that page.js draws; others become images


@dataclass
class StoryPart:
    """A block of a story with what it shows."""

    block: dict[str, Any]  # as in the contract of the API
    compiled: CompiledModel | None = None  # the model as it was executed
    output: RunOutput | None = None


@dataclass
class _Page:
    """What the script of the page needs, collected while the HTML is written."""

    theme: Theme | None
    programs: list[str] = field(default_factory=list)
    labs: list[dict[str, Any]] = field(default_factory=list)
    charts: list[list[dict[str, Any]]] = field(default_factory=list)
    maps: list[dict[str, Any]] = field(default_factory=list)
    count: int = 0

    def id(self) -> str:
        self.count += 1
        return f"part-{self.count}"

    def program(self, compiled: CompiledModel) -> int:
        text = export_model(compiled, "javascript")
        if text not in self.programs:
            self.programs.append(text)
        return self.programs.index(text)

    def html(self, title: str, description: str, body: str, kind: str = "") -> str:
        def asset(name: str) -> str:
            return files("stockflow").joinpath(f"assets/{name}").read_text(encoding="utf-8")

        def digest(text: str) -> str:
            code = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
            return f"'sha256-{code}'"

        # In functions, so that a worker can receive the text of a program.
        programs = "".join(f"function () {{\n{p}return stockflow;\n}},\n" for p in self.programs)
        script = (
            f'(() => {{\n"use strict";\nconst programs = [{programs}];\n{asset("page.js")}}})();'
        )
        style = asset("page.css")
        shown = {"labs": self.labs, "charts": self.charts, "maps": self.maps}
        content = json.dumps(shown, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
        policy = (
            f"default-src 'none'; script-src {digest(script)}; style-src {digest(style)}; "
            "img-src data:; worker-src blob:; base-uri 'none'; form-action 'none'"
        )
        theme = f' data-theme="{self.theme}"' if self.theme else ""
        lead = f"\n<p>{escape(description)}</p>" if description.strip() else ""
        return f"""<!doctype html>
<html lang="en"{theme}>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Stockflow">
<title>{escape(title)}</title>
<link rel="icon" href="data:,">
<style>{style}</style>
</head>
<body{f' class="{kind}"' if kind else ""}>
<header>
<h1>{escape(title)}</h1>{lead}
</header>
<main>
<noscript><p class="card">This page needs JavaScript to simulate and draw.</p></noscript>
{body}
</main>
<footer>Made with Stockflow. The page works offline: models run in your browser.</footer>
<script type="application/json" id="page-data">{content}</script>
<script>{script}</script>
</body>
</html>
"""


# -- pages ---------------------------------------------------------------------------------


def model_page(compiled: CompiledModel, theme: Theme | None = None) -> str:
    """A model with sliders, scenarios and its charts. ``theme=None`` follows the reader's system.

    Raises :class:`ModelError` for models that JavaScript cannot run: agents and processes.
    """
    model = compiled.model
    page = _Page(theme)
    set_by_scenarios = {name for s in model.scenarios.values() for name in s.set}
    main: list[str] = []
    more: list[str] = []
    for name in compiled.constants:
        ranged = model.constants[base_name(name)].range is not None
        (main if ranged or name in set_by_scenarios else more).append(name)
    charts = chart_specs(compiled)
    for chart in charts:
        chart["y"] = expand_names(chart["y"], compiled.outputs)
        if chart["x"] != "time":
            chart["x"] = expand_names([chart["x"]], compiled.outputs)[0]
    body = _lab(page, compiled, main, more, charts, scenarios=True, maps=map_specs(compiled))
    return page.html(model.display_title, model.description, body)


def story_page(
    title: str, description: str, blocks: Sequence[StoryPart], theme: Theme | None = None
) -> str:
    """A story: texts, charts of finished runs, live sliders, maps and diagrams in one column."""
    page = _Page(theme)
    write: dict[str, Callable[[_Page, StoryPart], str]] = {
        "text": lambda _, part: f'<div class="prose">{markdown(part.block["markdown"])}</div>',
        "chart": _chart_block,
        "numbers": _numbers_block,
        "sliders": _sliders_block,
        "map": _map_block,
        "diagram": _diagram_block,
    }
    parts = []
    for index, part in enumerate(blocks):
        kind = part.block.get("kind")
        if kind not in write:
            message = f"unknown kind '{kind}': use {', '.join(write)}"
            raise ModelError([Issue(f"blocks.{index}", message)])
        needs_run = kind in ("chart", "numbers", "map")
        if (needs_run and part.output is None) or (
            kind in ("sliders", "map", "diagram") and part.compiled is None
        ):
            parts.append('<p class="card note">The run of this part is no longer available.</p>')
            continue
        try:
            parts.append(write[kind](page, part))
        except ModelError as error:
            issues = [
                Issue(f"blocks.{index}{f'.{i.path}' if i.path else ''}", i.message)
                for i in error.issues
            ]
            raise ModelError(issues) from error
    return page.html(title, description, "\n".join(parts), "story")


# -- live models ---------------------------------------------------------------------------


def _nice(value: float) -> float:
    """Next 1, 2 or 5 times a power of ten."""
    power = 10.0 ** math.floor(math.log10(value))
    lead = value / power
    step = next(n for n in (1, 2, 5, 10) if lead <= n * (1 + 1e-9))
    return float(f"{step * power:.3g}")


def _slider_range(given: Sequence[float] | None, values: Iterable[float]) -> list[float]:
    """Minimum, maximum and step. Without a range in the model: from zero to about twice."""
    if given is not None and given[1] > given[0]:
        low, high = given[0], given[1]
        step = given[2] if len(given) > 2 and given[2] > 0 else 0.0
    else:
        known = [v for v in values if v]
        high = _nice(2 * max([v for v in known if v > 0], default=0.0) or 1) if known else 1.0
        low = -_nice(-2 * min(known)) if known and min(known) < 0 else 0.0
        high = 0.0 if known and max(known) < 0 else high
        step = 0.0
    if not step:
        step = float(f"{10.0 ** math.floor(math.log10((high - low) / 100) + 1e-9):.3g}")
    return [low, high, step]


def _number(value: float) -> str:
    """Four significant digits with thousands separators, exponents only at the extremes."""
    if not math.isfinite(value):
        return "–"
    size = abs(value)
    if size != 0 and (size >= 1e15 or size < 1e-4):
        mantissa, exponent = f"{value:.2e}".split("e")
        return f"{float(mantissa):g}e{int(exponent)}".replace("-", "−")
    digits = 0 if size == 0 else max(0, 3 - math.floor(math.log10(size)))
    text = f"{value:,.{digits}f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text).replace("-", "−")


def _unit(unit: str) -> str:
    return f' <span class="unit">({escape(unit)})</span>' if unit.strip() else ""


def _lab(
    page: _Page,
    compiled: CompiledModel,
    main: Sequence[str],
    more: Sequence[str],
    charts: Sequence[Mapping[str, Any]],
    *,
    scenarios: bool = False,
    maps: Sequence[dict[str, Any]] = (),
    values: Mapping[str, float] | None = None,
    options: Mapping[str, float] | None = None,
) -> str:
    """Controls and charts of a model that runs in the page."""
    model, span = compiled.model, compiled.model.time
    base = compiled.constants
    start = {**base, **{k: v for k, v in (values or {}).items() if k in base}}
    sets = [s.set for s in model.scenarios.values()] if scenarios else []
    described = {i["id"]: i for i in variable_info(model, base)}
    lab_id, constants, controls = page.id(), [], {}
    for name in base:
        item, info = model.constants[base_name(name)], described[name]
        candidates = [start[name], *(s[name] for s in sets if name in s)]
        low, high, step = _slider_range(item.range, candidates)
        low, high = min(low, *candidates), max(high, *candidates)
        constants.append(
            {"id": name, "value": start[name], "model": base[name], "low": low, "high": high}
        )
        key = f"{lab_id}-{len(constants)}"
        note = f' aria-describedby="{key}-doc"' if item.doc.strip() else ""
        slider = (
            f'<input type="range" aria-labelledby="{key}-label"{note} '
            f'min="{low!r}" max="{high!r}" step="{step!r}" value="{start[name]!r}">'
        )
        controls[name] = (
            f'<div class="control" data-constant="{escape(name)}">'
            f'<label id="{key}-label" for="{key}">{escape(info["label"])}{_unit(item.unit)}</label>'
            f'<input type="number" id="{key}" step="any" value="{start[name]!r}"{note}>'
            + (slider if name in main else "")
            + (f'<p class="doc" id="{key}-doc">{escape(item.doc)}</p>' if note else "")
            + "</div>"
        )
    page.labs.append(
        {
            "program": page.program(compiled),
            "name": model.name,
            "time": f"Time ({span.unit})" if span.unit.strip() else "Time",
            "variables": [
                {k: v[k] for k in ("id", "label", "unit")}
                for v in variable_info(model, compiled.outputs)
            ],
            "constants": constants,
            "scenarios": [
                {"description": s.description, "set": list(s.set.items())}
                for s in (model.scenarios.values() if scenarios else ())
            ],
            "charts": [{k: c[k] for k in ("kind", "x", "y")} for c in charts],
            "maps": [_page_map(compiled, m) for m in maps],
            "options": dict(options or {}),
        }
    )
    out = [f'<div class="lab{" wide" if len(charts) + len(maps) > 1 else ""}" ']
    out[0] += f'data-lab="{len(page.labs) - 1}">'
    out.append('<section class="controls card" aria-label="Controls">')
    if sets:
        out.append('<div><fieldset class="buttons"><legend>Scenarios</legend>')
        titles = ["Base", *(s.title or n for n, s in model.scenarios.items())]
        out += [
            f'<button type="button" data-scenario="{i}" aria-pressed="false">{escape(t)}</button>'
            for i, t in enumerate(titles, -1)
        ]
        out.append('</fieldset><p class="doc about" aria-live="polite"></p></div>')
    if main:
        out += ["<h2>Assumptions</h2>", *(controls[n] for n in main)]
    if more:
        out.append(f'<details class="more"{"" if main else " open"}>')
        out.append(f"<summary>{'More constants' if main else 'Constants'}</summary>")
        out += [*(controls[n] for n in more), "</details>"]
    out += [
        '<div class="buttons"><button type="button" data-action="reset">Reset</button>',
        '<button type="button" data-action="download">Download data (CSV)</button></div>',
        '<p class="status" role="status"></p>',
        "</section>",
        '<div class="views">',
    ]
    for index, chart in enumerate(charts):
        out.append(_figure(page.id(), chart["title"], f'data-chart="{index}"'))
    for index, place in enumerate(maps):
        out.append(_map_figure(page.id(), place["title"], f'data-map="{index}"'))
    return "\n".join([*out, "</div>", "</div>"])


def _caption(text: str) -> str:
    return f"<figcaption>{escape(text)}</figcaption>" if text.strip() else ""


def _figure(key: str, title: str, link: str, caption: str = "", name: str = "") -> str:
    head = f"<h3>{escape(title)}</h3>" if title.strip() else ""
    return (
        f'<figure class="card" id="{key}" {link} data-name="{escape(title or name or "Chart")}">'
        f'{head}<div class="plots"></div><details class="values"><summary>Table</summary>'
        f'<div class="table"></div></details>{_caption(caption)}</figure>'
    )


def _map_figure(key: str, title: str, link: str, caption: str = "") -> str:
    return (
        f'<figure class="card" id="{key}" {link} data-name="{escape(title)}">'
        f'<h3>{escape(title)}</h3><div class="map"></div>{_caption(caption)}</figure>'
    )


def _page_map(compiled: CompiledModel, spec: Mapping[str, Any]) -> dict[str, Any]:
    items = compiled.model.variables()

    def label(name: str) -> str:
        return items[name][1].label or name.replace("_", " ")

    size = spec["size"]
    return {
        **spec,
        "color_label": label(spec["color"]),
        "size_label": label(size) if size else "",
        "size_unit": items[size][1].unit if size else "",
        "time_unit": compiled.model.time.unit,
    }


# -- blocks of a story ---------------------------------------------------------------------


def _short(values: Any) -> list[float | None]:
    """Seven digits are more than a chart can show and keep the file small."""
    numbers = np.asarray(values, dtype=float)
    return [float(f"{v:.7g}") if math.isfinite(v) else None for v in numbers.tolist()]


def _series_output(output: RunOutput, spec: Mapping[str, Any], names: Sequence[str]) -> RunOutput:
    """The curves of any kind of run, as if they were scenarios, with a single chart."""
    datasets = output.meta["datasets"]
    if names:
        if unknown := [n for n in names if n not in {d["name"] for d in datasets}]:
            raise ModelError([Issue("datasets", f"unknown dataset '{unknown[0]}'")])
        datasets = [d for d in datasets if d["name"] in names]
    shown = {"kind": "simulate", "charts": [dict(spec)], "maps": [], "datasets": datasets}
    meta = {**output.meta, **shown}
    return RunOutput(meta, {"series": output.tables["series"]})


def _chart_block(page: _Page, part: StoryPart) -> str:
    from .charts import build_figures

    output, block = part.output, part.block
    assert output is not None
    chosen, names = block.get("chart"), list(block.get("variables") or [])
    specs = {c["id"]: c for c in output.meta["charts"]}
    figures: list[Figure]
    if "series" in output.tables and (chosen is None or chosen in specs):
        info = {v["id"]: v for v in output.meta["variables"]}
        shown = expand_names(names, info)
        if chosen is None and not shown:
            raise ModelError([Issue("variables", "choose a chart or at least one variable")])
        title = info[shown[0]]["label"].capitalize() if len(shown) == 1 else ""
        free = {"id": "chosen", "title": title, "kind": "line", "x": "time", "y": shown}
        spec = free if chosen is None else specs[chosen]
        figures = build_figures(_series_output(output, spec, block.get("datasets") or []))
    else:
        figures = build_figures(output)
        if chosen is None:
            # Runs without single curves show the range of each variable.
            order = list(dict.fromkeys(output.tables["bands"]["output"])) if names else []
            ids = {f"chart-{order.index(n) + 1}" for n in expand_names(names, order)}
            figures = [f for f in figures if f.id in ids]
        else:
            figures = [f for f in figures if f.id == chosen]
    if not figures:
        raise ModelError([Issue("chart", f"this run has no chart '{chosen or ', '.join(names)}'")])
    caption = str(block.get("caption") or "")
    return "\n".join(_stored_figure(page, f, caption if f is figures[-1] else "") for f in figures)


def _stored_figure(page: _Page, figure: Figure, caption: str) -> str:
    if any(p.kind not in DRAWN for p in figure.panels):
        return _image(page, figure, caption)
    page.charts.append([_stored_panel(p) for p in figure.panels])
    link = f'data-static-chart="{len(page.charts) - 1}"'
    first = figure.panels[0]
    return _figure(page.id(), figure.title, link, caption, first.y_label)


def _stored_panel(panel: Panel) -> dict[str, Any]:
    axes: list[Any] = []
    known: list[np.ndarray] = []

    def place(x: np.ndarray, keep: np.ndarray) -> int:
        chosen = np.asarray(x, dtype=float)[keep]
        for index, other in enumerate(known):
            if np.array_equal(other, chosen):
                return index
        known.append(chosen)
        dates = date_labels(chosen, *panel.calendar) if panel.calendar else None
        axes.append(dates or _short(chosen))
        return len(axes) - 1

    lines = [s for s in panel.series if not s.points]
    columns = [np.asarray(s.y, dtype=float) for s in lines]
    columns += [np.asarray(s.x, dtype=float) for s in lines if panel.kind == "phase"]
    columns += [np.asarray(v, dtype=float) for b in panel.bands for v in (b[1], b[2])]
    size = len(columns[0]) if columns else 0
    same = [np.nan_to_num(c) for c in columns if len(c) == size]
    rows = select_points(np.stack(same, axis=1), MAX_POINTS) if same else np.arange(0)

    def kept(values: np.ndarray, points: bool = False) -> np.ndarray:
        if not points and len(values) == size:
            return rows
        return np.arange(len(values))

    series = [
        {
            "label": s.label,
            "x": place(s.x, kept(s.x, s.points)),
            "y": _short(np.asarray(s.y, dtype=float)[kept(s.y, s.points)]),
            "color": s.color % 8,
            "points": s.points,
        }
        for s in panel.series
    ]
    bands = [
        {
            "label": label,
            "x": place(lines[0].x, rows),
            "low": _short(low[rows]),
            "high": _short(high[rows]),
            "alpha": alpha,
        }
        for label, low, high, alpha in panel.bands
    ]
    dated = bool(axes) and all(a and isinstance(a[0], str) for a in axes)
    if not dated:
        axes = [_short(x) for x in known]
    moments = [float(value) for _, value in panel.marks]
    places = date_labels(moments, *panel.calendar) if dated and panel.calendar else moments
    return {
        "title": panel.title,
        "kind": panel.kind,
        "x_label": "Date" if dated else panel.x_label,
        "y_label": panel.y_label,
        "dated": dated,
        "x": axes,
        "series": series,
        "bands": bands,
        "references": [[label, value] for label, value in panel.references],
        "marks": [[m[0], at] for m, at in zip(panel.marks, places or [], strict=False)],
        "note": panel.note,
    }


def _image(page: _Page, figure: Figure, caption: str) -> str:
    """Bars, histograms and tables do not change with a slider: pictures of the engine do."""
    from .charts import render

    def picture(theme: Theme) -> str:
        data = base64.b64encode(render(figure, "svg", theme)).decode()
        return f"data:image/svg+xml;base64,{data}"

    source = ""
    if page.theme is None:
        media = "screen and (prefers-color-scheme: dark)"
        source = f'<source media="{media}" srcset="{picture("dark")}">'
    alt = escape(figure.title)
    image = f'<img src="{picture(page.theme or "light")}" alt="{alt}">'
    return f'<figure class="card"><picture>{source}{image}</picture>{_caption(caption)}</figure>'


def _dataset(output: RunOutput, name: str | None) -> dict[str, Any]:
    datasets: list[dict[str, Any]] = output.meta.get("datasets") or []
    if not datasets:
        raise ModelError([Issue("dataset", "this kind of run has no single curves to show")])
    if not name:
        return datasets[0]
    found = next((d for d in datasets if d["name"] == name), None)
    if found is None:
        raise ModelError([Issue("dataset", f"unknown dataset '{name}'")])
    return found


def _numbers_block(page: _Page, part: StoryPart) -> str:
    output, block = part.output, part.block
    assert output is not None
    dataset = _dataset(output, block.get("dataset"))
    info = {v["id"]: v for v in output.meta["variables"]}
    rows = [
        f"<div><dt>{escape(info[n]['label'])}</dt>"
        f"<dd>{_number(dataset['summary'][n]['final'])} <small>{escape(info[n]['unit'])}</small>"
        "</dd></div>"
        for n in expand_names(block["variables"], info)
    ]
    caption = _caption(str(block.get("caption") or ""))
    return f'<figure class="card"><dl class="numbers">{"".join(rows)}</dl>{caption}</figure>'


def _sliders_block(page: _Page, part: StoryPart) -> str:
    compiled, output, block = part.compiled, part.output, part.block
    assert compiled is not None
    caption = str(block.get("caption") or "")
    if compiled.model.agents or compiled.model.processes:
        note = "This model has agents or processes, which cannot run inside a page. "
        note += "The curves are those of the stored run."
        text = f"{caption}\n{note}".strip()
        stored: dict[str, Any] = {
            **block,
            "kind": "chart",
            "chart": None,
            "datasets": [],
            "caption": text,
        }
        if output is None:
            return f'<p class="card note">{note.split(". ")[0]}.</p>'
        return _chart_block(page, replace(part, block=stored))
    main = expand_names(block["constants"], compiled.constants)
    shown_ids = expand_names(block["variables"], compiled.outputs)
    chart = {"title": "", "kind": "line", "x": "time", "y": shown_ids}
    values: dict[str, float] = {}
    options: dict[str, float] = {}
    if output is not None and output.meta.get("datasets"):
        # Constants that were changed for the run are in the scenario "custom".
        names = [d["name"] for d in output.meta["datasets"]]
        dataset = _dataset(output, "custom" if "custom" in names else None)
        values = dataset["parameters"]
        options = _stored_time(compiled, output, dataset["name"])
    lab = _lab(page, compiled, main, [], [chart], values=values, options=options)
    return f"<div>{lab}{f'<p class="note">{escape(caption)}</p>' if caption.strip() else ''}</div>"


def _stored_time(compiled: CompiledModel, output: RunOutput, dataset: str) -> dict[str, float]:
    """Time settings of the run where they differ from the model, as far as the results tell."""
    table, span = output.tables["series"], compiled.model.time
    times = table.loc[table["scenario"] == dataset, "time"].to_numpy(dtype=float)
    if len(times) < 2:
        return {}
    every = (times[-1] - times[0]) / (len(times) - 1)
    ratio = every / span.step
    if round(ratio) < 1 or abs(ratio - round(ratio)) > 1e-6 * ratio:
        return {}  # the run had another step, which is not stored
    given = {"start": span.start, "stop": span.stop, "save_step": span.save_every * span.step}
    found = {"start": float(times[0]), "stop": float(times[-1]), "save_step": float(every)}
    if all(
        math.isclose(given[k], found[k], abs_tol=1e-9 * span.step) for k in ("start", "save_step")
    ):
        # The last step is not saved when save_step does not divide the run.
        whole = span.start + span.steps // span.save_every * given["save_step"]
        if math.isclose(whole, found["stop"], rel_tol=1e-9, abs_tol=1e-9 * span.step):
            return {}
    return found


def _map_block(page: _Page, part: StoryPart) -> str:
    compiled, output, block = part.compiled, part.output, part.block
    assert compiled is not None
    assert output is not None
    spec = next((m for m in map_specs(compiled) if m["id"] == block["map"]), None)
    if spec is None:
        raise ModelError([Issue("map", f"unknown map '{block['map']}'")])
    dataset = _dataset(output, block.get("dataset"))
    table = output.tables["series"]
    frame = table[table["scenario"] == dataset["name"]]
    wanted = [i for p in spec["places"] for i in (p["color"], p["size"]) if i]
    wanted += [f["variable"] for f in spec["flows"]]
    ids = list(dict.fromkeys(wanted))
    # Evenly spaced, because the slider moves through them.
    count = min(MAX_MOMENTS, len(frame))
    rows = np.unique(np.linspace(0, len(frame) - 1, count).round().astype(int))
    times = frame["time"].to_numpy(dtype=float)[rows]
    span, constants = compiled.model.time, dataset["parameters"]
    result = {
        "time": _short(times),
        "dates": date_labels(times, span.origin, span.unit) if span.origin else None,
        "series": {
            # Constants, such as the population of a region, are not among the curves.
            i: _short(frame[i].to_numpy()[rows] if i in frame else [constants[i]] * len(rows))
            for i in ids
        },
    }
    page.maps.append({"spec": _page_map(compiled, spec), "result": result})
    link = f'data-static-map="{len(page.maps) - 1}"'
    return _map_figure(page.id(), spec["title"], link, str(block.get("caption") or ""))


def _diagram_block(page: _Page, part: StoryPart) -> str:
    assert part.compiled is not None
    title = f"Stocks and flows of {part.compiled.model.display_title}"
    drawing = diagram(build_graph(part.compiled), title)
    caption = _caption(str(part.block.get("caption") or ""))
    return f'<figure class="card diagram">{drawing}{caption}</figure>'


# -- diagram -------------------------------------------------------------------------------

_COLUMN, _LANE, _CLOUD_REACH, _LINK = 170.0, 130.0, 112.0, 105.0


@dataclass(slots=True)
class _Box:
    """A symbol with its centre and size, as in the diagram of the application."""

    id: str
    kind: str
    lines: list[str]
    x: float = 0.0
    y: float = 0.0
    width: float = 40.0
    height: float = 28.0


def _wrap(text: str, width: int = 18) -> list[str]:
    lines = [""]
    for word in text.split():
        if lines[-1] and len(lines[-1]) + 1 + len(word) > width:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    short = [line if len(line) <= width + 4 else f"{line[: width + 3]}…" for line in lines]
    return short if len(short) <= 3 else [*short[:2], f"{short[2][:width]}…"]


def _box(name: str, kind: str, label: str) -> _Box:
    lines = _wrap(label)
    if kind == "stock":
        return _Box(name, kind, lines, width=128, height=62)
    longest = max(len(line) for line in lines)
    height = 28 + len(lines) * 28 if kind == "flow" else 24 + len(lines) * 14
    return _Box(name, kind, lines, width=max(34.0, longest * 6.4 + 8), height=height)


def _place(graph: CausalGraph) -> tuple[dict[str, _Box], list[tuple[str, str, bool]]]:
    """Boxes with positions, and pipes ``(flow, end, fills)``. Positions of the model are kept."""
    boxes = {n.id: _box(n.id, n.kind, n.label) for n in graph.nodes}
    fixed = set()
    for node in graph.nodes:
        if node.x is not None and node.y is not None:
            boxes[node.id].x, boxes[node.id].y = node.x, node.y
            fixed.add(node.id)
    pipes = []
    for edge in graph.edges:
        if edge.type == "flow":
            fills = boxes[edge.source].kind == "flow"
            flow, end = (edge.source, edge.target) if fills else (edge.target, edge.source)
            pipes.append((flow, end, fills))
    for flow in dict.fromkeys(p[0] for p in pipes):
        for fills in (True, False):
            if not any(p[0] == flow and p[2] == fills for p in pipes):
                cloud = f"cloud {'in' if fills else 'out'} {flow}"
                boxes[cloud] = _Box(cloud, "cloud", [])
                pipes.append((flow, cloud, fills))

    # Material runs from left to right: source, flow, stock, flow, sink.
    after: dict[str, list[str]] = {}
    for flow, end, fills in pipes:
        a, b = (flow, end) if fills else (end, flow)
        after.setdefault(a, []).append(b)
        after.setdefault(b, [])
    chain = {**after, **{n.id: [] for n in graph.nodes if n.kind == "stock" and n.id not in after}}
    if not fixed & chain.keys():
        _place_chains(boxes, chain)
    else:
        _place_beside(boxes, chain, fixed)
    settled = fixed | chain.keys()
    _place_others(graph, boxes, pipes, settled)
    return boxes, pipes


def _place_chains(boxes: dict[str, _Box], after: Mapping[str, list[str]]) -> None:
    neighbours: dict[str, set[str]] = {n: set(t) for n, t in after.items()}
    for name, targets in after.items():
        for target in targets:
            neighbours[target].add(name)
    seen: set[str] = set()
    bottom = 0.0
    for first in after:
        if first in seen:
            continue
        group, stack = [], [first]
        seen.add(first)
        while stack:
            name = stack.pop()
            group.append(name)
            for other in sorted(neighbours[name] - seen):
                seen.add(other)
                stack.append(other)
        rank = dict.fromkeys(group, 0)
        # Longest path; a cycle of material stops moving after as many passes as there are nodes.
        for _ in range(min(len(group), 60)):
            moved = False
            for name in group:
                for target in after[name]:
                    if rank[target] <= rank[name] < len(group):
                        rank[target], moved = rank[name] + 1, True
            if not moved:
                break
        entered = {t for n in group for t in after[n]}
        for name in group:
            if name not in entered and after[name]:
                rank[name] = min(rank[t] for t in after[name]) - 1
        columns: dict[int, list[str]] = {}
        for name in group:
            columns.setdefault(rank[name], []).append(name)
        lane = {n: i - (len(c) - 1) / 2 for c in columns.values() for i, n in enumerate(c)}
        for _ in range(6):
            for column in columns.values():
                column.sort(
                    key=lambda n: (
                        sum(lane[o] for o in neighbours[n]) / max(1, len(neighbours[n])),
                        lane[n],
                    )
                )
                lane.update({n: i - (len(column) - 1) / 2 for i, n in enumerate(column)})
        tallest = max(map(len, columns.values()))
        middle = bottom + (tallest - 1) * _LANE / 2
        for position, column in enumerate(columns[k] for k in sorted(columns)):
            for name in column:
                boxes[name].x, boxes[name].y = position * _COLUMN, middle + lane[name] * _LANE
        for name in group:
            if boxes[name].kind == "cloud":
                [flow] = neighbours[name]
                side = -1 if after[name] else 1
                boxes[name].x = boxes[flow].x + side * _CLOUD_REACH
        bottom += (tallest - 1) * _LANE + _LANE + 150


def _place_beside(
    boxes: dict[str, _Box], after: Mapping[str, list[str]], fixed: Iterable[str]
) -> None:
    """Where the author placed a part, the rest of the chain goes next to its neighbours."""
    done = set(fixed)
    waiting = sorted((n for n in after if n not in done), key=lambda n: boxes[n].kind == "cloud")
    while waiting:
        ready = []
        for name in waiting:
            ahead = [t for t in after[name] if t in done]
            behind = [n for n in done if name in after.get(n, [])]
            if ahead or behind:
                ready.append((name, ahead, behind))
        if not ready:  # nothing near it was placed: below everything else
            lowest = max((boxes[n].y for n in done), default=0.0)
            boxes[waiting[0]].x = min((boxes[n].x for n in done), default=0.0)
            boxes[waiting[0]].y = lowest + 1.5 * _LANE
            done.add(waiting.pop(0))
            continue
        name, ahead, behind = ready[0]
        near, box = [boxes[n] for n in (*ahead, *behind)], boxes[name]
        box.x = sum(b.x for b in near) / len(near)
        box.y = sum(b.y for b in near) / len(near)
        if box.kind == "cloud":
            flow = near[0]
            stock = next(
                (boxes[n] for n in done if flow.id in after.get(n, []) or n in after[flow.id]),
                None,
            )
            dx, dy = (flow.x - stock.x, flow.y - stock.y) if stock else (1.0 if behind else -1.0, 0)
            if abs(dx) >= abs(dy):
                box.x += math.copysign(_CLOUD_REACH, dx or (1 if behind else -1))
            else:
                box.y += math.copysign(_CLOUD_REACH, dy)
        elif len(near) == 1:
            box.x += -_COLUMN if ahead else _COLUMN
        done.add(name)
        waiting.remove(name)


def _place_others(
    graph: CausalGraph,
    boxes: dict[str, _Box],
    pipes: Sequence[tuple[str, str, bool]],
    settled: Iterable[str],
) -> None:
    """Variables outside the chains settle near what they influence, without overlaps."""
    placed = set(settled)
    free = [boxes[n.id] for n in graph.nodes if n.id not in placed]
    if not free:
        return
    links = [(boxes[e.source], boxes[e.target]) for e in graph.edges if e.type == "influence"]
    near: dict[str, list[_Box]] = {}
    for a, b in links:
        near.setdefault(a.id, []).append(b)
        near.setdefault(b.id, []).append(a)
    obstacles = [boxes[n] for n in placed]
    for flow, end, _ in pipes:
        route = _route(boxes[flow], boxes[end])
        for (ax, ay), (bx, by) in itertools.pairwise(route):
            obstacles.append(_Box("", "pipe", [], (ax + bx) / 2, (ay + by) / 2, 40, 26))
    pending = list(free)
    for turn in range(len(free)):
        ready = (b for b in pending if any(o.id in placed for o in near.get(b.id, [])))
        box = next(ready, pending[0])
        pending.remove(box)
        anchors = [o for o in near.get(box.id, []) if o.id in placed]
        angle = turn * math.pi * (3 - math.sqrt(5)) - math.pi / 2
        radius = _LINK if len(anchors) == 1 else _LINK * 0.6
        box.x = sum(o.x for o in anchors) / max(1, len(anchors)) + math.cos(angle) * radius
        box.y = sum(o.y for o in anchors) / max(1, len(anchors)) + math.sin(angle) * radius
        placed.add(box.id)
    loose = {b.id for b in free}
    pairs = len(free) * (len(free) + len(obstacles))
    steps = max(20, min(260, 1_500_000 // max(1, pairs)))  # large diagrams must not take minutes
    for step in range(steps):
        heat = 1 - step / steps
        for a, b in links:
            dx, dy = b.x - a.x, b.y - a.y
            distance = math.hypot(dx, dy) or 1.0
            pull = (distance - _LINK) / distance * 0.06 * heat
            if a.id in loose:
                a.x, a.y = a.x + dx * pull, a.y + dy * pull
            if b.id in loose:
                b.x, b.y = b.x - dx * pull, b.y - dy * pull
        for i, box in enumerate(free):
            for other in obstacles:
                _separate(box, other, 1.0)
            for other in free[i + 1 :]:
                _separate(box, other, 0.5)
                _separate(other, box, 0.5)
                dx, dy = other.x - box.x, other.y - box.y
                distance = math.hypot(dx, dy) or 1.0
                if distance < 230:
                    push = (1 - distance / 230) * 5 * heat / distance
                    box.x, box.y = box.x - dx * push, box.y - dy * push
                    other.x, other.y = other.x + dx * push, other.y + dy * push


def _separate(box: _Box, other: _Box, share: float) -> None:
    dx, dy = box.x - other.x, box.y - other.y
    over_x = (box.width + other.width) / 2 + 26 - abs(dx)
    if over_x <= 0:
        return
    over_y = (box.height + other.height) / 2 + 20 - abs(dy)
    if over_y <= 0:
        return
    if over_x < over_y:
        box.x += math.copysign(over_x * share, dx)
    else:
        box.y += math.copysign(over_y * share, dy)


def _route(valve: _Box, box: _Box) -> list[tuple[float, float]]:
    """A pipe from the valve to the edge of a box: straight if possible, else with one bend."""
    dx, dy = valve.x - box.x, valve.y - box.y
    if abs(dy) < box.height / 2 - 6:
        return [(valve.x, valve.y), (box.x + math.copysign(box.width / 2, dx), valve.y)]
    end = box.y + math.copysign(box.height / 2, dy)
    if abs(dx) < box.width / 2 - 6:
        return [(valve.x, valve.y), (valve.x, end)]
    return [(valve.x, valve.y), (box.x, valve.y), (box.x, end)]


def _clip(box: _Box, x: float, y: float, margin: float) -> tuple[float, float]:
    """Where the line from the centre of a box towards a point leaves the box."""
    dx, dy = x - box.x, y - box.y
    scale = min(
        (box.width / 2 + margin) / abs(dx) if dx else math.inf,
        (box.height / 2 + margin) / abs(dy) if dy else math.inf,
        1.0,
    )
    return box.x + dx * scale, box.y + dy * scale


def _head(x: float, y: float, dx: float, dy: float, size: float, name: str) -> str:
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length * size, dy / length * size
    points = f"{x:.1f},{y:.1f} {x - ux - uy * 0.6:.1f},{y - uy + ux * 0.6:.1f} "
    points += f"{x - ux + uy * 0.6:.1f},{y - uy - ux * 0.6:.1f}"
    return f'<polygon class="{name}" points="{points}"/>'


def _text(x: float, y: float, lines: Sequence[str], name: str) -> str:
    rows = [
        f'<tspan x="{x:.1f}" y="{y + i * 14:.1f}">{escape(line)}</tspan>'
        for i, line in enumerate(lines)
    ]
    return f'<text class="{name}">{"".join(rows)}</text>'


def diagram(graph: CausalGraph, title: str) -> str:
    """The stocks-and-flows diagram as an SVG that takes its colours from the page."""
    boxes, pipes = _place(graph)
    if not boxes:
        return '<p class="note">This model has no variables.</p>'
    out = []
    for edge in graph.edges:
        if edge.type != "influence":
            continue
        a, b = boxes[edge.source], boxes[edge.target]
        dx, dy = b.x - a.x, b.y - a.y
        length = math.hypot(dx, dy) or 1.0
        bow = min(34.0, length * 0.16)
        cx, cy = (a.x + b.x) / 2 - dy / length * bow, (a.y + b.y) / 2 + dx / length * bow
        x0, y0 = _clip(a, cx, cy, 3)
        x1, y1 = _clip(b, cx, cy, 5)
        out.append(
            f'<path class="link" d="M{x0:.1f},{y0:.1f}Q{cx:.1f},{cy:.1f} {x1:.1f},{y1:.1f}"/>'
        )
        out.append(_head(x1, y1, x1 - cx, y1 - cy, 8, "arrow"))
        if edge.polarity != "?":
            x = 0.04 * x0 + 0.32 * cx + 0.64 * x1 - dy / length * 9
            y = 0.04 * y0 + 0.32 * cy + 0.64 * y1 + dx / length * 9 + 5
            out.append(_text(x, y, ["+" if edge.polarity == "+" else "−"], "sign"))
    tips = []
    vertical: dict[str, bool] = {}
    for flow, end, fills in pipes:
        route = _route(boxes[flow], boxes[end])
        path = "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in route)
        out.append(f'<path class="pipe" d="{path}"/><path class="inside" d="{path}"/>')
        (ax, ay), (bx, by) = route[-2:]
        if fills:
            tips.append(_head(bx, by, bx - ax, by - ay, 13, "tip-in"))
        (sx, sy), (tx, ty) = route[:2]
        vertical[flow] = vertical.get(flow, True) and abs(ty - sy) > abs(tx - sx)
    out += tips
    for box in boxes.values():
        x, y, half = box.x, box.y, box.height / 2
        match box.kind:
            case "stock":
                shape = f'x="{x - 64:.1f}" width="128"'
                out.append(f'<rect class="shape" {shape} y="{y - 31:.1f}" height="62" rx="4"/>')
                out.append(f'<rect class="level" {shape} y="{y + 12:.1f}" height="18" rx="3"/>')
                out.append(f'<rect fill="none" class="edge" {shape} y="{y - 31:.1f}" height="62"/>')
                first = y - 7 * (len(box.lines) - 1)
                out.append(_text(x, first, box.lines, "stock-name"))
                continue
            case "flow":
                valve = (
                    "M-12,-14H12L-12,14H12z" if vertical.get(box.id) else "M-14,-12V12L14,-12V12z"
                )
                move = f'transform="translate({x:.1f},{y:.1f})"'
                out.append(f'<path class="shape" {move} d="{valve}"/>')
                out.append(_text(x, y + 28, box.lines, "label"))
                continue
            case "cloud":
                move = f'transform="translate({x - 12:.1f},{y - 13:.1f})"'
                cloud = "M7,19a5,5 0 0 1 -.5,-10A6,6 0 0 1 18,9.5 4.8,4.800 0 0 1 17.500,19z"
                out.append(f'<path class="shape" {move} d="{cloud}"/>')
                continue
            case "constant":
                mark = f'<path class="shape" d="M{x:.1f},{y - half:.1f}l9,9l-9,9l-9,-9z"/>'
            case "auxiliary":
                mark = f'<circle class="shape" cx="{x:.1f}" cy="{y - half + 9:.1f}" r="8"/>'
            case _:
                left, top = x - 8, y - half + 1
                mark = f'<rect class="shape" x="{left:.1f}" y="{top:.1f}" width="16" height="16"/>'
        out += [mark, _text(x, y - half + 32, box.lines, "label")]
    left = min(b.x - b.width / 2 for b in boxes.values()) - 16
    top = min(b.y - b.height / 2 for b in boxes.values()) - 16
    width = max(b.x + b.width / 2 for b in boxes.values()) + 16 - left
    height = max(b.y + b.height / 2 for b in boxes.values()) + 16 - top
    # A minimum extent keeps the symbols of small models from becoming huge.
    wide, tall = max(width, 520.0), max(height, 160.0)
    view = f"{left - (wide - width) / 2:.0f} {top - (tall - height) / 2:.0f} {wide:.0f} {tall:.0f}"
    label = f'role="img" aria-label="{escape(title)}"'
    return f'<svg viewBox="{view}" {label}>{"".join(out)}</svg>'


# -- Markdown ------------------------------------------------------------------------------

_DEPTH = 6  # of quotes and lists inside each other
_ITEM = re.compile(r"( {0,3})([-*+]|\d{1,9}[.)])(?: +(?=\S)|$)")
_RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})[^`]*$")
_CELLS = re.compile(r"(?<!\\)\|")
_DIVIDER = re.compile(r"[ \t]*:?-+:?[ \t]*$")
_LINK_PART = re.compile(
    r"\[([^\[\]\n]*)\]\([ \t]*<?([^\s<>()]*(?:\([^\s<>()]*\)[^\s<>()]*)?)>?"
    r'(?:[ \t]+"([^"\n]*)")?[ \t]*\)'
)
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>")
_SCHEMES = ("http://", "https://", "mailto:")


def markdown(text: str) -> str:
    """A safe subset of Markdown as HTML.

    Headings (one level lower, because the page has a title), emphasis, lists, quotes, code,
    tables, rules and links to http, https and mailto. HTML in the text is shown as text.
    """
    clean = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return _blocks(clean.split("\n"), 0)


def _blocks(lines: Sequence[str], depth: int, tight: bool = False) -> str:
    out: list[str] = []
    paragraph: list[str] = []

    def close() -> None:
        if paragraph:
            inner = _inline("\n".join(paragraph).strip())
            out.append(inner if tight else f"<p>{inner}</p>")
            paragraph.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.strip():
            close()
        elif fence := _FENCE.match(line):
            close()
            body = []
            while index < len(lines) and not _closes(lines[index], fence[1]):
                body.append(lines[index])
                index += 1
            index += 1
            out.append(f"<pre><code>{escape(chr(10).join(body))}</code></pre>")
        elif heading := _HEADING.match(line):
            close()
            level = min(6, len(heading[1]) + 1)
            words = (heading[2] or "").rstrip()
            bare = words.rstrip("#")  # closing marks count only after a blank
            words = bare.rstrip() if bare.endswith((" ", "\t")) else words
            out.append(f"<h{level}>{_inline(words)}</h{level}>")
        elif _RULE.match(line):
            close()
            out.append("<hr>")
        elif line.lstrip().startswith(">") and depth < _DEPTH:
            close()
            body = [line]
            while index < len(lines) and lines[index].strip():
                body.append(lines[index])
                index += 1
            inner = [re.sub(r"^ *> ?", "", b) for b in body]
            out.append(f"<blockquote>{_blocks(inner, depth + 1)}</blockquote>")
        elif (item := _ITEM.match(line)) and depth < _DEPTH:
            close()
            text, index = _list(lines, index - 1, item, depth)
            out.append(text)
        elif not paragraph and index < len(lines) and _is_divider(line, lines[index]):
            rows = [line]
            aligns = _cells(lines[index])
            index += 1
            while index < len(lines) and "|" in lines[index]:
                rows.append(lines[index])
                index += 1
            out.append(_table(rows, aligns))
        else:
            paragraph.append(line)
    close()
    return "".join(out)


def _closes(line: str, fence: str) -> bool:
    text = line.strip()
    return len(text) >= len(fence) and set(text) == {fence[0]}


def _list(lines: Sequence[str], index: int, first: re.Match[str], depth: int) -> tuple[str, int]:
    """The list that starts at ``index``, and the line after it."""
    ordered = first[2][0].isdigit()
    items: list[list[str]] = []
    loose = False
    width = 0
    while index < len(lines):
        line = lines[index]
        found = _ITEM.match(line)
        indent = len(line) - len(line.lstrip())
        if not line.strip():
            blank = index
            while index < len(lines) and not lines[index].strip():
                index += 1
            after = lines[index] if index < len(lines) else ""
            more = _ITEM.match(after)
            inside = len(after) - len(after.lstrip()) >= width
            if not after or not (inside or (more and more[2][0].isdigit() == ordered)):
                break
            loose = True
            items[-1] += [""] * (index - blank)
            continue
        if items and indent >= width:
            items[-1].append(line[width:])
        elif found and found[2][0].isdigit() == ordered and not _RULE.match(line):
            width = found.end() if found.end() < len(line) else found.end() + 1
            items.append([line[found.end() :]])
        elif found or _starts_block(line) or not items[-1][-1].strip():
            break
        else:
            items[-1].append(line)  # a paragraph that continues without indentation
        index += 1
    inner = [f"<li>{_blocks(item, depth + 1, not loose)}</li>" for item in items]
    if not ordered:
        return f"<ul>{''.join(inner)}</ul>", index
    number = int(first[2][:-1])
    start = f' start="{number}"' if number != 1 else ""
    return f"<ol{start}>{''.join(inner)}</ol>", index


def _starts_block(line: str) -> bool:
    starts = (_HEADING, _FENCE, _RULE)
    return line.lstrip().startswith(">") or any(p.match(line) for p in starts)


def _cells(line: str) -> list[str]:
    text = line.strip().removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip().replace("\\|", "|") for cell in _CELLS.split(text)]


def _is_divider(head: str, line: str) -> bool:
    if "|" not in head or "-" not in line:
        return False
    cells = _cells(line)
    return len(cells) == len(_cells(head)) and all(_DIVIDER.match(c) for c in cells)


def _table(rows: Sequence[str], aligns: Sequence[str]) -> str:
    names = []
    for cell in aligns:
        left, right = cell.startswith(":"), cell.endswith(":")
        name = "center" if left and right else "right" if right else ""
        names.append(f' class="{name}"' if name else "")

    def row(line: str, tag: str) -> str:
        cells = [*_cells(line), *[""] * len(names)][: len(names)]
        inner = (f"<{tag}{n}>{_inline(c)}</{tag}>" for n, c in zip(names, cells, strict=True))
        return f"<tr>{''.join(inner)}</tr>"

    body = "".join(row(line, "td") for line in rows[1:])
    head = row(rows[0], "th")
    return f'<div class="scroll"><table><thead>{head}</thead><tbody>{body}</tbody></table></div>'


def _inline(text: str, links: bool = True) -> str:
    """Emphasis, code and links. One pass with a stack, so hostile text cannot make it slow."""
    out: list[str] = []
    opened: list[tuple[str, int]] = []  # delimiter, place in `out`
    missing: set[str] = set()  # runs of backticks that never close
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            after = text[index + 1]
            if after == "\n":
                out.append("<br>\n")
            elif after.isascii() and not after.isalnum() and not after.isspace():
                out.append(escape(after))
            else:
                out.append(escape(char + after))
            index += 2
        elif char == "`":
            run = _run(text, index)
            end = -1 if run in missing else _find_run(text, run, index + len(run))
            if end < 0:
                missing.add(run)
                out.append(run)
                index += len(run)
                continue
            code = text[index + len(run) : end].replace("\n", " ")
            if code.startswith(" ") and code.endswith(" ") and code.strip():
                code = code[1:-1]
            out.append(f"<code>{escape(code)}</code>")
            index = end + len(run)
        elif links and char in "![" and (found := _LINK_PART.match(text, index + (char == "!"))):
            # Pictures would need the network, so their description stands for them.
            label, address, title = found.groups()
            out.append(_link(_inline(label, False), address, title or ""))
            index = found.end()
        elif links and char == "<" and (found := _AUTOLINK.match(text, index)):
            out.append(_link(escape(found[1].removeprefix("mailto:")), found[1], ""))
            index = found.end()
        elif char in "*_":
            run = _run(text, index)
            _emphasis(text, index, run, out, opened)
            index += len(run)
        elif char == "\n":
            hard = "".join(out[-2:]).endswith("  ")
            out.append("<br>\n" if hard else "\n")
            index += 1
        else:
            out.append(escape(char))
            index += 1
    return "".join(out)


def _run(text: str, index: int) -> str:
    end = index
    while end < len(text) and text[end] == text[index]:
        end += 1
    return text[index:end]


def _find_run(text: str, run: str, start: int) -> int:
    """The next run of exactly as many backticks."""
    while (found := text.find(run, start)) >= 0:
        whole = _run(text, found)
        if len(whole) == len(run):
            return found
        start = found + len(whole)
    return -1


def _emphasis(
    text: str, index: int, run: str, out: list[str], opened: list[tuple[str, int]]
) -> None:
    before = text[index - 1] if index else " "
    after = text[index + len(run)] if index + len(run) < len(text) else " "
    can_open, can_close = not after.isspace(), not before.isspace()
    if run[0] == "_":  # names such as net_flow keep their underscores
        can_open, can_close = can_open and not before.isalnum(), can_close and not after.isalnum()
    left = len(run)
    while can_close and left and opened and opened[-1][0][0] == run[0]:
        mark, place = opened[-1]
        if len(mark) > left:
            break
        opened.pop()
        tag = "strong" if len(mark) == 2 else "em"
        out[place] = f"<{tag}>"
        out.append(f"</{tag}>")
        left -= len(mark)
    while can_open and left and left <= 3:
        size = 2 if left >= 2 else 1
        opened.append((run[0] * size, len(out)))
        out.append(run[0] * size)
        left -= size
    if left:
        out.append(run[0] * left)


def _link(label: str, address: str, title: str) -> str:
    if not address.lower().startswith(_SCHEMES):
        return label
    hint = f' title="{escape(title)}"' if title else ""
    shown = label or escape(address)
    return f'<a href="{escape(address)}" rel="noopener noreferrer"{hint}>{shown}</a>'
