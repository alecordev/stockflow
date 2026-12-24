"""Agents and processes as machine code: tables that describe a group, and its expressions.

:class:`GroupCode` turns the plans of :mod:`stockflow.hybrid` into arrays of integers, which the
loops of :mod:`stockflow.hybrid_kernels` read, and into one LLVM function that evaluates any
expression of any group for many agents. Results are those of the Python version: random numbers are
drawn from the same streams in the same order, so only rounding in functions such as ``exp`` can
differ.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

import numpy as np

from .expressions import calls, function_name
from .hybrid import DRAWS, GroupPlan, _Agents, _AgentsSpec, _Formula, _ProcessSpec, _Queueing
from .native import _Function

# The loops receive the random generators as a tuple of fixed length: its type decides which
# compiled version of the loops is used, and there should be only one.
MAX_GROUPS = 8
AGENTS, PROCESS = 0, 1
_KINDS = {name: i for i, name in enumerate(DRAWS)}
_TRIGGERS = {"rate": 0, "when": 1, "after": 2}
_ARGUMENTS = (
    "ptr noalias readonly %c, double %t, double %th, ptr noalias readonly %m, "
    "ptr noalias readonly %a, i64 %wide, ptr noalias readonly %rows, i64 %n, "
    "ptr noalias readonly %z, i64 %deep, ptr noalias %out"
)
_PASSED = (
    "ptr %c, double %t, double %th, ptr %m, ptr %a, i64 %wide, ptr %rows, i64 %n, "
    "ptr %z, i64 %deep, ptr %out"
)


_NONE: Mapping[str, str] = MappingProxyType({})


class NotCompilable(Exception):
    """The Python version has to run this model."""


class _FormulaFunction(_Function):
    """Writes a loop that computes one expression for the agents listed in ``rows``.

    Everything is evaluated for every agent and nothing raises, as in NumPy.
    """

    def __init__(self, name: str, places: dict[str, str], tables: dict[str, str]) -> None:
        super().__init__(name, places, tables)
        self.draws = 0

    def fail_if(self, condition: str) -> None:
        pass

    def pointer(self, place: str) -> str:
        array, index = place.split()
        if array == "a":
            index = self.do(f"add i64 %row, {self.do(f'mul i64 %wide, {index}')}")
        elif array == "z":
            index = self.do(f"add i64 %i, {self.do(f'mul i64 %deep, {index}')}")
        return self.do(f"getelementptr double, ptr %{array}, i64 {index}")

    def call(self, name: str, args: list[ast.expr]) -> str:
        if name not in DRAWS:
            return super().call(name, args)
        values = [self.emit(a) for a in args]
        drawn = self.do(f"load double, ptr {self.pointer(f'z {self.draws}')}")
        self.draws += 1
        if name == "random_exponential":
            return self.do(f"fmul double {values[0]}, {drawn}")
        if name == "random_uniform":
            width = self.do(f"fsub double {values[1]}, {values[0]}")
            return self.do(f"fadd double {values[0]}, {self.do(f'fmul double {width}, {drawn}')}")
        low, high, mean, sd = values
        value = self.do(f"fadd double {mean}, {self.do(f'fmul double {sd}, {drawn}')}")
        return self.extreme("max", [low, self.extreme("min", [high, value])])

    def loop(self, tree: ast.expr) -> str:
        value = self.emit(tree)
        if any("%row" in line for line in self.lines):  # else there may be no rows
            self.lines[:0] = [
                "  %prow = getelementptr i64, ptr %rows, i64 %i",
                "  %row = load i64, ptr %prow",
            ]
        body = "\n".join(self.lines)
        return (
            f"define internal void @{self.name}({_ARGUMENTS}) noinline {{\n"
            "entry:\n  %some = icmp sgt i64 %n, 0\n  br i1 %some, label %body, label %end\n"
            "body:\n  %i = phi i64 [0, %entry], [%following, %body]\n"
            f"{body}\n  %pout = getelementptr double, ptr %out, i64 %i\n"
            f"  store double {value}, ptr %pout\n  %following = add i64 %i, 1\n"
            "  %more = icmp slt i64 %following, %n\n  br i1 %more, label %body, label %end\n"
            "end:\n  ret void\n}"
        )


def _literal(node: ast.expr) -> float | None:
    """The value of plain arithmetic between numbers, which Python computes with its own rules."""
    match node:
        case ast.Constant(value=value):
            return float(value)  # type: ignore[arg-type]
        case ast.Name(id="pi"):
            return 3.141592653589793
        case ast.UnaryOp(op=ast.USub() | ast.UAdd() as op, operand=operand):
            inner = _literal(operand)
            return -inner if inner is not None and isinstance(op, ast.USub) else inner
        case ast.BinOp(left=left, op=op, right=right) if not isinstance(op, ast.Pow):
            a, b = _literal(left), _literal(right)
            if a is None or b is None:
                return None
            if isinstance(op, ast.Div | ast.Mod):
                if b == 0:
                    raise NotCompilable
                return a / b if isinstance(op, ast.Div) else a % b
            if isinstance(op, ast.Add):
                return a + b
            return a - b if isinstance(op, ast.Sub) else a * b
    return None


def _check(tree: ast.expr) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.expr) and not isinstance(node, ast.Slice):
            _literal(node)
        # NumPy code computes the middle of `a < b < c` twice, and would draw twice.
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) > 1
            and any(function_name(c) in DRAWS for c in calls(node))
        ):
            raise NotCompilable


@dataclass(slots=True)
class GroupCode:
    """All groups of a model as arrays of integers. The layouts are described in the builders."""

    plans: list[GroupPlan]
    spec: list[int] = field(default_factory=list)  # one block per group, found through `starts`
    starts: list[int] = field(default_factory=list)
    formulas: list[tuple[_Formula, dict[str, str]]] = field(default_factory=list)
    table: list[list[int]] = field(default_factory=list)  # one row per formula
    lists: list[int] = field(default_factory=list)  # kinds of random numbers, and values read
    reads: list[str] = field(default_factory=list)  # model values, group after group

    def __post_init__(self) -> None:
        if len(self.plans) > MAX_GROUPS:
            raise NotCompilable
        for plan in self.plans:
            offset = len(self.reads)
            places = {name: f"m {i}" for i, name in enumerate(plan.reads)}
            self.reads += plan.reads
            if isinstance(plan.spec, _AgentsSpec):
                block = self._agents(plan.spec, places, offset)
            else:
                assert isinstance(plan.spec, _ProcessSpec)
                block = self._process(plan.spec, places, offset)
            self.starts.append(len(self.spec))
            self.spec += block

    def _formula(
        self, formula: _Formula, places: Mapping[str, str], columns: Mapping[str, str] = _NONE
    ) -> int:
        _check(formula.tree)
        kinds = [_KINDS[name] for name in _draw_order(formula.tree)]
        # Slots number the names in the book of the group; the loops need places in its reads.
        reads = [int(places[name].split()[1]) for name in formula.reads]
        each = bool(formula.own) or formula.random
        row = [int(each), len(kinds), len(self.lists), int(formula.clock)]
        self.lists += kinds
        self.table.append([*row, len(reads), len(self.lists)])
        self.lists += reads
        # The same name may be an attribute here and a variable of the model there.
        own = {name: columns[name] for name in formula.own}
        self.formulas.append((formula, {**places, **own}))
        return len(self.formulas) - 1

    def _agents(self, spec: _AgentsSpec, places: dict[str, str], offset: int) -> list[int]:
        """Header of 24 numbers, then tables.

        Columns of agents: attributes, index, time_in_state, neighbors, in_<state>,
        neighbors_<state>, moment of entry, lengths of stay.
        """
        people = spec.population
        attributes, states = list(people.attributes), people.states
        na, ns = len(attributes), len(states)
        names = [*attributes, "index", "time_in_state", "neighbors"]
        names += [f"in_{s}" for s in states] + [f"neighbors_{s}" for s in states]
        columns = {name: f"a {i}" for i, name in enumerate(names)}
        number = {name: i for i, name in enumerate(attributes)}

        def code(formula: _Formula) -> int:
            return self._formula(formula, places, columns)

        block = [0] * 24

        def table(items: Sequence[int]) -> int:
            block.extend(items)
            return len(block) - len(items)

        first = len(self.formulas)
        changes = [
            n for name, is_rate, f in spec.changes for n in (number[name], int(is_rate), code(f))
        ]
        stays = [k for k, move in enumerate(spec.moves) if move.kind == "after"]
        moves: list[int] = []
        for k, move in enumerate(spec.moves):
            sets = [n for name, f in move.sets for n in (number[name], code(f))]
            due = na + 4 + 2 * ns + stays.index(k) if k in stays else -1
            moves += [_TRIGGERS[move.kind], move.source, move.target, code(move.formula)]
            moves += [move.flow, table(sets), len(move.sets), due]
        sources: list[int] = []
        by_source: dict[int, list[int]] = {}
        for k, move in enumerate(spec.moves):
            by_source.setdefault(move.source, []).append(k)
        most_rates = 1
        for source, chosen in by_source.items():
            kinds = {
                kind: [k for k in chosen if spec.moves[k].kind == kind]
                for kind in ("rate", "after", "when")
            }
            most_rates = max(most_rates, len(kinds["rate"]))
            sources.append(source)
            for some in (kinds["rate"], kinds["after"], kinds["when"][::-1], chosen):
                sources += [table(some), len(some)]
        arrives = spec.arrivals is not None
        shares = [n for s, f in spec.shares for n in (s, code(f))] if arrives else []
        initial = [n for name, f in spec.initial for n in (number[name], code(f))]
        if not arrives:
            initial = []
        ends = [-1 if f is None else code(f) for f in (spec.arrivals, spec.departures)]
        used = {name for f, _ in self.formulas[first:] for name in f.own}
        set_or_changed = {name for name, _, _ in spec.changes}
        set_or_changed |= {name for move in spec.moves for name, _ in move.sets}
        mutable = [number[name] for name in attributes if name in set_or_changed]
        block[:24] = [
            AGENTS, offset, na, ns, len(stays), spec.flows, people.max_count,
            int("time_in_state" in used), int(people.network is not None), *ends,
            table(changes), len(spec.changes), table(sources), len(by_source),
            table(shares), len(shares) // 2, table(initial), len(initial) // 2,
            table(moves), len(spec.moves), table(mutable), len(mutable), most_rates,
        ]  # fmt: skip
        return block

    def _process(self, spec: _ProcessSpec, places: dict[str, str], offset: int) -> list[int]:
        """Header of 11 numbers, then tables."""
        block = [0] * 11

        def table(items: Sequence[int]) -> int:
            block.extend(items)
            return len(block) - len(items)

        supplies: list[int] = []

        def supply(formula: _Formula | None) -> int:
            if formula is None:
                return -1
            supplies.append(self._formula(formula, places))
            return len(supplies) - 1

        stages: list[int] = []
        for stage in spec.stages:
            routes = [n for following, share in stage.routes for n in (following, supply(share))]
            stages += [supply(stage.duration), supply(stage.patience), stage.resource, stage.units]
            stages += [table(routes), len(stage.routes)]
        resources = [self._formula(f, places) for f in spec.resources]
        block[:11] = [
            PROCESS, offset, len(spec.stages), len(resources), spec.process.max_in_system,
            self._formula(spec.arrivals, places), table(resources), table(stages),
            len(supplies), table(supplies), spec.process.initial,
        ]  # fmt: skip
        return block

    def write(self, clock: Mapping[str, str], tables: dict[str, str]) -> list[str]:
        """LLVM functions; ``formula`` chooses one by its number."""
        written = []
        for number, (formula, places) in enumerate(self.formulas):
            function = _FormulaFunction(f"formula{number}", {**clock, **places}, tables)
            for name in ("time", "pi"):  # these may not be hidden by the names of a group
                assert name not in places
            written.append(function.loop(formula.tree))
            assert function.draws == self.table[number][1]
        cases = "\n".join(f"    i64 {i}, label %case{i}" for i in range(len(self.formulas)))
        bodies = "\n".join(
            f"case{i}:\n  call void @formula{i}({_PASSED})\n  ret void"
            for i in range(len(self.formulas))
        )
        written.append(
            f"define void @formula(i64 %which, {_ARGUMENTS}) {{\n"
            f"  switch i64 %which, label %none [\n{cases}\n  ]\n{bodies}\nnone:\n  ret void\n}}"
        )
        return written

    def arrays(self) -> tuple[np.ndarray, ...]:
        """What the loops need: spec, starts, formula table, lists."""
        return (
            np.array(self.spec, dtype=np.int64),
            np.array(self.starts, dtype=np.int64),
            np.array(self.table, dtype=np.int64).reshape(-1, 6),
            np.array([*self.lists, 0], dtype=np.int64),
        )

    def pack(self, groups: Sequence[Any]) -> tuple[np.ndarray, ...]:
        """The state of started groups: numbers, columns, states and networks, with offsets."""
        sizes, columns, states, pointers, links = [], [], [], [], []
        places = np.zeros((len(groups) + 1, 4), dtype=np.int64)
        for k, group in enumerate(groups):
            if isinstance(group, _Agents):
                people = group.people
                sizes.append((len(people), group.entered))
                columns += [people.attributes[n] for n in group.spec.population.attributes]
                columns += [people.index, people.since]
                states.append(people.state)
                if group.network is not None:
                    pointers.append(group.network.indptr)
                    links.append(group.network.indices)
            else:
                assert isinstance(group, _Queueing)
                sizes.append((group.unserved, 0))
            for i, parts in enumerate((columns, states, pointers, links)):
                places[k + 1, i] = sum(map(len, parts))

        def join(parts: list[Any], kind: Any) -> np.ndarray:
            return np.concatenate([np.asarray(p, dtype=kind) for p in parts] or [np.empty(0, kind)])

        return (
            np.array(sizes, dtype=np.int64),
            places,
            join(columns, np.float64),
            join(states, np.int64),
            join(pointers, np.int64),
            join(links, np.int32),
        )


def _draw_order(node: ast.expr) -> list[str]:
    """Random functions in the order in which both versions of the code reach them."""
    if isinstance(node, ast.Call):
        name = function_name(node)
        args = node.args[::-1] if name == "step" else node.args
        inner = [found for arg in args for found in _draw_order(arg)]
        return [*inner, name] if name in DRAWS else inner
    children = [c for c in ast.iter_child_nodes(node) if isinstance(c, ast.expr)]
    return [found for child in children for found in _draw_order(child)]
