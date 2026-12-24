"""Results as tables plus metadata: one form for storage, charts, reports and the API."""

from __future__ import annotations

import dataclasses
import itertools
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from .analysis import OptimizationResult, SensitivityResult
from .compiler import CompiledModel
from .dates import labels as date_labels
from .decisions import CalibrationResult, CheckResult, PolicyResult, TestReport
from .discovery import DiscoveryResult
from .errors import Issue, ModelError
from .expressions import base_name, flat_id
from .forecast import ForecastResult
from .information import InformationResult
from .schema import Model
from .simulate import SimulationResult

Kind = Literal[
    "simulate", "sensitivity", "optimize", "calibrate", "policy", "test",
    "forecast", "discover", "information",
]  # fmt: skip
_MAIN_TABLES = {
    "sensitivity": "bands", "test": "tests", "forecast": "bands", "discover": "samples",
    "information": "samples",
}  # fmt: skip
_BAND_COLUMNS = ["p05", "p25", "p50", "p75", "p95", "mean"]
MAX_DRAWS = 2000  # posterior draws in a payload; all of them are stored


@dataclass(slots=True)
class RunOutput:
    """Everything one run produced.

    Tables by kind: ``simulate`` has ``series`` (scenario, time, variables); ``sensitivity`` has
    ``bands`` (output, time, percentiles) and ``samples``; ``optimize`` has ``series`` and
    ``history``; ``calibrate`` has ``series``, ``bands``, ``samples`` (draws from the posterior)
    and ``observed`` (the data points); ``policy`` has ``series`` and ``front`` (one row per
    policy); ``test`` has ``tests`` and ``times``; ``forecast`` has ``bands`` and ``points`` (the
    data), both by check; ``discover`` and ``information`` have ``samples`` (one row per run or
    future) and ``times``, and ``information`` also ``curves``.

    If the model has a ``time.origin``, tables with a ``time`` also have the ``date``.
    """

    meta: dict[str, Any]
    tables: dict[str, pd.DataFrame]

    @property
    def kind(self) -> Kind:
        return self.meta["kind"]  # type: ignore[no-any-return]

    def save(self, folder: str | Path) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for name, table in self.tables.items():
            table.to_parquet(folder / f"{name}.parquet", index=False)
        text = json.dumps({**self.meta, "tables": list(self.tables)}, indent=2, ensure_ascii=False)
        (folder / "result.json").write_text(text, encoding="utf-8")
        return folder

    @staticmethod
    def load(folder: str | Path) -> RunOutput:
        folder = Path(folder)
        meta = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        names = meta.pop("tables")
        return RunOutput(meta, {n: pd.read_parquet(folder / f"{n}.parquet") for n in names})

    @property
    def main_table(self) -> pd.DataFrame:
        """What an export contains. It is one of the tables, so it is also stored as a file."""
        return self.tables[_MAIN_TABLES.get(self.kind, "series")]


def variable_info(model: Model, ids: Iterable[str]) -> list[dict[str, str]]:
    described = model.variables()
    found = []
    for identifier in ids:
        name = base_name(identifier)
        kind, item = described[name]
        label = (item.label or name.replace("_", " ")) + identifier[len(name) :]
        found.append(
            {"id": identifier, "label": label, "unit": item.unit, "kind": kind, "doc": item.doc}
        )
    return found


def chart_specs(compiled: CompiledModel) -> list[dict[str, Any]]:
    """Charts of the model, or one per stock when it defines none."""
    model = compiled.model
    charts = [chart.model_dump() for chart in model.charts]
    if not charts:
        names = list(model.stocks) or list(dict.fromkeys(map(base_name, compiled.outputs)))
        items = model.variables()
        charts = [
            {
                "title": (items[n][1].label or n.replace("_", " ")).capitalize(),
                "kind": "line",
                "x": "time",
                "y": [n],
            }
            for n in names[:6]
        ]
    return [{"id": f"chart-{i}", **chart} for i, chart in enumerate(charts, 1)]


