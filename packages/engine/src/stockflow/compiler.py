"""Turn a model document into executable simulation code.

Steps: check names and parse equations, expand arrays into scalars, rewrite functions with
memory (SMOOTH, DELAY, ...) into hidden stocks, order equations by dependency, and generate one
Python function for the derivatives. See ``docs/architecture.md`` of this package.
"""

from __future__ import annotations

import ast
import itertools
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from types import CodeType
from typing import Any, Literal

from .errors import ExpressionError, Issue, ModelError
from .expressions import (
    BUILTINS,
    FUNCTIONS,
    REDUCTIONS,
    RESERVED,
    STATEFUL,
    Emitter,
    base_name,
    calls,
    expand,
    flat_id,
    function_name,
    names,
    parse,
    size,
)
from .hybrid import GroupPlan, plan_groups
from .modules import flatten
from .native import NativeProgram
from .runtime import SCALAR, VECTOR, make_table
from .schema import Constant, Model, Stock
from .sparse import Pattern, dependencies, make_pattern

FILENAME = "<stockflow model>"
NodeKind = Literal[
    "constant", "stock", "flow", "auxiliary", "data", "initial", "noise", "discrete", "hybrid"
]
MAX_NODES = 20_000
#: Limits of what arrays, sums and functions with memory may expand to.
MAX_ALL_NODES = 100_000
MAX_PARTS = 2_000_000


@dataclass(slots=True)
class Node:
    """One scalar quantity. Hidden nodes, created for functions with memory, start with '#'."""

    id: str
    kind: NodeKind
    equation: ast.expr | None = None  # net flow for stocks, input for discrete nodes
    start: ast.expr | None = None  # value at the initial time when it differs
    value: float = 0.0  # constants only
    noise: Literal["uniform", "normal"] | None = None
    delay: ast.expr | None = None  # delay_fixed only
    condition: ast.expr | None = None  # sample_if_true only
    non_negative: bool = False
    shock: ast.expr | None = None  # stocks with noise: disturbance per square root of time
    reads: tuple[str, ...] = ()  # hybrid only: what the group needs at the start

    @property
    def hidden(self) -> bool:
        return self.id.startswith("#")

    def inputs(self) -> set[str]:
        """Names needed at the same instant while running."""
        if self.kind in ("flow", "auxiliary") and self.equation is not None:
            return set(names(self.equation))
        return set()

    def start_inputs(self) -> set[str]:
        """Names needed to compute the value at the initial time."""
        source = self.start if self.start is not None else None
        if source is None and self.kind in ("flow", "auxiliary", "initial"):
            source = self.equation
        found = set(names(source)) if source is not None else set()
        if self.delay is not None:
            found |= set(names(self.delay))
        found |= set(self.reads)
        return found


def _num(value: float) -> ast.expr:
    return ast.Constant(value)


def _bin(left: ast.expr, op: ast.operator, right: ast.expr) -> ast.expr:
    return ast.BinOp(left, op, right)


def _sub(a: ast.expr, b: ast.expr) -> ast.expr:
    return _bin(a, ast.Sub(), b)


def _add(a: ast.expr, b: ast.expr) -> ast.expr:
    return _bin(a, ast.Add(), b)


def _mul(a: ast.expr, b: ast.expr) -> ast.expr:
    return _bin(a, ast.Mult(), b)


def _div(a: ast.expr, b: ast.expr) -> ast.expr:
    return _bin(a, ast.Div(), b)


def _call(name: str, *args: ast.expr) -> ast.expr:
    return ast.Call(ast.Name(name), list(args), [])


