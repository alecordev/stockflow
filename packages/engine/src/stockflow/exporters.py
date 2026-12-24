"""Models as standalone programs in other languages, and as a LaTeX document.

One plan is made from the compiled model: names, constant quantities, initial values, equations in
order. Each language only decides how to write it. Smooth models use the solver of the language;
models with test inputs, noise or discrete memory take the steps of the engine, because a solver
that chooses its own steps would miss or smear jumps.

Free text of the model (titles, units, documentation) appears in comments only, never in strings
or code, and is reduced to one printable line first. JavaScript is the exception: its program
carries labels and documentation as data, escaped so that it can also stand inside an HTML page.
"""

from __future__ import annotations

import ast
import builtins
import json
import keyword
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from typing import Any

from .compiler import CompiledModel, Node
from .dates import calendar_unit
from .errors import Issue, ModelError
from .expressions import PRODUCT, SUM, base_name, calls, function_name, names, parse
from .schema import Lookup, Model, Stock, Variable
from .symbolic import (
    GREEK,
    LatexWriter,
    name_latex,
    number_latex,
    terms,
    variable_latex,
    visible_owner,
)

TARGETS: dict[str, str] = {
    "latex": "tex",
    "python": "py",
    "julia": "jl",
    "matlab": "m",
    "r": "r",
    "javascript": "js",
}

_ZERO = ast.Constant(0)
_STEP_FUNCTIONS = {"step", "pulse", "pulse_train"}


def export_model(compiled: CompiledModel, target: str) -> str:
    """The model as text in the language ``target``, one of :data:`TARGETS`."""
    if target == "latex":
        return _latex(compiled)
    if target not in _LANGUAGES:
        raise ModelError([Issue("target", f"unknown target '{target}': use {', '.join(TARGETS)}")])
    model = compiled.model
    issues = [
        Issue(f"{section}.{name}", f"{what} have no equivalent in {target}: remove '{name}'")
        for section, what in (("agents", "agents"), ("processes", "discrete-event processes"))
        for name in getattr(model, section)
    ]
    if issues:
        raise ModelError(issues)
    language = _LANGUAGES[target]
    plan = _plan(compiled, language)
    return _javascript(compiled, plan) if target == "javascript" else language.render(plan)


# -- text ----------------------------------------------------------------------------------


def one_line(text: str, limit: int = 300) -> str:
    """Text that cannot leave a comment: one line without control or direction characters."""
    clean = "".join(" " if c.isspace() else c for c in text)
    clean = "".join(c for c in clean if unicodedata.category(c)[0] != "C")
    clean = " ".join(clean.split())
    return clean if len(clean) <= limit else clean[: limit - 3] + "..."


def _describe(unit: str, doc: str) -> str:
    return one_line(": ".join(part for part in (unit, doc) if part.strip()))


# -- expressions ---------------------------------------------------------------------------

_CHOICE, _LOGIC, _COMPARISON, _SUM, _PRODUCT, _SIGN, _POWER, _ATOM = range(8)
_ARITHMETIC = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
_COMPARE = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
    ast.NotEq: "!=",
}


@dataclass(slots=True)
class Language:
    """How a language writes expressions, and the function that writes a whole program."""

    render: Callable[[_Plan], str]
    functions: dict[str, str]  # names of functions that differ from ours
    reserved: set[str]
    helpers: dict[str, str]  # functions to add to the program when used
    comment: str = "#"
    power: str = "^"
    unequal: str = "!="
    negation: str = "!"
    both: str = "&&"
    either: str = "||"
    choice: str = "({test} ? {yes} : {no})"
    floats: bool = True  # write 2.0, where 2 would be an integer with other rules
    pairs: bool = False  # min and max take two arguments only
    modulo: str = "mod({a}, {b})"


class _Writer:
    """Writes expressions with as few brackets as the order of calculation allows."""

    def __init__(
        self, language: Language, resolve: Callable[[str], str], middle: str = "middle"
    ) -> None:
        self.language = language
        self.middle = middle  # of the current step, with which inputs that jump compare
        self.resolve = resolve
        self.used: set[str] = set()  # helpers

    def __call__(self, node: ast.expr, level: int = _CHOICE) -> str:
        text, own = self._write(node)
        return f"({text})" if own < level else text

    def number(self, value: float) -> str:
        text = repr(float(value))
        return text if self.language.floats else text.removesuffix(".0")

    def condition(self, node: ast.expr, level: int = _CHOICE) -> str:
        """Languages disagree on whether numbers are conditions, so compare with zero."""
        if _is_logical(node):
            return self(node, level)
        text = f"{self(node, _SUM)} {self.language.unequal} 0"
        return f"({text})" if level > _COMPARISON else text

    def _write(self, node: ast.expr) -> tuple[str, int]:
        style = self.language
        match node:
            case ast.Constant(value=int() | float() as value):
                return self.number(value), _ATOM
            case ast.Name(id=name):
                return self.resolve(name), _ATOM
            case ast.BinOp(left=ast.Constant(value=0), op=ast.Add(), right=right):
                return self._write(right)
            case ast.BinOp(left=ast.Constant(value=0), op=ast.Sub(), right=right):
                return f"-{self(right, _POWER)}", _SIGN
            case ast.BinOp(left=left, op=ast.Pow(), right=right):
                # Operators differ in associativity, so nested powers always have brackets.
                return f"{self(left, _ATOM)}{style.power}{self(right, _ATOM)}", _POWER
            case ast.BinOp(left=left, op=ast.Mod(), right=right):
                level = _CHOICE if style.modulo.startswith("mod") else _ATOM
                return style.modulo.format(a=self(left, level), b=self(right, level)), _ATOM
            case ast.BinOp(left=left, op=op, right=right):
                own = _SUM if isinstance(op, (ast.Add, ast.Sub)) else _PRODUCT
                right_level = _PRODUCT if own == _SUM else _POWER
                if isinstance(right, ast.UnaryOp):
                    right_level = _POWER
                second = self(right, right_level)
                return f"{self(left, own)} {_ARITHMETIC[type(op)]} {second}", own
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return f"{style.negation}({self.condition(operand)})", _LOGIC
            case ast.UnaryOp(op=op, operand=operand):
                return f"{'-' if isinstance(op, ast.USub) else '+'}{self(operand, _POWER)}", _SIGN
            case ast.BoolOp(op=op, values=values):
                word = style.both if isinstance(op, ast.And) else style.either
                return f" {word} ".join(self.condition(v, _COMPARISON) for v in values), _LOGIC
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                items = [self(left, _SUM), *(self(c, _SUM) for c in comparators)]
                signs = [
                    style.unequal if isinstance(o, ast.NotEq) else _COMPARE[type(o)] for o in ops
                ]
                parts = [
                    f"{a} {sign} {b}" for a, sign, b in zip(items, signs, items[1:], strict=False)
                ]
                return f" {style.both} ".join(parts), _COMPARISON if len(parts) == 1 else _LOGIC
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return self._choose(self.condition(test), body, orelse)
            case ast.Call(args=args):
                return self._call(function_name(node), args)
        raise AssertionError(f"unchecked node {node!r}")

    def _choose(self, test: str, yes: ast.expr, no: ast.expr) -> tuple[str, int]:
        if "iif" in self.language.helpers:
            self.used.add("iif")
        return self.language.choice.format(test=test, yes=self(yes), no=self(no)), _ATOM

    def _call(self, name: str, args: list[ast.expr]) -> tuple[str, int]:
        style = self.language
        if name in (SUM, PRODUCT):
            level = _SUM if name == SUM else _PRODUCT
            joined = (" + " if name == SUM else " * ").join(self(a, level + 1) for a in args)
            return joined, level
        if name == "if_then_else":
            return self._choose(self.condition(args[0]), args[1], args[2])
        if name == "step":
            return self._choose(f"{self.middle} > {self(args[1], _SUM)}", args[0], _ZERO)
        if name == "mod":
            return self._write(ast.BinOp(args[0], ast.Mod(), args[1]))
        texts = [self(a) for a in args]
        if name in ("min", "max") and style.pairs:
            joined = texts[-1]
            for text in reversed(texts[:-1]):
                joined = f"{name}({text}, {joined})"
            return joined, _ATOM
        if name in ("pulse", "pulse_train"):
            texts = [self.middle, self.resolve("time_step"), *texts]
        if name == "ramp":
            texts = [self.resolve("time"), *texts]
        if name in style.helpers:
            self.used.add(name)
        elif name in FUNCTION_NAMES:
            name = style.functions.get(name, name)
        else:
            name = self.resolve(name)  # a lookup
        return f"{name}({', '.join(texts)})", _ATOM


FUNCTION_NAMES = {
    "abs", "sqrt", "exp", "ln", "log10", "sin", "cos", "tan", "arcsin", "arccos", "arctan",
    "floor", "integer", "min", "max",
}  # fmt: skip


def _is_logical(node: ast.expr) -> bool:
    return isinstance(node, (ast.Compare, ast.BoolOp)) or (
        isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)
    )


# -- plan ----------------------------------------------------------------------------------


@dataclass(slots=True)
class _Line:
    name: str
    value: str
    comment: str = ""
    owner: str = ""  # id of the quantity


@dataclass(slots=True)
class _Table:
    name: str
    xs: list[str]
    ys: list[str]
    mode: str
    comment: str