def map_specs(compiled: CompiledModel) -> list[dict[str, Any]]:
    """The maps of the model, with the ids of the variables of every place."""
    model = compiled.model
    items = model.variables()
    found = []
    for name, item in model.maps.items():

        def ids(variable: str | None, place: str) -> str | None:
            return None if variable is None else flat_id(variable, (place,))

        shown = items[item.color][1]
        dims = compiled.dims_of[item.flows] if item.flows is not None else []
        found.append(
            {
                "id": name,
                "title": item.title or (shown.label or item.color.replace("_", " ")).capitalize(),
                "dimension": item.dimension,
                "coordinates": item.coordinates,
                "places": [
                    {
                        "name": place,
                        "label": place.replace("_", " "),
                        "x": item.places[place][0],
                        "y": item.places[place][1],
                        "shape": item.shapes.get(place, []),
                        "color": ids(item.color, place),
                        "size": ids(item.size, place),
                    }
                    for place in model.dimensions[item.dimension]
                ],
                "color": item.color,
                "size": item.size,
                "unit": shown.unit,
                "flows": [
                    {"from": a, "to": b, "variable": flat_id(item.flows or "", (a, b))}
                    for a, b in (
                        itertools.product(*(model.dimensions[d] for d in dims)) if dims else ()
                    )
                    if a != b
                ],
                "flow_unit": items[item.flows][1].unit if item.flows is not None else "",
            }
        )
    return found


def maps_shown(output: RunOutput, names: Iterable[str]) -> list[dict[str, Any]]:
    """Maps that can be drawn from the given variables.

    Constants, such as the area of a region, are found in the parameters of the datasets.
    """
    meta = output.meta
    if output.kind == "test":
        return []  # only the verdicts are kept
    available = set(names) | set(meta["datasets"][0]["parameters"] if "datasets" in meta else [])

    def used(item: Mapping[str, Any]) -> set[str]:
        places = {p[key] for p in item["places"] for key in ("color", "size")}
        return (places | {f["variable"] for f in item["flows"]}) - {None}

    return [item for item in meta.get("maps", []) if used(item) <= available]


def goal_unit(unit: str, reduce: str, time_unit: str) -> str:
    """The unit of a reduced variable: an integral over time multiplies by the unit of time."""
    if reduce != "integral":
        return unit
    per = f"/{time_unit}"
    if time_unit and unit.endswith(per):
        return unit.removesuffix(per)
    return f"{unit}*{time_unit}".strip("*")


def _dates(times: Iterable[float], meta: Mapping[str, Any]) -> list[str] | None:
    origin = meta.get("time_origin")
    return date_labels(times, origin, meta["time_unit"]) if origin else None


def _output(meta: dict[str, Any], tables: dict[str, pd.DataFrame]) -> RunOutput:
    """Adds the date of every time, next to it."""
    if meta["time_origin"]:
        for table in tables.values():
            if "time" not in table:
                continue
            times = table["time"].dropna().unique()
            dates = _dates(times, meta)
            if dates is not None:
                # A variable of the model may already be called that.
                name = "date" if "date" not in table else "calendar_date"
                column = table["time"].map(dict(zip(times, dates, strict=True)))
                table.insert(list(table.columns).index("time") + 1, name, column)
    return RunOutput(meta, tables)


def _base_meta(
    compiled: CompiledModel, kind: Kind, time_unit: str, ids: Iterable[str]
) -> dict[str, Any]:
    model = compiled.model
    return {
        "kind": kind,
        "model": {
            "name": model.name,
            "title": model.display_title,
            "description": model.description,
        },
        "time_unit": time_unit,
        "time_origin": model.time.origin,
        "variables": variable_info(model, ids),
        "charts": chart_specs(compiled),
        "maps": map_specs(compiled),
    }


def _stack(runs: list[SimulationResult]) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    frames = []
    for result in runs:
        frame = result.frame.reset_index()
        frame.insert(0, "scenario", result.name)
        frames.append(frame)
    datasets = [
        {
            "name": r.name,
            "title": r.title,
            "parameters": r.parameters,
            "summary": r.summary().to_dict(orient="index"),
        }
        for r in runs
    ]
    return pd.concat(frames, ignore_index=True), datasets