class _Builder:
    """Collects nodes and issues while walking the document."""

    def __init__(self, source: Model) -> None:
        self.source = source
        self.model = model = flatten(source)
        self.issues: list[Issue] = []
        self.nodes: dict[str, Node] = {}
        self.dimensions = model.dimensions
        self.dims_of: dict[str, list[str]] = {}
        self.tables = {name: f"table_{name}" for name in model.lookups}
        self.known: dict[str, str] = {}
        self._counter = itertools.count(1)
        self._path = ""  # equation being expanded, for messages
        self.groups: list[GroupPlan] = []
        self._shared: dict[str, ast.expr] = {}
        self._parts = 0
        self._sizes: dict[int, tuple[ast.expr, int]] = {}  # the tree too: ids are reused

    # -- document checks ---------------------------------------------------------------

    def build(self) -> dict[str, Node]:
        model = self.model
        for section in ("constants", "stocks", "flows", "auxiliaries", "lookups", "data"):
            for name, item in getattr(model, section).items():
                path = f"{section}.{name}"
                if name in RESERVED or name in self.dimensions:
                    self.fail(path, f"'{name}' is a reserved or dimension name")
                elif name in self.known:
                    self.fail(path, f"'{name}' is already defined in {self.known[name]}")
                else:
                    self.known[name] = section
                dims = getattr(item, "dims", [])
                unknown = [d for d in dims if d not in self.dimensions]
                if unknown or len(set(dims)) != len(dims):
                    self.fail(path, f"unknown or repeated dimension in {dims}")
                    dims = []
                self.dims_of[name] = dims
        for name, elements in self.dimensions.items():
            if len(set(elements)) != len(elements):
                self.fail(f"dimensions.{name}", "element listed more than once")
        for identifier, (kind, _) in model.hybrid_outputs().items():
            path = f"{'agents' if kind == 'agent' else 'processes'}.{identifier}"
            if identifier in self.known or identifier in RESERVED | self.dimensions.keys():
                self.fail(path, f"its result '{identifier}' has the name of something else")
            self.known[identifier] = "agents" if kind == "agent" else "processes"
            self.dims_of[identifier] = []
        total = sum(math.prod(len(self.dimensions[d]) for d in self.dims_of[n]) for n in self.known)
        if total > MAX_NODES:
            self.fail("dimensions", f"the model expands to {total:,} variables (max {MAX_NODES:,})")
        self.stop_on_issues()

        for name, constant in model.constants.items():
            self.constant(name, constant)
        for name in model.data:
            self.nodes[name] = Node(name, "data")
        self.groups, issues = plan_groups(model, self.dims_of)
        self.issues += issues
        for group in self.groups:
            for identifier in group.outputs:
                self.nodes[identifier] = Node(identifier, "hybrid", reads=group.start_reads)
        kinds: list[tuple[str, NodeKind]] = [("flows", "flow"), ("auxiliaries", "auxiliary")]
        for section, kind in kinds:
            for name, item in getattr(model, section).items():
                path = f"{section}.{name}"
                tree = self.parse(path, item.equation)
                if tree is None:
                    continue
                for element in self.elements(name):
                    node_id = flat_id(name, element)
                    self.nodes[node_id] = self.equation_node(path, node_id, kind, tree, element)
        for name, stock in model.stocks.items():
            self.stock(name, stock)
        self.stop_on_issues()
        for name, stock in model.stocks.items():
            if stock.non_negative:
                self.limit_outflows(name, stock)
        self.check_references()
        self.stop_on_issues()
        return self.nodes

    def fail(self, path: str, message: str) -> None:
        self.issues.append(Issue(path, message))

    def stop_on_issues(self) -> None:
        if self.issues:
            raise ModelError(self.issues)

    def elements(self, name: str) -> list[tuple[str, ...]]:
        return list(itertools.product(*(self.dimensions[d] for d in self.dims_of[name])))

    def constant(self, name: str, constant: Constant) -> None:
        path = f"constants.{name}"
        dims = self.dims_of[name]
        for elements in self.elements(name):
            value: Any = constant.value
            for dim, element in zip(dims, elements, strict=True):
                if isinstance(value, dict):
                    if set(value) != set(self.dimensions[dim]):
                        self.fail(path, f"value needs exactly the keys {self.dimensions[dim]}")
                        return
                    value = value[element]
                elif isinstance(value, list):
                    if len(value) != len(self.dimensions[dim]):
                        self.fail(path, f"value needs {len(self.dimensions[dim])} items for {dim}")
                        return
                    value = value[self.dimensions[dim].index(element)]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                self.fail(path, "value must be a number (use dims for lists and mappings)")
                return
            node_id = flat_id(name, elements)
            self.nodes[node_id] = Node(node_id, "constant", value=float(value))

    def parse(self, path: str, text: str) -> ast.expr | None:
        """Parse and check that every name and function exists with the right arguments."""
        try:
            tree = parse(text)
        except ExpressionError as error:
            self.fail(path, str(error))
            return None
        before = len(self.issues)
        for call in calls(tree):
            name = function_name(call)
            if name in self.tables or name in REDUCTIONS:
                low, high = 1, 1
            elif name in FUNCTIONS or name in STATEFUL:
                low, high = {**FUNCTIONS, **STATEFUL}[name]
            else:
                self.fail(path, f"unknown function or lookup '{name}'")
                continue
            if not low <= len(call.args) <= high:
                expected = str(low) if low == high else f"{low} to {high}"
                self.fail(path, f"{name} takes {expected} argument(s), got {len(call.args)}")
        for name in dict.fromkeys(names(tree)):
            if name in self.tables:
                self.fail(path, f"lookup '{name}' must be called: {name}(x)")
            elif name not in self.known and name not in BUILTINS:
                self.fail(path, f"unknown variable '{name}'")
        return tree if len(self.issues) == before else None

    def expand(self, path: str, tree: ast.expr, name: str, elements: tuple[str, ...]) -> ast.expr:
        self._path = path
        bound = dict(zip(self.dims_of[name], elements, strict=True))
        try:
            if id(tree) not in self._sizes:
                self._sizes[id(tree)] = tree, size(tree)
            self.spend(self._sizes[id(tree)][1])
            return expand(
                tree, self.dims_of, self.dimensions, bound, self.share, self.spend, self._shared
            )
        except ExpressionError as error:
            if (issue := Issue(path, str(error))) not in self.issues:
                self.issues.append(issue)
            return _num(0)

    def spend(self, parts: int) -> None:
        """Stop before equations become too long to compile."""
        self._parts += parts
        if self._parts > MAX_PARTS:
            message = f"with it the equations grow beyond {MAX_PARTS:,} parts"
            raise ModelError([Issue(self._path, f"{message}: use fewer elements or simpler sums")])

    def share(self, key: str, total: ast.expr) -> ast.expr:
        """Compute a sum over many elements once, also when each element of an array uses it."""
        assert isinstance(total, ast.Call)
        if len(total.args) < 8 or any(function_name(c) in STATEFUL for c in calls(total)):
            return total
        self._shared[key] = self.hidden("total", "auxiliary", total)
        return self._shared[key]

    # -- nodes -------------------------------------------------------------------------

    def equation_node(
        self, path: str, node_id: str, kind: NodeKind, tree: ast.expr, elements: tuple[str, ...]
    ) -> Node:
        scalar = self.expand(path, tree, base_name(node_id), elements)
        if isinstance(scalar, ast.Call) and function_name(scalar) == "active_initial":
            run, start = (self.rewrite(arg) for arg in scalar.args)
            return Node(node_id, kind, run, start)
        return Node(node_id, kind, self.rewrite(scalar))

    def stock(self, name: str, stock: Stock) -> None:
        path = f"stocks.{name}"
        start = self.parse(f"{path}.initial", stock.initial)
        net = self.parse(f"{path}.net_flow", stock.net_flow) if stock.net_flow else None
        for side in ("inflows", "outflows"):
            for flow in getattr(stock, side):
                if self.known.get(flow) not in ("flows", "auxiliaries"):
                    self.fail(f"{path}.{side}", f"'{flow}' is not a flow")
                elif self.dims_of[flow] != self.dims_of[name]:
                    self.fail(f"{path}.{side}", f"'{flow}' must have the dimensions of {name}")
        noise = self.parse(f"{path}.noise", stock.noise) if stock.noise else None
        if start is None or (stock.net_flow and net is None) or (stock.noise and noise is None):
            return
        for elements in self.elements(name):
            node_id = flat_id(name, elements)
            if net is not None:
                equation = self.rewrite(self.expand(f"{path}.net_flow", net, name, elements))
            else:
                equation = _num(0)
                for flow in stock.inflows:
                    equation = _add(equation, ast.Name(flat_id(flow, elements)))
                for flow in stock.outflows:
                    equation = _sub(equation, ast.Name(flat_id(flow, elements)))
            initial = self.rewrite(self.expand(f"{path}.initial", start, name, elements))
            self.nodes[node_id] = Node(
                node_id, "stock", equation, initial, non_negative=stock.non_negative
            )
            if noise is not None:
                strength = self.rewrite(self.expand(f"{path}.noise", noise, name, elements))
                draw = self.hidden("noise", "noise", None, noise="normal")
                self.nodes[node_id].shock = _mul(strength, draw)

    def limit_outflows(self, name: str, stock: Stock) -> None:
        """Scale the outflows of a non-negative stock so one step cannot overdraw it."""
        for elements in self.elements(name):
            flows = [flat_id(flow, elements) for flow in stock.outflows]
            requested: list[ast.expr] = []
            for flow in flows:
                node = self.nodes[flow]
                if f"#wanted {flow}" in self.nodes:
                    self.fail(f"stocks.{name}", f"'{flow}' leaves two non-negative stocks")
                    return
                self.nodes[f"#wanted {flow}"] = Node(
                    f"#wanted {flow}", node.kind, node.equation, node.start
                )
                requested.append(_call("max", ast.Name(f"#wanted {flow}"), _num(0)))
            if not flows:
                continue
            total = requested[0]
            for term in requested[1:]:
                total = _add(total, term)
            stock_id = flat_id(name, elements)
            available = _div(_call("max", ast.Name(stock_id), _num(0)), ast.Name("time_step"))
            scale = self.hidden(
                "share",
                "auxiliary",
                _call("min", _num(1), _call("xidz", available, total, _num(1))),
            )
            for flow in flows:
                wanted = ast.Name(f"#wanted {flow}")
                limited = ast.IfExp(
                    ast.Compare(wanted, [ast.Gt()], [_num(0)]), _mul(wanted, scale), wanted
                )
                self.nodes[flow] = Node(flow, self.nodes[flow].kind, limited)

    def hidden(
        self, label: str, kind: NodeKind, equation: ast.expr | None, **extra: Any
    ) -> ast.Name:
        if len(self.nodes) >= MAX_ALL_NODES:
            message = f"with it the model needs more than {MAX_ALL_NODES:,} variables"
            hint = "use fewer elements, or functions with memory of a lower order"
            raise ModelError([Issue(self._path, f"{message}: {hint}")])
        node_id = f"#{label} {next(self._counter)}"
        self.nodes[node_id] = Node(node_id, kind, equation, **extra)
        return ast.Name(node_id)

    def named(self, node: ast.expr) -> ast.expr:
        """Give a compound expression its own node, so that it is computed once."""
        if isinstance(node, (ast.Name, ast.Constant)):
            return node
        return self.hidden("input", "auxiliary", node)

    def rewrite(self, node: ast.expr) -> ast.expr:
        """Replace functions with memory by references to hidden nodes."""
        if isinstance(node, (ast.Name, ast.Constant)):
            return node
        for name, value in ast.iter_fields(node):
            if name == "func":
                continue
            if isinstance(value, ast.expr):
                setattr(node, name, self.rewrite(value))
            elif isinstance(value, list):
                setattr(
                    node, name, [self.rewrite(v) if isinstance(v, ast.expr) else v for v in value]
                )
        if isinstance(node, ast.Call) and function_name(node) in STATEFUL:
            return self.stateful(function_name(node), node.args)
        return node

    def stateful(self, name: str, args: list[ast.expr]) -> ast.expr:
        if name.startswith(("smooth", "delay")) and name != "delay_fixed":
            smooth = name.startswith("smooth")
            x, t = self.named(args[0]), self.named(args[1])
            start = args[2] if len(args) > 2 else x
            if name.endswith("_n"):
                order_node = args[3]
                value = order_node.value if isinstance(order_node, ast.Constant) else None
                if value not in range(1, 101):
                    self.fail(self._path, f"{name}: the order must be a whole number, 1 to 100")
                    value = 1
                order = int(value)  # type: ignore[arg-type]
            else:
                order = 3 if "3" in name else 1
            return self.chain(smooth, x, t, start, order)
        if name == "delay_fixed":
            return self.hidden("delay", "discrete", args[0], delay=args[1], start=args[2])
        if name == "sample_if_true":
            condition, x, start = args
            held = self.hidden("sample", "discrete", x, condition=condition, start=start)
            # The current value passes straight through while the condition holds.
            return self.hidden("sampled", "auxiliary", ast.IfExp(condition, x, held), start=start)
        if name == "latch":
            return self.latch(*args)
        if name in ("trend", "forecast"):
            x, t = self.named(args[0]), self.named(args[1])
            initial = _div(x, _add(_num(1), _mul(args[2], t))) if name == "trend" else x
            average = self.hidden("average", "stock", _num(0), start=initial)
            self.nodes[average.id].equation = _div(_sub(x, average), t)
            gap = _sub(x, average)
            if name == "trend":
                return _call("zidz", gap, _mul(t, _call("abs", average)))
            growth = _call("zidz", gap, _mul(t, average))
            return _mul(x, _add(_num(1), _mul(growth, args[2])))
        if name == "random_uniform":
            low, high = args
            draw = self.hidden("noise", "noise", None, noise="uniform")
            return _add(low, _mul(_sub(high, low), draw))
        if name == "random_normal":
            low, high, mean, sd = args
            draw = self.hidden("noise", "noise", None, noise="normal")
            return _call("max", low, _call("min", high, _add(mean, _mul(sd, draw))))
        if name == "random_exponential":
            draw = self.hidden("noise", "noise", None, noise="uniform")
            return _mul(ast.UnaryOp(ast.USub(), args[0]), _call("ln", _sub(_num(1), draw)))
        if name == "initial":
            return self.hidden("initial", "initial", args[0])
        return self.hidden("active", "auxiliary", args[0], start=args[1])  # active_initial

    def latch(self, on: ast.expr, off: ast.expr, at_least: ast.expr) -> ast.expr:
        """1 from the step after ``on`` holds until the step after ``off`` does, else 0."""
        state = self.hidden("latch", "discrete", None, start=_num(0))
        since = self.hidden("since", "discrete", None, start=ast.Name("initial_time"))
        zero, one, now, dt = _num(0), _num(1), ast.Name("time"), ast.Name("time_step")
        # Switching off now ends it one step later; the other half step hides rounding.
        age = _add(_sub(now, since), _mul(_num(1.5), dt))
        stop = ast.BoolOp(ast.And(), [off, ast.Compare(age, [ast.GtE()], [at_least])])
        after = self.hidden(
            "latched",
            "auxiliary",
            ast.IfExp(
                ast.Compare(state, [ast.Gt()], [zero]),
                ast.IfExp(stop, zero, one),
                ast.IfExp(on, one, zero),
            ),
            start=zero,
        )
        self.nodes[state.id].equation = after
        unchanged = ast.Compare(after, [ast.Eq()], [state])
        self.nodes[since.id].equation = ast.IfExp(unchanged, since, _add(now, dt))
        return state

    def chain(
        self, smooth: bool, x: ast.expr, t: ast.expr, start: ast.expr, order: int
    ) -> ast.expr:
        """A cascade of ``order`` first-order stages: SMOOTH keeps averages, DELAY material."""
        stage_time = self.named(_div(t, _num(order))) if order > 1 else t
        previous = x
        self.spend(order * size(start))
        for _ in range(order):
            if smooth:
                level = self.hidden("smooth", "stock", _num(0), start=start)
                self.nodes[level.id].equation = _div(_sub(previous, level), stage_time)
                previous = level
            else:
                level = self.hidden("delay", "stock", _num(0), start=_mul(start, stage_time))
                output = self.hidden("outflow", "auxiliary", _div(level, stage_time))
                self.nodes[level.id].equation = _sub(previous, output)
                previous = output
        return previous

    # -- references outside equations --------------------------------------------------

    def check_references(self) -> None:
        model = self.model
        variables = {n for n, s in self.known.items() if s != "lookups"}
        dynamic = {n for n in variables if self.known[n] not in ("constants", "data")}

        def check(path: str, name: str, allowed: set[str], what: str) -> None:
            if name not in self.nodes and base_name(name) not in allowed:
                self.fail(path, f"unknown {what} '{name}'")
            elif base_name(name) not in allowed:
                self.fail(path, f"'{name}' is not a {what}")
            elif name not in self.nodes and name != base_name(name):
                self.fail(path, f"unknown element '{name}'")

        def constant(path: str, name: str) -> None:
            if name not in self.nodes or self.nodes[name].kind != "constant":
                hint = " (give an element, such as name[north])" if name in self.known else ""
                self.fail(path, f"'{name}' is not a constant{hint}")

        for name, scenario in model.scenarios.items():
            for target in scenario.set:
                constant(f"scenarios.{name}", target)
        for index, chart in enumerate(model.charts):
            for item in chart.y if chart.x == "time" else [chart.x, *chart.y]:
                check(f"charts.{index}", item, variables - set(model.constants), "variable")
        for name, spec in model.sensitivity.items():
            for target in spec.parameters:
                constant(f"sensitivity.{name}", target)
            for output in spec.outputs:
                check(f"sensitivity.{name}", output, dynamic, "simulated variable")
        for name, goal in model.optimization.items():
            for target in goal.parameters:
                constant(f"optimization.{name}", target)
            if goal.variable not in self.nodes or base_name(goal.variable) not in dynamic:
                self.fail(f"optimization.{name}", f"'{goal.variable}' is not a simulated variable")
            if goal.data is not None and goal.data not in model.data:
                self.fail(f"optimization.{name}", f"unknown data series '{goal.data}'")
        for name, calibration in model.calibration.items():
            path = f"calibration.{name}"
            for target in calibration.parameters:
                constant(path, target)
            for observation in calibration.observations:
                if self.nodes.get(observation.variable) is None:
                    self.fail(path, f"unknown variable '{observation.variable}'")
                elif base_name(observation.variable) not in dynamic:
                    self.fail(path, f"'{observation.variable}' is not a simulated variable")
                if observation.data not in model.data:
                    self.fail(path, f"unknown data series '{observation.data}'")
        for name, policy in model.policies.items():
            path = f"policies.{name}"
            for target in [*policy.parameters, *policy.uncertain]:
                constant(path, target)
            judged = [i.variable for i in policy.objectives]
            for variable in [*judged, *(i.variable for i in policy.constraints)]:
                if variable not in self.nodes or base_name(variable) not in dynamic:
                    self.fail(path, f"'{variable}' is not a simulated variable")
        for name, test in model.tests.items():
            path = f"tests.{name}"
            for target in test.set:
                constant(path, target)
            if test.scenario not in {None, "base", *model.scenarios}:
                self.fail(path, f"unknown scenario '{test.scenario}'")
            tree = self.parse(f"{path}.check", test.check)
            if tree is None:
                continue
            for call in calls(tree):
                if function_name(call) in STATEFUL:
                    self.fail(f"{path}.check", f"{function_name(call)} is not allowed in a test")
            self._path = f"{path}.check"
            try:
                # `pop[region] >= 0` is checked for every element; any one shows mistakes.
                first = {dim: elements[0] for dim, elements in self.dimensions.items()}
                expand(tree, self.dims_of, self.dimensions, first)
            except ExpressionError as error:
                self.fail(f"{path}.check", str(error))
        self.check_studies(constant, dynamic)
        self.check_presentation(constant, variables)
        places = {*self.known, *self.source.modules, *model.agents, *model.processes}
        for name in model.layout:
            if name not in places:
                self.fail(f"layout.{name}", f"unknown variable '{name}'")

    def check_studies(self, constant: Callable[[str, str], None], dynamic: set[str]) -> None:
        model = self.model

        def simulated(path: str, name: str) -> None:
            if name not in self.nodes or base_name(name) not in dynamic:
                self.fail(path, f"'{name}' is not a simulated variable")

        for name, forecast in model.forecasts.items():
            path = f"forecasts.{name}"
            if forecast.calibration not in model.calibration:
                self.fail(path, f"unknown calibration '{forecast.calibration}'")
            for moment in forecast.cutoffs:
                if not model.time.start < float(moment) < model.time.stop:
                    self.fail(f"{path}.cutoffs", f"{moment:g} is not inside the run")
        for name, discovery in model.discovery.items():
            path = f"discovery.{name}"
            for target in [*discovery.parameters, *discovery.set]:
                constant(path, target)
            simulated(path, discovery.outcome.variable)
        for name, information in model.information.items():
            path = f"information.{name}"
            simulated(path, information.objective.variable)
            for target in information.uncertain:
                constant(path, target)
            for option in information.options:
                if option != "base" and option not in model.scenarios:
                    self.fail(f"{path}.options", f"unknown scenario '{option}'")
                elif option != "base" and (
                    shared := model.scenarios[option].set.keys() & information.uncertain.keys()
                ):
                    message = f"'{option}' fixes the uncertain {', '.join(sorted(shared))}"
                    self.fail(f"{path}.options", message)

    def check_presentation(self, constant: Callable[[str, str], None], variables: set[str]) -> None:
        model = self.model
        for name, item in model.maps.items():
            path = f"maps.{name}"
            elements = self.dimensions.get(item.dimension)
            if elements is None:
                self.fail(path, f"unknown dimension '{item.dimension}'")
                continue
            if missing := [e for e in elements if e not in item.places]:
                self.fail(f"{path}.places", f"no place for {', '.join(missing)}")
            for place in [*item.places, *item.shapes]:
                if place not in elements:
                    message = f"'{place}' is not an element of {item.dimension}"
                    self.fail(f"{path}.places", message)
            for key in ("color", "size"):
                shown = getattr(item, key)
                if shown is None:
                    continue
                if shown not in variables or self.dims_of[shown] != [item.dimension]:
                    message = f"'{shown}' is not a variable with the dimension {item.dimension}"
                    self.fail(f"{path}.{key}", message)
            if item.flows is not None:
                dims = self.dims_of.get(item.flows, [])
                ends = {e for d in dims for e in self.dimensions[d]}
                if len(dims) != 2 or item.flows not in variables or not ends <= set(elements):
                    message = f"'{item.flows}' needs two dimensions, from and to, with places"
                    self.fail(f"{path}.flows", message)
        for name, board in model.dashboards.items():
            path = f"dashboards.{name}"
            for chart in board.charts:
                if chart.isdecimal():
                    if int(chart) >= max(len(model.charts), 1):
                        self.fail(f"{path}.charts", f"there is no chart {chart}; the first is 0")
                elif base_name(chart.replace(".", "_")) not in variables:
                    self.fail(f"{path}.charts", f"unknown variable '{chart}'")
            for number in board.numbers:
                if base_name(number) not in variables:
                    self.fail(f"{path}.numbers", f"unknown variable '{number}'")
            for decision in board.decisions:
                constant(f"{path}.decisions", decision)