@dataclass(slots=True)
class _Discrete:
    held: str  # name while running
    start: str  # name of the initial value
    lag: str | None  # expression for the delay in units of time; None for samples
    input: str


@dataclass(slots=True)
class _Plan:
    """A program in pieces, already written in the target language."""

    header: list[str]
    function: str  # a name for the whole model
    times: list[_Line]
    save_every: int
    seed: int
    method: str
    stepping: bool
    parameters: list[_Line]
    tables: list[_Table]
    fixed: list[_Line]  # computed once, from parameters
    start: list[_Line]  # values at the initial time, in order
    stocks: list[str]
    initial: list[str]
    equations: list[_Line]
    rates: list[str]
    outputs: list[tuple[str, str]]  # id in results, expression
    noise: list[tuple[str, str]]  # name, "uniform" or "normal"
    noise_start: list[tuple[str, int]]
    discrete: list[_Discrete]
    shocks: list[tuple[int, str]]
    floors: list[int]
    helpers: list[str] = field(default_factory=list)


_SHARED_NAMES = {
    "model", "state", "middle", "held", "rates", "values", "inputs", "shocks", "rows",
    "results", "names", "steps", "save_every", "save_step", "seed", "n", "k", "now", "slope",
    "k1", "k2", "k3", "k4", "solution", "times", "history", "lag", "lags", "draw", "noise",
    "streams", "discrete", "interpolate", "initial_state", "simulate", "table", "current",
    "column", "zidz", "xidz", "quantum", "pulse", "pulse_train", "ramp", "iif", "problem",
    "parameters", "time", "time_step", "initial_time", "final_time", "pi", "abs", "sqrt", "exp",
    "log", "log10", "sin", "cos", "tan", "floor", "min", "max", "mod", "trunc", "round",
    "length", "sum", "random", "names_",
}  # fmt: skip


class _Names:
    """Valid and distinct names in the target language, as close to the ids as possible."""

    def __init__(self, reserved: set[str]) -> None:
        self.taken = reserved | _SHARED_NAMES
        self.found: dict[str, str] = {}

    def __call__(self, identifier: str, suffix: str = "") -> str:
        key = identifier + suffix
        if key not in self.found:
            name = re.sub(r"\W+", "_", identifier, flags=re.ASCII).strip("_") or "x"
            name = (name if name[0].isalpha() else f"x_{name}")[:50] + suffix
            base, count = name, 1
            while name in self.taken:
                count += 1
                name = f"{base}_{count}" if count > 2 else f"{base}_"
            self.taken.add(name)
            self.found[key] = name
        return self.found[key]


def _plan(compiled: CompiledModel, language: Language) -> _Plan:
    model, nodes, static = compiled.model, compiled.nodes, compiled.static
    span = model.time
    fresh = _Names(language.reserved)
    items = {name: item for name, (_, item) in model.variables().items()}
    # The visible names first, so that hidden helpers get the numbered variants.
    for node_id in sorted(nodes, key=lambda i: i.startswith("#")):
        fresh(node_id)
    for name in model.lookups:
        fresh(name)

    def shared(name: str) -> str | None:
        if name == "pi":
            return "math.pi" if language is _LANGUAGES["python"] else "pi"
        if name in ("time_step", "initial_time", "final_time"):
            return name
        return fresh(name) if name in model.lookups else None

    def running(name: str) -> str:
        return shared(name) or ("time" if name == "time" else fresh(name))

    def at_start(name: str) -> str:
        if name == "time":
            return "initial_time"
        steady = name in static or name not in nodes
        return shared(name) or (fresh(name) if steady else fresh(name, "_start"))

    writer = _ScriptWriter if language is _LANGUAGES["javascript"] else _Writer
    run = writer(language, running)
    begin = writer(language, at_start, "initial_time + 0.5 * time_step")
    short = len(nodes) <= 500

    def comment(node: Node) -> str:
        if node.hidden:
            return f"part of {visible_owner(compiled, node.id)}" if short else ""
        item = items.get(base_name(node.id))
        return _describe(item.unit, item.doc) if item else ""

    parameters = [
        _Line(fresh(n.id), run.number(n.value), comment(n))
        for n in nodes.values()
        if n.kind == "constant"
    ]
    tables = [
        _Table(
            fresh(name),
            [run.number(x) for x, _ in lookup.points],
            [run.number(y) for _, y in lookup.points],
            lookup.mode,
            _describe(lookup.unit, lookup.doc),
        )
        for name, lookup in model.lookups.items()
    ] + [
        _Table(
            fresh(name, "_data"),
            [run.number(x) for x in series.numbers],
            [run.number(y) for y in series.values],
            series.mode,
            _describe(series.unit, series.doc),
        )
        for name, series in model.data.items()
    ]
    noise = compiled.ids("noise")
    fixed, start, noise_start = [], [], []
    pure = {n.id for n in nodes.values() if n.kind == "constant"}
    for node_id in compiled.start_order:
        node = nodes[node_id]
        if node.kind == "constant":
            continue
        name = at_start(node_id)
        if node.kind == "noise":
            noise_start.append((name, noise.index(node_id)))
            continue
        if node.kind == "data":
            start.append(_Line(name, f"{fresh(node_id, '_data')}(initial_time)", owner=node_id))
            continue
        source = node.start if node.start is not None else node.equation or _ZERO
        line = _Line(name, begin(source), comment(node), node_id)
        inner = {i for i in names(source) if i in nodes}
        if node_id in static and node.kind != "initial" and inner <= pure:
            pure.add(node_id)
            fixed.append(line)
        else:
            start.append(line)

    equations = [
        _Line(fresh(name), f"{fresh(name, '_data')}(time)", comment(nodes[name]), name)
        for name in model.data
    ]
    equations += [
        _Line(fresh(i), run(nodes[i].equation or _ZERO), comment(nodes[i]), i)
        for i in compiled.order
    ]
    stocks = compiled.ids("stock")
    discrete = []
    for node_id in compiled.ids("discrete"):
        node = nodes[node_id]
        given = node.equation or _ZERO
        if node.condition is not None:
            given = ast.IfExp(node.condition, given, ast.Name(node_id))
        lag = begin(node.delay, _PRODUCT) if node.delay is not None else None
        discrete.append(_Discrete(fresh(node_id), at_start(node_id), lag, run(given)))
    trees = [t for n in nodes.values() for t in (n.equation, n.start, n.shock) if t is not None]
    shocks = [(i, nodes[s].shock) for i, s in enumerate(stocks)]
    floors = [i for i, s in enumerate(stocks) if nodes[s].non_negative]
    jumps = any(function_name(c) in _STEP_FUNCTIONS for t in trees for c in calls(t))
    stepping = bool(jumps or noise or discrete or floors or span.method in ("euler", "heun"))

    header = [one_line(model.display_title), one_line(model.description, 2000)]
    plan = _Plan(
        header=[line for line in header if line],
        function="model_" + model.name.replace("-", "_")[:50],
        times=[
            _Line("initial_time", run.number(span.start), one_line(span.unit)),
            _Line("final_time", run.number(span.stop)),
            _Line("time_step", run.number(span.step)),
        ],
        save_every=span.save_every,
        seed=model.seed,
        method=span.method,
        stepping=stepping,
        parameters=parameters,
        tables=tables,
        fixed=fixed,
        start=start,
        stocks=[fresh(s) for s in stocks],
        initial=[at_start(s) for s in stocks],
        equations=equations,
        rates=[run(nodes[s].equation or _ZERO) for s in stocks],
        outputs=[(i, fresh(i)) for i in compiled.outputs],
        noise=[(fresh(i), nodes[i].noise or "normal") for i in noise],
        noise_start=noise_start,
        discrete=discrete,
        shocks=[(i, run(tree)) for i, tree in shocks if tree is not None],
        floors=floors,
    )
    used = run.used | begin.used
    if tables:
        used.add("interpolate")
    plan.helpers = [text for name, text in language.helpers.items() if name in used]
    return plan


def _assign(lines: Iterable[_Line], mark: str, sign: str = "=", end: str = "") -> list[str]:
    return [
        f"{line.name} {sign} {line.value}{end}"
        + (f"  {mark} {line.comment}" if line.comment else "")
        for line in lines
    ]


def _section(title: str, lines: Sequence[str], mark: str = "#") -> list[str]:
    return ["", f"{mark} {title}", *lines] if lines else []


def _indent(lines: Iterable[str], width: int = 4) -> list[str]:
    return [" " * width + line if line else "" for line in lines]


def _header(plan: _Plan, mark: str, how: str) -> list[str]:
    return [f"{mark} Generated by Stockflow. {how}", mark, *(f"{mark} {t}" for t in plan.header)]


def _finish(lines: Iterable[str]) -> str:
    return "\n".join(line.rstrip() for line in lines) + "\n"


# -- Python --------------------------------------------------------------------------------

