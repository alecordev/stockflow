"""Why a model behaves as it does: loop dominance over time, and the causes of a change.

Loop scores follow the method "Loops That Matter" of Schoenberg, Davidsen and Eberlein
(arXiv:1908.11434). A link score compares the change of the target due to one input with the
total change of the target. For links from flows to stocks, the authors later replaced the
original ratio ``flow / net flow`` by ``change of the flow / change of the net flow``. This module
uses the later form. It treats two flows like one flow with two terms, and it alone puts the shift
of dominance of logistic growth at half the capacity.
"""

from __future__ import annotations

import ast
import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import fields, replace
from typing import Any

import networkx as nx
import numpy as np

from .compiler import CompiledModel, Node
from .errors import Issue, ModelError
from .expressions import base_name, calls, function_name, names
from .schema import TimeSpec
from .simulate import run
from .symbolic import CLOCK_FUNCTIONS, numeric_space, stock_rate, terms, vector_code, visible_owner

_ZERO = ast.Constant(0)
_MAX_ROWS = 20_000  # saved steps of the run that is analysed
_MAX_CELLS = 20_000_000  # numbers held at once
_MOMENTS = 2_000  # at which scores are computed
_MAX_LOOPS = 3_000  # considered
_MAX_SHOWN = 100  # returned
_NOTHING = 1e-12  # smaller relative changes are rounding errors

Cycle = tuple[str, ...]


