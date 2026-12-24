"""Charts from run results, drawn with Matplotlib, Seaborn or Plotly.

:func:`build_figures` decides *what* to draw as plain data; the renderers only decide *how*.
Rules that hold for every renderer: one unit per axis (other units get their own panel), colour
follows the variable, or the scenario when several are compared, and at most eight series.
"""

from __future__ import annotations

import io
import itertools
import math
import textwrap
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from html import escape
from typing import Any, Literal

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure as MplFigure
from matplotlib.ticker import MaxNLocator

from .analysis import prior_density
from .dates import to_date
from .results import RunOutput, expand_names, goal_unit, labels, maps_shown, select_points

Theme = Literal["light", "dark"]
Engine = Literal["matplotlib", "seaborn"]
PanelKind = Literal[
    "line",
    "area",
    "stacked",
    "phase",
    "curve",
    "bar",
    "histogram",
    "density",
    "interval",
    "scatter",
    "table",
    "map",
]
MAX_SERIES = 8
_PERCENTILES = ("p05", "p25", "p50", "p75", "p95")
MAX_PANELS = 6
MAX_POINTS = 2000
MAX_ROWS = 30  # of a table
MAX_ARROWS = 30  # of a map


@dataclass(frozen=True, slots=True)
class Colors:
    surface: str
    ink: str
    muted: str
    grid: str
    series: tuple[str, ...]
    scale: tuple[str, ...]  # one hue for amounts, from few to many


# Eight hues in an order checked for colour-vision deficiency, stepped separately per surface.
THEMES: dict[Theme, Colors] = {
    "light": Colors(
        "#ffffff", "#191919", "#666666", "#e6e6e6",
        ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
        ("#d3e5fa", "#86b7ee", "#257de0", "#124f96", "#0a2a52"),
    ),
    "dark": Colors(
        "#191919", "#efefef", "#9c9c9c", "#333333",
        ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
        ("#1d3a5c", "#22609f", "#338ced", "#8dbdf4", "#e0eefc"),
    ),
}  # fmt: skip


@dataclass(slots=True)
class Series:
    label: str
    x: np.ndarray
    y: np.ndarray
    color: int = 0
    points: bool = False  # markers without a line
    low: np.ndarray | None = None  # ends of the error bars of an "interval" panel
    high: np.ndarray | None = None


@dataclass(slots=True)
class Place:
    label: str
    x: float
    y: float
    value: float
    size: float | None  # of the circle, 0 to 1 by area; None: the same for all
    rings: list[np.ndarray]  # outlines, each with rows (x, y)


@dataclass(slots=True)
class Arrow:
    """A flow between places, already shortened so that it does not cover them."""

    x: tuple[float, float]
    y: tuple[float, float]
    width: float  # 0 to 1
    text: str


@dataclass(slots=True)
class MapView:
    places: list[Place]
    arrows: list[Arrow]
    limits: tuple[float, float]  # of the colours, the same in all panels
    unit: str
    aspect: float  # length of a unit of y relative to one of x
    extent: tuple[float, float, float, float]  # x from, to; y from, to


@dataclass(slots=True)
class Panel:
    title: str
    x_label: str
    y_label: str
    kind: PanelKind
    series: list[Series]
    bands: list[tuple[str, np.ndarray, np.ndarray, float]] = field(default_factory=list)
    note: str = ""
    references: list[tuple[str, float]] = field(default_factory=list)  # horizontal lines
    marks: list[tuple[str, Any]] = field(default_factory=list)  # vertical lines
    rows: list[list[str]] = field(default_factory=list)  # of a table; the first is the head
    limits: tuple[float, float] | None = None  # of the x axis of bars and intervals
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)  # outlined areas
    map: MapView | None = None
    #: Origin and unit of the times on the x axis, which renderers then show as dates.
    calendar: tuple[str, str] | None = None


@dataclass(slots=True)
class Figure:
    id: str
    title: str
    panels: list[Panel]


def _plain(text: str) -> str:
    """Stop Matplotlib from reading units such as '$/unit' as mathematical notation."""
    return text.replace("$", r"\$")


def _axis(name: str, unit: str) -> str:
    return f"{name} ({unit})" if unit else name


def build_figures(output: RunOutput) -> list[Figure]:
    """All charts of a run: the model's own plus those specific to the analysis.

    Times stay numbers here; panels say how to show them as dates (``calendar``).
    """
    figures = [*_figures(output), *_maps(output)]
    if origin := output.meta.get("time_origin"):
        time_label = _axis("Time", output.meta["time_unit"])
        for figure in figures:
            for panel in figure.panels:
                if panel.x_label == time_label and panel.kind != "phase":
                    panel.calendar = (origin, output.meta["time_unit"])
    return figures


def _with_dates(panel: Panel) -> Panel:
    """The panel with dates instead of times, unless some lie outside the calendar."""
    if panel.calendar is None:
        return panel
    origin, unit = panel.calendar

    def dates(values: Iterable[float]) -> np.ndarray:
        moments = [to_date(float(v), origin, unit) for v in values]
        return np.array(moments, dtype="datetime64[ms]")

    try:
        columns = [dates(item.x) for item in panel.series]
        marks = [(label, dates([value])[0]) for label, value in panel.marks]
    except ValueError:
        return replace(panel, calendar=None)
    series = [replace(s, x=column) for s, column in zip(panel.series, columns, strict=True)]
    return replace(panel, series=series, marks=marks, x_label="Date")


def _figures(output: RunOutput) -> list[Figure]:
    if output.kind == "forecast":
        return _forecasts(output)
    if output.kind == "discover":
        return _discovery(output)
    if output.kind == "information":
        return _information(output)
    if output.kind == "sensitivity":
        return _sensitivity(output)
    if output.kind == "test":
        return [_test_table(output)]
    if output.kind == "calibrate":
        return [*_calibration(output), *(_chart(output, s) for s in output.meta["charts"])]
    if output.kind == "policy":
        return [*_front(output), *(_chart(output, s) for s in output.meta["charts"])]
    figures = [_chart(output, spec) for spec in output.meta["charts"]]
    if output.kind == "optimize":
        history = output.tables["history"]
        x = history["evaluation"].to_numpy(dtype=float)
        panel = Panel(
            "", "Evaluation", "Objective", "line",
            [
                Series("Best so far", x, history["best"].to_numpy(dtype=float), 0),
                Series("Evaluated", x, history["value"].to_numpy(dtype=float), 1),
            ],
        )  # fmt: skip
        figures.append(Figure("convergence", "Optimisation progress", [panel]))
    return figures


def _chart(output: RunOutput, spec: dict[str, Any]) -> Figure:
    info = labels(output)
    table = output.tables["series"]
    datasets = output.meta["datasets"]
    names = expand_names(spec["y"], info)
    time_label = _axis("Time", output.meta["time_unit"])
    frames = dict(iter(table.groupby("scenario", sort=False)))
    x_names = [] if spec["x"] == "time" else expand_names([spec["x"]], info)[:1]
    shown = names + x_names
    rows = {
        n: select_points(g[shown].to_numpy(), MAX_POINTS) if spec["kind"] != "phase"
        else np.arange(len(g)) for n, g in frames.items()
    }  # fmt: skip

    def series(dataset: dict[str, Any], variable: str, label: str, color: int) -> Series:
        frame, keep = frames[dataset["name"]], rows[dataset["name"]]
        x = frame[x_names[0] if x_names else "time"].to_numpy(dtype=float)[keep]
        return Series(label, x, frame[variable].to_numpy(dtype=float)[keep], color)

    x_label = _axis(info[x_names[0]]["label"], info[x_names[0]]["unit"]) if x_names else time_label
    panels: list[Panel] = []
    compare = len(datasets) > 1
    if compare and spec["kind"] != "stacked":
        fixed = {} if x_names else _references(datasets, names, info)
        # Overlapping areas would hide each other, so comparisons use lines.
        kind: PanelKind = "phase" if x_names else "line"
        varying = [name for name in names if name not in fixed]
        for name in varying:
            item = info[name]
            panels.append(
                Panel(
                    item["label"] if len(varying) > 1 or x_names else "",
                    x_label,
                    _axis(item["label"], item["unit"]),
                    kind,
                    [series(d, name, d["title"], i) for i, d in enumerate(datasets[:MAX_SERIES])],
                    note=_more(len(datasets)),
                    references=[
                        (info[n]["label"], value)
                        for n, value in fixed.items()
                        if info[n]["unit"] == item["unit"]
                    ],
                )
            )
    else:
        units = dict.fromkeys(info[n]["unit"] for n in names)
        for dataset in datasets:
            for unit in units:
                members = [n for n in names if info[n]["unit"] == unit]
                lines = [
                    series(dataset, n, info[n]["label"], names.index(n) % MAX_SERIES)
                    for n in members[:MAX_SERIES]
                ]
                y_label = info[members[0]]["label"] if len(members) == 1 else "Value"
                title = dataset["title"] if compare else ""
                panels.append(
                    Panel(title, x_label, _axis(y_label, unit), spec["kind"], lines,
                          note=_more(len(members)))
                )  # fmt: skip
    if len(panels) > MAX_PANELS:
        panels[MAX_PANELS - 1].note = f"{len(panels) - MAX_PANELS} more panels are not shown"
    return Figure(spec["id"], spec["title"], panels[:MAX_PANELS])