_PYTHON_HELPERS = {
    "zidz": """def zidz(a, b):
    return a / b if abs(b) > 1e-6 else 0.0""",
    "xidz": """def xidz(a, b, x):
    return a / b if abs(b) > 1e-6 else x""",
    "quantum": """def quantum(x, unit):
    return unit * math.trunc(x / unit) if unit > 0 else x""",
    "pulse": """def pulse(middle, time_step, start, width):
    return 1.0 if start < middle < start + max(width, time_step) else 0.0""",
    "pulse_train": """def pulse_train(middle, time_step, start, width, period, end):
    if not start < middle < end:
        return 0.0
    if period <= 0:
        return 1.0
    return 1.0 if (middle - start) % period < max(width, time_step) else 0.0""",
    "ramp": """def ramp(time, slope, start, end):
    return slope * max(0.0, min(time, end) - start)""",
    "interpolate": """def interpolate(x, xs, ys, mode):
    \"\"\"Table function; holds its ends unless mode is "extrapolate".\"\"\"
    last = len(xs) - 1
    if last == 0:
        return ys[0]
    i = bisect_right(xs, x) - 1
    if mode == "hold":
        return ys[min(max(i, 0), last)]
    if mode != "extrapolate" and i < 0:
        return ys[0]
    if mode != "extrapolate" and i >= last:
        return ys[last]
    i = min(max(i, 0), last - 1)
    width = xs[i + 1] - xs[i]
    return ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / width if width else ys[i]""",
}


def _python(plan: _Plan) -> str:
    solver = "LSODA" if plan.method == "stiff" else "RK45"
    solves = not plan.stepping or plan.method in ("rk45", "stiff")
    # The first two lines are fixed: Python would read "coding: ..." there as an instruction.
    out = ["#!/usr/bin/env python3", "# -*- coding: utf-8 -*-"]
    out += _header(plan, "#", "Needs NumPy" + (" and SciPy." if solves else "."))
    out += ["", "import math"]
    if plan.tables:
        out.append("from bisect import bisect_right")
    out += ["", "import numpy as np"]
    if solves:
        out.append("from scipy.integrate import solve_ivp")
    times = [*plan.times, _Line("save_every", str(plan.save_every), "steps between saved values")]
    out += _section("Time", _assign(times, "#"))
    out += _section("Parameters", _assign(plan.parameters, "#"))
    for helper in plan.helpers:
        out += ["", "", *helper.split("\n")]
    for table in plan.tables:
        note = [f"    # {table.comment}"] if table.comment else []
        out += ["", "", f"def {table.name}(x):", *note]
        out += [f"    xs = [{', '.join(table.xs)}]", f"    ys = [{', '.join(table.ys)}]"]
        out.append(f'    return interpolate(x, xs, ys, "{table.mode}")')
    if plan.helpers or plan.tables:
        out.append("")
    out += _section("Quantities that never change", _assign(plan.fixed, "#"))
    if plan.noise:
        out += [
            "",
            "# Random numbers: one stream for each source, one number per step",
            f"seed = {plan.seed}",
            "streams = [",
            "    np.random.default_rng(s)",
            f"    for s in np.random.SeedSequence(seed).spawn({len(plan.noise)})",
            "]",
            "",
            "",
            "def draw():",
            "    return [",
        ]
        for index, (_, kind) in enumerate(plan.noise):
            call = "random()" if kind == "uniform" else "standard_normal()"
            out.append(f"        streams[{index}].{call},")
        out += ["    ]", "", "", "noise = draw()"]
        out += [f"{name} = noise[{index}]" for name, index in plan.noise_start]
    out += _section("Values at the start", _assign(plan.start, "#"))

    arguments = "time, state, middle, held" if plan.stepping else "time, state"
    out += ["", "", f"def model({arguments}):"]
    out.append('    """Rates of change of the stocks, and all values, at one moment."""')
    out += [f"    {name} = state[{i}]" for i, name in enumerate(plan.stocks)]
    held = [name for name, _ in plan.noise] + [d.held for d in plan.discrete]
    out += [f"    {name} = held[{i}]" for i, name in enumerate(held)]
    out += _indent(_assign(plan.equations, "#"))
    out.append("    rates = [")
    out += [f"        {r},  # {s}" for r, s in zip(plan.rates, plan.stocks, strict=True)]
    out += ["    ]", "    values = ["]
    out += [f"        {expression}," for _, expression in plan.outputs]
    out.append("    ]")
    if plan.stepping:
        out += ["    inputs = [", *(f"        {d.input}," for d in plan.discrete), "    ]"]
        out += ["    shocks = [", *(f"        {text}," for _, text in plan.shocks), "    ]"]
        out.append("    return rates, values, inputs, shocks")
    else:
        out.append("    return rates, values")
    out += ["", "", "names = [", *(f'    "{i}",' for i, _ in plan.outputs), "]"]
    out += [
        "steps = round((final_time - initial_time) / time_step)",
        f"state = np.array([{', '.join(plan.initial)}], dtype=float)",
    ]
    if plan.stepping:
        out += _python_steps(plan, solver)
    else:
        out += [
            "times = initial_time + np.arange(steps // save_every + 1) * save_every * time_step",
        ]
        if plan.stocks:
            out += [
                "solution = solve_ivp(",
                "    lambda time, state: model(time, state)[0],",
                "    (initial_time, times[-1]),",
                "    state,",
                f'    method="{solver}",',
                "    t_eval=times,",
                "    rtol=1e-8,",
                "    atol=1e-8,",
                ")",
                "if not solution.success:",
                "    raise RuntimeError(solution.message)",
                "rows = [model(t, s)[1] for t, s in zip(times, solution.y.T)]",
            ]
        else:
            out.append("rows = [model(t, state)[1] for t in times]")
    out += [
        'results = {"time": np.array(times)}',
        "results.update(zip(names, np.array(rows, dtype=float).T))",
        "",
        'if __name__ == "__main__":',
        "    for name, column in results.items():",
        '        print(f"{name}: {column[0]:g} at the start, {column[-1]:g} at the end")',
    ]
    return _finish(out)


def _python_steps(plan: _Plan, solver: str) -> list[str]:
    parts = [*(["*noise"] if plan.noise else []), *(d.start for d in plan.discrete)]
    out = [f"held = [{', '.join(parts)}]"]
    delayed = [(k, d) for k, d in enumerate(plan.discrete) if d.lag is not None]
    if delayed:
        out.append("# Delays in steps, and the inputs so far")
        out += [f"lag_{k} = max(1, round({d.lag} / time_step))" for k, d in delayed]
        out += [f"history_{k} = []" for k, _ in delayed]
    out += [
        "times, rows = [], []",
        "for n in range(steps + 1):",
        "    time = initial_time + n * time_step",
        "    middle = time + 0.5 * time_step  # inputs that jump are constant within a step",
        "    rates, values, inputs, shocks = model(time, state, middle, held)",
        "    if n % save_every == 0:",
        "        times.append(time)",
        "        rows.append(values)",
        "    if n == steps:",
        "        break",
    ]
    step: list[str] = []
    if plan.stocks:
        slope = "np.array(model({t}, {s}, middle, held)[0], dtype=float)"
        half = "time + 0.5 * time_step"
        k1 = "k1 = np.array(rates, dtype=float)"
        match plan.method:
            case "euler":
                step = ["state = state + time_step * np.array(rates, dtype=float)"]
            case "heun":
                k2 = slope.format(t="time + time_step", s="state + time_step * k1")
                step = [k1, f"k2 = {k2}", "state = state + 0.5 * time_step * (k1 + k2)"]
            case "rk4":
                step = [
                    k1,
                    f"k2 = {slope.format(t=half, s='state + 0.5 * time_step * k1')}",
                    f"k3 = {slope.format(t=half, s='state + 0.5 * time_step * k2')}",
                    f"k4 = {slope.format(t='time + time_step', s='state + time_step * k3')}",
                    "state = state + time_step / 6 * (k1 + 2 * (k2 + k3) + k4)",
                ]
            case _:
                step = [
                    "solution = solve_ivp(",
                    "    lambda t, s: model(t, s, middle, held)[0],",
                    "    (time, time + time_step),",
                    "    state,",
                    f'    method="{solver}",',
                    "    rtol=1e-8,",
                    "    atol=1e-8,",
                    ")",
                    "if not solution.success:",
                    "    raise RuntimeError(solution.message)",
                    "state = solution.y[:, -1]",
                ]
        for place, (stock, _) in enumerate(plan.shocks):
            step.append(f"state[{stock}] += math.sqrt(time_step) * shocks[{place}]")
        step += [f"state[{i}] = max(state[{i}], 0.0)  # {plan.stocks[i]}" for i in plan.floors]
    for k, _ in delayed:
        step.append(f"history_{k}.append(inputs[{k}])")
    if plan.noise:
        step.append("noise = draw()")
    if plan.noise or plan.discrete:
        parts = ["    *noise,"] if plan.noise else []
        for k, item in enumerate(plan.discrete):
            late = f"history_{k}[n + 1 - lag_{k}] if n + 1 >= lag_{k} else {item.start}"
            parts.append(f"    {late if item.lag is not None else f'inputs[{k}]'},")
        step += ["held = [", *parts, "]"]
    return out + _indent(step)


# -- Julia ---------------------------------------------------------------------------------