@dataclass(slots=True)
class Program:
    """Compiled code for one mode, plus the map from line numbers to variables."""

    factory: Callable[..., Any]
    lines: dict[int, str]


@dataclass(slots=True)
class CompiledModel:
    """A validated model ready to run."""

    model: Model
    nodes: dict[str, Node]
    order: list[str]  # changing equations, in dependency order
    static: set[str]  # quantities that never change during a run
    start_order: list[str]
    dims_of: dict[str, list[str]]
    source: Model  # as written; `model` has no modules
    groups: list[GroupPlan] = field(default_factory=list)  # agents and processes
    _programs: dict[tuple[bool, bool], Program] = field(default_factory=dict)
    _native: NativeProgram | None = None
    _pattern: Pattern | None = None

    @property
    def constants(self) -> dict[str, float]:
        return {n.id: n.value for n in self.nodes.values() if n.kind == "constant"}

    def ids(self, *kinds: NodeKind) -> list[str]:
        return [n.id for n in self.nodes.values() if n.kind in kinds]

    @property
    def outputs(self) -> list[str]:
        """Visible results: everything that changes, and data series."""
        kinds = ("stock", "flow", "auxiliary", "data", "hybrid")
        return [n.id for n in self.nodes.values() if n.kind in kinds and not n.hidden]

    def resolve_outputs(self, requested: Iterable[str]) -> list[str]:
        """Expand base names to array elements and check that each output exists."""
        available = self.outputs
        chosen: dict[str, None] = {}
        for name in requested:
            matches = [o for o in available if o == name or base_name(o) == name]
            if not matches:
                raise ModelError([Issue("", f"unknown output '{name}'")])
            chosen.update(dict.fromkeys(matches))
        return list(chosen)

    def program(self, vector: bool, start_only: bool = False) -> Program:
        """Python code; with ``start_only`` just the part that computes the initial state."""
        key = (vector, start_only)
        if key not in self._programs:
            self._programs[key] = _generate(self, vector, start_only)
        return self._programs[key]

    @property
    def native(self) -> NativeProgram:
        """Machine code of the equations, built on first use."""
        if self._native is None:
            self._native = NativeProgram(self)
        return self._native

    @property
    def has_native(self) -> bool:
        return self._native is not None

    @property
    def pattern(self) -> Pattern:
        """Which net flow reads which stock, prepared for the implicit method."""
        if self._pattern is None:
            self._pattern = make_pattern(dependencies(self))
        return self._pattern

    @property
    def observed(self) -> list[str]:
        """What ``observe`` returns: everything that changes during a run, hidden nodes included."""
        return [*self.ids("stock", "data", "hybrid"), *self.order]

    @property
    def fixed(self) -> list[str]:
        """Computed once per run."""
        return [
            i for i in self.start_order if i in self.static and self.nodes[i].kind != "constant"
        ]

    def derivative_inputs(self) -> set[str]:
        """The nodes that the net flows need, directly or not."""
        wanted: set[str] = set()
        pending = {n for i in self.ids("stock") for n in names(self.nodes[i].equation or _num(0))}
        while pending:
            node_id = pending.pop()
            if node_id in self.nodes and node_id not in wanted:
                wanted.add(node_id)
                pending |= self.nodes[node_id].inputs()
        return wanted

    @property
    def held(self) -> list[str]:
        """Constant within a step, as the generated code expects them."""
        return [*self.ids("noise"), *self.ids("discrete"), *self.ids("hybrid")]