def _references(
    datasets: list[dict[str, Any]], names: list[str], info: Mapping[str, dict[str, str]]
) -> dict[str, float]:
    """Variables such as thresholds: one constant value in every scenario.

    They become reference lines in the panels of other variables with the same unit.
    """
    fixed = {}
    for name in names:
        values = {d["summary"][name][key] for d in datasets for key in ("min", "max")}
        if len(values) == 1:
            fixed[name] = float(values.pop())
    units = {info[n]["unit"] for n in names if n not in fixed}
    return {n: v for n, v in fixed.items() if info[n]["unit"] in units}


def _more(count: int) -> str:
    return f"{count - MAX_SERIES} more series are not shown" if count > MAX_SERIES else ""


def _fan(table: pd.DataFrame, what: str, y_label: str, time_unit: str) -> Panel:
    """The median over time between bands of percentiles ``of what``."""
    columns = table[list(_PERCENTILES)].to_numpy(dtype=float)
    keep = select_points(columns, MAX_POINTS)
    level = dict(zip(_PERCENTILES, columns[keep].T, strict=True))
    times = table["time"].to_numpy(dtype=float)[keep]
    return Panel(
        "", _axis("Time", time_unit), y_label, "line", [Series("Median", times, level["p50"], 0)],
        [(f"5-95% of {what}", level["p05"], level["p95"], 0.18),
         (f"25-75% of {what}", level["p25"], level["p75"], 0.32)],
    )  # fmt: skip


def _sensitivity(output: RunOutput) -> list[Figure]:
    info = labels(output)
    bands, samples = output.tables["bands"], output.tables["samples"]
    figures = []
    for number, (name, group) in enumerate(bands.groupby("output", sort=False), 1):
        item = info[str(name)]
        axis = _axis(item["label"], item["unit"])
        fan = _fan(group, "runs", axis, output.meta["time_unit"])
        figures.append(Figure(f"chart-{number}", f"Range of {item['label']}", [fan]))
        finals = samples[f"final:{name}"].to_numpy(dtype=float)
        spread = Panel("", f"Final {axis}", "Runs", "histogram", [Series("Runs", finals, finals)])
        figures.append(Figure(f"final-{number}", f"Final {item['label']}", [spread]))
        influence = sorted(output.meta["influence"][name].items(), key=lambda p: abs(p[1]))
        names = np.array([p for p, _ in influence], dtype=object)
        values = np.array([v for _, v in influence])
        bars = Panel("", "Rank correlation with the final value (-1 to 1)", "", "bar",
                     [Series("Influence", values, names)])  # fmt: skip
        title = f"What drives {item['label']}"
        figures.append(Figure(f"influence-{number}", title, [bars]))
        if output.meta.get("sobol"):
            figures.append(_sobol(output.meta["sobol"][name], number, item["label"]))
    return figures


def _sobol(shares: Mapping[str, Mapping[str, float]], number: int, label: str) -> Figure:
    order = sorted(shares, key=lambda p: shares[p]["total"])
    names = np.array(order, dtype=object)

    def column(key: str) -> np.ndarray:
        return np.array([shares[p][key] for p in order], dtype=float)

    panel = Panel(
        "", "Share of the variance of the final value, with 95% intervals", "", "interval",
        [
            Series("Alone", column("first"), names, 0,
                   low=column("first_low"), high=column("first_high")),
            Series("With interactions", column("total"), names, 1,
                   low=column("total_low"), high=column("total_high")),
        ],
    )  # fmt: skip
    return Figure(f"sobol-{number}", f"Where the uncertainty of {label} comes from", [panel])


def _calibration(output: RunOutput) -> list[Figure]:
    """What the data say about each parameter, and how well the model then fits the data."""
    info, meta = labels(output), output.meta
    figures = []
    observed, bands = output.tables["observed"], output.tables["bands"]
    for number, (name, group) in enumerate(bands.groupby("output", sort=False), 1):
        item = info[str(name)]
        fit = _fan(group, "the posterior", _axis(item["label"], item["unit"]), meta["time_unit"])
        seen = observed[observed["variable"] == name]
        for color, (data, part) in enumerate(seen.groupby("data", sort=False), 1):
            label = info[str(data)]["label"] if str(data) in info else str(data)
            fit.series.append(
                Series(
                    label, part["time"].to_numpy(dtype=float),
                    part["value"].to_numpy(dtype=float), color % MAX_SERIES, points=True,
                )
            )  # fmt: skip
        fit.note = _more(len(fit.series))
        del fit.series[MAX_SERIES:]
        figures.append(Figure(f"fit-{number}", f"Fit of {item['label']}", [fit]))
    samples = output.tables["samples"]
    panels = []
    for name, prior in meta["spec"]["parameters"].items():
        draws = samples[name].to_numpy(dtype=float)
        low, high = float(draws.min()), float(draws.max())
        pad = (high - low) * 0.1 or abs(low) * 0.1 or 1.0
        grid = np.linspace(low - pad, high + pad, 200)
        title = name if len(meta["spec"]["parameters"]) > 1 else ""
        before = float(meta["parameters"][name]["before"])
        # A value far outside would squeeze the distribution into a line.
        near = low - 3 * pad <= before <= high + 3 * pad
        panels.append(
            Panel(
                title, name, "Density", "density",
                [Series("Posterior", draws, draws, 0),
                 Series("Prior", grid, prior_density(prior, grid), 1)],
                marks=[("In the model", before)] if near else [],
                note="" if near else f"In the model: {before:.4g}",
            )
        )  # fmt: skip
    for start in range(0, len(panels), MAX_PANELS):
        number = start // MAX_PANELS + 1
        shown = panels[start : start + MAX_PANELS]
        figures.append(Figure(f"posterior-{number}", "Parameters given the data", shown))
    return figures


def _front(output: RunOutput) -> list[Figure]:
    """The best compromises, one panel for each pair of goals."""
    meta, info, front = output.meta, labels(output), output.tables["front"]
    goals = meta["objectives"]
    if len(goals) < 2:
        return []
    columns = [front[f"objective:{i}"].to_numpy(dtype=float) for i in range(len(goals))]

    def axis(goal: dict[str, Any]) -> str:
        unit = goal_unit(info[goal["variable"]]["unit"], goal["reduce"], meta["time_unit"])
        better = "higher is better" if goal["goal"] == "maximize" else "lower is better"
        return _axis(goal["label"], ", ".join(filter(None, [unit, better])))

    panels = []
    for a, b in itertools.combinations(range(len(goals)), 2):
        middle, today = [meta["balanced"]], np.array(meta["baseline"], dtype=float)
        panels.append(
            Panel(
                "", axis(goals[a]), axis(goals[b]), "scatter",
                [Series("Best compromises", columns[a], columns[b], 0, points=True),
                 Series("Balanced", columns[a][middle], columns[b][middle], 1, points=True),
                 Series("Model as it is", today[[a]], today[[b]], 2, points=True)],
            )
        )  # fmt: skip
    if not meta["feasible"]:
        panels[0].note = "No policy meets all constraints; these come closest"
    return [Figure("front", "Best compromises between the goals", panels)]