def from_simulations(compiled: CompiledModel, runs: list[SimulationResult]) -> RunOutput:
    series, datasets = _stack(runs)
    meta = _base_meta(compiled, "simulate", runs[0].time.unit, runs[0].frame.columns)
    return _output({**meta, "datasets": datasets}, {"series": series})


def _stack_bands(bands: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    frames = []
    for name, band in bands.items():
        frame = band.reset_index()
        frame.insert(0, "output", name)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def from_sensitivity(compiled: CompiledModel, result: SensitivityResult) -> RunOutput:
    samples = pd.concat(
        [result.parameters.add_prefix("parameter:"), result.finals.add_prefix("final:")], axis=1
    )
    meta = _base_meta(compiled, "sensitivity", compiled.model.time.unit, result.bands)
    sobol = None
    if result.sobol is not None:
        sobol = {name: table.to_dict(orient="index") for name, table in result.sobol.items()}
    details = {
        "runs": result.runs,
        "failed_runs": result.failed_runs,
        "influence": result.influence.to_dict(orient="index"),
        "sobol": sobol,
        "spec": result.spec.model_dump(mode="json"),
    }
    return _output({**meta, **details}, {"bands": _stack_bands(result.bands), "samples": samples})


def from_optimization(compiled: CompiledModel, result: OptimizationResult) -> RunOutput:
    series, datasets = _stack(result.runs)
    first = result.runs[0]
    meta = _base_meta(compiled, "optimize", first.time.unit, first.frame.columns)
    spec = result.spec
    chart = {
        "id": "objective-variable",
        "title": variable_info(compiled.model, [spec.variable])[0]["label"].capitalize(),
        "kind": "line",
        "x": "time",
        "y": [spec.variable, *([spec.data] if spec.data else [])],
    }
    details = {
        "charts": [chart, *meta["charts"]],
        "datasets": datasets,
        "goal": spec.goal,
        "variable": spec.variable,
        "best": {"value": result.value, "parameters": result.parameters},
        "baseline": result.baseline,
        "evaluations": result.evaluations,
        "spec": spec.model_dump(mode="json"),
    }
    history = pd.DataFrame(result.history, columns=["evaluation", "value", "best"])
    return _output({**meta, **details}, {"series": series, "history": history})


def from_calibration(compiled: CompiledModel, result: CalibrationResult) -> RunOutput:
    series, datasets = _stack(result.runs)
    first, spec = result.runs[0], result.spec
    meta = _base_meta(compiled, "calibrate", first.time.unit, first.frame.columns)
    details = {
        "datasets": datasets,
        "evaluations": result.evaluations,
        "acceptance": result.acceptance,
        "parameters": result.parameters.to_dict(orient="index"),
        "converged": result.converged,
        "observations": [{"variable": o.variable, "data": o.data} for o in spec.observations],
        "spec": spec.model_dump(mode="json"),
    }
    tables = {
        "series": series,
        "bands": _stack_bands(result.bands),
        "samples": result.samples,
        "observed": result.observed,
    }
    return _output({**meta, **details}, tables)


def from_policy(compiled: CompiledModel, result: PolicyResult) -> RunOutput:
    series, datasets = _stack(result.runs)
    first, spec = result.runs[0], result.spec
    meta = _base_meta(compiled, "policy", first.time.unit, first.frame.columns)
    goals = [
        {
            "label": goal.label or _goal_label(compiled.model, goal.variable, goal.reduce),
            "variable": goal.variable,
            "goal": goal.goal,
            "reduce": goal.reduce,
        }
        for goal in spec.objectives
    ]
    front = result.parameters.add_prefix("parameter:")
    for index, column in enumerate(result.objectives.T):
        front[f"objective:{index}"] = column
    details = {
        "datasets": datasets,
        "evaluations": result.evaluations,
        "futures": result.futures,
        "measure": spec.measure,
        "objectives": goals,
        "baseline": result.baseline,
        "feasible": result.feasible,
        "balanced": result.balanced,
        "spec": spec.model_dump(mode="json"),
    }
    return _output({**meta, **details}, {"series": series, "front": front})


def _goal_label(model: Model, variable: str, reduce: str) -> str:
    label = variable_info(model, [variable])[0]["label"]
    words = {"final": "Final", "mean": "Mean", "min": "Lowest", "max": "Highest"}
    return f"{words.get(reduce, 'Total')} {label}"


def from_tests(compiled: CompiledModel, result: TestReport) -> RunOutput:
    meta = _base_meta(compiled, "test", compiled.model.time.unit, compiled.outputs)
    rows = [dataclasses.asdict(test) for test in result.tests]
    details = {"charts": [], "passed": result.passed, "failed": result.failed}
    tests = pd.DataFrame(rows, columns=[f.name for f in dataclasses.fields(CheckResult)])
    tables = {
        "tests": tests.astype({"time": float}),
        "times": pd.DataFrame({"time": result.times}),
    }
    return _output({**meta, **details}, tables)


def from_forecast(compiled: CompiledModel, result: ForecastResult) -> RunOutput:
    pairs = [name for o in result.calibration.observations for name in (o.variable, o.data)]
    ids = list(dict.fromkeys(pairs))
    meta = _base_meta(compiled, "forecast", compiled.model.time.unit, ids)
    bands: list[pd.DataFrame] = []
    points: list[pd.DataFrame] = []
    checks = []
    for number, check in enumerate(result.checks):
        forecasts = []
        for index, item in enumerate(check.forecasts):
            keys: dict[str, Any] = {"check": number, "forecast": index, "cutoff": check.cutoff,
                    "variable": item.variable, "data": item.data}  # fmt: skip
            for frames, table in ((bands, item.bands.reset_index()), (points, item.points.copy())):
                for place, (key, value) in enumerate(keys.items()):
                    table.insert(place, key, value)
                frames.append(table)
            score = None if item.score is None else dataclasses.asdict(item.score)
            forecasts.append({"variable": item.variable, "data": item.data, "score": score})
        ranges = check.parameters[["p05", "p50", "p95"]].to_dict(orient="index")
        checks.append(
            {"from": check.cutoff, "to": check.to, "converged": check.converged,
             "parameters": ranges, "forecasts": forecasts}
        )  # fmt: skip
    details = {
        "charts": [],
        "calibration": result.spec.calibration,
        "checks": checks,
        "scores": [
            {"variable": variable, "data": data, "score": dataclasses.asdict(score)}
            for variable, data, score in result.scores
        ],
        "warnings": result.warnings,
        "evaluations": result.evaluations,
        "spec": result.spec.model_dump(mode="json"),
    }
    tables = {
        "bands": pd.concat(bands, ignore_index=True),
        "points": pd.concat(points, ignore_index=True),
    }
    return _output({**meta, **details}, tables)


def from_discovery(compiled: CompiledModel, result: DiscoveryResult) -> RunOutput:
    goal = result.spec.outcome
    meta = _base_meta(compiled, "discover", compiled.model.time.unit, [goal.variable])
    details = {
        "charts": [],
        "runs": result.runs,
        "failed_runs": result.failed_runs,
        "outcome": {
            "variable": goal.variable,
            "label": _goal_label(compiled.model, goal.variable, goal.reduce),
            "reduce": goal.reduce, "min": goal.min, "max": goal.max,
        },
        "of_interest": int(result.of_interest.sum()),
        "boxes": [dataclasses.asdict(box) for box in result.boxes],
        "path": [
            {"coverage": coverage, "density": density, "restricted": restricted}
            for coverage, density, restricted in result.path
        ],
        "importance": result.importance,
        "spec": result.spec.model_dump(mode="json"),
    }  # fmt: skip
    samples = result.parameters.add_prefix("parameter:")
    samples["outcome"], samples["of_interest"] = result.outcome, result.of_interest
    times = pd.DataFrame({"time": result.times})
    return _output({**meta, **details}, {"samples": samples, "times": times})


def from_information(compiled: CompiledModel, result: InformationResult) -> RunOutput:
    model, goal = compiled.model, result.spec.objective
    meta = _base_meta(compiled, "information", model.time.unit, [goal.variable])
    values = result.objectives.to_numpy()
    ranked = values if goal.goal == "maximize" else -values
    winners = ranked == ranked.max(axis=1, keepdims=True)
    shares = (winners / winners.sum(axis=1, keepdims=True)).mean(axis=0)  # ties are divided
    options = []
    for index, name in enumerate(result.spec.options):
        low, high = np.percentile(values[:, index], [5, 95])
        title = "Base" if name == "base" else model.scenarios[name].title or name
        options.append(
            {"name": name, "title": title, "mean": float(values[:, index].mean()),
             "p05": float(low), "p95": float(high), "best_share": float(shares[index])}
        )  # fmt: skip
    unit = variable_info(model, [goal.variable])[0]["unit"]
    details = {
        "charts": [],
        "runs": result.runs,
        "failed_runs": result.failed_runs,
        "objective": {
            "variable": goal.variable,
            "label": goal.label or _goal_label(model, goal.variable, goal.reduce),
            "unit": goal_unit(unit, goal.reduce, model.time.unit),
            "goal": goal.goal,
            "reduce": goal.reduce,
        },
        "options": options,
        "chosen": result.chosen,
        "perfect": result.perfect,
        "parameters": {
            name: {
                "value": item.value, "low": item.low, "high": item.high,
                "share": item.value / result.perfect if result.perfect > 0 else 0.0,
            }
            for name, item in result.values.items()
        },
        "spec": result.spec.model_dump(mode="json"),
    }  # fmt: skip
    curves = []
    for name, table in result.curves.items():
        frame = table.add_prefix("option:").reset_index()
        frame.insert(0, "parameter", name)
        curves.append(frame)
    samples = [result.parameters.add_prefix("parameter:"), result.objectives.add_prefix("option:")]
    tables = {
        "samples": pd.concat(samples, axis=1),
        "curves": pd.concat(curves, ignore_index=True),
        "times": pd.DataFrame({"time": result.times}),
    }
    return _output({**meta, **details}, tables)


def select_points(values: np.ndarray, limit: int) -> np.ndarray:
    """Row numbers for a chart of at most ``limit`` points that keeps short spikes.

    Rows are divided into buckets; from each, the row that departs most from its bucket's mean
    in any column is kept, together with the first and last rows.
    """
    count = len(values)
    if limit < 3 or count <= limit:
        return np.arange(count)
    spread = np.ptp(values, axis=0)
    scaled = values / np.where(spread > 0, spread, 1.0)
    edges = np.linspace(1, count - 1, limit - 1).astype(int)
    chosen = [0]
    for start, stop in itertools.pairwise(edges):
        bucket = scaled[start:stop]
        chosen.append(start + int(np.abs(bucket - bucket.mean(axis=0)).max(axis=1).argmax()))
    return np.array([*chosen, count - 1])


def _numbers(values: Any) -> list[float | None]:
    """JSON has no NaN or infinity; they become null."""
    found = np.asarray(values, dtype=float)
    listed: list[float | None] = found.tolist()
    for index in np.flatnonzero(~np.isfinite(found)):
        listed[index] = None
    return listed


def expand_names(requested: Iterable[str], available: Iterable[str]) -> list[str]:
    """Match names, letting a base name stand for every element of its array."""
    options = list(available)
    chosen: dict[str, None] = {}
    for name in requested:
        matches = [o for o in options if o == name or base_name(o) == name]
        if not matches:
            raise ModelError([Issue("variables", f"unknown variable '{name}'")])
        chosen.update(dict.fromkeys(matches))
    return list(chosen)


def payload(
    output: RunOutput, variables: Iterable[str] | None = None, max_points: int | None = None
) -> dict[str, Any]:
    """The JSON document described in ``apps/backend/docs/api.md``."""
    meta = output.meta
    ids = [v["id"] for v in meta["variables"]]
    names = expand_names(variables, ids) if variables is not None else ids
    common = {
        "kind": meta["kind"],
        "model": meta["model"],
        "variables": [v for v in meta["variables"] if v["id"] in set(names)],
        "charts": meta["charts"],
        "maps": maps_shown(output, names),
    }

    def clock(times: np.ndarray) -> dict[str, Any]:
        values = times.tolist()
        return {"unit": meta["time_unit"], "values": values, "dates": _dates(values, meta)}

    def limited(blocks: list[np.ndarray]) -> np.ndarray:
        stacked = np.nan_to_num(np.concatenate(blocks, axis=1)) if blocks else np.empty((0, 0))
        return select_points(stacked, max_points or len(stacked))

    if output.kind == "sensitivity":
        groups = dict(iter(output.tables["bands"].groupby("output", sort=False)))
        rows = limited([groups[n][_BAND_COLUMNS].to_numpy() for n in names])
        samples = output.tables["samples"]
        times = next(iter(groups.values()))["time"].to_numpy()[rows]
        return {
            **common,
            "time": clock(times),
            "runs": meta["runs"],
            "failed_runs": meta["failed_runs"],
            "influence": {n: meta["influence"][n] for n in names},
            "sobol": {n: meta["sobol"][n] for n in names} if meta.get("sobol") else None,
            "bands": _bands(groups, names, rows),
            "samples": {
                "parameters": {
                    c.removeprefix("parameter:"): _numbers(samples[c])
                    for c in map(str, samples)
                    if c.startswith("parameter:")
                },
                "finals": {n: _numbers(samples[f"final:{n}"]) for n in names},
            },
        }

    if output.kind == "test":
        times = output.tables["times"]["time"].to_numpy()
        rows = select_points(times[:, None], max_points or len(times))
        return {
            **common,
            "time": clock(times[rows]),
            "passed": meta["passed"],
            "failed": meta["failed"],
            "tests": [
                {
                    **{k: str(row[k]) for k in ("name", "title", "message")},
                    **{k: bool(row[k]) for k in ("automatic", "passed")},
                    "time": _numbers([row["time"]])[0],
                }
                for row in output.tables["tests"].to_dict(orient="records")
            ],
        }

    if output.kind == "forecast":
        return {**common, **_forecasts(output, names, limited, clock)}
    if output.kind in ("discover", "information"):
        times = output.tables["times"]["time"].to_numpy()
        rows = select_points(times[:, None], max_points or len(times))
        found = _discovered(output) if output.kind == "discover" else _valued(output)
        return {**common, "time": clock(times[rows]), **found}

    series = output.tables["series"]
    frames = dict(iter(series.groupby("scenario", sort=False)))
    groups, observed = {}, []
    if output.kind == "calibrate":
        groups = dict(iter(output.tables["bands"].groupby("output", sort=False)))
        observed = [n for n in names if n in groups]
    blocks = [f[names].to_numpy() for f in frames.values()] if names else []
    rows = limited([*blocks, *(groups[n][_BAND_COLUMNS].to_numpy() for n in observed)])
    times = next(iter(frames.values()))["time"].to_numpy()[rows]
    result = {
        **common,
        "time": clock(times),
        "datasets": [
            {
                "name": d["name"],
                "title": d["title"],
                "parameters": d["parameters"],
                "summary": {n: d["summary"][n] for n in names},
                "series": {n: _numbers(frames[d["name"]][n].to_numpy()[rows]) for n in names},
            }
            for d in meta["datasets"]
        ],
    }
    if output.kind == "optimize":
        history = output.tables["history"]
        result |= {k: meta[k] for k in ("goal", "variable", "best", "baseline", "evaluations")}
        result["history"] = [
            {"evaluation": int(e), "value": v, "best": b}
            for e, v, b in zip(
                history["evaluation"],
                _numbers(history["value"]),
                _numbers(history["best"]),
                strict=True,
            )
        ]
    keys: tuple[str, ...]
    if output.kind == "calibrate":
        draws = output.tables["samples"].iloc[:MAX_DRAWS]
        keys = ("evaluations", "acceptance", "parameters", "converged")
        result |= {k: meta[k] for k in keys}
        points = output.tables["observed"]
        result["observations"] = []
        for item in meta["observations"]:
            same = points[
                (points["variable"] == item["variable"]) & (points["data"] == item["data"])
            ]
            pairs = same[["time", "value"]].to_numpy(dtype=float).tolist()
            result["observations"].append({**item, "points": pairs})
        result["samples"] = {str(c): _numbers(draws[c]) for c in draws}
        result["bands"] = _bands(groups, observed, rows)
    if output.kind == "policy":
        front = output.tables["front"]
        chosen = [c for c in map(str, front) if c.startswith("parameter:")]
        goals = [f"objective:{i}" for i in range(len(meta["objectives"]))]
        keys = ("evaluations", "futures", "measure", "objectives", "feasible", "balanced")
        result |= {k: meta[k] for k in keys}
        result["baseline"] = _numbers(meta["baseline"])
        result["front"] = [
            {
                "parameters": {c.removeprefix("parameter:"): float(row[c]) for c in chosen},
                "objectives": _numbers([row[g] for g in goals]),
            }
            for row in front.to_dict(orient="records")
        ]
    return result


def _forecasts(
    output: RunOutput,
    names: list[str],
    limited: Callable[[list[np.ndarray]], np.ndarray],
    clock: Callable[[np.ndarray], dict[str, Any]],
) -> dict[str, Any]:
    meta, keys = output.meta, ["check", "forecast"]
    groups = dict(iter(output.tables["bands"].groupby(keys, sort=False)))
    points = dict(iter(output.tables["points"].groupby(keys, sort=False)))
    rows = limited([group[_BAND_COLUMNS].to_numpy() for group in groups.values()])
    checks = []
    for number, check in enumerate(meta["checks"]):
        forecasts = []
        for index, item in enumerate(check["forecasts"]):
            if item["variable"] not in names:
                continue
            table = points[(number, index)]
            seen = [
                {"time": time, "value": value, "seen": bool(used)}
                for time, value, used in zip(
                    table["time"].tolist(), table["value"].tolist(), table["seen"], strict=True
                )
            ]
            band = _bands({"": groups[(number, index)]}, [""], rows)[""]
            forecasts.append({**item, "bands": band, "points": seen})
        checks.append({**check, "forecasts": forecasts})
    return {
        "time": clock(next(iter(groups.values()))["time"].to_numpy()[rows]),
        "calibration": meta["calibration"],
        "checks": checks,
        "scores": [item for item in meta["scores"] if item["variable"] in names],
        "warnings": meta["warnings"],
    }


def _columns(table: pd.DataFrame, prefix: str) -> dict[str, list[float | None]]:
    chosen = [c for c in map(str, table) if c.startswith(prefix)]
    return {c.removeprefix(prefix): _numbers(table[c]) for c in chosen}


def _discovered(output: RunOutput) -> dict[str, Any]:
    keys = ("runs", "failed_runs", "outcome", "of_interest", "boxes", "path", "importance")
    samples = output.tables["samples"]
    return {
        **{key: output.meta[key] for key in keys},
        "samples": {
            "parameters": _columns(samples, "parameter:"),
            "outcome": _numbers(samples["outcome"]),
            "of_interest": [bool(value) for value in samples["of_interest"]],
        },
    }


def _valued(output: RunOutput) -> dict[str, Any]:
    keys = ("runs", "failed_runs", "objective", "options", "chosen", "perfect", "parameters")
    curves = output.tables["curves"].groupby("parameter", sort=False)
    return {
        **{key: output.meta[key] for key in keys},
        "curves": {
            str(name): {"x": _numbers(table["x"]), "options": _columns(table, "option:")}
            for name, table in curves
        },
    }


def _bands(
    groups: Mapping[Any, pd.DataFrame], names: Iterable[str], rows: np.ndarray
) -> dict[str, dict[str, list[float | None]]]:
    return {n: {c: _numbers(groups[n][c].to_numpy()[rows]) for c in _BAND_COLUMNS} for n in names}


def labels(output: RunOutput) -> Mapping[str, dict[str, str]]:
    return {v["id"]: v for v in output.meta["variables"]}
