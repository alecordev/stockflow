"""HTML report: charts, statistics and assumptions in one file, interactive or for conversion."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
from typing import Any

from .charts import THEMES, Theme, build_figures, draw_plotly
from .dates import labels as date_labels
from .mathml import to_mathml
from .results import RunOutput, labels

_KINDS = {
    "simulate": "Simulation",
    "sensitivity": "Sensitivity analysis",
    "optimize": "Optimisation",
    "calibrate": "Bayesian calibration",
    "policy": "Policy search",
    "test": "Tests",
    "forecast": "Forecast check",
    "discover": "Scenario discovery",
    "information": "Value of information",
}


#: A longer table helps no reader; the data has all rows.
_MOST_ROWS = 1000


def _number(value: float) -> str:
    return f"{value:,.4g}" if abs(value) < 1000 else f"{value:,.0f}"


def _table(head: list[str], rows: list[list[Any]]) -> str:
    def cell(value: Any) -> str:
        if isinstance(value, (int, float)):
            return f'<td class="n">{_number(value)}</td>'
        return f"<td>{escape(str(value))}</td>"

    header = "".join(f"<th>{escape(h)}</th>" for h in head)
    shown = rows[:_MOST_ROWS]
    body = "".join(f"<tr>{''.join(map(cell, row))}</tr>" for row in shown)
    more = (
        f"<p>The first {_MOST_ROWS:,} of {len(rows):,} rows.</p>" if len(rows) > len(shown) else ""
    )
    # Widths let Word and LaTeX wrap the cells; browsers get them reset by the style sheet.
    first = 100 * 2 / (len(head) + 1)
    widths = [first, *([(100 - first) / (len(head) - 1)] * (len(head) - 1))]
    columns = "".join(f'<col style="width: {width:.1f}%">' for width in widths)
    return (
        f'<div class="scroll"><table><colgroup>{columns}</colgroup><thead><tr>{header}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>{more}"
    )


def _tables(output: RunOutput) -> str:
    meta, info = output.meta, labels(output)
    parts: list[str] = []
    if output.kind == "optimize":
        verb = {"maximize": "Highest", "minimize": "Lowest", "fit": "Smallest error of"}
        rows: list[list[Any]] = [
            [name, value] for name, value in meta["best"]["parameters"].items()
        ]
        parts.append(
            f"<h2>Result</h2><p>{verb[meta['goal']]} {escape(info[meta['variable']]['label'])}: "
            f"<b>{_number(meta['best']['value'])}</b> (baseline {_number(meta['baseline'])}, "
            f"{meta['evaluations']} evaluations).</p>" + _table(["Parameter", "Best value"], rows)
        )
    if output.kind == "sensitivity":
        final = output.tables["bands"].groupby("output", sort=False).last()
        rows = [
            [info[str(name)]["label"], *(float(row[c]) for c in ("p05", "p50", "p95", "mean"))]
            for name, row in final.iterrows()
        ]
        failed = f", {meta['failed_runs']} failed" if meta["failed_runs"] else ""
        parts.append(
            f"<h2>Final values</h2><p>{meta['runs']} runs{failed}.</p>"
            + _table(["Variable", "5%", "Median", "95%", "Mean"], rows)
        )
        for name, shares in (meta.get("sobol") or {}).items():
            columns = ("first", "first_low", "first_high", "total", "total_low", "total_high")
            rows = [[p, *(row[k] for k in columns)] for p, row in shares.items()]
            head = ["Parameter", "Alone", "from", "to", "With interactions", "from", "to"]
            title = f"Share of the variance of {info[name]['label']}"
            parts.append(f"<h2>{escape(title)}</h2>" + _table(head, rows))
        return "".join(parts)
    if output.kind == "test":
        return ""  # the figure is the table
    if output.kind == "forecast":
        return _forecasts(meta, info)
    if output.kind == "discover":
        return _discovery(meta)
    if output.kind == "information":
        return _information(meta)
    if output.kind == "calibrate":
        parts.append(_posterior(meta))
    if output.kind == "policy":
        parts.append(_policies(output))
    keys = ("initial", "final", "min", "max", "mean")
    main = [v for v in info if info[v]["kind"] in ("stock", "flow")] or list(info)
    for dataset in meta["datasets"]:
        rows = [[info[v]["label"], info[v]["unit"], *(dataset["summary"][v][k] for k in keys)]
                for v in main]  # fmt: skip
        head = ["Variable", "Unit", "Initial", "Final", "Minimum", "Maximum", "Mean"]
        parts.append(f"<h2>{escape(dataset['title'])}</h2>" + _table(head, rows))
        constants = [[name, value] for name, value in dataset["parameters"].items()]
        if constants:
            parts.append(
                "<details><summary>Constants</summary>"
                + _table(["Name", "Value"], constants)
                + "</details>"
            )
    return "".join(parts)


def _posterior(meta: Mapping[str, Any]) -> str:
    keys = ("p50", "p05", "p95", "mean", "best", "before", "rhat", "ess")
    rows = [[name, *(row[k] for k in keys)] for name, row in meta["parameters"].items()]
    if meta["converged"]:
        verdict = "The independent groups of chains agree, so these numbers can be trusted."
    else:
        verdict = (
            "The chains did not converge: do not rely on these numbers. Take more samples, or "
            "calibrate fewer parameters. The data may not tell some of them apart."
        )
    head = ["Parameter", "Median", "5%", "95%", "Mean", "Best fit", "In the model",
            "R-hat (below 1.05)", "Effective draws (above 200)"]  # fmt: skip
    return f"<h2>Parameters given the data</h2><p>{verdict}</p>" + _table(head, rows)


def _policies(output: RunOutput) -> str:
    meta, front = output.meta, output.tables["front"]
    goals = [f"{g['label']} ({g['goal'][:3]})" for g in meta["objectives"]]
    names = [c for c in map(str, front) if c.startswith("parameter:")]
    columns = [*(f"objective:{i}" for i in range(len(goals))), *names]
    rows: list[list[Any]] = [
        [("Balanced" if i == meta["balanced"] else str(i + 1)), *(float(row[c]) for c in columns)]
        for i, row in enumerate(front.to_dict(orient="records"))
    ]
    rows.insert(0, ["Model as it is", *meta["baseline"], *([""] * len(names))])
    text = f"{meta['evaluations']} simulations"
    if meta["futures"] > 1:
        judged = {"mean": "the mean", "worst": "the worst case", "p10": "the value that 90% beat"}
        text += f"; each policy is judged by {judged[meta['measure']]} of {meta['futures']} futures"
    if not meta["feasible"]:
        text += ". <b>No policy meets all constraints; these come closest</b>"
    head = ["Policy", *goals, *(n.removeprefix("parameter:") for n in names)]
    return f"<h2>Best compromises</h2><p>{text}.</p>" + _table(head, rows)


def _forecasts(meta: Mapping[str, Any], info: Mapping[str, Mapping[str, str]]) -> str:
    head = ["Cutoff", "Variable", "Points", "RMSE", "Mean error", "Bias", "CRPS", "In 50% band",
            "In 90% band", "RMSE of the naive forecast", "Skill"]  # fmt: skip
    keys = ("points", "rmse", "mae", "bias", "crps", "coverage_50", "coverage_90", "naive_rmse")

    def row(name: str, item: Mapping[str, Any]) -> list[Any]:
        score, label = item["score"], info[item["variable"]]["label"]
        if score is None:
            return [name, label, 0, *([""] * 8)]
        skill = "" if score["skill"] is None else score["skill"]
        return [name, label, *(score[k] for k in keys), skill]

    cutoffs = [c["from"] for c in meta["checks"]]
    origin = meta.get("time_origin")
    dates = date_labels(cutoffs, origin, meta["time_unit"]) if origin else None
    names = dates or [f"{cutoff:g}" for cutoff in cutoffs]
    checks = list(zip(names, meta["checks"], strict=True))
    rows = [row(name, item) for name, c in checks for item in c["forecasts"]]
    rows += [row("All", item) for item in meta["scores"]]
    text = (
        "The model was calibrated with the data up to each cutoff and then predicted the rest. "
        "Skill above 0 beats the forecast that the last measured value stays. A good model has "
        "about 50% and 90% of the points inside its bands."
    )
    doubtful = [name for name, c in checks if not c["converged"]]
    if doubtful:
        text += (
            f" <b>The calibration did not converge for the cutoff {', '.join(doubtful)}: take "
            "more samples before you rely on it.</b>"
        )
    warnings = "".join(f"<p><b>Warning:</b> {escape(w)}</p>" for w in meta["warnings"])
    ranges = [
        [cutoff, name, *(r[k] for k in ("p50", "p05", "p95"))]
        for cutoff, c in checks
        for name, r in c["parameters"].items()
    ]
    return (
        f"<h2>Scores</h2><p>{text}</p>{warnings}{_table(head, rows)}<h2>Parameters by cutoff</h2>"
        + _table(["Cutoff", "Parameter", "Median", "5%", "95%"], ranges)
    )


def _condition(limits: Mapping[str, Any]) -> str:
    """``1 to 2``, ``above 1`` or ``below 2``."""
    low, high = limits["min"], limits["max"]
    if low is None:
        return f"below {high:.4g}"
    return f"above {low:.4g}" if high is None else f"{low:.4g} to {high:.4g}"


def _discovery(meta: Mapping[str, Any]) -> str:
    done = meta["runs"] - meta["failed_runs"]
    text = f"{meta['of_interest']} of {done} runs are of interest: "
    text += f"{escape(meta['outcome']['label'])} is {_condition(meta['outcome'])}."
    if meta["failed_runs"]:
        text += f" {meta['failed_runs']} runs failed and are left out."
    rows: list[list[Any]] = []
    for number, box in enumerate(meta["boxes"], 1):
        limits = "; ".join(f"{name} {_condition(item)}" for name, item in box["limits"].items())
        chance = max(item["p_value"] for item in box["limits"].values())
        rows.append([str(number), limits, box["coverage"], box["density"], box["runs"],
                     f"{chance:.1g}"])  # fmt: skip
    if rows:
        head = ["Box", "Conditions", "Coverage", "Density", "Runs", "Largest p-value"]
        found = (
            "<p>Coverage is the share of all cases of interest inside a box, density the share of "
            "its runs that are of interest.</p>" + _table(head, rows)
        )
    elif meta["of_interest"] in (0, done):
        found = "<p>All runs agree, so no conditions can be told apart.</p>"
    else:
        found = "<p>No conditions were found that chance does not explain as well.</p>"
    return f"<h2>Conditions</h2><p>{text}</p>{found}"


def _information(meta: Mapping[str, Any]) -> str:
    goal, titles = meta["objective"], {o["name"]: o["title"] for o in meta["options"]}
    unit = f" {goal['unit']}" if goal["unit"] else ""
    text = (
        f"Without more information, <b>{escape(titles[meta['chosen']])}</b> is best. Knowing "
        f"everything before choosing would be worth <b>{_number(meta['perfect'])}"
        f"{escape(unit)}</b> on average."
    )
    if meta["failed_runs"]:
        text += f" {meta['failed_runs']} of {meta['runs']} futures failed and are left out."
    options = [[o["title"], *(o[k] for k in ("mean", "p05", "p95", "best_share"))]
               for o in meta["options"]]  # fmt: skip
    values = [[name, *(item[k] for k in ("value", "low", "high", "share"))]
              for name, item in meta["parameters"].items()]  # fmt: skip
    return (
        f"<h2>Options</h2><p>{text}</p>"
        + _table([f"Option ({goal['goal']})", "Mean", "5%", "95%", "Share of futures in which "
                  "it is best"], options)
        + "<h2>Value of knowing one constant</h2>"
        + _table(["Constant", "Value", "from", "to", "Share of knowing everything"], values)
    )  # fmt: skip


def _equations(equations: Sequence[Mapping[str, str]]) -> str:
    """Typeset equations; the plain text stands in for notation that cannot be typeset."""
    if not equations:
        return ""
    parts = []
    for item in equations:
        shown = to_mathml(item.get("latex", "")) or f"<code>{escape(item.get('text', ''))}</code>"
        unit = f' <span class="kind">({escape(item["unit"])})</span>' if item.get("unit") else ""
        doc = f'<p class="kind">{escape(item["doc"])}</p>' if item.get("doc") else ""
        parts.append(
            f'<div class="equation"><b>{escape(item["label"])}</b>{unit}{doc}'
            f'<div class="scroll">{shown}</div></div>'
        )
    return f"<h2>Equations</h2>{''.join(parts)}"


def static_report(
    output: RunOutput,
    charts: Sequence[str],
    equations: Sequence[Mapping[str, str]] | None = None,
) -> str:
    """The same report for other programs: pictures instead of scripts, given by their addresses."""
    model = output.meta["model"]
    pictures = "".join(f'<p><img src="{escape(source)}" alt=""></p>' for source in charts)
    description = f"<p>{escape(model['description'])}</p>" if model["description"] else ""
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(model['title'])}</title></head><body>"
        f"<p>{_KINDS[output.kind]}</p>{description}{pictures}"
        f"{_tables(output)}{_equations(equations or [])}</body></html>"
    )


def html_report(
    output: RunOutput,
    theme: Theme = "light",
    animate: bool = True,
    equations: Sequence[Mapping[str, str]] | None = None,
) -> str:
    """One self-contained HTML page (Plotly is embedded, so it works offline).

    ``equations`` is the list made by :func:`stockflow.symbolic.equations`.
    """
    colors, meta = THEMES[theme], output.meta
    title = escape(meta["model"]["title"])
    charts = []
    for index, figure in enumerate(build_figures(output)):
        plot = draw_plotly(figure, theme, animate)
        charts.append(
            plot.to_html(
                full_html=False,
                include_plotlyjs=index == 0,
                auto_play=False,
                config={"displaylogo": False, "responsive": True},
            )
        )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>
:root {{ color-scheme: {theme}; }}
body {{ margin: 0 auto; max-width: 1080px; padding: 32px 20px; background: {colors.surface};
  color: {colors.ink}; font: 16px/1.5 system-ui, sans-serif; }}
h1 {{ margin: 0; }} h2 {{ margin: 32px 0 8px; font-size: 1.15rem; }}
.kind, th, summary {{ color: {colors.muted}; }}
.scroll {{ overflow-x: auto; }} col {{ width: auto !important; }}
table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
th, td {{ padding: 6px 12px 6px 0; text-align: left; border-bottom: 1px solid {colors.grid}; }}
.n {{ font-variant-numeric: tabular-nums; }} summary {{ cursor: pointer; margin: 12px 0; }}
.equation {{ padding: 10px 0; border-bottom: 1px solid {colors.grid}; }}
.equation p {{ margin: 0; font-size: 14px; }}
.equation .scroll {{ padding: 8px 0 4px; overflow-y: hidden; }} math {{ font-size: 1.1rem; }}
code {{ font: 14px ui-monospace, monospace; white-space: pre-wrap; }}
</style></head><body>
<p class="kind">{_KINDS[output.kind]}</p><h1>{title}</h1>
<p>{escape(meta["model"]["description"])}</p>
{"".join(charts)}{_tables(output)}{_equations(equations or [])}
</body></html>"""


def chart_html(figure_html: Any, theme: Theme = "light") -> str:
    """A single Plotly figure as a full page."""
    page: str = figure_html.to_html(
        full_html=True, include_plotlyjs=True, auto_play=False, config={"displaylogo": False}
    )
    return page.replace("<body>", f'<body style="margin:0;background:{THEMES[theme].surface}">', 1)