def _forecasts(output: RunOutput) -> list[Figure]:
    """One figure per series of measurements with a panel for each cutoff."""
    meta, info = output.meta, labels(output)
    bands = dict(iter(output.tables["bands"].groupby(["check", "forecast"], sort=False)))
    points = dict(iter(output.tables["points"].groupby(["check", "forecast"], sort=False)))
    checks = meta["checks"]
    figures = []
    for index, pair in enumerate(checks[0]["forecasts"]):
        item = info[pair["variable"]]
        panels = []
        for number, check in enumerate(checks[:MAX_PANELS]):
            band, seen = bands[(number, index)], points[(number, index)]
            band = band[band["time"] <= check["to"] * (1 + 1e-9)]
            panel = _fan(band, "predictions", _axis(item["label"], item["unit"]), meta["time_unit"])
            for label, color, part in (
                ("Data used", 2, seen[seen["seen"]]),
                ("Data to predict", 1, seen[~seen["seen"]]),
            ):
                if len(part):
                    x, y = (part[c].to_numpy(dtype=float) for c in ("time", "value"))
                    panel.series.append(Series(label, x, y, color, points=True))
            score = check["forecasts"][index]["score"]
            skill = None if score is None else score["skill"]
            panel.title = f"Check {number + 1}" + ("" if skill is None else f": skill {skill:.2f}")
            panel.marks = [("End of the data used", check["from"])]
            panels.append(panel)
        if len(checks) > MAX_PANELS:
            panels[-1].note = f"{len(checks) - MAX_PANELS} more checks are not shown"
        same = sum(p["variable"] == pair["variable"] for p in checks[0]["forecasts"]) > 1
        data = f" ({info[pair['data']]['label']})" if same else ""
        title = f"Forecasts of {item['label']}{data}"
        figures.append(Figure(f"forecast-{index + 1}", title, panels))
    return figures


def _discovery(output: RunOutput) -> list[Figure]:
    """The conditions with their boxes, the trade-off of the first box, and what matters."""
    meta, samples = output.meta, output.tables["samples"]
    names = list(meta["importance"])
    wanted = samples["of_interest"].to_numpy(dtype=bool)
    ranked = sorted(names, key=lambda n: -meta["importance"][n])
    pairs: list[tuple[str, str, list[dict[str, Any]]]] = []
    for box in meta["boxes"]:
        limited = sorted(box["limits"], key=lambda n: box["limits"][n]["p_value"])
        others = [n for n in ranked if n not in limited]
        # A box is a rectangle only where both axes are its limits; two are shown.
        if len(names) < 2:
            continue
        x, y = [*limited, *others][:2]
        found = next((p for p in pairs if {p[0], p[1]} == {x, y}), None)
        if found is None:
            pairs.append((x, y, [box]))
        else:
            found[2].append(box)
    if not pairs and len(ranked) > 1:
        pairs = [(ranked[0], ranked[1], [])]
    if not pairs:
        pairs = [(names[0], "", [])]
    label = meta["outcome"]["label"]
    spoken = label[:1].lower() + label[1:]
    panels = []
    for x, y, boxes in pairs[:MAX_PANELS]:
        columns = [samples[f"parameter:{x}"].to_numpy(dtype=float)]
        columns.append(samples[f"parameter:{y}" if y else "outcome"].to_numpy(dtype=float))
        series = []
        for name, color, chosen in (("Other runs", 0, ~wanted), ("Of interest", 1, wanted)):
            rows = np.flatnonzero(chosen)[:MAX_POINTS]
            if len(rows):
                a, b = (c[rows] for c in columns)
                series.append(Series(name, a, b, color, points=True))
        ends = [(float(c.min()), float(c.max())) for c in columns]
        outlines = []
        for box in boxes:
            sides: list[float] = []
            for name, (low, high) in zip((x, y), ends, strict=True):
                limit = box["limits"].get(name, {"min": None, "max": None})
                sides.append(low if limit["min"] is None else limit["min"])
                sides.append(high if limit["max"] is None else limit["max"])
            outlines.append((sides[0], sides[1], sides[2], sides[3]))
        more = max((len(box["limits"]) for box in boxes), default=0) - 2
        note = "Limits on other parameters are not shown" if more > 0 else ""
        kind_note = note or ("" if meta["boxes"] else "No box was found")
        panels.append(Panel("", x, y or label, "scatter", series, boxes=outlines, note=kind_note))
    figures = [Figure("boxes", f"Where the {spoken} is of interest", panels)]
    if meta["path"]:
        coverage = np.array([p["coverage"] for p in meta["path"]])
        density = np.array([p["density"] for p in meta["path"]])
        chosen_box = meta["boxes"][0] if meta["boxes"] else None
        series = [Series("Boxes on the way", coverage, density, 0, points=True)]
        if chosen_box is not None:
            x, y = (np.array([chosen_box[key]]) for key in ("coverage", "density"))
            series.append(Series("Chosen box", x, y, 1, points=True))
        panel = Panel("", "Coverage: share of the cases of interest that are inside",
                      "Density: share of the inside that is of interest", "scatter",
                      series)  # fmt: skip
        figures.append(Figure("trade-off", "Trade-off of the first box", [panel]))
    order = ranked[::-1][-20:]
    shares = np.array([meta["importance"][n] for n in order])
    bars = Panel("", "Share of the variance, with interactions divided equally", "", "bar",
                 [Series("Importance", shares, np.array(order, dtype=object))],
                 limits=(0, 1.1))  # fmt: skip
    figures.append(Figure("importance", f"What drives the {spoken}", [bars]))
    return figures


def _information(output: RunOutput) -> list[Figure]:
    """What knowledge is worth, and how the best option depends on each constant."""
    meta = output.meta
    goal, values = meta["objective"], meta["parameters"]
    ranked = sorted(values, key=lambda n: -values[n]["value"])
    order = ranked[:20][::-1]
    columns = [np.array([values[n][key] for n in order]) for key in ("value", "low", "high")]
    top = max(float(meta["perfect"]), float(columns[2].max()))
    bars = Panel(
        "", _axis("Value of knowing it before choosing", goal["unit"]), "", "interval",
        [Series("Value with 95% interval", columns[0], np.array(order, dtype=object), 0,
                low=columns[1], high=columns[2])],
        marks=[("Knowing everything", float(meta["perfect"]))], limits=(0, top * 1.05 or 1.0),
    )  # fmt: skip
    figures = [Figure("value", "What it is worth to know a constant", [bars])]
    curves = dict(iter(output.tables["curves"].groupby("parameter", sort=False)))
    better = "higher is better" if goal["goal"] == "maximize" else "lower is better"
    axis = _axis(f"Expected {goal['label'][:1].lower()}{goal['label'][1:]}",
                 ", ".join(filter(None, [goal["unit"], better])))  # fmt: skip
    panels = []
    for name in ranked[:MAX_PANELS]:
        table = curves[name]
        x = table["x"].to_numpy(dtype=float)
        lines = [
            Series(option["title"], x, table[f"option:{option['name']}"].to_numpy(dtype=float), i)
            for i, option in enumerate(meta["options"][:MAX_SERIES])
        ]
        panels.append(Panel("", name, axis, "curve", lines, note=_more(len(meta["options"]))))
    if len(ranked) > MAX_PANELS:
        panels[-1].note = f"{len(ranked) - MAX_PANELS} more constants are not shown"
    figures.append(Figure("curves", "Which option is best, by what turns out to be true", panels))
    return figures


# -- maps ------------------------------------------------------------------------------


def _last_values(output: RunOutput) -> list[tuple[str, Mapping[str, float]]]:
    """Every variable at the last saved time, for each dataset, or the median of all runs."""
    if "series" in output.tables:
        table = output.tables["series"].groupby("scenario", sort=False).last()
        return [
            (d["title"], {**d["parameters"], **table.loc[d["name"]].to_dict()})
            for d in output.meta["datasets"]
        ]
    if "bands" in output.tables and output.kind == "sensitivity":
        last = output.tables["bands"].groupby("output", sort=False).last()
        return [("Median of all runs", {str(k): float(v) for k, v in last["p50"].items()})]
    return []


