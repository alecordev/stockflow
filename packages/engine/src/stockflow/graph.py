"""Causal structure: variables, links with polarity, and feedback loops."""

from __future__ import annotations

import ast
import itertools
from dataclasses import dataclass, field
from typing import Literal

import networkx as nx
import numpy as np

from .compiler import CompiledModel
from .errors import StockflowError
from .expressions import BUILTINS, Emitter, base_name, calls, function_name, names, parse
from .runtime import SCALAR, make_table
from .schema import Constant, Lookup, Model, Stock, Variable
from .simulate import run, time_limit

_SECONDS = 3.0  # for the run behind the signs of the links

Sign = Literal["+", "-", "?"]
MAX_LOOPS = 200


@dataclass(slots=True)
class GraphNode:
    id: str
    label: str
    kind: str
    unit: str
    doc: str
    equation: str
    x: float | None
    y: float | None


@dataclass(slots=True)
class GraphEdge:
    """``flow`` edges follow material: inflow -> stock and stock -> outflow."""

    source: str
    target: str
    type: Literal["flow", "influence"]
    polarity: Sign


@dataclass(slots=True)
class Loop:
    nodes: list[str]
    polarity: Literal["R", "B", "?"]


@dataclass(slots=True)
class CausalGraph:
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    loops: list[Loop] = field(default_factory=list)


def _times(a: Sign, b: Sign) -> Sign:
    if "?" in (a, b):
        return "?"
    return "+" if a == b else "-"


def describe(name: str, item: object) -> str:
    """The equation of a variable as readable text."""
    match item:
        case Variable():
            return item.equation
        case Stock(net_flow=str() as net):
            return f"integral of {net}, starting at {item.initial}"
        case Stock():
            terms = [f"+ {f}" for f in item.inflows] + [f"- {f}" for f in item.outflows]
            net = " ".join(terms).removeprefix("+ ") or "0"
            return f"integral of {net}, starting at {item.initial}"
        case Constant(value=int() | float() as value):
            return f"{value:g}"
        case Constant():
            return str(item.value)
        case Lookup():
            return ", ".join(f"({x:g}, {y:g})" for x, y in item.points)
    return ""


def _link_signs(compiled: CompiledModel) -> dict[tuple[str, str], Sign]:
    """Sign of every scalar link, from finite differences at five moments of the base run."""
    model = compiled.model
    try:
        frame = run(compiled, include_hidden=True, progress=time_limit(_SECONDS)).frame
    except StockflowError:
        return {}  # the model does not run; the structure is still useful
    space = dict(SCALAR)
    for name, lookup in model.lookups.items():
        xs, ys = zip(*lookup.points, strict=True)
        space[f"table_{name}"] = make_table(xs, ys, lookup.mode, False)
    emit = Emitter(
        False,
        lambda name: BUILTINS.get(name, f"e[{name!r}]"),
        {name: f"table_{name}" for name in model.lookups},
    )
    rows = np.unique(np.linspace(0, len(frame) - 1, 5).astype(int))
    columns = {c: frame[c].to_numpy() for c in frame.columns}
    environments = [
        (
            float(frame.index[r]),
            {**compiled.constants, **{c: float(v[r]) for c, v in columns.items()}},
        )
        for r in rows
    ]
    clock = {"dt": model.time.step, "t0": model.time.start, "t1": model.time.stop}

    signs: dict[tuple[str, str], Sign] = {}
    for node in compiled.nodes.values():
        for tree in (node.equation, node.start if node.kind == "stock" else None):
            if tree is None:
                continue
            code = compile(emit(tree), "<link>", "eval")
            for source in dict.fromkeys(names(tree)):
                if source in BUILTINS or source == node.id:
                    continue
                seen: set[str] = set()
                for time, env in environments:
                    env = {**dict.fromkeys(compiled.ids("noise", "discrete", "hybrid"), 0.5), **env}
                    if source not in env:
                        continue
                    at = {**clock, "t": time, "th": time + model.time.step / 2, "e": env}
                    value = env[source]
                    delta = 1e-4 * abs(value) or 1e-4
                    try:
                        env[source] = value + delta
                        high = eval(code, space, at)
                        env[source] = value - delta
                        low = eval(code, space, at)
                    except (ArithmeticError, ValueError):
                        continue
                    finally:
                        env[source] = value
                    if high != low:
                        seen.add("+" if high > low else "-")
                sign: Sign = "?" if len(seen) != 1 else ("+" if "+" in seen else "-")
                key = (source, node.id)
                signs[key] = sign if key not in signs or signs[key] == sign else "?"
    return signs