_JULIA_HELPERS = {
    "zidz": "zidz(a, b) = abs(b) > 1e-6 ? a / b : 0.0",
    "xidz": "xidz(a, b, x) = abs(b) > 1e-6 ? a / b : x",
    "quantum": "quantum(x, unit) = unit > 0 ? unit * trunc(x / unit) : x",
    "pulse": """pulse(middle, time_step, start, width) =
    start < middle < start + max(width, time_step) ? 1.0 : 0.0""",
    "pulse_train": """function pulse_train(middle, time_step, start, width, period, last)
    start < middle < last || return 0.0
    period <= 0 && return 1.0
    return mod(middle - start, period) < max(width, time_step) ? 1.0 : 0.0
end""",
    "ramp": "ramp(time, slope, start, last) = slope * max(0.0, min(time, last) - start)",
    "interpolate": """\"\"\"Table function; holds its ends unless mode is "extrapolate".\"\"\"
function interpolate(x, xs, ys, mode)
    last = length(xs)
    last == 1 && return ys[1]
    i = searchsortedlast(xs, x)
    mode == "hold" && return ys[clamp(i, 1, last)]
    mode != "extrapolate" && i < 1 && return ys[1]
    mode != "extrapolate" && i >= last && return ys[last]
    i = clamp(i, 1, last - 1)
    width = xs[i + 1] - xs[i]
    return width > 0 ? ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / width : ys[i]
end""",
}


def _julia(plan: _Plan) -> str:
    solver = "Rodas5P" if plan.method == "stiff" else "Tsit5"
    solves = bool(plan.stocks) and (not plan.stepping or plan.method in ("rk45", "stiff"))
    out = _header(plan, "#", "Needs DifferentialEquations." if solves else "")
    if solves:
        out += ["", f"using DifferentialEquations: ODEProblem, solve, {solver}"]
    if plan.noise:
        out += ["", "using Random"]

    def constants(lines: Iterable[_Line]) -> list[str]:
        return [f"const {text}" for text in _assign(lines, "#")]

    times = [*plan.times, _Line("save_every", str(plan.save_every), "steps between saved values")]
    out += _section("Time", constants(times))
    out += _section("Parameters", constants(plan.parameters))
    for helper in plan.helpers:
        out += ["", *helper.split("\n")]
    for table in plan.tables:
        out += ["", *([f"# {table.comment}"] if table.comment else [])]
        out += [f"function {table.name}(x)"]
        out += [f"    xs = [{', '.join(table.xs)}]", f"    ys = [{', '.join(table.ys)}]"]
        out += [f'    return interpolate(x, xs, ys, "{table.mode}")', "end"]
    out += _section("Quantities that never change", constants(plan.fixed))
    if plan.noise:
        draws = ", ".join("rand()" if kind == "uniform" else "randn()" for _, kind in plan.noise)
        out += ["", "# Random numbers: one for each source and step", f"Random.seed!({plan.seed})"]
        out += [f"draw() = [{draws}]", "const noise = draw()"]
        out += [f"const {name} = noise[{index + 1}]" for name, index in plan.noise_start]
    out += _section("Values at the start", constants(plan.start))

    arguments = "time, state, middle, held" if plan.stepping else "time, state"
    out += ["", '"""Rates of change of the stocks, and all values, at one moment."""']
    out.append(f"function model({arguments})")
    out += [f"    {name} = state[{i}]" for i, name in enumerate(plan.stocks, 1)]
    held = [name for name, _ in plan.noise] + [d.held for d in plan.discrete]
    out += [f"    {name} = held[{i}]" for i, name in enumerate(held, 1)]
    out += _indent(_assign(plan.equations, "#"))
    out.append("    rates = [")
    out += [f"        {r},  # {s}" for r, s in zip(plan.rates, plan.stocks, strict=True)]
    out += ["    ]", "    values = [", *(f"        {e}," for _, e in plan.outputs), "    ]"]
    if plan.stepping:
        out += ["    inputs = [", *(f"        {d.input}," for d in plan.discrete), "    ]"]
        out += ["    shocks = [", *(f"        {text}," for _, text in plan.shocks), "    ]"]
        out.append("    return rates, values, inputs, shocks")
    else:
        out.append("    return rates, values")
    out += ["end", "", "const names_ = ["]
    out += [*(f'    "{i}",' for i, _ in plan.outputs), "]", "", "function simulate()"]
    body = [
        "steps = round(Int, (final_time - initial_time) / time_step)",
        f"state = Float64[{', '.join(plan.initial)}]",
        "times, rows = Float64[], Vector{Float64}[]",
    ]
    if plan.stepping:
        body += _julia_steps(plan, solver)
    else:
        body.append(
            "append!(times, initial_time .+ (0:div(steps, save_every)) .* save_every .* time_step)"
        )
        if plan.stocks:
            body += [
                "slope = (s, p, t) -> model(t, s)[1]",
                "problem = ODEProblem(slope, state, (initial_time, times[end]))",
                f"solution = solve(problem, {solver}();",
                "    reltol = 1e-8, abstol = 1e-8, saveat = times)",
                "for (now, current) in zip(times, solution.u)",
                "    push!(rows, model(now, current)[2])",
                "end",
            ]
        else:
            body += ["for now in times", "    push!(rows, model(now, state)[2])", "end"]
    body.append("return times, permutedims(reduce(hcat, rows))")
    out += [*_indent(body), "end", "", "times, results = simulate()  # one row per time"]
    out += [
        "for (k, name) in enumerate(names_)",
        '    println(name, ": ", results[1, k], " at the start, ", results[end, k], " at the end")',
        "end",
    ]
    return _finish(out)


def _julia_steps(plan: _Plan, solver: str) -> list[str]:
    parts = [*(["noise..."] if plan.noise else []), *(d.start for d in plan.discrete)]
    out = [f"held = Float64[{', '.join(parts)}]"]
    delayed = [(k, d) for k, d in enumerate(plan.discrete, 1) if d.lag is not None]
    if delayed:
        out.append("# Delays in steps, and the inputs so far")
        out += [f"lag_{k} = max(1, round(Int, {d.lag} / time_step))" for k, d in delayed]
        out += [f"history_{k} = Float64[]" for k, _ in delayed]
    out += [
        "for n in 0:steps",
        "    now = initial_time + n * time_step",
        "    middle = now + 0.5 * time_step  # inputs that jump are constant within a step",
        "    rates, values, inputs, shocks = model(now, state, middle, held)",
        "    if n % save_every == 0",
        "        push!(times, now)",
        "        push!(rows, values)",
        "    end",
        "    n == steps && break",
    ]
    step: list[str] = []
    if plan.stocks:
        slope = "model({t}, {s}, middle, held)[1]"
        match plan.method:
            case "euler":
                step = ["state = state .+ time_step .* rates"]
            case "heun":
                k2 = slope.format(t="now + time_step", s="state .+ time_step .* rates")
                step = [f"k2 = {k2}", "state = state .+ 0.5 * time_step .* (rates .+ k2)"]
            case "rk4":
                half = "now + 0.5 * time_step"
                step = [
                    f"k2 = {slope.format(t=half, s='state .+ 0.5 * time_step .* rates')}",
                    f"k3 = {slope.format(t=half, s='state .+ 0.5 * time_step .* k2')}",
                    f"k4 = {slope.format(t='now + time_step', s='state .+ time_step .* k3')}",
                    "state = state .+ time_step / 6 .* (rates .+ 2 .* (k2 .+ k3) .+ k4)",
                ]
            case _:
                step = [
                    "slope = let middle = middle, held = held",
                    "    (s, p, t) -> model(t, s, middle, held)[1]",
                    "end",
                    "problem = ODEProblem(slope, state, (now, now + time_step))",
                    f"state = solve(problem, {solver}(), reltol = 1e-8, abstol = 1e-8).u[end]",
                ]
        for place, (stock, _) in enumerate(plan.shocks, 1):
            step.append(f"state[{stock + 1}] += sqrt(time_step) * shocks[{place}]")
        step += [
            f"state[{i + 1}] = max(state[{i + 1}], 0.0)  # {plan.stocks[i]}" for i in plan.floors
        ]
    step += [f"push!(history_{k}, inputs[{k}])" for k, _ in delayed]
    if plan.noise or plan.discrete:
        items = ["draw()..."] if plan.noise else []
        for k, item in enumerate(plan.discrete, 1):
            late = f"n + 1 >= lag_{k} ? history_{k}[n + 2 - lag_{k}] : {item.start}"
            items.append(late if item.lag is not None else f"inputs[{k}]")
        step += ["held = Float64[", *(f"    {i}," for i in items), "]"]
    return [*out, *_indent(step), "end"]


# -- R -------------------------------------------------------------------------------------

_R_HELPERS = {
    "zidz": "zidz <- function(a, b) if (abs(b) > 1e-6) a / b else 0",
    "xidz": "xidz <- function(a, b, x) if (abs(b) > 1e-6) a / b else x",
    "quantum": "quantum <- function(x, unit) if (unit > 0) unit * trunc(x / unit) else x",
    "pulse": """pulse <- function(middle, time_step, start, width) {
  if (start < middle && middle < start + max(width, time_step)) 1 else 0
}""",
    "pulse_train": """pulse_train <- function(middle, time_step, start, width, period, end) {
  if (!(start < middle && middle < end)) return(0)
  if (period <= 0) return(1)
  if ((middle - start) %% period < max(width, time_step)) 1 else 0
}""",
    "ramp": """ramp <- function(time, slope, start, end) {
  slope * max(0, min(time, end) - start)
}""",
    "interpolate": """# Table function; holds its ends unless mode is "extrapolate".
interpolate <- function(x, xs, ys, mode) {
  last <- length(xs)
  if (last == 1) return(ys[1])
  i <- findInterval(x, xs)
  if (mode == "hold") return(ys[min(max(i, 1), last)])
  if (mode != "extrapolate" && i < 1) return(ys[1])
  if (mode != "extrapolate" && i >= last) return(ys[last])
  i <- min(max(i, 1), last - 1)
  width <- xs[i + 1] - xs[i]
  if (width > 0) ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / width else ys[i]
}""",
}