def _maps(output: RunOutput) -> list[Figure]:
    meta = output.meta
    found = maps_shown(output, [v["id"] for v in meta["variables"]])
    if not found:
        return []
    states = _last_values(output)
    if not states:
        return []
    info = labels(output)
    main = output.main_table
    clock = main["time"].iloc[-1]
    dates = next((c for c in ("calendar_date", "date") if c in main and c not in info), None)
    moment = str(main[dates].iloc[-1]) if dates and meta.get("time_origin") else (
        f"time {clock:g}" + (f" {meta['time_unit']}" if meta["time_unit"] else "")
    )  # fmt: skip
    figures = []
    for item in found:
        shown = states[:MAX_PANELS]
        colors = [float(v[p["color"]]) for _, v in shown for p in item["places"]]
        sizes = [float(v[p["size"]]) for _, v in shown for p in item["places"] if p["size"]]
        flows = [float(v[f["variable"]]) for _, v in shown for f in item["flows"]]
        limits = (min(colors), max(colors))
        if limits[0] == limits[1]:
            limits = (min(0.0, limits[0]), max(limits[1], 0.0)) if limits[0] else (0.0, 1.0)
        tops = max([abs(s) for s in sizes], default=0.0), max([abs(f) for f in flows], default=0.0)
        notes = []
        if sizes:
            notes.append(f"Area of circles: {_name(info, item['size'])}")
        if flows:
            label = _name(info, item["flows"][0]["variable"].split("[")[0])
            widest = _axis(f"{tops[1]:.3g}", "").strip() + f" {item['flow_unit']}".rstrip()
            notes.append(f"Arrows: {label}, widest {widest}")
        panels = [
            Panel(title if len(states) > 1 or output.kind == "sensitivity" else "", "", "", "map",
                  [], map=_view(item, values, limits, tops))
            for title, values in shown
        ]  # fmt: skip
        if len(states) > MAX_PANELS:
            notes.append(f"{len(states) - MAX_PANELS} more scenarios are not shown")
        panels[-1].note = ". ".join(notes)
        figures.append(Figure(f"map-{item['id']}", f"{item['title']}, {moment}", panels))
    return figures


def _name(info: Mapping[str, dict[str, str]], variable: str) -> str:
    """The label of an array without the element that belongs to it."""
    for identifier, item in info.items():
        if identifier.split("[", 1)[0] == variable:
            return item["label"].split("[", 1)[0]
    return variable.replace("_", " ")


def _view(
    item: Mapping[str, Any],
    values: Mapping[str, float],
    limits: tuple[float, float],
    tops: tuple[float, float],
) -> MapView:
    places = [
        Place(
            p["label"], float(p["x"]), float(p["y"]), float(values[p["color"]]),
            None if not p["size"] else max(float(values[p["size"]]), 0) / (tops[0] or 1),
            [np.array(ring, dtype=float) for ring in p["shape"]],
        )
        for p in item["places"]
    ]  # fmt: skip
    outline = [np.array([[p.x, p.y] for p in places]), *(r for p in places for r in p.rings)]
    corners = np.concatenate(outline)
    low, high = corners.min(axis=0), corners.max(axis=0)
    aspect = 1.0
    if item["coordinates"] == "geographic":
        # A degree of longitude is shorter than one of latitude, except at the equator.
        aspect = 1 / max(math.cos(math.radians((low[1] + high[1]) / 2)), 0.1)
    span = max(float(high[0] - low[0]), float(high[1] - low[1]) * aspect) or 1.0
    pad = 0.04 if all(p.rings for p in places) else 0.2
    middle = (low + high) / 2
    half_x = max(float(high[0] - low[0]) / 2, span * 0.2) + pad * span
    half_y = max(float(high[1] - low[1]) / 2, span * 0.2 / aspect) + pad * span / aspect
    centres = {p["name"]: (float(p["x"]), float(p["y"])) for p in item["places"]}
    arrows = []
    strong = sorted(item["flows"], key=lambda f: -abs(values[f["variable"]]))[:MAX_ARROWS]
    for flow in strong:
        amount = float(values[flow["variable"]])
        ends = [flow["from"], flow["to"]] if amount >= 0 else [flow["to"], flow["from"]]
        (ax, ay), (bx, by) = (centres[e] for e in ends)
        dx, dy = bx - ax, (by - ay) * aspect
        length = math.hypot(dx, dy)
        if not amount or not length:
            continue
        # Beside the straight line, so that both directions can be seen.
        side_x, side_y = -dy / length * span * 0.012, dx / length * span * 0.012
        gap = min(0.055 * span / length, 0.3)
        arrows.append(
            Arrow(
                (ax + gap * dx + side_x, bx - gap * dx + side_x),
                (ay + (gap * dy + side_y) / aspect, by + (side_y - gap * dy) / aspect),
                abs(amount) / tops[1],
                f"{ends[0]} to {ends[1]}: {abs(amount):.4g} {item['flow_unit']}".rstrip(),
            )
        )  # fmt: skip
    x, y = middle.tolist()
    extent = (x - half_x, x + half_x, y - half_y, y + half_y)
    return MapView(places, arrows, limits, item["unit"], aspect, extent)


def _test_table(output: RunOutput) -> Figure:
    """Failures first: they are what the reader looks for."""
    tests = output.tables["tests"].sort_values("passed", kind="stable")
    rows = [["Result", "Test", "Details"]]
    for row in tests.head(MAX_ROWS).to_dict(orient="records"):
        rows.append(["Passed" if row["passed"] else "Failed", str(row["title"]), row["message"]])
    left = len(tests) - MAX_ROWS
    note = f"{left} more tests are not shown" if left > 0 else ""
    title = f"{output.meta['passed']} tests passed, {output.meta['failed']} failed"
    return Figure("tests", title, [Panel("", "", "", "table", [], rows=rows, note=note)])


# -- static images ---------------------------------------------------------------------


def draw_static(figure: Figure, theme: Theme = "light", engine: Engine = "matplotlib") -> MplFigure:
    """Draw with Matplotlib axes; ``seaborn`` uses its statistical plots on the same axes."""
    colors = THEMES[theme]
    if figure.panels and figure.panels[0].kind == "table":
        return _draw_table(figure, colors)
    count = len(figure.panels)
    columns = 1 if count == 1 else 2
    rows = math.ceil(count / columns)
    canvas = MplFigure(
        figsize=(8 if columns == 1 else 12, 4.5 if rows == 1 else 3.6 * rows),
        dpi=150, facecolor=colors.surface, layout="constrained",
    )  # fmt: skip
    canvas.suptitle(
        _plain(figure.title), color=colors.ink, fontsize=13, fontweight="bold", x=0.01, ha="left"
    )
    if figure.panels and figure.panels[0].kind == "map":
        _draw_maps(canvas, figure, colors, rows, columns)
        return canvas
    for index, panel in enumerate(map(_with_dates, figure.panels), 1):
        axes = canvas.add_subplot(rows, columns, index)
        _style(axes, panel, colors)
        (_draw_seaborn if engine == "seaborn" else _draw_matplotlib)(axes, panel, colors)
        _legend(axes, panel, colors)
        if index > 1 and panel.marks and panel.bands and (legend := axes.get_legend()):
            legend.remove()  # all panels of a forecast have the same one
    return canvas


def _color_map(colors: Colors) -> LinearSegmentedColormap:
    return LinearSegmentedColormap.from_list("amount", colors.scale)


def _on_shape(value: float, limits: tuple[float, float], colors: Colors) -> str:
    """Dark or light text, whichever can be read on the colour of a value."""
    share = (value - limits[0]) / (limits[1] - limits[0])
    red, green, blue, _ = _color_map(colors)(share)
    light = 0.2126 * red**2.2 + 0.7152 * green**2.2 + 0.0722 * blue**2.2
    return "#191919" if light > 0.18 else "#ffffff"