def compile_model(model: Model) -> CompiledModel:
    """Validate the whole model and prepare it to run. Raises :class:`ModelError`."""
    builder = _Builder(model)
    nodes = builder.build()
    held: set[str] = {n.id for n in nodes.values() if n.kind in ("constant", "initial")}

    run_graph = {n.id: n.inputs() & nodes.keys() for n in nodes.values()}
    order = [i for i in _sorted(run_graph, "") if nodes[i].kind in ("flow", "auxiliary")]
    static = set(held)
    for node_id in order:
        node = nodes[node_id]
        inputs = node.inputs()
        steady = node.start is None and "time" not in inputs and not _uses_clock(node.equation)
        if steady and inputs - BUILTINS.keys() <= static:
            static.add(node_id)

    needed: set[str] = set()
    pending = [
        i
        for i, n in nodes.items()
        if i in static or n.kind in ("stock", "initial", "discrete", "hybrid")
    ]
    while pending:
        node_id = pending.pop()
        if node_id not in needed:
            needed.add(node_id)
            pending.extend(nodes[node_id].start_inputs() & nodes.keys())
    start_graph = {i: nodes[i].start_inputs() & nodes.keys() for i in needed}
    start_order = _sorted(start_graph, " at the initial time")
    return CompiledModel(
        model=builder.model,
        source=model,
        groups=builder.groups,
        nodes=nodes,
        order=[i for i in order if i not in static],
        static=static,
        start_order=start_order,
        dims_of=builder.dims_of,
    )