def _vector(name: str, items: Sequence[str], comments: Sequence[str] = ()) -> list[str]:
    """``name <- c(...)`` with one item per line; R allows no comma after the last."""
    rows = []
    for index, item in enumerate(items):
        comma = "," if index < len(items) - 1 else ""
        note = f"  # {comments[index]}" if comments else ""
        rows.append(f"  {item}{comma}{note}")
    return [f"{name} <- c(", *rows, ")"]


def _r(plan: _Plan) -> str:
    solver = "lsoda" if plan.method == "stiff" else "ode45"
    solves = bool(plan.stocks) and (not plan.stepping or plan.method in ("rk45", "stiff"))
    out = _header(plan, "#", "Needs deSolve." if solves else "")
    if solves:
        out += ["", "library(deSolve)"]
    times = [*plan.times, _Line("save_every", str(plan.save_every), "steps between saved values")]
    out += _section("Time", _assign(times, "#", "<-"))
    out += _section("Parameters", _assign(plan.parameters, "#", "<-"))
    for helper in plan.helpers:
        out += ["", *helper.split("\n")]
    for table in plan.tables:
        out += ["", *([f"# {table.comment}"] if table.comment else [])]
        out += [f"{table.name} <- function(x) {{"]
        out += [f"  xs <- c({', '.join(table.xs)})", f"  ys <- c({', '.join(table.ys)})"]
        out += [f'  interpolate(x, xs, ys, "{table.mode}")', "}"]
    out += _section("Quantities that never change", _assign(plan.fixed, "#", "<-"))
    if plan.noise:
        draws = ", ".join("runif(1)" if kind == "uniform" else "rnorm(1)" for _, kind in plan.noise)
        out += ["", "# Random numbers: one for each source and step", f"set.seed({plan.seed})"]
        out += [f"draw <- function() c({draws})", "noise <- draw()"]
        out += [f"{name} <- noise[{index + 1}]" for name, index in plan.noise_start]
    out += _section("Values at the start", _assign(plan.start, "#", "<-"))

    arguments = "time, state, middle, held" if plan.stepping else "time, state"
    out += ["", "# Rates of change of the stocks, and all values, at one moment"]
    out.append(f"model <- function({arguments}) {{")
    out += [f"  {name} <- state[{i}]" for i, name in enumerate(plan.stocks, 1)]
    held = [name for name, _ in plan.noise] + [d.held for d in plan.discrete]
    out += [f"  {name} <- held[{i}]" for i, name in enumerate(held, 1)]
    out += _indent(_assign(plan.equations, "#", "<-"), 2)
    out += _indent(_vector("rates", plan.rates, plan.stocks), 2)
    out += _indent(_vector("values", [e for _, e in plan.outputs]), 2)
    if plan.stepping:
        out += _indent(_vector("inputs", [d.input for d in plan.discrete]), 2)
        out += _indent(_vector("shocks", [text for _, text in plan.shocks]), 2)
        out.append("  list(rates = rates, values = values, inputs = inputs, shocks = shocks)")
    else:
        out.append("  list(rates = rates, values = values)")
    out += ["}", "", *_vector("names_", [f'"{i}"' for i, _ in plan.outputs])]
    out += [
        "steps <- round((final_time - initial_time) / time_step)",
        f"state <- c({', '.join(plan.initial)})",
        "times <- initial_time + (0:(steps %/% save_every)) * save_every * time_step",
        "rows <- matrix(0, nrow = length(times), ncol = length(names_))",
    ]
    if plan.stepping:
        out += _r_steps(plan, solver)
    elif plan.stocks:
        out += [
            "solution <- ode(",
            "  y = state, times = times, parms = NULL,",
            "  func = function(t, s, p) list(model(t, s)$rates),",
            f'  method = "{solver}", rtol = 1e-8, atol = 1e-8',
            ")",
            "for (k in seq_along(times)) rows[k, ] <- model(times[k], solution[k, -1])$values",
        ]
    else:
        out.append("for (k in seq_along(times)) rows[k, ] <- model(times[k], state)$values")
    out += ["results <- data.frame(times, rows)", 'names(results) <- c("time", names_)']
    out.append("print(results[c(1, nrow(results)), ])")
    return _finish(out)


def _r_steps(plan: _Plan, solver: str) -> list[str]:
    parts = [*(["noise"] if plan.noise else []), *(d.start for d in plan.discrete)]
    out = [f"held <- c({', '.join(parts)})"]
    delayed = [(k, d) for k, d in enumerate(plan.discrete, 1) if d.lag is not None]
    if delayed:
        out.append("# Delays in steps, and the inputs so far")
        out += [f"lag_{k} <- max(1, round({d.lag} / time_step))" for k, d in delayed]
        out += [f"history_{k} <- numeric(steps)" for k, _ in delayed]
    out += [
        "for (n in 0:steps) {",
        "  now <- initial_time + n * time_step",
        "  middle <- now + 0.5 * time_step  # inputs that jump are constant within a step",
        "  current <- model(now, state, middle, held)",
        "  if (n %% save_every == 0) rows[n %/% save_every + 1, ] <- current$values",
        "  if (n == steps) break",
    ]
    step: list[str] = []
    if plan.stocks:
        slope = "model({t}, {s}, middle, held)$rates"
        match plan.method:
            case "euler":
                step = ["state <- state + time_step * current$rates"]
            case "heun":
                k2 = slope.format(t="now + time_step", s="state + time_step * k1")
                step = ["k1 <- current$rates", f"k2 <- {k2}"]
                step.append("state <- state + 0.5 * time_step * (k1 + k2)")
            case "rk4":
                half = "now + 0.5 * time_step"
                step = [
                    "k1 <- current$rates",
                    f"k2 <- {slope.format(t=half, s='state + 0.5 * time_step * k1')}",
                    f"k3 <- {slope.format(t=half, s='state + 0.5 * time_step * k2')}",
                    f"k4 <- {slope.format(t='now + time_step', s='state + time_step * k3')}",
                    "state <- state + time_step / 6 * (k1 + 2 * (k2 + k3) + k4)",
                ]
            case _:
                step = [
                    "solution <- ode(",
                    "  y = state, times = c(now, now + time_step), parms = NULL,",
                    "  func = function(t, s, p) list(model(t, s, middle, held)$rates),",
                    f'  method = "{solver}", rtol = 1e-8, atol = 1e-8',
                    ")",
                    "state <- as.numeric(solution[2, -1])",
                ]
        for place, (stock, _) in enumerate(plan.shocks, 1):
            target = f"state[{stock + 1}]"
            step.append(f"{target} <- {target} + sqrt(time_step) * current$shocks[{place}]")
        for i in plan.floors:
            step.append(f"state[{i + 1}] <- max(state[{i + 1}], 0)  # {plan.stocks[i]}")
    step += [f"history_{k}[n + 1] <- current$inputs[{k}]" for k, _ in delayed]
    if plan.noise or plan.discrete:
        items = ["draw()"] if plan.noise else []
        for k, item in enumerate(plan.discrete, 1):
            late = f"if (n + 1 >= lag_{k}) history_{k}[n + 2 - lag_{k}] else {item.start}"
            items.append(late if item.lag is not None else f"current$inputs[{k}]")
        step += _vector("held", items)
    return [*out, *_indent(step, 2), "}"]


# -- MATLAB --------------------------------------------------------------------------------

_MATLAB_HELPERS = {
    "iif": """function value = iif(test, yes, no)
    if test
        value = yes;
    else
        value = no;
    end
end""",
    "zidz": """function value = zidz(a, b)
    value = 0;
    if abs(b) > 1e-6
        value = a / b;
    end
end""",
    "xidz": """function value = xidz(a, b, x)
    if abs(b) > 1e-6
        value = a / b;
    else
        value = x;
    end
end""",
    "quantum": """function value = quantum(x, unit)
    value = x;
    if unit > 0
        value = unit * fix(x / unit);
    end
end""",
    "pulse": """function value = pulse(middle, time_step, start, width)
    value = double(start < middle && middle < start + max(width, time_step));
end""",
    "pulse_train": """function value = pulse_train(middle, time_step, start, width, period, last)
    value = double(start < middle && middle < last);
    if value && period > 0
        value = double(mod(middle - start, period) < max(width, time_step));
    end
end""",
    "ramp": """function value = ramp(time, slope, start, last)
    value = slope * max(0, min(time, last) - start);
end""",
    "interpolate": """function value = interpolate(x, xs, ys, mode)
    % Table function; holds its ends unless mode is 'extrapolate'.
    last = numel(xs);
    i = sum(xs <= x);
    if last == 1
        value = ys(1);
    elseif strcmp(mode, 'hold')
        value = ys(min(max(i, 1), last));
    elseif ~strcmp(mode, 'extrapolate') && i < 1
        value = ys(1);
    elseif ~strcmp(mode, 'extrapolate') && i >= last
        value = ys(last);
    else
        i = min(max(i, 1), last - 1);
        width = xs(i + 1) - xs(i);
        value = ys(i);
        if width > 0
            value = ys(i) + (ys(i + 1) - ys(i)) * (x - xs(i)) / width;
        end
    end
end""",
}