def _draw_maps(canvas: MplFigure, figure: Figure, colors: Colors, rows: int, columns: int) -> None:
    from matplotlib.cm import ScalarMappable
    from matplotlib.patheffects import withStroke

    scale, every, note = _color_map(colors), [], figure.panels[-1].note
    for index, panel in enumerate(figure.panels, 1):
        view = panel.map
        assert view is not None
        axes = canvas.add_subplot(rows, columns, index)
        every.append(axes)
        axes.set_facecolor(colors.surface)
        axes.axis("off")
        axes.set_title(_plain(panel.title), color=colors.ink, fontsize=10, loc="left")
        axes.set(xlim=view.extent[:2], ylim=view.extent[2:])
        axes.set_aspect(view.aspect)
        norm = Normalize(*view.limits)
        for place in view.places:
            for ring in place.rings:
                axes.fill(ring[:, 0], ring[:, 1], facecolor=scale(norm(place.value)),
                          edgecolor=colors.surface, linewidth=1.5)  # fmt: skip
        for arrow in view.arrows:
            axes.annotate(
                "", (arrow.x[1], arrow.y[1]), (arrow.x[0], arrow.y[0]), zorder=4,
                arrowprops={"arrowstyle": "-|>", "color": colors.muted, "shrinkA": 0,
                            "shrinkB": 0, "linewidth": 0.6 + 4 * arrow.width,
                            "mutation_scale": 9 + 9 * arrow.width},
            )  # fmt: skip
        halo = [withStroke(linewidth=2.5, foreground=colors.surface)]
        for place in view.places:
            inside = bool(place.rings) and place.size is None
            radius = 0.0  # in points
            if place.size is not None or not place.rings:
                area = 420 if place.size is None else 900 * place.size
                radius = math.sqrt(area / math.pi)
                face = "none" if place.rings else scale(norm(place.value))
                axes.scatter([place.x], [place.y], s=area, color=[face] if face != "none" else face,
                             edgecolors=colors.ink, linewidths=1, zorder=3)  # fmt: skip
            axes.annotate(
                _plain(f"{place.label}\n{place.value:.3g}"), (place.x, place.y),
                (0, -radius - 3), textcoords="offset points", ha="center",
                va="top" if radius else "center", fontsize=8, zorder=5,
                color=_on_shape(place.value, view.limits, colors) if inside else colors.ink,
                path_effects=[] if inside else halo,
            )  # fmt: skip
    view = figure.panels[0].map
    assert view is not None
    source = ScalarMappable(Normalize(*view.limits), scale)
    bar = canvas.colorbar(source, ax=every, shrink=0.7, aspect=30, pad=0.02)
    bar.outline.set_visible(False)
    bar.ax.tick_params(colors=colors.muted, length=0, labelsize=9)
    bar.set_label(_plain(view.unit), color=colors.muted, fontsize=9)
    if note:
        canvas.supxlabel(_plain(note), color=colors.muted, fontsize=8, x=0.01, ha="left")


def _draw_table(figure: Figure, colors: Colors) -> MplFigure:
    """Text in columns. Matplotlib's own tables cannot wrap lines."""
    panel = figure.panels[0]
    widths, starts = (8, 38, 72), (0.01, 0.095, 0.42)
    cells = [
        [textwrap.wrap(text, width)[:6] or [""] for text, width in zip(row, widths, strict=True)]
        for row in panel.rows
    ]
    heights = [max(map(len, row)) + 0.8 for row in cells]
    total = sum(heights) + (1.5 if panel.note else 0)
    size = 0.17 * total + 0.6  # inches
    canvas = MplFigure(figsize=(10, size), dpi=150, facecolor=colors.surface)
    canvas.suptitle(_plain(figure.title), color=colors.ink, fontsize=13, fontweight="bold",
                    x=0.01, y=1 - 0.12 / size, ha="left", va="top")  # fmt: skip
    axes = canvas.add_axes((0, 0, 1, 1 - 0.5 / size))
    axes.set(xlim=(0, 1), ylim=(total + 0.3, 0))
    axes.axis("off")
    top = 0.0
    for number, (row, height) in enumerate(zip(cells, heights, strict=True)):
        for column, (lines, x) in enumerate(zip(row, starts, strict=True)):
            color = colors.muted if number == 0 else colors.ink
            failed = number > 0 and panel.rows[number][0] == "Failed"
            if column == 0 and failed:
                color = colors.series[7]
            axes.text(x, top + 0.4, _plain("\n".join(lines)), color=color, fontsize=9, va="top",
                      linespacing=1.3, fontweight="bold" if failed and column < 2 else "normal",
                      )  # fmt: skip
        top += height
        axes.plot([0.01, 0.99], [top, top], color=colors.grid, linewidth=0.8)
    if panel.note:
        axes.text(0.01, top + 0.4, panel.note, color=colors.muted, fontsize=9, va="top")
    return canvas


def _style(axes: Axes, panel: Panel, colors: Colors) -> None:
    axes.set_facecolor(colors.surface)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(colors.muted)
    axes.tick_params(colors=colors.muted, length=0, labelsize=9)
    axes.grid(
        axis="x" if panel.kind in ("bar", "interval") else "y", color=colors.grid, linewidth=0.8
    )
    axes.set_axisbelow(True)
    pad = 24 if panel.kind == "stacked" and panel.title else 6  # room for its legend
    axes.set_title(_plain(panel.title), color=colors.ink, fontsize=10, loc="left", pad=pad)


def _legend(axes: Axes, panel: Panel, colors: Colors) -> None:
    if panel.calendar:
        locator = AutoDateLocator(maxticks=8)  # type: ignore[no-untyped-call]
        axes.xaxis.set_major_locator(locator)
        axes.xaxis.set_major_formatter(ConciseDateFormatter(locator))  # type: ignore[no-untyped-call]
        axes.xaxis.get_offset_text().set(color=colors.muted, fontsize=9)
    for number, (left, right, bottom, top) in enumerate(panel.boxes, 1):
        axes.plot([left, right, right, left, left], [bottom, bottom, top, top, bottom],
                  color=colors.ink, linewidth=2, zorder=5)  # fmt: skip
        if len(panel.boxes) > 1:
            at_right, at_top = _CORNERS[(number - 1) % 4]
            axes.annotate(str(number), (right if at_right else left, top if at_top else bottom),
                          xytext=(-4 if at_right else 4, -4 if at_top else 4),
                          textcoords="offset points", ha="right" if at_right else "left",
                          va="top" if at_top else "bottom", color=colors.surface, fontsize=9,
                          fontweight="bold", zorder=6,
                          bbox={"facecolor": colors.ink, "edgecolor": "none",
                                "pad": 2})  # fmt: skip
    axes.set_xlabel(_plain(panel.x_label), color=colors.muted, fontsize=9)
    axes.set_ylabel(_plain(panel.y_label), color=colors.muted, fontsize=9)
    for label, value in panel.marks:
        # Named in the legend, because text on top of the bars would be hard to read.
        axes.axvline(value, color=colors.muted, linewidth=1.4, linestyle="--", label=_plain(label))
    if panel.kind not in ("bar", "histogram"):
        if panel.kind not in ("interval", "density"):
            axes.margins(x=0.02 if panel.kind != "scatter" else 0.06, y=0.12)
        if len(panel.series) + len(panel.bands) + len(panel.marks) > 1:
            # On stacked areas a legend inside the plot would disappear into the fills.
            above: dict[str, Any] = {"loc": "lower right", "bbox_to_anchor": (1, 1), "ncols": 4}
            place = above if panel.kind == "stacked" or panel.boxes else {}
            axes.legend(**{"frameon": bool(panel.marks), "labelcolor": colors.ink, "fontsize": 9,
                           "facecolor": colors.surface, "edgecolor": "none", "framealpha": 0.85,
                           **place})  # fmt: skip
        for label, value in panel.references:
            axes.axhline(value, color=colors.muted, linewidth=1.2, linestyle="--")
            axes.annotate(_plain(label), (1, value), xycoords=("axes fraction", "data"),
                          xytext=(0, 3), textcoords="offset points", ha="right", fontsize=8,
                          color=colors.muted)  # fmt: skip
    if panel.kind == "histogram":
        axes.yaxis.set_major_locator(MaxNLocator(integer=True))
    if panel.note:
        axes.annotate(panel.note, (1, 1.01), xycoords="axes fraction", ha="right", fontsize=8,
                      color=colors.muted)  # fmt: skip