def build_graph(compiled: CompiledModel) -> CausalGraph:
    """Graph between the variables of the document; array elements are merged by name."""
    model = compiled.model
    graph = CausalGraph()
    for name, (kind, item) in model.variables().items():
        place = model.layout.get(name)
        graph.nodes.append(
            GraphNode(
                name,
                item.label or name.replace("_", " "),
                kind,
                item.unit,
                item.doc,
                describe(name, item),
                place[0] if place else None,
                place[1] if place else None,
            )
        )

    signs = _visible_signs(compiled)
    causal = nx.DiGraph()
    flow_links: set[tuple[str, str]] = set()
    for name, stock in model.stocks.items():
        for flow in stock.inflows:
            graph.edges.append(GraphEdge(flow, name, "flow", "+"))
            causal.add_edge(flow, name, sign="+")
            flow_links.add((flow, name))
        for flow in stock.outflows:
            graph.edges.append(GraphEdge(name, flow, "flow", "-"))
            causal.add_edge(flow, name, sign="-")
            flow_links.add((flow, name))
    for source, target, initial_only in _links(model):
        if (source, target) in flow_links or source == target:
            continue
        sign = signs.get((source, target), "?")
        if source in model.lookups:
            sign = "?"
        graph.edges.append(GraphEdge(source, target, "influence", sign))
        if not initial_only:
            causal.add_edge(source, target, sign=sign)

    # What populations and processes read acts on those of their results that the model uses.
    used = {source for source, _, _ in _links(model)}
    for plan in compiled.groups:
        targets = [o for o in plan.outputs if o in used] or list(plan.outputs[:1])
        reads = dict.fromkeys(base_name(i) for i in (*plan.reads, *plan.start_reads))
        for source, target in itertools.product(reads, targets):
            if source != target and not causal.has_edge(source, target):
                graph.edges.append(GraphEdge(source, target, "influence", "?"))
                if any(base_name(i) == source for i in plan.reads):
                    causal.add_edge(source, target, sign="?")

    cycles = itertools.islice(nx.simple_cycles(causal, length_bound=25), MAX_LOOPS)
    for cycle in sorted(cycles, key=len):
        total: Sign = "+"
        for a, b in zip(cycle, [*cycle[1:], cycle[0]], strict=True):
            total = _times(total, causal.edges[a, b]["sign"])
        graph.loops.append(Loop(cycle, {"+": "R", "-": "B", "?": "?"}[total]))  # type: ignore[arg-type]
    return graph


def _links(model: Model) -> list[tuple[str, str, bool]]:
    """(source, target, only at the start) for every name used in an equation."""
    links: dict[tuple[str, str], bool] = {}

    def add(text: str | None, target: str, initial_only: bool) -> None:
        if text is None:
            return
        tree: ast.expr = parse(text)
        tables = [function_name(c) for c in calls(tree) if function_name(c) in model.lookups]
        for source in dict.fromkeys([*names(tree), *tables]):
            if source not in BUILTINS:
                key = (source, target)
                links[key] = links.get(key, True) and initial_only

    for section in (model.flows, model.auxiliaries):
        for name, item in section.items():
            add(item.equation, name, False)
    for name, stock in model.stocks.items():
        add(stock.initial, name, True)
        add(stock.net_flow, name, False)
        add(stock.noise, name, False)
    return [(a, b, only) for (a, b), only in links.items()]


def _visible_signs(compiled: CompiledModel) -> dict[tuple[str, str], Sign]:
    """Collapse hidden nodes (inside SMOOTH, DELAY, ...) and array elements."""
    signs = _link_signs(compiled)
    targets: dict[str, list[tuple[str, Sign]]] = {}
    for (source, target), sign in signs.items():
        targets.setdefault(source, []).append((target, sign))

    found: dict[tuple[str, str], set[Sign]] = {}
    for source in [n for n in targets if not n.startswith("#")]:
        pending: list[tuple[str, Sign]] = list(targets[source])
        visited: set[tuple[str, Sign]] = set()
        while pending:
            target, sign = pending.pop()
            if (target, sign) in visited:
                continue
            visited.add((target, sign))
            if target.startswith("#"):
                pending.extend((t, _times(sign, s)) for t, s in targets.get(target, []))
            else:
                found.setdefault((base_name(source), base_name(target)), set()).add(sign)
    return {key: next(iter(s)) if len(s) == 1 else "?" for key, s in found.items()}