def _column(name: str, items: Sequence[str], comments: Sequence[str] = ()) -> list[str]:
    """A column vector with one item per line."""
    if not items:
        return [f"{name} = zeros(0, 1);"]
    notes = [f"  % {c}" for c in comments] or [""] * len(items)
    # Brackets, because "a -b" inside a matrix would be read as two elements.
    rows = [f"    ({item}){note}" for item, note in zip(items, notes, strict=True)]
    return [f"{name} = [", *rows, "];"]


def _matlab(plan: _Plan) -> str:
    solver = "ode15s" if plan.method == "stiff" else "ode45"
    out = [f"function results = {plan.function}()"]
    out += _header(plan, "%", f"Save as {plan.function}.m and call {plan.function}().")
    body: list[str] = []

    def assign(lines: Iterable[_Line]) -> list[str]:
        return _assign(lines, "%", "=", ";")

    times = [*plan.times, _Line("save_every", str(plan.save_every), "steps between saved values")]
    body += _section("Time", assign(times), "%")
    body += _section("Parameters", assign(plan.parameters), "%")
    body += _section("Quantities that never change", assign(plan.fixed), "%")
    if plan.noise:
        body += ["", "% Random numbers: one for each source and step", f"rng({plan.seed});"]
        body.append("noise = draw();")
        body += [f"{name} = noise({index + 1});" for name, index in plan.noise_start]
    body += _section("Values at the start", assign(plan.start), "%")
    body += ["", "names_ = {", *(f"    '{i}'" for i, _ in plan.outputs), "}';"]
    body += [
        "steps = round((final_time - initial_time) / time_step);",
        "times = initial_time + (0:floor(steps / save_every))' * save_every * time_step;",
        "rows = zeros(numel(times), numel(names_));",
        *_column("current", plan.initial, plan.stocks),
    ]
    if plan.stepping:
        body += _matlab_steps(plan, solver)
    else:
        if plan.stocks:
            body += [
                "options = odeset('RelTol', 1e-8, 'AbsTol', 1e-8);",
                f"[~, solution] = {solver}(@model, times, current, options);",
                "if numel(times) == 2  % the solver then returns its own steps",
                "    solution = solution([1, end], :);",
                "end",
            ]
        body.append("for k = 1:numel(times)")
        body.append(
            f"    [~, found] = model(times(k), {'solution(k, :)' if plan.stocks else 'current'});"
        )
        body += ["    rows(k, :) = found';", "end"]
    body.append("results = array2table([times, rows], 'VariableNames', [{'time'}, names_]);")

    # A nested function shares the parameters above.
    arguments = "time, state, middle, held" if plan.stepping else "time, state"
    returned = "rates, values, inputs, shocks" if plan.stepping else "rates, values"
    inner = [f"function [{returned}] = model({arguments})"]
    inner.append("    % Rates of change of the stocks, and all values, at one moment")
    inner += [f"    {name} = state({i});" for i, name in enumerate(plan.stocks, 1)]
    held = [name for name, _ in plan.noise] + [d.held for d in plan.discrete]
    inner += [f"    {name} = held({i});" for i, name in enumerate(held, 1)]
    inner += _indent(assign(plan.equations))
    inner += _indent(_column("rates", plan.rates, plan.stocks))
    inner += _indent(_column("values", [e for _, e in plan.outputs]))
    if plan.stepping:
        inner += _indent(_column("inputs", [d.input for d in plan.discrete]))
        inner += _indent(_column("shocks", [text for _, text in plan.shocks]))
    inner.append("end")
    out += [*_indent(body), "", *_indent(inner), "end"]
    if plan.noise:
        draws = "; ".join("rand()" if kind == "uniform" else "randn()" for _, kind in plan.noise)
        out += ["", "function numbers = draw()", f"    numbers = [{draws}];", "end"]
    for table in plan.tables:
        out += ["", f"function value = {table.name}(x)"]
        out += [f"    % {table.comment}"] if table.comment else []
        out += [f"    xs = [{', '.join(table.xs)}];", f"    ys = [{', '.join(table.ys)}];"]
        out += [f"    value = interpolate(x, xs, ys, '{table.mode}');", "end"]
    for helper in plan.helpers:
        out += ["", *helper.split("\n")]
    return _finish(out)


def _matlab_steps(plan: _Plan, solver: str) -> list[str]:
    parts = [*(["noise"] if plan.noise else []), *(d.start for d in plan.discrete)]
    out = [f"held = [{'; '.join(parts)}];"]
    delayed = [(k, d) for k, d in enumerate(plan.discrete, 1) if d.lag is not None]
    if delayed:
        out.append("% Delays in steps, and the inputs so far")
        out += [f"lag_{k} = max(1, round({d.lag} / time_step));" for k, d in delayed]
        out += [f"history_{k} = zeros(steps, 1);" for k, _ in delayed]
    out += [
        "for n = 0:steps",
        "    now_ = initial_time + n * time_step;",
        "    half = now_ + 0.5 * time_step;  % inputs that jump are constant within a step",
        "    [k1, found, given, disturbed] = model(now_, current, half, held);",
        "    if mod(n, save_every) == 0",
        "        rows(n / save_every + 1, :) = found';",
        "    end",
        "    if n == steps",
        "        break",
        "    end",
    ]
    step: list[str] = []
    if plan.stocks:
        slope = "model({t}, {s}, half, held)"
        match plan.method:
            case "euler":
                step = ["current = current + time_step * k1;"]
            case "heun":
                k2 = slope.format(t="now_ + time_step", s="current + time_step * k1")
                step = [f"k2 = {k2};", "current = current + 0.5 * time_step * (k1 + k2);"]
            case "rk4":
                step = [
                    f"k2 = {slope.format(t='half', s='current + 0.5 * time_step * k1')};",
                    f"k3 = {slope.format(t='half', s='current + 0.5 * time_step * k2')};",
                    f"k4 = {slope.format(t='now_ + time_step', s='current + time_step * k3')};",
                    "current = current + time_step / 6 * (k1 + 2 * (k2 + k3) + k4);",
                ]
            case _:
                step = [
                    "options = odeset('RelTol', 1e-8, 'AbsTol', 1e-8);",
                    f"[~, solution] = {solver}(@(t, s) model(t, s, half, held), ...",
                    "    [now_, now_ + time_step], current, options);",
                    "current = solution(end, :)';",
                ]
        for place, (stock, _) in enumerate(plan.shocks, 1):
            target = f"current({stock + 1})"
            step.append(f"{target} = {target} + sqrt(time_step) * disturbed({place});")
        for i in plan.floors:
            step.append(f"current({i + 1}) = max(current({i + 1}), 0);  % {plan.stocks[i]}")
    step += [f"history_{k}(n + 1) = given({k});" for k, _ in delayed]
    offset = len(plan.noise)
    if plan.noise:
        step.append(f"held(1:{offset}) = draw();")
    for k, item in enumerate(plan.discrete, 1):
        if item.lag is None:
            step.append(f"held({offset + k}) = given({k});")
        else:
            step += [
                f"if n + 1 >= lag_{k}",
                f"    held({offset + k}) = history_{k}(n + 2 - lag_{k});",
                "end",
            ]
    return [*out, *_indent(step), "end"]


# -- JavaScript ----------------------------------------------------------------------------

# Functions of assets/simulate.js that report errors, so the program notes who called them.
_CHECKED = re.compile(r"\b(div|pow|mod|sqrt|exp|log|log10|asin|acos|floor|trunc|quantum)\(")


class _ScriptWriter(_Writer):
    """Division and powers become functions, because JavaScript would go on with infinity."""

    def condition(self, node: ast.expr, level: int = _CHOICE) -> str:
        if not _is_logical(node):
            return super().condition(node, level)
        text, own = super()._write(node)
        return f"({text})" if own < level else text

    def _write(self, node: ast.expr) -> tuple[str, int]:
        match node:
            case ast.Constant(value=int() | float() as value):
                text = self.number(value).replace("inf", "Infinity")
                return text, _SIGN if text.startswith("-") else _ATOM
            case ast.BinOp(left=left, op=ast.Div(), right=right):
                return f"div({self(left)}, {self(right)})", _ATOM
            case ast.BinOp(left=left, op=ast.Pow(), right=right):
                return f"pow({self(left)}, {self(right)})", _ATOM
        if _is_logical(node):
            return f"({self.condition(node)} ? 1 : 0)", _ATOM
        return super()._write(node)


def script_literal(value: Any) -> str:
    """Data as a JavaScript expression that is also safe inside a ``<script>`` element."""
    if isinstance(value, dict):
        # Written plainly, this one name would set the prototype of the object instead.
        keys = ('["__proto__"]' if k == "__proto__" else script_literal(str(k)) for k in value)
        items = (f"{k}: {script_literal(v)}" for k, v in zip(keys, value.values(), strict=True))
        return f"{{{', '.join(items)}}}"
    if isinstance(value, (list, tuple)):
        return f"[{', '.join(map(script_literal, value))}]"
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")