def _uses_clock(node: ast.expr | None) -> bool:
    clock = {"step", "pulse", "pulse_train", "ramp"}
    return node is not None and any(function_name(c) in clock for c in calls(node))


def _sorted(graph: Mapping[str, set[str]], when: str) -> list[str]:
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as error:
        cycle = [n for n in reversed(error.args[1]) if not n.startswith("#")]
        path = " -> ".join(cycle)
        message = f"simultaneous equations{when}: {path}. Break the loop with a stock or a delay"
        raise ModelError([Issue(cycle[0] if cycle else "", message)]) from error


def _generate(compiled: CompiledModel, vector: bool, start_only: bool) -> Program:
    """Write the ``make`` factory.

    ``make`` computes the initial state once and returns closures. Quantities that never change
    become closure variables, so the time loop does not recompute them.
    """
    nodes, static = compiled.nodes, compiled.static
    index = {node_id: i for i, node_id in enumerate(nodes)}
    stocks = compiled.ids("stock")
    held = compiled.held
    discrete = compiled.ids("discrete")
    data = compiled.ids("data")
    tables = {name: f"table_{name}" for name in compiled.model.lookups}

    def at_start(name: str) -> str:
        if name in BUILTINS:
            return "t0" if name == "time" else BUILTINS[name]
        return f"i{index[name]}"

    def running(name: str) -> str:
        if name in BUILTINS:
            return BUILTINS[name]
        return f"i{index[name]}" if name in static else f"v{index[name]}"

    start, run = Emitter(vector, at_start, tables), Emitter(vector, running, tables)
    lines: list[str] = []
    owners: dict[int, str] = {}

    def write(text: str, owner: str = "") -> None:
        lines.append(text)
        if owner:
            owners[len(lines)] = owner

    def unpack(prefix: str, ids: list[str], source: str, indent: str) -> None:
        if ids:
            write(f"{indent}({', '.join(prefix + str(index[i]) for i in ids)},) = {source}")

    group_of = {i: k for k, plan in enumerate(compiled.groups) for i in plan.outputs}
    started: set[int] = set()

    write("def make(p, h0, t0, t1, dt, groups=()):")
    write("    t = t0; th = t0 + 0.5 * dt")
    unpack("i", compiled.ids("constant"), "p", "    ")
    noise = compiled.ids("noise")
    unpack("i", noise, "h0", "    ")
    for node_id in compiled.start_order:
        node = nodes[node_id]
        if node.kind == "data":
            write(f"    i{index[node_id]} = data_{node_id}(t0)", node_id)
        elif node.kind == "hybrid":
            if (group := group_of[node_id]) not in started:
                started.add(group)
                reads = "".join(f"{at_start(i)}, " for i in node.reads)
                outputs = list(compiled.groups[group].outputs)
                unpack("i", outputs, f"groups[{group}](({reads}))", "    ")
        elif node.kind not in ("constant", "noise"):
            source = node.start if node.start is not None else node.equation
            assert source is not None
            write(f"    i{index[node_id]} = {start(source)}", node_id)
    write(f"    y0 = ({''.join(f'i{index[i]}, ' for i in stocks)})")
    write(f"    d0 = ({''.join(f'i{index[i]}, ' for i in discrete)})")
    write("    delays = [")
    for node_id in discrete:
        delay = nodes[node_id].delay
        write(f"        {start(delay) if delay is not None else 'None'},", node_id)
    write("    ]")
    write(f"    b0 = ({''.join(f'i{index[i]}, ' for i in compiled.ids('hybrid'))})")
    write(f"    fixed = ({''.join(f'i{index[i]}, ' for i in compiled.fixed)})")
    if start_only:
        write("    return y0, d0, delays, b0, fixed")
        return _finish(compiled, vector, lines, owners)

    wanted = compiled.derivative_inputs()

    def body(only: set[str] | None) -> None:
        unpack("v", stocks, "y", "        ")
        unpack("v", held, "h", "        ")
        for node_id in data:
            if only is None or node_id in only:
                write(f"        v{index[node_id]} = data_{node_id}(t)", node_id)
        for node_id in compiled.order:
            if only is None or node_id in only:
                equation = nodes[node_id].equation
                assert equation is not None
                write(f"        v{index[node_id]} = {run(equation)}", node_id)

    write("    def rhs(t, th, y, h):")
    body(wanted)
    write("        return (")
    for node_id in stocks:
        equation = nodes[node_id].equation
        assert equation is not None
        write(f"            {run(equation)},", node_id)
    write("        )")

    write("    def observe(t, th, y, h):")
    body(None)
    write(f"        values = ({''.join(f'v{index[i]}, ' for i in compiled.observed)})")
    write("        inputs = (")
    for node_id in discrete:
        node = nodes[node_id]
        assert node.equation is not None
        text = run(node.equation)
        if node.condition is not None:
            text = run(ast.IfExp(node.condition, node.equation, ast.Name(node_id)))
        write(f"            {text},", node_id)
    write("        )")
    write("        shocks = (")
    for node_id in stocks:
        shock = nodes[node_id].shock
        if shock is not None:
            write(f"            {run(shock)},", node_id)
    write("        )")
    write("        reads = (")
    for plan in compiled.groups:
        write(f"            ({''.join(f'{running(i)}, ' for i in plan.reads)}),", plan.owner)
    write("        )")
    write("        return values, inputs, shocks, reads")
    write("    return y0, d0, delays, b0, fixed, rhs, observe")
    return _finish(compiled, vector, lines, owners)


def _finish(
    compiled: CompiledModel, vector: bool, lines: list[str], owners: dict[int, str]
) -> Program:
    try:
        code: CodeType = compile("\n".join(lines), FILENAME, "exec")
    except (SyntaxError, RecursionError, MemoryError) as error:
        raise ModelError([Issue("", f"an equation is nested too deeply: {error}")]) from error
    namespace: dict[str, Any] = {"__builtins__": {}, **(VECTOR if vector else SCALAR)}
    for name, lookup in compiled.model.lookups.items():
        xs, ys = zip(*lookup.points, strict=True)
        namespace[f"table_{name}"] = make_table(xs, ys, lookup.mode, vector)
    for name, series in compiled.model.data.items():
        namespace[f"data_{name}"] = make_table(series.numbers, series.values, series.mode, vector)
    exec(code, namespace)
    return Program(namespace["make"], owners)