_CORRELATION = (-1.15, 1.15)


def _draw_matplotlib(axes: Axes, panel: Panel, colors: Colors) -> None:
    first = panel.series[0]
    if panel.kind == "bar":
        bars = axes.barh(first.y.astype(str), first.x, height=0.5, color=colors.series[0])
        axes.bar_label(bars, fmt="%.2f", padding=4, color=colors.ink, fontsize=9)
        axes.axvline(0, color=colors.muted, linewidth=1)
        axes.set_xlim(*(panel.limits or _CORRELATION))
        return
    if panel.kind == "histogram":
        axes.hist(first.x, bins=_bins(first.x), color=colors.series[0], edgecolor=colors.surface,
                  linewidth=1.5)  # fmt: skip
        return
    if panel.kind == "density":
        axes.hist(first.x, bins=_bins(first.x), density=True, color=colors.series[first.color],
                  alpha=0.55, edgecolor=colors.surface, linewidth=0.8,
                  label=first.label)  # fmt: skip
        for item in panel.series[1:]:
            axes.plot(item.x, item.y, color=colors.series[item.color], linewidth=2,
                      label=item.label)  # fmt: skip
        return
    if panel.kind == "interval":
        _draw_intervals(axes, panel, colors)
        return
    if panel.kind == "stacked":
        axes.stackplot(
            first.x, *[s.y for s in panel.series], labels=[_plain(s.label) for s in panel.series],
            colors=[colors.series[s.color] for s in panel.series], edgecolor=colors.surface,
            linewidth=1,
        )  # fmt: skip
        return
    _draw_bands(axes, panel, colors)
    for item in panel.series:
        color = colors.series[item.color]
        if item.points:
            _draw_points(axes, panel, item, colors)
            continue
        axes.plot(item.x, item.y, color=color, linewidth=2, label=_plain(item.label))
        if panel.kind == "area":
            axes.fill_between(item.x, 0, item.y, color=color, alpha=0.15, linewidth=0)
        if panel.kind == "phase":
            axes.plot(item.x[:1], item.y[:1], "o", color=color, markersize=8,
                      markeredgecolor=colors.surface, markeredgewidth=2)  # fmt: skip


# Where the numbers of boxes go, as (right, top): overlapping boxes often share a corner.
_CORNERS = ((False, False), (True, True), (True, False), (False, True))

# Shapes tell the highlighted points apart without colour.
_MARKERS = ("o", "D", "s", "^", "v", "P", "X", "*")
_SYMBOLS = ("circle", "diamond", "square", "triangle-up", "triangle-down", "cross", "x", "star")


def _draw_points(axes: Axes, panel: Panel, item: Series, colors: Colors) -> None:
    single = len(item.x) == 1 and panel.kind == "scatter"
    axes.plot(item.x, item.y, _MARKERS[item.color], color=colors.series[item.color],
              markersize=10 if single else 6, markeredgecolor=colors.surface, markeredgewidth=1,
              label=_plain(item.label), zorder=4 if single else 3)  # fmt: skip


def _draw_intervals(axes: Axes, panel: Panel, colors: Colors) -> None:
    """Horizontal bars side by side for each name, with error bars."""
    count = len(panel.series)
    height = 0.7 / count
    places = np.arange(len(panel.series[0].y))
    for number, item in enumerate(panel.series):
        assert item.low is not None
        assert item.high is not None
        y = places - (number - (count - 1) / 2) * height  # the first series on top
        axes.barh(y, item.x, height * 0.85, color=colors.series[item.color], label=item.label)
        axes.hlines(y, item.low, item.high, color=colors.ink, linewidth=1.3)
    axes.set_yticks(places, [_plain(str(n)) for n in panel.series[0].y])
    axes.axvline(0, color=colors.muted, linewidth=1)
    axes.set_xlim(*_share_limits(panel))


def _share_limits(panel: Panel) -> tuple[float, float]:
    """Shares lie between 0 and 1, but estimates and their intervals can leave that range."""
    if panel.limits is not None:
        return panel.limits
    lows = [float(np.min(s.low)) for s in panel.series if s.low is not None]
    highs = [float(np.max(s.high)) for s in panel.series if s.high is not None]
    return min(0.0, *lows) - 0.02 * bool(min(lows) < 0), max(1.0, *highs) * 1.02


def _draw_bands(axes: Axes, panel: Panel, colors: Colors) -> None:
    for label, low, high, alpha in panel.bands:
        axes.fill_between(
            panel.series[0].x, low, high, color=colors.series[0], alpha=alpha, linewidth=0,
            label=label,
        )  # fmt: skip


def _draw_seaborn(axes: Axes, panel: Panel, colors: Colors) -> None:
    import seaborn as sns

    first = panel.series[0]
    if panel.kind == "bar":
        sns.barplot(x=first.x, y=first.y.astype(str), order=first.y.astype(str)[::-1], ax=axes,
                    color=colors.series[0], width=0.5, saturation=1)  # fmt: skip
        axes.set_xlim(*(panel.limits or _CORRELATION))
    elif panel.kind == "histogram":
        sns.histplot(x=first.x, bins=_bins(first.x), kde=len(np.unique(first.x)) > 2, ax=axes,
                     color=colors.series[0], edgecolor=colors.surface)  # fmt: skip
    elif panel.kind in ("stacked", "interval"):
        _draw_matplotlib(axes, panel, colors)
    elif panel.kind == "density":
        sns.histplot(x=first.x, bins=_bins(first.x), stat="density", ax=axes, alpha=0.55,
                     kde=len(np.unique(first.x)) > 2, color=colors.series[first.color],
                     edgecolor=colors.surface, label=first.label)  # fmt: skip
        for item in panel.series[1:]:
            sns.lineplot(x=item.x, y=item.y, ax=axes, color=colors.series[item.color],
                         linewidth=2, label=item.label, legend=False)  # fmt: skip
    else:
        _draw_bands(axes, panel, colors)
        for item in panel.series:
            if item.points:
                _draw_points(axes, panel, item, colors)
                continue
            sns.lineplot(x=item.x, y=item.y, ax=axes, color=colors.series[item.color], linewidth=2,
                         label=_plain(item.label), sort=False, estimator=None,
                         legend=False)  # fmt: skip


def _bins(values: np.ndarray) -> int:
    return int(min(40, max(8, math.sqrt(len(values)))))


def render(
    figure: Figure,
    format: Literal["png", "svg", "pdf"] = "png",
    theme: Theme = "light",
    engine: Engine = "matplotlib",
) -> bytes:
    buffer = io.BytesIO()
    draw_static(figure, theme, engine).savefig(buffer, format=format, facecolor="auto")
    return buffer.getvalue()


# -- interactive -----------------------------------------------------------------------