def _script_comment(text: str) -> str:
    """HTML looks for tags inside comments of a script too."""
    return re.sub(r"<(?=[/!a-zA-Z])", "< ", text)


def _script_lines(lines: Iterable[_Line]) -> list[str]:
    out = []
    for line in lines:
        note = f" // {_script_comment(line.comment)}" if line.comment else ""
        out.append(
            f"{_script_owner(line.owner, line.value)}const {line.name} = {line.value};{note}"
        )
    return out


def _script_owner(owner: str, value: str) -> str:
    return f"at = {script_literal(owner)}; " if _CHECKED.search(value) else ""


def _script_model(compiled: CompiledModel) -> dict[str, Any]:
    from .results import chart_specs, expand_names, map_specs, variable_info

    model, span, outputs = compiled.model, compiled.model.time, compiled.outputs
    constants = []
    for info in variable_info(model, compiled.constants):
        item = model.constants[base_name(info["id"])]
        value = compiled.constants[info["id"]]
        row = {k: info[k] for k in ("id", "label", "unit")}
        constants.append({**row, "value": value, "range": item.range, "doc": item.doc})
    charts = chart_specs(compiled)
    for chart in charts:
        chart["y"] = expand_names(chart["y"], outputs)
        if chart["x"] != "time":
            chart["x"] = expand_names([chart["x"]], outputs)[0]
    return {
        "name": model.name,
        "title": model.display_title,
        "description": model.description,
        "time": {
            "unit": span.unit,
            "origin": span.origin,
            "calendar": calendar_unit(span.unit),
            "start": span.start,
            "stop": span.stop,
            "step": span.step,
            "save_step": span.save_step,
            "method": span.method,
        },
        "seed": model.seed,
        "variables": variable_info(model, outputs),
        "constants": constants,
        "scenarios": [
            {"name": n, "title": s.title or n, "description": s.description, "set": s.set}
            for n, s in model.scenarios.items()
        ],
        "charts": charts,
        "maps": map_specs(compiled),
    }


def _javascript(compiled: CompiledModel, plan: _Plan) -> str:
    nodes, wanted = compiled.nodes, compiled.derivative_inputs()
    stocks, discrete = compiled.ids("stock"), compiled.ids("discrete")
    shocked = [s for s in stocks if nodes[s].shock is not None]
    out = [
        "// Generated by Stockflow. Needs no library; runs in browsers and in Node.",
        "// Try: stockflow.simulate({some_constant: 2}, {stop: 50}).series",
        "// Random numbers follow the same laws as in Stockflow, but the draws are others.",
        "//",
        *(f"// {_script_comment(line)}" for line in plan.header),
        "const stockflow = (() => {",
        '"use strict";',
        files("stockflow").joinpath("assets/simulate.js").read_text(encoding="utf-8"),
        "const model = {",
    ]
    for key, value in _script_model(compiled).items():
        if isinstance(value, list) and value:
            out += [f"  {key}: [", *(f"    {script_literal(v)}," for v in value), "  ],"]
        else:
            out.append(f"  {key}: {script_literal(value)},")
    structure = {
        "noise": [kind for _, kind in plan.noise],
        "floors": plan.floors,
        "shocked": [i for i, _ in plan.shocks],
    }
    out += [
        "};",
        f"const structure = {script_literal(structure)};",
        "",
        "/** The equations, for one set of constants. `at` is the quantity being computed. */",
        "function create(constants, noise, initial_time, final_time, time_step) {",
        '  let at = "";',
    ]
    body: list[str] = []
    for index, line in enumerate(plan.parameters):
        note = f" // {_script_comment(line.comment)}" if line.comment else ""
        body.append(f"const {line.name} = constants[{index}];{note}")
    for table in plan.tables:
        body += [f"// {_script_comment(table.comment)}"] if table.comment else []
        points = f"[{', '.join(table.xs)}], [{', '.join(table.ys)}]"
        body.append(f'const {table.name} = interpolate({points}, "{table.mode}");')
    out += _indent(body, 2)

    # Errors at the start must find `owner`, so what is computed once is assigned in `begin`.
    once = [*plan.fixed, *plan.start]
    first = [_Line(name, f"noise[{index}]") for name, index in plan.noise_start]
    if declared := [line.name for line in [*first, *once]]:
        out.append(f"  let {', '.join(declared)};")
    out += ["", "  function begin() {"]
    for line in [*first, *once]:
        note = f" // {_script_comment(line.comment)}" if line.comment else ""
        text = f"{_script_owner(line.owner, line.value)}{line.name} = {line.value};{note}"
        out.append(f"    {text}")
    lags = []
    for node_id, item in zip(discrete, plan.discrete, strict=True):
        lags.append(item.lag if item.lag is not None else "null")
        if item.lag is not None and _CHECKED.search(item.lag):
            out.append(f"    at = {script_literal(node_id)};")
    out += [
        "    return {",
        f"      state: [{', '.join(plan.initial)}],",
        f"      first: [{', '.join(d.start for d in plan.discrete)}],",
        f"      delays: [{', '.join(lags)}],",
        "    };",
        "  }",
    ]
    names_of = [f"const {name} = state[{i}];" for i, name in enumerate(plan.stocks)]
    memory = [name for name, _ in plan.noise] + [d.held for d in plan.discrete]
    names_of += [f"const {name} = held[{i}];" for i, name in enumerate(memory)]

    def results(target: str, owners: Iterable[str], texts: Iterable[str]) -> list[str]:
        return [
            f"{_script_owner(owner, text)}{target}[{i}] = {text};"
            for i, (owner, text) in enumerate(zip(owners, texts, strict=True))
        ]

    out += ["", "  /** Rates of change of the stocks. */"]
    out.append("  function rates(time, middle, state, held, slope) {")
    needed = [line for line in plan.equations if line.owner in wanted]
    out += _indent([*names_of, *_script_lines(needed), *results("slope", stocks, plan.rates)])
    out += [
        "  }",
        "",
        "  /** All values, and what noise, delays and samples need, at one moment. */",
    ]
    out.append("  function observe(time, middle, state, held, values, inputs, shocks) {")
    ids = [i for i, _ in plan.outputs]
    out += _indent(
        [
            *names_of,
            *_script_lines(plan.equations),
            *results("values", ids, [text for _, text in plan.outputs]),
            *results("inputs", discrete, [d.input for d in plan.discrete]),
            *results("shocks", shocked, [text for _, text in plan.shocks]),
        ]
    )
    out += [
        "  }",
        "  return { begin, rates, observe, owner: () => at };",
        "}",
        "",
        "return {",
        "  ...model,",
        "  /** Constants by id; options: start, stop, step, save_step, method, seed. */",
        "  simulate: (overrides = {}, options = {}) =>",
        "    run(model, structure, create, overrides, options),",
        "};",
        "})();",
        "",
        'if (typeof module !== "undefined") module.exports = stockflow;',
    ]
    return _finish(out)


# -- languages -----------------------------------------------------------------------------

_PYTHON_WORDS = {
    *keyword.kwlist,
    *keyword.softkwlist,
    *dir(builtins),
    "np",
    "math",
    "solve_ivp",
    "bisect_right",
}
_JULIA_WORDS = {
    "Base", "Core", "Float64", "Inf", "Int", "Main", "NaN", "ODEProblem", "Random", "Rodas5P",
    "Tsit5", "Vector", "abstract", "ans", "append", "baremodule", "begin", "break", "catch",
    "clamp", "const", "continue", "div", "do", "else", "elseif", "end", "enumerate", "eval",
    "export", "false", "finally", "for", "function", "global", "hcat", "if", "ifelse", "im",
    "import", "in", "include", "isa", "let", "local", "macro", "missing", "module", "mutable",
    "names", "nothing", "outer", "permutedims", "primitive", "println", "public", "push",
    "quote", "rand", "randn", "reduce", "return", "searchsortedlast", "solve", "struct", "time",
    "true", "try", "type", "using", "where", "while", "zip",
}  # fmt: skip
_MATLAB_WORDS = {
    "Inf", "NaN", "ans", "array2table", "break", "case", "catch", "classdef", "continue",
    "current", "disturbed", "double", "else", "elseif", "end", "eps", "false", "fix", "for",
    "found", "function", "given", "global", "half", "if", "j", "no", "now_", "numbers", "numel",
    "ode15s", "ode45", "odeset", "options", "otherwise", "parfor", "persistent", "rand",
    "randn", "return", "rng", "spmd", "strcmp", "switch", "test", "true", "try", "value",
    "while", "yes", "zeros",
}  # fmt: skip
_R_WORDS = {
    "F", "FALSE", "Inf", "NA", "NULL", "NaN", "T", "TRUE", "as", "break", "c", "data", "else",
    "findInterval", "for", "frame", "function", "if", "in", "library", "list", "matrix", "ncol",
    "next", "nrow", "numeric", "ode", "p", "print", "repeat", "return", "rnorm", "runif", "s",
    "seq_along", "set", "t", "while",
}  # fmt: skip