class _History:
    """One run with every quantity, including the memory that results do not contain."""

    def __init__(
        self,
        compiled: CompiledModel,
        overrides: Mapping[str, float] | None,
        time: TimeSpec | None,
        seed: int | None,
    ) -> None:
        time = time or compiled.model.time
        rows = min(_MAX_ROWS, max(50, _MAX_CELLS // max(1, len(compiled.nodes))))
        every = math.ceil(time.steps / rows)
        self.time = time.model_copy(update={"save_step": every * time.step})
        self.every = every
        self.compiled = compiled
        self.space = numeric_space(compiled)
        result = run(compiled, overrides, time=self.time, seed=seed, include_hidden=True)
        self.times = result.frame.index.to_numpy(dtype=float)
        self.values: dict[str, Any] = {k: np.float64(v) for k, v in result.parameters.items()}
        columns = result.frame.to_numpy()
        self.values |= {str(c): columns[:, i] for i, c in enumerate(result.frame.columns)}
        self._add_noise(compiled.model.seed if seed is None else seed)
        for name in compiled.ids("discrete"):
            self._add_discrete(compiled.nodes[name])

    def _add_noise(self, seed: int) -> None:
        """The draws of the run: one stream per node, one number per step."""
        ids = self.compiled.ids("noise")
        streams = np.random.SeedSequence(seed).spawn(len(ids))
        for name, stream in zip(ids, streams, strict=True):
            random = np.random.default_rng(stream)
            size = self.time.steps + 1
            uniform = self.compiled.nodes[name].noise == "uniform"
            draws = random.random(size) if uniform else random.standard_normal(size)
            self.values[name] = draws[:: self.every]

    def lag(self, node: Node) -> int:
        """Rows between the input of a discrete node and its output."""
        if node.delay is None:
            return 1
        delay = float(np.ravel(self.evaluate(node.delay, self.at(slice(0, 1))))[0])
        return max(1, round(delay / (self.time.step * self.every)))

    def _add_discrete(self, node: Node) -> None:
        everything = self.at(slice(None))
        size = len(self.times)
        given = np.broadcast_to(self.evaluate(node.equation or _ZERO, everything), size)
        first = np.ravel(self.evaluate(node.start or _ZERO, self.at(slice(0, 1))))[0]
        output = np.full(size, float(first))
        if node.condition is not None:
            taken = np.broadcast_to(self.evaluate(node.condition, everything), size) != 0
            last = np.maximum.accumulate(np.where(taken, np.arange(size), -1))[:-1]
            output[1:] = np.where(last >= 0, given[last], first)
        else:
            lag = self.lag(node)
            output[lag:] = given[: max(0, size - lag)]
        self.values[node.id] = output

    def at(self, rows: Any) -> dict[str, Any]:
        """All quantities at some rows, ready for :meth:`evaluate`."""
        found = {k: v[rows] if np.ndim(v) else v for k, v in self.values.items()}
        return found | {"time": self.times[rows]}

    def evaluate(self, tree: ast.expr, values: Mapping[str, Any]) -> Any:
        return self.evaluator(tree)(values)

    def evaluator(self, tree: ast.expr) -> Any:
        clock = {
            "time": "v['time']",
            "time_step": "dt",
            "initial_time": "t0",
            "final_time": "t1",
            "pi": repr(math.pi),
        }
        text = vector_code(self.compiled, tree, lambda n: clock.get(n) or f"v[{n!r}]")
        # Only generated names and numbers: identifiers appear as quoted keys.
        code = compile(text, "<link>", "eval")
        step = self.time.step
        moments = {"dt": step, "t0": self.time.start, "t1": self.time.stop}

        def evaluate(values: Mapping[str, Any]) -> Any:
            t = values["time"]
            with np.errstate(all="ignore"):
                return eval(code, self.space, {**moments, "v": values, "t": t, "th": t + step / 2})

        return evaluate


# -- loops ---------------------------------------------------------------------------------


def _graph(compiled: CompiledModel) -> nx.DiGraph:
    """Causal links between scalar quantities, without those that only set initial values."""
    graph = nx.DiGraph()
    for node in compiled.nodes.values():
        if node.kind not in ("flow", "auxiliary", "stock", "discrete"):
            continue
        for tree in (node.equation, node.condition):
            for source in names(tree) if tree is not None else ():
                if source in compiled.nodes and source not in compiled.static:
                    graph.add_edge(source, node.id)
    return graph


def _link_scores(
    history: _History, targets: Mapping[str, list[str]], rows: np.ndarray
) -> dict[tuple[str, str], np.ndarray]:
    """Signed scores of the links into each target, for the changes that end at ``rows``."""
    scores: dict[tuple[str, str], np.ndarray] = {}
    for target, sources in targets.items():
        node = history.compiled.nodes[target]
        tree = node.equation or _ZERO
        ends = rows
        if node.kind == "discrete":
            # The output repeats an earlier input, so its changes have the causes of that time.
            ends = rows - history.lag(node)
            if node.condition is not None:
                tree = ast.IfExp(node.condition, tree, ast.Name(target))
        active = ends >= 1
        ends = np.maximum(ends, 1)
        function = history.evaluator(tree)
        before, after = history.at(ends - 1), history.at(ends)
        old = function(before)
        # For a stock this is the change of its net flow, and each source changes some flows.
        total = function(after) - old
        size = np.abs(old)
        partial = {}
        for source in sources:
            partial[source] = function({**before, source: after[source]}) - old
            size = size + np.abs(partial[source])
        for source in sources:
            change = after[source] - before[source]
            moved = partial[source]
            valid = active & (np.abs(total) > _NOTHING * size) & (change != 0)
            valid &= np.isfinite(total) & np.isfinite(moved) & (np.abs(moved) > _NOTHING * size)
            ratio = np.abs(moved / np.where(valid, total, 1.0)) * np.sign(moved) * np.sign(change)
            scores[source, target] = np.where(valid, ratio, 0.0) * np.ones(len(rows))
    return scores


def _canonical(cycle: Sequence[str]) -> Cycle:
    start = min(range(len(cycle)), key=lambda i: cycle[i])
    return (*cycle[start:], *cycle[:start])


def _strong_cycles(
    links: Mapping[str, list[tuple[str, np.ndarray]]], stocks: Sequence[str]
) -> set[Cycle]:
    """Loops that are strong at some moment, for models with too many loops to list.

    The search of Eberlein and Schoenberg (arXiv:2006.08425): walk from each stock along the
    strongest links first, and give a node up when it was already reached by a stronger path.
    """
    found: set[Cycle] = set()
    count = len(next(iter(links.values()))[0][1])
    for moment in np.unique(np.linspace(0, count - 1, 12).astype(int)):
        ordered = {
            source: sorted(
                ((abs(float(s[moment])), target) for target, s in out if s[moment]), reverse=True
            )
            for source, out in links.items()
        }
        for stock in stocks[:60]:
            best: dict[str, float] = {}
            path: list[str] = [stock]
            inside = {stock}
            pending = [iter([(w, t, 1.0) for w, t in ordered.get(stock, [])])]
            for _ in range(5_000):
                if not pending:
                    break
                step = next(pending[-1], None)
                if step is None:
                    pending.pop()
                    inside.discard(path.pop())
                    continue
                weight, target, before = step
                score = before * weight
                if target == stock:
                    found.add(_canonical(path))
                if target in inside or score <= best.get(target, 0.0):
                    continue
                best[target] = score
                path.append(target)
                inside.add(target)
                pending.append(iter([(w, t, score) for w, t in ordered.get(target, [])]))
    return found


def _shown(compiled: CompiledModel, cycle: Cycle, stocks: set[str]) -> Cycle:
    """A loop without hidden nodes, beginning at a stock."""
    visible = [n for n in cycle if not n.startswith("#")]
    if not visible:  # inside smooth, delay3, ...
        return (visible_owner(compiled, cycle[0]),)
    rotations = [(*visible[i:], *visible[:i]) for i in range(len(visible))]
    return min(rotations, key=lambda r: (r[0] not in stocks, r))


def loop_scores(
    compiled: CompiledModel,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    max_points: int = 400,
) -> dict[str, Any]:
    """The share of each feedback loop in the behaviour of the model at each time.

    Loops are compared within groups of stocks that all influence each other: in such a group the
    absolute scores add up to 1. The first time repeats the scores of the first step, because
    scores describe changes.
    """
    if max_points < 2:
        raise ModelError([Issue("max_points", "at least 2 points are needed")])
    history = _History(compiled, overrides, time, seed)
    graph = _graph(compiled)
    parts = [
        graph.subgraph(sorted(part))
        for part in nx.strongly_connected_components(graph)
        if len(part) > 1 or graph.has_edge(*(2 * list(part)))
    ]
    complete = not _loops_through_groups(compiled, graph)
    links = sum(part.number_of_edges() for part in parts)
    count = min(len(history.times), _MOMENTS, max(100, _MAX_CELLS // max(1, links)))
    moments = np.unique(np.linspace(0, len(history.times) - 1, count).astype(int))
    rows = np.maximum(moments, 1)
    stocks = set(compiled.ids("stock"))

    merged: dict[Cycle, np.ndarray] = {}
    for part in parts:
        targets = {n: sorted(part.predecessors(n)) for n in part}
        scores = _link_scores(history, targets, rows)
        limit = max(100, min(_MAX_LOOPS, 20_000_000 // max(1, part.number_of_edges())))
        listed = list(itertools.islice(nx.simple_cycles(part), limit + 1))
        cycles = {_canonical(c) for c in listed[:limit]}
        if len(listed) > limit:
            complete = False
            outgoing = {n: [(t, scores[n, t]) for t in part.successors(n)] for n in part}
            cycles |= _strong_cycles(outgoing, sorted(stocks & set(part)))
        for cycle, share in _relative(sorted(cycles), scores).items():
            key = _shown(compiled, cycle, stocks)
            merged[key] = merged[key] + share if key in merged else share

    ranked = sorted(merged.items(), key=lambda item: (-float(np.abs(item[1]).mean()), item[0]))
    chosen = np.unique(np.linspace(0, len(moments) - 1, max_points).astype(int))
    numbers = {"R": 0, "B": 0, "?": 0}
    loops = []
    for nodes, share in ranked[:_MAX_SHOWN]:
        polarity = _polarity(share)
        numbers[polarity] += 1
        loops.append(
            {
                "id": f"{polarity.replace('?', 'U')}{numbers[polarity]}",
                "nodes": list(nodes),
                "polarity": polarity,
                "scores": share[chosen].tolist(),
                "share": float(np.abs(share).mean()),
            }
        )
    return {
        "time": {
            "unit": history.time.unit,
            "values": history.times[moments[chosen]].tolist(),
        },
        "loops": loops,
        "complete": complete and len(ranked) <= _MAX_SHOWN,
    }


def _loops_through_groups(compiled: CompiledModel, graph: nx.DiGraph) -> bool:
    """Whether feedback passes through agents or processes, whose links have no score."""
    whole = nx.DiGraph(graph)
    ends = []
    for group in compiled.groups:
        ends.append(f"#group {group.owner}")
        whole.add_edges_from((read, ends[-1]) for read in group.reads)
        whole.add_edges_from((ends[-1], output) for output in group.outputs)
    return any(len(c) > 1 for c in nx.strongly_connected_components(whole) if c & set(ends))


def _relative(
    cycles: Sequence[Cycle], scores: Mapping[tuple[str, str], np.ndarray]
) -> dict[Cycle, np.ndarray]:
    """Products of link scores, divided by the sum of their absolute values at each time."""
    if not cycles:
        return {}
    size = len(next(iter(scores.values())))
    logs, signs = np.empty((len(cycles), size)), np.empty((len(cycles), size))
    with np.errstate(divide="ignore"):
        magnitude = {key: np.log(np.abs(value)) for key, value in scores.items()}
    for i, cycle in enumerate(cycles):
        pairs = list(zip(cycle, (*cycle[1:], cycle[0]), strict=True))
        # Logarithms, because scores become huge near turning points and equilibria.
        logs[i] = sum(magnitude[p] for p in pairs)
        signs[i] = math.prod(np.sign(scores[p]) for p in pairs)
    top = logs.max(axis=0)
    strength = np.where(np.isfinite(top), np.exp(logs - np.where(np.isfinite(top), top, 0.0)), 0.0)
    total = strength.sum(axis=0)
    shares = signs * strength / np.where(total > 0, total, 1.0)
    return dict(zip(cycles, shares, strict=True))


def _polarity(share: np.ndarray) -> str:
    """R or B when at least 99% of the activity has one sign; rounding can flip single points."""
    up, down = float(share[share > 0].sum()), float(-share[share < 0].sum())
    if up + down == 0 or min(up, down) > 0.01 * (up + down):
        return "?"
    return "R" if up > down else "B"


# -- causes --------------------------------------------------------------------------------


def causes(
    compiled: CompiledModel,
    variable: str,
    start: float,
    stop: float,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Split the change of a variable between two times among its direct inputs.

    For a stock these are its flows, integrated by the method of the run. A net flow written as
    one expression is split into its terms. For other variables they are Shapley values: the effect
    of changing one input, averaged over the orders in which the inputs could change.
    Contributions and ``other`` add up to the change.
    """
    if variable not in compiled.nodes or variable.startswith("#"):
        hint = ""
        if compiled.dims_of.get(variable):
            hint = f": choose an element, such as {_first_element(compiled, variable)}"
        raise ModelError([Issue("variable", f"'{variable}' is not a variable of the model{hint}")])
    node = compiled.nodes[variable]
    parts: list[tuple[int, ast.expr]] = []
    if node.kind == "stock":
        parts = terms(node.equation or _ZERO)
        compiled = _with_integrals(compiled, [tree for _, tree in parts])
    history = _History(compiled, overrides, time, seed)
    span = history.time
    step = float(history.times[1] - history.times[0])
    slack = 1e-6 * step
    if not span.start - slack <= start < stop <= span.stop + slack:
        message = f"choose from < to between {span.start:g} and {span.stop:g}"
        raise ModelError([Issue("from", message)])
    first, last = (
        min(round((t - span.start) / step), len(history.times) - 1) for t in (start, stop)
    )
    if first == last:
        raise ModelError([Issue("from", f"both times fall on the same step ({step:g})")])
    before, after = history.at(np.array([first])), history.at(np.array([last]))

    def number(values: Mapping[str, Any], name: str) -> float:
        return float(np.ravel(values[name])[0])

    found: dict[str, dict[str, Any]] = {}

    def add(identifier: str, label: str, old: float, new: float, contribution: float) -> None:
        if identifier in found:
            found[identifier]["contribution"] += contribution
        else:
            found[identifier] = {
                "id": identifier,
                "label": label,
                "before": old,
                "after": new,
                "contribution": contribution,
            }

    if node.kind == "stock":
        texts = _term_texts(compiled, variable, [tree for _, tree in parts])
        for index, ((sign, tree), text) in enumerate(zip(parts, texts, strict=True)):
            total = f"#integral {index}"
            old, new = (
                float(np.ravel(history.evaluate(tree, values))[0]) for values in (before, after)
            )
            change = number(after, total) - number(before, total)
            add(text, _label(compiled, text), old, new, sign * change)
    elif node.kind in ("flow", "auxiliary"):
        tree = _inline(compiled, node.equation or _ZERO)
        inputs = [n for n in dict.fromkeys(names(tree)) if _moves(compiled, n)]
        if "time" not in inputs and any(function_name(c) in CLOCK_FUNCTIONS for c in calls(tree)):
            inputs.append("time")
        function = history.evaluator(tree)
        for name, part in zip(inputs, _shapley(function, inputs, before, after), strict=True):
            shown = _source(compiled, name)
            if shown is not None:
                old, new = number(before, shown), number(after, shown)
                add(shown, _label(compiled, shown), old, new, part)

    listed = sorted(found.values(), key=lambda c: -abs(c["contribution"]))
    old, new = number(before, variable), number(after, variable)
    return {
        "variable": variable,
        "from": float(history.times[first]),
        "to": float(history.times[last]),
        "before": old,
        "after": new,
        "causes": listed,
        "other": (new - old) - math.fsum(c["contribution"] for c in listed),
    }


def _first_element(compiled: CompiledModel, name: str) -> str:
    return next((i for i in compiled.nodes if base_name(i) == name), name)


def _with_integrals(compiled: CompiledModel, trees: Sequence[ast.expr]) -> CompiledModel:
    """The same model with one more stock per tree, which adds the tree up over time.

    The method of the run integrates them, so they sum to the change of the stock exactly, for
    pulses and Runge-Kutta as well. They are added after compiling, which keeps the random
    numbers and hidden nodes of the model as they are.
    """
    extra = {f"#integral {i}": tree for i, tree in enumerate(trees)}
    nodes = {n: Node(n, "stock", tree, start=ast.Constant(0)) for n, tree in extra.items()}
    changes: dict[str, Any] = {
        "nodes": {**compiled.nodes, **nodes},
        "start_order": [*compiled.start_order, *extra],
    }
    # Programs generated for the original model do not know the new stocks.
    for item in fields(compiled):
        if item.name.startswith("_"):
            changes[item.name] = item.default_factory() if callable(item.default_factory) else None
    return replace(compiled, **changes)


def _term_texts(compiled: CompiledModel, stock: str, trees: Sequence[ast.expr]) -> list[str]:
    """Flows by their id; terms of a net flow as the modeller wrote them."""
    written = terms(stock_rate(compiled.model.stocks[base_name(stock)]))
    result = []
    for index, tree in enumerate(trees):
        if isinstance(tree, ast.Name) and not tree.id.startswith("#"):
            result.append(tree.id)
        else:
            # Random functions expand to several terms; then the texts no longer correspond.
            same = len(written) == len(trees)
            result.append(ast.unparse(written[index][1] if same else tree))
    return result


def _label(compiled: CompiledModel, identifier: str) -> str:
    name, _, index = identifier.partition("[")
    item = compiled.model.variables().get(name)
    if item is None:
        return identifier
    label = item[1].label or name.replace("_", " ")
    return f"{label} [{index}" if index else label


def _moves(compiled: CompiledModel, name: str) -> bool:
    return name == "time" or (name in compiled.nodes and name not in compiled.static)


def _inline(compiled: CompiledModel, tree: ast.expr) -> ast.expr:
    """Replace hidden auxiliaries by their equations; hidden memory remains."""

    class Inline(ast.NodeTransformer):
        def visit_Call(self, node: ast.Call) -> ast.expr:
            args: list[ast.expr] = [self.visit(a) for a in node.args]
            return ast.Call(node.func, args, [])

        def visit_Name(self, node: ast.Name) -> ast.expr:
            hidden = compiled.nodes.get(node.id)
            if hidden is None or not hidden.hidden or hidden.kind != "auxiliary":
                return node
            result: ast.expr = self.visit(_copy(hidden.equation or _ZERO))
            return result

    result: ast.expr = Inline().visit(_copy(tree))
    return result


def _copy(tree: ast.expr) -> ast.expr:
    """Transformers edit nodes in place, and the model must keep its equations."""
    if not isinstance(tree, ast.AST):
        return tree
    copied: dict[str, Any] = {}
    for name, value in ast.iter_fields(tree):
        if isinstance(value, list):
            copied[name] = [_copy(v) for v in value]
        else:
            copied[name] = _copy(value) if isinstance(value, ast.expr) else value
    return type(tree)(**copied)


def _source(compiled: CompiledModel, name: str) -> str | None:
    """The visible variable behind an input; None for memory with several sources, and noise."""
    if not name.startswith("#"):
        return name
    pending, seen, visible = [name], {name}, set()
    while pending:
        node = compiled.nodes[pending.pop()]
        if node.kind == "noise":
            return None
        trees = (node.equation, node.condition)
        for source in {s for t in trees if t is not None for s in names(t)} - seen:
            seen.add(source)
            if source.startswith("#"):
                pending.append(source)
            elif _moves(compiled, source):
                visible.add(source)
        if any(
            function_name(c) in CLOCK_FUNCTIONS for t in trees if t is not None for c in calls(t)
        ):
            visible.add("time")
    return visible.pop() if len(visible) == 1 else None


def _shapley(
    function: Any, inputs: Sequence[str], before: Mapping[str, Any], after: Mapping[str, Any]
) -> list[float]:
    """Contribution of each input to ``function(after) - function(before)``."""
    count = len(inputs)
    if count == 0:
        return []
    if count <= 8:
        masks = np.arange(2**count)
        chosen = {n: (masks >> i) & 1 == 1 for i, n in enumerate(inputs)}
        mixed = {n: np.where(chosen[n], after[n], before[n]) for n in inputs}
        values = np.broadcast_to(function({**before, **mixed}), len(masks))
        if np.isfinite(values).all():
            sizes = sum(c.astype(int) for c in chosen.values())
            weights = np.array(
                [
                    math.factorial(s) * math.factorial(count - s - 1) / math.factorial(count)
                    for s in range(count)
                ]
            )
            result = []
            for i, name in enumerate(inputs):
                without = masks[~chosen[name]]
                gain = values[without + (1 << i)] - values[without]
                result.append(float((weights[np.asarray(sizes)[without]] * gain).sum()))
            return result
    # Every order gives contributions that add up to the change. Each is used in both directions.
    random = np.random.default_rng(0)
    pairs = 32 if count <= 100 else 4 if count <= 1000 else 1
    totals, used = np.zeros(count), 0
    for _ in range(pairs):
        order = random.permutation(count)
        for ranks in (np.argsort(order), count - 1 - np.argsort(order)):
            values = _along(function, inputs, ranks, before, after)
            # Mixtures of two states can leave the domain of a function; skip such orders.
            if np.isfinite(values).all():
                totals += np.diff(values)[ranks]
                used += 1
    return (totals / used).tolist() if used else [0.0] * count


def _along(
    function: Any,
    inputs: Iterable[str],
    ranks: np.ndarray,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> np.ndarray:
    """Values while the inputs change one after the other, in blocks to save memory."""
    steps, found = np.arange(len(ranks) + 1), []
    for block in np.array_split(steps, math.ceil(len(steps) / 256)):
        mixed = {}
        for name, rank in zip(inputs, ranks, strict=True):
            if rank < block[0]:
                mixed[name] = after[name]
            elif rank < block[-1]:
                mixed[name] = np.where(rank < block, after[name], before[name])
        found.append(np.broadcast_to(function({**before, **mixed}), len(block)))
    return np.concatenate(found)