def draw_plotly(figure: Figure, theme: Theme = "light", animate: bool = False) -> Any:
    """Interactive figure. ``animate`` adds play controls that reveal time charts step by step."""
    from plotly import graph_objects as go
    from plotly.subplots import make_subplots

    colors = THEMES[theme]
    if figure.panels and figure.panels[0].kind == "table":
        return _plotly_table(figure, go, colors)
    if figure.panels and figure.panels[0].kind == "map":
        return _plotly_maps(figure, go, make_subplots, colors)
    count = len(figure.panels)
    columns = 1 if count == 1 else 2
    rows = math.ceil(count / columns)
    plot = make_subplots(
        rows, columns, subplot_titles=[p.title for p in figure.panels] if count > 1 else None,
        vertical_spacing=0.5 / rows / 1.8 if rows > 1 else 0, horizontal_spacing=0.09,
    )  # fmt: skip
    seen: set[str] = set()
    moving: list[tuple[int, Series]] = []
    for index, panel in enumerate(map(_with_dates, figure.panels)):
        place = {"row": index // columns + 1, "col": index % columns + 1}
        first = panel.series[0]
        for label, low, high, alpha in panel.bands:
            x = np.concatenate([first.x, first.x[::-1]])
            plot.add_scatter(
                x=x, y=np.concatenate([high, low[::-1]]), fill="toself", name=label,
                fillcolor=_rgba(colors.series[0], alpha), line={"width": 0}, hoverinfo="skip",
                legendgroup=label, showlegend=label not in seen, **place,
            )  # fmt: skip
            seen.add(label)
        # Plotly stacks grouped bars upwards; the first series belongs on top.
        for item in panel.series[:: -1 if panel.kind == "interval" else 1]:
            color = colors.series[item.color]
            if panel.kind == "bar":
                plot.add_bar(
                    x=item.x, y=item.y, orientation="h", marker={"color": color, "cornerradius": 4},
                    width=0.5, text=[f"{v:.2f}" for v in item.x], textposition="outside",
                    hovertemplate="%{y}: %{x:.3f}<extra></extra>", **place,
                )  # fmt: skip
                plot.update_xaxes(range=list(panel.limits or _CORRELATION), **place)
                continue
            if panel.kind == "interval":
                assert item.low is not None
                assert item.high is not None
                plot.add_bar(
                    x=item.x, y=item.y, orientation="h", name=item.label,
                    marker={"color": color, "cornerradius": 3}, showlegend=item.label not in seen,
                    # Plotly wants distances from the bar, which cannot be negative.
                    error_x={"type": "data", "symmetric": False, "color": colors.ink,
                             "thickness": 1.3, "width": 3,
                             "array": np.maximum(item.high - item.x, 0),
                             "arrayminus": np.maximum(item.x - item.low, 0)},
                    customdata=np.column_stack([item.low, item.high]),
                    hovertemplate="%{y}: %{x:.3f} (%{customdata[0]:.3f} to %{customdata[1]:.3f})",
                    **place,
                )  # fmt: skip
                seen.add(item.label)
                plot.update_xaxes(range=list(_share_limits(panel)), **place)
                continue
            if panel.kind == "density" and item is first:
                plot.add_histogram(
                    x=item.x, nbinsx=_bins(item.x), histnorm="probability density",
                    name=item.label, legendgroup=item.label, showlegend=item.label not in seen,
                    marker={"color": _rgba(color, 0.55),
                            "line": {"color": colors.surface, "width": 1}},
                    hovertemplate="%{x}: %{y:.3~g}<extra></extra>", **place,
                )  # fmt: skip
                seen.add(item.label)
                continue
            if item.points:
                single = len(item.x) == 1 and panel.kind == "scatter"
                plot.add_scatter(
                    x=item.x, y=item.y, name=item.label, mode="markers", legendgroup=item.label,
                    marker={"color": color, "size": 13 if single else 8,
                            "symbol": _SYMBOLS[item.color],
                            "line": {"color": colors.surface, "width": 1}},
                    showlegend=item.label not in seen,
                    hovertemplate="(%{x:.4~g}, %{y:.4~g})" if panel.kind == "scatter"
                    else "%{y:.4~g}", **place,
                )  # fmt: skip
                seen.add(item.label)
                continue
            if panel.kind == "histogram":
                plot.add_histogram(
                    x=item.x, nbinsx=_bins(item.x),
                    marker={"color": color, "line": {"color": colors.surface, "width": 2}},
                    hovertemplate="%{x}: %{y} runs<extra></extra>", **place,
                )  # fmt: skip
                continue
            fill: dict[str, Any] = {}
            if panel.kind == "stacked":
                fill = {"stackgroup": f"s{index}", "fillcolor": _rgba(color, 0.75)}
            elif panel.kind == "area":
                fill = {"fill": "tozeroy", "fillcolor": _rgba(color, 0.15)}
            if not panel.bands and panel.kind not in ("density", "curve"):
                moving.append((len(plot.data), item))  # a line that leaves its band confuses
            plot.add_scatter(
                x=item.x, y=item.y, name=item.label, mode="lines", legendgroup=item.label,
                line={"color": color, "width": 2}, showlegend=item.label not in seen,
                hovertemplate="%{y:.4~g}" if panel.kind != "phase" else "(%{x:.4~g}, %{y:.4~g})",
                **fill, **place,
            )  # fmt: skip
            seen.add(item.label)
        for label, value in panel.references:
            plot.add_hline(
                y=value, line={"color": colors.muted, "width": 1.2, "dash": "dash"},
                annotation={"text": label, "font": {"size": 11, "color": colors.muted}},
                annotation_position="top right", **place,
            )  # fmt: skip
        for label, value in panel.marks:
            dashed = {"color": colors.muted, "width": 1.4, "dash": "dash"}
            plot.add_vline(x=value, line=dashed, **place)
            plot.add_scatter(x=[None], y=[None], mode="lines", line=dashed, name=label,
                             legendgroup=label, showlegend=label not in seen,
                             **place)  # fmt: skip
            seen.add(label)
        for number, (left, right, bottom, top_) in enumerate(panel.boxes, 1):
            plot.add_shape(type="rect", x0=left, x1=right, y0=bottom, y1=top_,
                           line={"color": colors.ink, "width": 2}, **place)  # fmt: skip
            if len(panel.boxes) > 1:
                at_right, at_top = _CORNERS[(number - 1) % 4]
                plot.add_annotation(x=right if at_right else left, y=top_ if at_top else bottom,
                                    text=str(number), showarrow=False,
                                    xanchor="right" if at_right else "left",
                                    yanchor="top" if at_top else "bottom", bgcolor=colors.ink,
                                    font={"color": colors.surface}, **place)  # fmt: skip
        if panel.note:
            # Below the axis, where no legend, title or button can be.
            plot.add_annotation(
                text=escape(panel.note), x=1, y=0, xanchor="right", yanchor="top", yshift=-34,
                xref="x domain", yref="y domain", showarrow=False,
                font={"size": 11, "color": colors.muted}, **place,
            )  # fmt: skip
        # Dates explain themselves, and take the room of the title between rows of panels.
        shown = "" if panel.calendar and rows > 1 else panel.x_label
        plot.update_xaxes(title_text=shown, **place)
        plot.update_yaxes(title_text=panel.y_label, **place)
    lines = any(p.kind in ("line", "area", "stacked", "curve") for p in figure.panels)
    intervals = any(p.kind == "interval" for p in figure.panels)
    traces = sum(len(p.series) + len(p.bands) + len(p.marks) for p in figure.panels)
    # Panel titles sit just above the plots; legend and buttons go above those.
    top, height = 96 if count == 1 else 120, 460 if rows == 1 else 330 * rows
    above = 1 + (10 if count == 1 else 34) / (height - top - 56)
    plot.update_layout(
        title={"text": figure.title, "font": {"size": 16, "color": colors.ink},
               "yref": "container", "y": 1 - 12 / height, "yanchor": "top"},
        paper_bgcolor=colors.surface, plot_bgcolor=colors.surface,
        font={"family": "system-ui, sans-serif", "color": colors.muted, "size": 12},
        hovermode="x unified" if lines else "closest", showlegend=traces > 1,
        hoverlabel={"bgcolor": colors.surface, "font": {"color": colors.ink}},
        legend={"orientation": "h", "y": above, "yanchor": "bottom", "x": 1, "xanchor": "right",
                "font": {"color": colors.ink}, "traceorder": "reversed" if intervals else "normal"},
        margin={"l": 64, "r": 24, "t": top, "b": 56}, height=height,
        bargap=0.3 if intervals else 0.05,
    )  # fmt: skip
    grid = {"gridcolor": colors.grid, "zerolinecolor": colors.grid, "linecolor": colors.muted}
    plot.update_xaxes(showgrid=False, linecolor=colors.muted, zeroline=False)
    plot.update_yaxes(**grid)
    if animate and moving:
        _animate(plot, go, moving, colors, above)
    return plot


def _plotly_table(figure: Figure, go: Any, colors: Colors) -> Any:
    panel = figure.panels[0]
    head, body = panel.rows[0], panel.rows[1:]
    columns = [[escape(row[c]) for row in body] for c in range(len(head))]
    first = [colors.series[7] if row[0] == "Failed" else colors.ink for row in body]
    lines = sum(max(1, math.ceil(len(row[-1]) / 70), math.ceil(len(row[1]) / 38)) for row in body)
    table = go.Table(
        columnwidth=[1, 4, 7],
        header={"values": head, "align": "left", "fill": {"color": colors.surface},
                "font": {"color": colors.muted}, "line": {"color": colors.grid}},
        cells={"values": columns, "align": "left", "height": 26, "line": {"color": colors.grid},
               "fill": {"color": colors.surface},
               "font": {"color": [first, colors.ink, colors.ink]}},
    )  # fmt: skip
    title = figure.title + (f" ({panel.note})" if panel.note else "")
    plot = go.Figure(table)
    plot.update_layout(
        title={"text": title, "font": {"size": 16, "color": colors.ink}},
        paper_bgcolor=colors.surface, font={"family": "system-ui, sans-serif", "size": 13},
        margin={"l": 12, "r": 12, "t": 56, "b": 12}, height=130 + 20 * lines + 8 * len(body),
    )  # fmt: skip
    return plot


def _plotly_maps(figure: Figure, go: Any, make_subplots: Any, colors: Colors) -> Any:
    count = len(figure.panels)
    columns = 1 if count == 1 else 2
    rows = math.ceil(count / columns)
    titles = [escape(p.title) for p in figure.panels]
    plot = make_subplots(rows, columns, subplot_titles=titles if any(titles) else None,
                         horizontal_spacing=0.03, vertical_spacing=0.16 / rows)  # fmt: skip
    scale = _color_map(colors)
    steps = [[i / 4, color] for i, color in enumerate(colors.scale)]
    for index, panel in enumerate(figure.panels):
        view = panel.map
        assert view is not None
        place_ = {"row": index // columns + 1, "col": index % columns + 1}
        name = "" if index == 0 else str(index + 1)
        low, high = view.limits
        for place in view.places:
            red, green, blue, _ = scale((place.value - low) / (high - low), bytes=True)
            for ring in place.rings:
                closed = np.vstack([ring, ring[:1]])
                plot.add_scatter(
                    x=closed[:, 0], y=closed[:, 1], mode="lines", fill="toself",
                    fillcolor=f"rgb({red},{green},{blue})", hoverinfo="skip",
                    line={"color": colors.surface, "width": 1.5}, **place_,
                )  # fmt: skip
        for arrow in view.arrows:
            plot.add_annotation(
                x=arrow.x[1], y=arrow.y[1], ax=arrow.x[0], ay=arrow.y[0],
                xref=f"x{name}", yref=f"y{name}", axref=f"x{name}", ayref=f"y{name}",
                showarrow=True, arrowhead=2, arrowwidth=0.8 + 4 * arrow.width, arrowsize=0.8,
                arrowcolor=colors.muted, text="",
            )  # fmt: skip
        if view.arrows:  # annotations have no hover text of their own
            plot.add_scatter(
                x=[sum(a.x) / 2 for a in view.arrows], y=[sum(a.y) / 2 for a in view.arrows],
                mode="markers", marker={"size": 14, "opacity": 0},
                text=[a.text for a in view.arrows], hovertemplate="%{text}<extra></extra>",
                **place_,
            )  # fmt: skip
        # Circles over shapes show the size only; without a size, shapes need no circle.
        drawn = [p.size is not None or not p.rings for p in view.places]
        sizes = [
            (26 if p.size is None else 38 * math.sqrt(p.size)) if show else 0
            for p, show in zip(view.places, drawn, strict=True)
        ]
        plot.add_scatter(
            x=[p.x for p in view.places], y=[p.y for p in view.places], mode="markers+text",
            text=[f"{escape(p.label)}<br>{p.value:.3g}" for p in view.places],
            textposition=["bottom center" if show else "middle center" for show in drawn],
            textfont={
                "color": [colors.ink if show else _on_shape(p.value, view.limits, colors)
                          for p, show in zip(view.places, drawn, strict=True)],
                "shadow": [", ".join([f"0 0 3px {colors.surface}"] * 3) if show else "none"
                           for show in drawn],
            },
            marker={
                "size": sizes, "sizemin": 0, "color": [p.value for p in view.places],
                "colorscale": steps, "cmin": low, "cmax": high, "showscale": index == 0,
                "opacity": 1, "line": {"color": colors.ink, "width": 1},
                "colorbar": {"title": {"text": escape(view.unit), "side": "right"},
                             "thickness": 12, "len": 0.8, "outlinewidth": 0},
            },
            hovertemplate="%{text}<extra></extra>",
            **place_,
        )  # fmt: skip
        plot.update_xaxes(range=list(view.extent[:2]), visible=False, constrain="domain", **place_)
        plot.update_yaxes(range=list(view.extent[2:]), visible=False, scaleanchor=f"x{name}",
                          scaleratio=view.aspect, **place_)  # fmt: skip
    height = 520 if rows == 1 else 380 * rows
    if note := figure.panels[-1].note:
        plot.add_annotation(text=escape(note), x=0, y=0, xref="paper", yref="paper", yshift=-28,
                            xanchor="left", yanchor="top", showarrow=False,
                            font={"size": 11, "color": colors.muted})  # fmt: skip
    plot.update_layout(
        title={"text": escape(figure.title), "font": {"size": 16, "color": colors.ink}},
        paper_bgcolor=colors.surface, plot_bgcolor=colors.surface, showlegend=False,
        font={"family": "system-ui, sans-serif", "color": colors.muted, "size": 12},
        hoverlabel={"bgcolor": colors.surface, "font": {"color": colors.ink}},
        margin={"l": 24, "r": 24, "t": 76, "b": 56}, height=height,
    )  # fmt: skip
    return plot


def _animate(
    plot: Any, go: Any, moving: list[tuple[int, Series]], colors: Colors, above: float
) -> None:
    """Fix the axes at their full range, then grow every line over 60 frames."""
    for axis in ("xaxis", "yaxis"):
        ranges: dict[str, list[Any]] = {}
        for number, item in moving:
            key = getattr(plot.data[number], axis) or axis[0]
            values = item.x if axis == "xaxis" else item.y
            if plot.data[number].stackgroup:
                return  # stacked totals are easier to read complete
            low, high = np.nanmin(values), np.nanmax(values)
            if axis == "yaxis":
                references = [
                    shape.y0 for shape in plot.layout.shapes if shape.yref == (key or "y")
                ]
                low, high = min([low, *references]), max([high, *references])
            if key in ranges:
                low, high = min(low, ranges[key][0]), max(high, ranges[key][1])
            ranges[key] = [low, high]
        for key, (low, high) in ranges.items():
            # Dates, which only occur on the x axis, cannot be padded with a number.
            pad = 0.0 if axis == "xaxis" else (high - low) * 0.05 or 1.0
            plot.layout[f"{axis}{key[1:]}"].range = [low - pad, high + pad] if pad else [low, high]
    numbers = [n for n, _ in moving]
    longest = max(len(s.x) for _, s in moving)
    plot.frames = [
        go.Frame(
            name=str(step), traces=numbers,
            data=[go.Scatter(x=s.x[:end], y=s.y[:end]) for _, s in moving],
        )
        for step, end in enumerate(np.linspace(1, longest, 60).astype(int))
    ]  # fmt: skip
    play = {"frame": {"duration": 40, "redraw": False}, "transition": {"duration": 0},
            "fromcurrent": True}  # fmt: skip
    stop = {"frame": {"duration": 0, "redraw": False}, "mode": "immediate"}
    plot.update_layout(
        updatemenus=[
            {
                "type": "buttons", "direction": "left", "showactive": False,
                "x": 0, "xanchor": "left", "y": above, "yanchor": "bottom",
                "bgcolor": colors.surface, "bordercolor": colors.grid,
                "font": {"color": colors.ink},
                "buttons": [
                    {"label": "Play", "method": "animate", "args": [None, play]},
                    {"label": "Pause", "method": "animate", "args": [[None], stop]},
                ],
            }
        ]
    )  # fmt: skip


def _rgba(color: str, alpha: float) -> str:
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red},{green},{blue},{alpha})"