_SCRIPT_WORDS = {
    "Infinity", "Math", "NaN", "acos", "arguments", "asin", "async", "at", "await", "begin",
    "break", "case", "catch", "class", "const", "constants", "continue", "debugger", "default",
    "delete", "div", "do", "else", "enum", "eval", "export", "extends", "false", "finally", "for",
    "function", "if", "implements", "import", "in", "instanceof", "interface", "let", "ln",
    "new", "null", "observe", "of", "owner", "package", "pow", "private", "protected", "public",
    "return", "static", "super", "switch", "this", "throw", "true", "try", "typeof", "undefined",
    "var", "void", "while", "with", "yield",
}  # fmt: skip

_LANGUAGES: dict[str, Language] = {
    "python": Language(
        _python,
        {
            "sqrt": "math.sqrt",
            "exp": "math.exp",
            "ln": "math.log",
            "log10": "math.log10",
            "sin": "math.sin",
            "cos": "math.cos",
            "tan": "math.tan",
            "arcsin": "math.asin",
            "arccos": "math.acos",
            "arctan": "math.atan",
            "floor": "math.floor",
            "integer": "math.trunc",
        },
        _PYTHON_WORDS,
        _PYTHON_HELPERS,
        power=" ** ",
        negation="not ",
        both="and",
        either="or",
        choice="({yes} if {test} else {no})",
        modulo="({a} % {b})",
    ),
    "julia": Language(
        _julia,
        {"ln": "log", "arcsin": "asin", "arccos": "acos", "arctan": "atan", "integer": "trunc"},
        _JULIA_WORDS,
        _JULIA_HELPERS,
    ),
    "matlab": Language(
        _matlab,
        {"ln": "log", "arcsin": "asin", "arccos": "acos", "arctan": "atan", "integer": "fix"},
        _MATLAB_WORDS,
        _MATLAB_HELPERS,
        comment="%",
        unequal="~=",
        negation="~",
        choice="iif({test}, {yes}, {no})",
        floats=False,
        pairs=True,
    ),
    "r": Language(
        _r,
        {"ln": "log", "arcsin": "asin", "arccos": "acos", "arctan": "atan", "integer": "trunc"},
        _R_WORDS,
        _R_HELPERS,
        choice="(if ({test}) {yes} else {no})",
        floats=False,
        modulo="({a} %% {b})",
    ),
    "javascript": Language(
        lambda plan: "",  # needs the model too: see export_model
        {
            "abs": "Math.abs",
            "sin": "Math.sin",
            "cos": "Math.cos",
            "tan": "Math.tan",
            "min": "Math.min",
            "max": "Math.max",
            "ln": "log",
            "arcsin": "asin",
            "arccos": "acos",
            "arctan": "Math.atan",
            "integer": "trunc",
        },
        _SCRIPT_WORDS,
        dict.fromkeys(("zidz", "xidz", "quantum", "pulse", "pulse_train", "ramp"), ""),
        comment="//",
        floats=False,
    ),
}


# -- LaTeX ---------------------------------------------------------------------------------

_LATEX_SPECIAL = {
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#",
    "%": r"\%", "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
    "<": r"\textless{}", ">": r"\textgreater{}", "|": r"\textbar{}", '"': r"\textquotedbl{}",
    "€": r"\texteuro{}", "–": "--", "—": "---", "‘": "`", "’": "'", "“": "``", "”": "''",
    "…": r"\dots{}", "−": r"\ensuremath{-}", "×": r"\ensuremath{\times}",
    "·": r"\ensuremath{\cdot}", "°": r"\ensuremath{^\circ}", "≤": r"\ensuremath{\le}",
    "≥": r"\ensuremath{\ge}", "≠": r"\ensuremath{\ne}", "≈": r"\ensuremath{\approx}",
    "→": r"\ensuremath{\to}", "²": r"\ensuremath{^2}", "³": r"\ensuremath{^3}",
    "µ": r"\ensuremath{\mu}", "±": r"\ensuremath{\pm}", "₂": r"\ensuremath{_2}",
}  # fmt: skip


def latex_text(text: str) -> str:
    """Free text for a LaTeX document that pdfLaTeX can also set."""
    parts = []
    for char in one_line(text, 4000):
        if char in _LATEX_SPECIAL:
            parts.append(_LATEX_SPECIAL[char])
        elif ord(char) < 127 or (0xC0 <= ord(char) <= 0x17F and char.isalpha()):
            parts.append(char)
        else:
            words = unicodedata.name(char, "").lower().replace("lamda", "lambda").split()
            letter = words[-1] if words[:1] == ["greek"] else ""
            letter = letter.capitalize() if "capital" in words else letter
            known = letter in GREEK
            parts.append(rf"\ensuremath{{\{letter}}}" if known else f"[U+{ord(char):04X}]")
    # Quotes that TeX would join into ligatures such as ?` stay apart.
    return "".join(parts).replace("?`", "?{}`").replace("!`", "!{}`")


def _latex(compiled: CompiledModel) -> str:
    model = compiled.model
    items = model.variables()
    out = [
        r"\documentclass{article}",
        r"\usepackage[T1]{fontenc}",
        r"\usepackage[utf8]{inputenc}",
        r"\usepackage[margin=2.5cm]{geometry}",
        r"\usepackage{amsmath}",
        r"\usepackage{longtable}",
        r"\allowdisplaybreaks",
        rf"\title{{{latex_text(model.display_title)}}}",
        r"\date{}",
        r"\begin{document}",
        r"\maketitle",
        latex_text(model.description),
        "",
    ]
    span = model.time
    unit = f" ({latex_text(span.unit)})" if span.unit.strip() else ""
    begin, end = number_latex(span.start), number_latex(span.stop)
    out.append(
        f"Time runs from ${begin}$ to ${end}${unit} in steps "
        f"of ${number_latex(span.step)}$, integrated with the method {span.method}."
    )
    sections = [
        ("Stocks", "stock"),
        ("Flows", "flow"),
        ("Auxiliary variables", "auxiliary"),
        ("Table functions", "lookup"),
    ]
    for title, kind in sections:
        chosen = {n: i for n, (k, i) in items.items() if k == kind}
        if chosen:
            out += ["", rf"\section*{{{title}}}", r"\begin{align*}"]
            out.append(" \\\\\n".join(_aligned(model, n, i) for n, i in chosen.items()))
            out.append(r"\end{align*}")
    groups = [
        *(f"the population {latex_text(p.label or n)}" for n, p in model.agents.items()),
        *(f"the process {latex_text(p.label or n)}" for n, p in model.processes.items()),
    ]
    if groups:
        out += [
            "",
            f"Not shown as equations, because it is simulated individually: {', '.join(groups)}.",
        ]
    constants = {n: i for n, (k, i) in items.items() if k == "constant"}
    if constants:
        out += ["", r"\section*{Parameters}"]
        out += _latex_table(
            ["Symbol", "Value", "Unit", "Meaning"],
            [
                (*_split(variable_latex(model, n, i)), latex_text(i.unit), _meaning(n, i))
                for n, i in constants.items()
            ],
            "llp{3.2cm}p{5.5cm}",
        )
    others = {n: i for n, (k, i) in items.items() if k != "constant"}
    out += ["", r"\section*{Variables}"]
    out += _latex_table(
        ["Symbol", "Kind", "Unit", "Meaning"],
        [
            (f"${name_latex(n)}$", items[n][0], latex_text(i.unit), _meaning(n, i))
            for n, i in others.items()
        ],
        "llp{3.2cm}p{5.5cm}",
    )
    out.append(r"\end{document}")
    return _finish(out)


def _split(equation: str) -> tuple[str, str]:
    symbol, _, value = equation.partition(" = ")
    return f"${symbol}$", f"${value}$"


def _meaning(name: str, item: object) -> str:
    label = getattr(item, "label", "") or name.replace("_", " ")
    doc = getattr(item, "doc", "")
    return latex_text(f"{label}: {doc}" if doc.strip() else label)


def _aligned(model: Model, name: str, item: object) -> str:
    """An equation with an alignment point; long sums continue on further lines."""
    text = variable_latex(model, name, item)
    left, _, right = text.partition(" = ")
    if len(text) > 160 and isinstance(item, Variable):
        dims_of: Mapping[str, list[str]] = {
            n: getattr(i, "dims", []) for n, (_, i) in model.variables().items()
        }
        write = LatexWriter(dims_of, item.dims)
        parts = terms(parse(item.equation))
        if len(parts) > 1:
            lines = [
                ("- " if sign < 0 else "+ " if index else "") + write(tree, 2)
                for index, (sign, tree) in enumerate(parts)
            ]
            right = " \\\\\n&\\quad ".join(lines)
    if isinstance(item, Lookup):
        head, *points = right.split(r",\ ")
        rows = [[head, *points[:3]], *(points[i : i + 5] for i in range(3, len(points), 5))]
        right = ",\\\\\n&\\quad ".join(r",\ ".join(row) for row in rows)
    if isinstance(item, Stock):
        right = right.replace(r", \quad ", ", \\\\\n&\\quad ", 1) if len(text) > 160 else right
    return f"{left} &= {right}"


def _latex_table(head: Sequence[str], rows: Iterable[Sequence[str]], columns: str) -> list[str]:
    lines = [
        rf"\begin{{longtable}}{{{columns}}}",
        " & ".join(head) + r" \\",
        r"\hline",
        r"\endhead",
    ]
    # Without the empty group, a cell that starts with "[" would be an argument of \\.
    lines += ["{}" + " & ".join(row) + r" \\" for row in rows]
    return [*lines, r"\end{longtable}"]
