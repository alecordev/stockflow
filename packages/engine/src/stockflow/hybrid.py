"""Agents and processes: the parts of a model that are simulated one by one.

:func:`plan_groups` checks every expression of ``agents`` and ``processes`` once and returns a plan
per group. A plan creates the simulator of one run, which exchanges values with the rest of the
model once per step. The rules, beyond those of ``docs/model-format.md``:

**Expressions.** A group's own names (attributes, ``index``, ``in_<state>``, ...) hide variables of
the model with the same name. ``time`` is the start of the step, also for events inside it.
Functions with memory belong in an auxiliary. Lookups can be used.

**Agents**

- ``count`` is rounded. Constant shares of ``initial_state`` give exact numbers (99% of 1000 is
  990), placed at random, and must add up to 1. Shares that differ between agents, through
  ``index``, ``neighbors`` or a random function, and the shares of agents that arrive later are
  probabilities. Without ``initial_state`` everybody starts in the first state listed.
- Initial attributes may use the state, the network and each other, in any order without loops.
- In a step, everything is computed from the values at its start, for all agents at once. An agent
  makes at most one transition per step, so ``step`` must be short next to the time in a state: a
  mean stay of ``T`` is observed as about ``T + step / 2`` if it follows a rate.
- ``rate`` is a hazard: the agent moves within the step with probability ``1 - exp(-rate * step)``,
  and competing rates share the moves in proportion. ``when`` acts at once and beats the others; the
  first one listed wins. Otherwise the earliest event wins: ``rate``, ``after`` or departure.
- ``after`` is computed at the start of the first step that the agent spends in the state.
- ``time_in_state`` counts from the moment inside the step at which a ``rate`` or ``after`` acted,
  so rounding to steps does not add up along a chain of states. A ``when`` acts at the end of the
  step. Without states it is the time since the agent entered. A transition to the same state
  restarts it.
- ``set`` uses values of the start of the step and replaces what ``rate`` or ``next`` of the
  attribute did in that step.
- Agents arrive at random moments with initial values computed from the start of the step, and may
  depart in the same step. ``index`` is never used twice. Means of an empty population are 0.

**Networks** are undirected, without loops or double links. All kinds have exactly
``round(count * degree / 2)`` links, so the mean degree is ``degree``, unless that exceeds a
complete network. ``random``: links drawn uniformly among all pairs. ``small_world``: a ring of
nearest neighbours in which a share ``rewiring`` of the links gets a new random end.
``scale_free``: agents join one after another and link to earlier ones in proportion to their links.

**Processes**

- Customers of ``initial`` count as arrived at the initial time. The first step serves them; until
  then they are reported in the queue of the first stage, or in service if it needs no resource.
- Stages that share a resource share one queue. It is strict: if the first in line needs more units
  than are free, those behind wait too.
- ``patience`` is computed when a customer starts to wait. Service that becomes free at the very
  moment patience ends is still taken. Without a resource there is no wait and ``patience`` has no
  effect.
- ``<stage>_wait`` averages all waits that ended, in service or in leaving, zeros included.
  ``mean_duration`` averages the time in the system of completed customers. Both start at 0.
- ``<stage>_busy`` counts customers, not units. ``<resource>_use`` is the share of units in use at
  the reported moment, at most 1 while a reduced resource finishes its work.
- Units are rounded down. Lowering them never interrupts service.

:mod:`stockflow.hybrid_kernels` does the same in machine code, with the same random numbers. This
code is the reference: it runs what cannot be compiled, and repeats failed runs to explain them.
"""

from __future__ import annotations

import ast
import heapq
import math
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from typing import Any, Literal, NoReturn, Protocol

import numpy as np
from numpy.typing import NDArray

from .errors import ExpressionError, Issue, SimulationError
from .expressions import (
    BUILTINS,
    FUNCTIONS,
    REDUCTIONS,
    RESERVED,
    STATEFUL,
    Emitter,
    calls,
    expand,
    function_name,
    names,
    parse,
)
from .runtime import VECTOR, make_table
from .schema import Model, Network, Population, Process

Array = NDArray[Any]

DRAWS = {"random_uniform": 2, "random_normal": 4, "random_exponential": 1}
CLOCK = {"step", "pulse", "pulse_train", "ramp"}
MAX_LINKS = 20_000_000
MAX_ARRIVALS = 20_000_000  # in one step
MAX_EVENTS_AT_ONCE = 1_000_000
# A stay of 5 steps must end after 5 steps although times such as 0.1 * 3 are rounded.
TOLERANCE = 1e-6


class Group(Protocol):
    """One population or process during one run."""

    def start(self, values: Sequence[float], rng: np.random.Generator) -> tuple[float, ...]:
        """Outputs at the initial time."""

    def step(self, values: Sequence[float], t: float) -> tuple[float, ...]:
        """Move from ``t`` to ``t + dt`` given the values at ``t``; outputs at ``t + dt``."""


@dataclass
class GroupPlan:
    """A checked population or process, ready to be simulated any number of times."""

    owner: str
    outputs: tuple[str, ...]
    start_reads: tuple[str, ...]
    reads: tuple[str, ...]
    build: Callable[[float, float, float], Group] = field(repr=False)
    spec: Any = field(default=None, repr=False)  # what `hybrid_native` compiles

    def create(self, t0: float, t1: float, dt: float) -> Group:
        return self.build(t0, t1, dt)


# -- expressions ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class _Formula:
    path: str
    text: str
    tree: ast.expr  # with arrays expanded
    function: Callable[..., Any]
    reads: tuple[str, ...]  # model values
    slots: tuple[int, ...]  # places of these
    own: tuple[str, ...]  # names that belong to the agent
    random: bool
    clock: bool

    def fail(self, value: float, t: float, rule: str) -> NoReturn:
        raise SimulationError(
            f"{self.path} ('{' '.join(self.text.split())}') gives {value:g} at time {t:g}: {rule}"
        )


class _Book:
    """Checks and compiles the expressions of one group, and collects what they read."""

    def __init__(self, model: Model, dims_of: Mapping[str, list[str]], issues: list[Issue]) -> None:
        self.model, self.dims_of, self.issues = model, dims_of, issues
        self.known = model.variables().keys() - model.lookups.keys()
        self.tables = {name: f"table_{name}" for name in model.lookups}
        self.slots: dict[str, int] = {}
        self.space: dict[str, Any] = {"__builtins__": {}, **VECTOR}
        for name, lookup in model.lookups.items():
            xs, ys = zip(*lookup.points, strict=True)
            self.space[self.tables[name]] = make_table(xs, ys, lookup.mode, vector=True)

    def fail(self, path: str, message: str) -> None:
        self.issues.append(Issue(path, message))

    def check(self, path: str, tree: ast.expr, own: set[str], elsewhere: set[str]) -> None:
        for call in calls(tree):
            name, given = function_name(call), len(call.args)
            if name in self.tables or name in REDUCTIONS:
                low, high = 1, 1
            elif name in DRAWS:
                low = high = DRAWS[name]
            elif name in FUNCTIONS:
                low, high = FUNCTIONS[name]
            elif name in STATEFUL:
                self.fail(
                    path,
                    f"{name} remembers earlier values and cannot be used here: "
                    "compute it in an auxiliary and use the name of that",
                )
                continue
            else:
                self.fail(path, f"unknown function or lookup '{name}'")
                continue
            if not low <= given <= high:
                expected = str(low) if low == high else f"{low} to {high}"
                self.fail(path, f"{name} takes {expected} argument(s), got {given}")
        for name in dict.fromkeys(names(tree)):
            if name in own or name in BUILTINS or name in self.known:
                continue
            if name in self.tables:
                self.fail(path, f"lookup '{name}' must be called: {name}(x)")
            elif name in elsewhere:
                self.fail(path, f"'{name}' belongs to single agents and has no value here")
            else:
                self.fail(path, f"unknown variable '{name}'")

    def formula(
        self, path: str, text: str, own: Iterable[str] = (), elsewhere: Iterable[str] = ()
    ) -> _Formula | None:
        """Compile an expression, or report what is wrong with it and return None."""
        mine = set(own)
        before = len(self.issues)
        try:
            tree = parse(text)
            self.check(path, tree, mine, set(elsewhere))
            if len(self.issues) > before:
                return None
            dims_of = {name: dims for name, dims in self.dims_of.items() if name not in mine}
            tree = expand(tree, dims_of, self.model.dimensions, {})
        except ExpressionError as error:
            self.fail(path, str(error))
            return None

        used: dict[str, int] = {}
        reads: dict[int, None] = {}

        def resolve(name: str) -> str:
            if name in mine:
                return f"a[{used.setdefault(name, len(used))}]"
            if name in BUILTINS:
                return BUILTINS[name]
            slot = self.slots.setdefault(name, len(self.slots))
            reads[slot] = None
            return f"m[{slot}]"

        draws = ", ".join(f"{name}_" for name in DRAWS)
        try:
            code = Emitter(True, resolve, self.tables)(tree)
            function = eval(f"lambda m, a, t, th, dt, t0, t1, {draws}: {code}", self.space)
        except (SyntaxError, RecursionError, MemoryError):
            self.fail(path, "expression too long: compute a part of it in an auxiliary")
            return None
        functions = {function_name(call) for call in calls(tree)}
        clock = bool(functions & CLOCK) or "time" in set(names(tree)) - mine
        return _Formula(
            path=path,
            text=text,
            tree=tree,
            function=function,
            reads=tuple(name for name, slot in self.slots.items() if slot in reads),
            slots=tuple(reads),
            own=tuple(used),
            random=bool(functions & DRAWS.keys()),
            clock=clock,
        )

    def reads(self, formulas: Iterable[_Formula | None]) -> tuple[str, ...]:
        slots = {slot for f in formulas if f is not None for slot in f.slots}
        return tuple(name for name, slot in self.slots.items() if slot in slots)


class _Runner:
    """What both kinds of groups share: current model values, time and random numbers."""

    rng: np.random.Generator

    def __init__(self, slots: Mapping[str, int], t0: float, t1: float, dt: float) -> None:
        self.slots = slots
        # NumPy numbers, because eager vector code divides by zero in branches it does not use.
        self.model_values: list[Any] = [np.float64(math.nan)] * len(slots)
        self.t0, self.t1, self.dt = np.float64(t0), np.float64(t1), np.float64(dt)
        self.t = self.t0

    def load(self, ids: Sequence[str], values: Sequence[float], t: float) -> None:
        for name, value in zip(ids, values, strict=True):
            self.model_values[self.slots[name]] = np.float64(value)
        self.t = np.float64(t)

    def compute(self, formula: _Formula, own: Sequence[Array] = (), size: int | None = None) -> Any:
        """The value for each of ``size`` agents, or one number if it does not differ."""
        rng = self.rng

        def uniform(low: Any, high: Any) -> Any:
            return low + (high - low) * rng.random(size)

        def normal(low: Any, high: Any, mean: Any, sd: Any) -> Any:
            draw = mean + sd * rng.standard_normal(size)
            return np.maximum(low, np.minimum(high, draw))

        def exponential(mean: Any) -> Any:
            return mean * rng.standard_exponential(size)

        t, dt = self.t, self.dt
        clock = (t, t + 0.5 * dt, dt, self.t0, self.t1)
        try:
            return formula.function(self.model_values, own, *clock, uniform, normal, exponential)
        except (ArithmeticError, ValueError) as error:  # between literals, such as 1 / 0
            raise SimulationError(
                f"cannot compute {formula.path} at time {t:g}: {error}"
            ) from error

    def finite(self, formula: _Formula, values: Any) -> Any:
        fine = np.isfinite(values)
        if not np.all(fine):
            formula.fail(np.ravel(values)[~np.ravel(fine)][0], self.t, "it must be a finite number")
        return values

    def positive(self, formula: _Formula, values: Any) -> Any:
        """Check rates, durations and other quantities that cannot be negative."""
        fine = (values >= 0) & (values < math.inf)  # also false for NaN
        if not np.all(fine):
            bad = np.ravel(values)[~np.ravel(fine)][0]
            formula.fail(bad, self.t, "it must be a finite number, zero or positive")
        return values

    def number(self, formula: _Formula) -> float:
        return float(self.positive(formula, self.compute(formula)))


# -- networks ------------------------------------------------------------------------------


def _pairs(codes: Array, n: int) -> tuple[Array, Array]:
    """Number the ``n * (n - 1) / 2`` pairs of agents by their distance on a ring."""
    first = codes % n
    return first, (first + codes // n + 1) % n


def _key(a: Array, b: Array, n: int) -> Array:
    key: Array = np.minimum(a, b) * n + np.maximum(a, b)
    return key


def _repeated(keys: Array) -> Array:
    """True for every occurrence of a key after its first."""
    order = np.argsort(keys, kind="stable")
    same = np.zeros(len(keys), dtype=bool)
    same[order[1:]] = keys[order[1:]] == keys[order[:-1]]
    return same


def _small_world(
    n: int, links: int, rewiring: float, rng: np.random.Generator
) -> tuple[Array, Array]:
    codes = np.arange(links)
    full = links // n * n
    # An incomplete outer ring, as with an odd degree, is spread evenly.
    if rest := links - full:
        ring = n if full // n < (n - 1) // 2 else n // 2
        codes[full:] = full + np.arange(rest) * ring // rest
    a, b = _pairs(codes, n)
    pending = np.flatnonzero(rng.random(links) < rewiring)
    keys = _key(a, b, n)
    for _ in range(50):  # what still collides then, in nearly complete networks, stays
        if not len(pending):
            break
        ends = rng.integers(0, n, len(pending))
        wanted = _key(a[pending], ends, n)
        fine = ends != a[pending]
        fine &= ~_repeated(np.concatenate([keys, wanted]))[links:]
        done = pending[fine]
        b[done], keys[done] = ends[fine], wanted[fine]
        pending = pending[~fine]
    return a, b


def _scale_free(n: int, links: int, rng: np.random.Generator) -> tuple[Array, Array]:
    # The first `core` agents are all linked; the others share the remaining links evenly. An agent
    # cannot have more links to earlier agents than there are, which sets the size of the core.
    core = 1
    while core < n and links - core * (core - 1) // 2 > core * (n - core):
        core += 1
    inside = core * (core - 1) // 2
    later = n - core
    shares = np.diff(np.arange(later + 1) * (links - inside) // max(later, 1))
    source = np.repeat(np.arange(n), np.concatenate([np.arange(core), shares]))
    target = np.zeros(links, dtype=np.int64)
    target[:inside] = np.arange(inside) - source[:inside] * (source[:inside] - 1) // 2
    # Preferential attachment is choosing a random end of a random earlier link. End 2e is the
    # source of link e and end 2e + 1 its target, which may itself be such a choice: follow these
    # references, for all links at once. If there is no earlier link, the target is agent 0.
    limit = 2 * np.searchsorted(source, source)
    free = (np.arange(links) >= inside) & (limit > 0)
    refers = 2 * np.arange(links) + 1  # to itself: the target is known
    refers[free] = rng.integers(0, limit[free])
    end = refers[free]
    while True:
        onward = refers[end // 2]
        moving = (end % 2 == 1) & (onward != end)
        if not moving.any():
            break
        end = np.where(moving, onward, end)
    target[free] = np.where(end % 2 == 0, source[end // 2], target[end // 2])
    for _ in range(50):
        again = np.flatnonzero(_repeated(source * n + target))
        if not len(again):
            return source, target
        pick = rng.integers(0, limit[again])
        target[again] = np.where(pick % 2 == 0, source[pick // 2], target[pick // 2])
    # Early agents may need nearly all earlier ones, which chance finds slowly.
    for link in np.flatnonzero(_repeated(source * n + target)):
        taken = target[source == source[link]]
        target[link] = rng.choice(np.setdiff1d(np.arange(source[link]), taken))
    return source, target


def _links(spec: Network, n: int, rng: np.random.Generator) -> tuple[Array, Array]:
    """Both ends of every link."""
    possible = n * (n - 1) // 2
    links = min(math.floor(n * spec.degree / 2 + 0.5), possible)
    if links > MAX_LINKS:
        raise SimulationError(
            f"a network of {n:,} agents with degree {spec.degree} has {links:,} links "
            f"(max {MAX_LINKS:,}): use fewer agents or a lower degree"
        )
    if links == 0:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    if spec.kind == "random" or links == possible:
        return _pairs(rng.choice(possible, links, replace=False, shuffle=False), n)
    if spec.kind == "small_world":
        return _small_world(n, links, spec.rewiring, rng)
    return _scale_free(n, links, rng)


def _adjacency(spec: Network, n: int, rng: np.random.Generator) -> Any:
    from scipy.sparse import csr_array

    a, b = _links(spec, n, rng)
    ends = (np.concatenate([a, b]), np.concatenate([b, a]))
    return csr_array((np.ones(len(ends[0])), ends), shape=(n, n))


# -- agents --------------------------------------------------------------------------------


@dataclass(slots=True)
class _Move:
    kind: Literal["rate", "when", "after"]
    source: int
    target: int
    formula: _Formula
    flow: int  # place among the reported flows
    sets: list[tuple[str, _Formula]]


@dataclass(slots=True)
class _People:
    """Columns of a table with one row per agent."""

    index: Array
    state: Array
    since: Array  # when each entered its state
    attributes: dict[str, Array]
    due: dict[int, Array]  # length of stay by `after` transition, NaN until computed

    def __len__(self) -> int:
        return len(self.index)

    def keep(self, rows: Array) -> _People:
        return _People(
            self.index[rows],
            self.state[rows],
            self.since[rows],
            {name: column[rows] for name, column in self.attributes.items()},
            {move: column[rows] for move, column in self.due.items()},
        )

    def join(self, other: _People) -> _People:
        def both(a: Array, b: Array) -> Array:
            return np.concatenate([a, b])

        return _People(
            both(self.index, other.index),
            both(self.state, other.state),
            both(self.since, other.since),
            {k: both(v, other.attributes[k]) for k, v in self.attributes.items()},
            {k: both(v, other.due[k]) for k, v in self.due.items()},
        )


@dataclass(slots=True)
class _AgentsSpec:
    owner: str
    population: Population
    slots: dict[str, int]
    start_reads: tuple[str, ...]
    reads: tuple[str, ...]
    count: _Formula
    initial: list[tuple[str, _Formula]]  # in order of dependency
    shares: list[tuple[int, _Formula]]
    changes: list[tuple[str, bool, _Formula]]  # attribute, is it a rate, formula
    moves: list[_Move]
    flows: int
    arrivals: _Formula | None
    departures: _Formula | None


class _Agents(_Runner):
    people: _People

    def __init__(self, spec: _AgentsSpec, t0: float, t1: float, dt: float) -> None:
        super().__init__(spec.slots, t0, t1, dt)
        self.spec = spec
        self.states = {f"in_{s}": i for i, s in enumerate(spec.population.states)}
        self.by_source: dict[int, list[int]] = {}
        for k, move in enumerate(spec.moves):
            self.by_source.setdefault(move.source, []).append(k)
        self.stays = [k for k, move in enumerate(spec.moves) if move.kind == "after"]
        self.network: Any = None
        self.degrees: Array = np.zeros(0)
        self.around: dict[str, Array] = {}  # neighbours by state, valid for one step
        self.entered = 0
        self.decimals = max(0, 9 - math.floor(math.log10(dt)))

    def start(self, values: Sequence[float], rng: np.random.Generator) -> tuple[float, ...]:
        self.rng = rng
        spec = self.spec
        with np.errstate(all="ignore"):
            self.load(spec.start_reads, values, float(self.t0))
            wanted = self.number(spec.count)
            if wanted > spec.population.max_count + 0.5:
                self.too_many(wanted, float(self.t0))
            count = round(wanted)
            if spec.population.network is not None:
                self.network = _adjacency(spec.population.network, count, rng)
                self.degrees = np.diff(self.network.indptr).astype(float)
            self.people = self.enter(count, np.full(count, self.t0), exact=True)
            return self.report(np.zeros(spec.flows))

    def too_many(self, count: float, t: float) -> NoReturn:
        limit = self.spec.population.max_count
        raise SimulationError(
            f"agents.{self.spec.owner} would have {count:,.0f} agents at time {t:g}, more than "
            f"max_count ({limit:,}). Check count and arrivals, or raise max_count"
        )

    def own(self, people: _People, formula: _Formula, rows: Array | None) -> list[Array]:
        """The columns that a formula needs, for some of the agents."""
        columns = []
        for name in formula.own:
            if name in people.attributes:
                column = people.attributes[name]
            elif name == "index":
                column = people.index
            elif name == "time_in_state":
                # Rounded, so that `time_in_state >= 0.3` holds after three steps of 0.1.
                since = people.since if rows is None else people.since[rows]
                columns.append(np.round(self.t - since, self.decimals))
                continue
            elif name == "neighbors":
                column = self.degrees
            elif name in self.states:
                state = people.state if rows is None else people.state[rows]
                columns.append((state == self.states[name]) * 1.0)
                continue
            else:
                if name not in self.around:
                    number = self.states[f"in_{name.removeprefix('neighbors_')}"]
                    self.around[name] = self.network @ ((people.state == number) * 1.0)
                column = self.around[name]
            columns.append(column if rows is None else column[rows])
        return columns

    def evaluate(self, people: _People, formula: _Formula, rows: Array | None = None) -> Any:
        size = len(people) if rows is None else len(rows)
        return self.compute(formula, self.own(people, formula, rows), size)

    def enter(self, count: int, since: Array, exact: bool) -> _People:
        """New agents with their initial state and attributes."""
        index = np.arange(self.entered, self.entered + count, dtype=float)
        self.entered += count
        due = {k: np.full(count, math.nan) for k in self.stays}
        people = _People(index, np.zeros(count, dtype=np.int64), since, {}, due)
        if self.spec.shares:
            people.state = self.first_states(people, exact)
        for name, formula in self.spec.initial:
            value = self.finite(formula, self.evaluate(people, formula))
            people.attributes[name] = np.array(np.broadcast_to(value, count), dtype=float)
        return people

    def first_states(self, people: _People, exact: bool) -> Array:
        count = len(people)
        states = np.array([state for state, _ in self.spec.shares])
        shares = [self.positive(f, self.evaluate(people, f)) for _, f in self.spec.shares]
        total = np.asarray(sum(shares))
        if not np.all(np.abs(total - 1) < 1e-6):
            wrong = np.ravel(total)[np.argmax(np.abs(np.ravel(total) - 1))]
            raise SimulationError(
                f"agents.{self.spec.owner}.initial_state: the shares add up to {wrong:g} instead "
                "of 1. Give the share of every state in which agents start"
            )
        if len(states) == 1:
            return np.full(count, states[0])
        if exact and all(np.ndim(share) == 0 for share in shares):
            limits = np.rint(np.cumsum(shares) * count).astype(np.int64)
            limits[-1] = count
            return self.rng.permutation(np.repeat(states, np.diff(limits, prepend=0)))
        draw = self.rng.random(count) * total
        place = np.zeros(count, dtype=np.int64)
        reached: Any = 0.0
        for share in shares[:-1]:
            reached = reached + share
            place += draw >= reached
        chosen: Array = states[place]
        return chosen

    def step(self, values: Sequence[float], t: float) -> tuple[float, ...]:
        with np.errstate(all="ignore"):
            self.load(self.spec.reads, values, t)
            self.around = {}
            return self.advance()

    def advance(self) -> tuple[float, ...]:
        spec, people = self.spec, self.people
        t, dt, count = self.t, float(self.dt), len(self.people)
        attributes = dict(people.attributes)
        for name, is_rate, formula in spec.changes:
            value = self.evaluate(people, formula)
            if is_rate:
                value = people.attributes[name] + value * dt
            value = np.array(np.broadcast_to(value, count), dtype=float)
            attributes[name] = self.finite(formula, value)
        fresh = {name for name, _, _ in spec.changes}  # columns not shared with the old table

        gone: Array | None = None
        if spec.departures is not None:
            gone = self.first_event(self.positive_rate(people, spec.departures), count)

        after = _People(
            people.index, people.state.copy(), people.since.copy(), attributes, people.due
        )
        flows = np.zeros(spec.flows)
        for source, moves in self.by_source.items():
            rows = np.flatnonzero(people.state == source)
            if not len(rows):
                continue
            at, choice = self.next_move(people, moves, rows)
            happens = at <= dt * (1 + TOLERANCE)
            if gone is not None:
                happens &= at <= gone[rows]
            rows, at, choice = rows[happens], at[happens], choice[happens]
            for k in moves:
                move, mine = spec.moves[k], choice == k
                movers = rows[mine]
                if not len(movers):
                    continue
                flows[move.flow] += len(movers) / dt
                for name, formula in move.sets:
                    value = self.finite(formula, self.evaluate(people, formula, movers))
                    if name not in fresh:
                        attributes[name] = attributes[name].copy()
                        fresh.add(name)
                    attributes[name][movers] = value
                after.state[movers] = move.target
                after.since[movers] = t + (dt if move.kind == "when" else at[mine])
                for stay in self.stays:
                    if spec.moves[stay].source == move.target:
                        after.due[stay][movers] = math.nan

        if gone is not None and (gone <= dt).any():
            after = after.keep(gone > dt)
        if spec.arrivals is not None:
            after = self.arrive(after, spec.arrivals)
        self.people = after
        return self.report(flows)

    def positive_rate(self, people: _People, formula: _Formula, rows: Array | None = None) -> Any:
        return self.positive(formula, self.evaluate(people, formula, rows))

    def first_event(self, hazard: Any, count: int) -> Array:
        """Time until an event with a constant hazard; never if that is zero."""
        moment: Array = self.rng.standard_exponential(count) / hazard
        moment[np.isnan(moment)] = math.inf  # 0 / 0
        return moment

    def next_move(self, people: _People, moves: list[int], rows: Array) -> tuple[Array, Array]:
        """When, counted from the start of the step, and which transition acts on each agent."""
        count, formulas = len(rows), {k: self.spec.moves[k].formula for k in moves}
        at = np.full(count, math.inf)
        choice = np.full(count, -1)
        kinds: dict[str, list[int]] = {"rate": [], "after": [], "when": []}
        for k in moves:
            kinds[self.spec.moves[k].kind].append(k)

        if rates := kinds["rate"]:
            hazards = [self.positive_rate(people, formulas[k], rows) for k in rates]
            total = sum(hazards)
            at = self.first_event(total, count)
            choice[:] = rates[0]
            if len(rates) > 1:
                draw = self.rng.random(count) * total
                reached: Any = 0.0
                for hazard, k in zip(hazards, rates[1:], strict=False):
                    reached = reached + hazard
                    choice[draw >= reached] = k
        for k in kinds["after"]:
            due = people.due[k]
            new = rows[np.isnan(due[rows])]
            if len(new):
                due[new] = self.positive_rate(people, formulas[k], new)
            left = due[rows] + people.since[rows] - self.t
            sooner = left < at
            at = np.where(sooner, left, at)
            choice[sooner] = k
        for k in reversed(kinds["when"]):
            holds = self.finite(formulas[k], self.evaluate(people, formulas[k], rows)) != 0
            holds = np.broadcast_to(holds, count)
            at = np.where(holds, 0.0, at)
            choice[holds] = k
        return at, choice

    def arrive(self, people: _People, formula: _Formula) -> _People:
        """Add the agents that arrive during the step."""
        expected = self.number(formula) * float(self.dt)
        end = float(self.t + self.dt)
        if expected > MAX_ARRIVALS:
            self.too_many(len(people) + expected, end)
        count = int(self.rng.poisson(expected))
        if not count:
            return people
        since = self.t + np.sort(self.rng.random(count)) * self.dt
        new = self.enter(count, since, exact=False)
        if self.spec.departures is not None:
            gone = self.first_event(self.positive_rate(new, self.spec.departures), count)
            new = new.keep(gone > end - since)
        if len(people) + len(new) > self.spec.population.max_count:
            self.too_many(len(people) + len(new), end)
        return people.join(new)

    def report(self, flows: Array) -> tuple[float, ...]:
        people, count = self.people, len(self.people)
        found = [float(count)]
        if states := len(self.spec.population.states):
            found += np.bincount(people.state, minlength=states).astype(float).tolist()
        for name in self.spec.population.attributes:
            total = float(people.attributes[name].sum())
            found += [total / count if count else 0.0, total]
        return (*found, *flows.tolist())


def _plan_agents(book: _Book, owner: str, population: Population) -> GroupPlan | None:
    base = f"agents.{owner}"
    before = len(book.issues)
    states, attributes = population.states, population.attributes
    network = population.network is not None
    place = {state: i for i, state in enumerate(states)}

    special = {"index", "time_in_state", *(f"in_{s}" for s in states)}
    if network:
        special |= {"neighbors", *(f"neighbors_{s}" for s in states)}
    for name in attributes:
        if name in RESERVED or name in DRAWS or name in book.model.dimensions:
            book.fail(f"{base}.attributes.{name}", f"'{name}' is a reserved or dimension name")
        elif name in special:
            book.fail(f"{base}.attributes.{name}", f"'{name}' already has a meaning for agents")
    own = {*special, *attributes}

    count = book.formula(f"{base}.count", population.count, (), own)
    initial: dict[str, _Formula] = {}
    changes: list[tuple[str, bool, _Formula]] = []
    for name, attribute in attributes.items():
        path = f"{base}.attributes.{name}"
        if formula := book.formula(f"{path}.initial", attribute.initial, own):
            initial[name] = formula
        for key, text in (("rate", attribute.rate), ("next", attribute.next)):
            if text is not None and (changed := book.formula(f"{path}.{key}", text, own)):
                changes.append((name, key == "rate", changed))
    order: list[str] = []
    try:
        graph = {k: [n for n in f.own if n in attributes] for k, f in initial.items()}
        order = [name for name in TopologicalSorter(graph).static_order() if name in initial]
    except CycleError as error:
        cycle = error.args[1][::-1]
        book.fail(
            f"{base}.attributes.{cycle[0]}.initial",
            f"initial values depend on each other: {' -> '.join(cycle)}",
        )

    start = population.initial_state
    if isinstance(start, dict):
        texts = start
        if not start:
            book.fail(f"{base}.initial_state", "give a state, or the share of each state")
    else:
        texts = {start or states[0]: "1"} if states else {}
    at_first = {"index", "neighbors"} if network else {"index"}
    shares = [
        (place[state], book.formula(f"{base}.initial_state.{state}", text, at_first, own))
        for state, text in texts.items()
    ]

    pairs = list(dict.fromkeys((move.from_, move.to) for move in population.transitions))
    moves: list[_Move] = []
    for i, move in enumerate(population.transitions):
        path = f"{base}.transitions.{i}"
        kinds: list[tuple[Literal["rate", "when", "after"], str | None]] = [
            ("rate", move.rate),
            ("when", move.when),
            ("after", move.after),
        ]
        for kind, trigger in kinds:
            if trigger is None:
                continue
            compiled = book.formula(f"{path}.{kind}", trigger, own)
            sets = [(k, book.formula(f"{path}.set.{k}", v, own)) for k, v in move.set.items()]
            if compiled is not None:
                ends = place[move.from_], place[move.to]
                known = [(k, f) for k, f in sets if f is not None]
                flow = pairs.index((move.from_, move.to))
                moves.append(_Move(kind, *ends, compiled, flow, known))

    arrivals = departures = None
    if population.arrivals is not None:
        arrivals = book.formula(f"{base}.arrivals", population.arrivals, (), own)
    if population.departures is not None:
        departures = book.formula(f"{base}.departures", population.departures, own)

    outputs = ["count", *states]
    outputs += [f"{kind}_{name}" for name in attributes for kind in ("mean", "total")]
    outputs += [f"{a}_to_{b}" for a, b in pairs]
    _check_outputs(book, base, outputs)
    if len(book.issues) > before or count is None:
        return None

    first = [*initial.values(), *(f for _, f in shares)]
    running = [*(f for _, _, f in changes), arrivals, departures]
    running += [f for m in moves for f in (m.formula, *(g for _, g in m.sets))]
    if arrivals is not None:
        running += first
    spec = _AgentsSpec(
        owner=owner,
        population=population,
        slots=book.slots,
        start_reads=book.reads([count, *first]),
        reads=book.reads(running),
        count=count,
        initial=[(name, initial[name]) for name in order],
        shares=[(state, f) for state, f in shares if f is not None],
        changes=changes,
        moves=moves,
        flows=len(pairs),
        arrivals=arrivals,
        departures=departures,
    )
    return GroupPlan(
        owner,
        tuple(f"{owner}_{name}" for name in outputs),
        spec.start_reads,
        spec.reads,
        lambda t0, t1, dt: _Agents(spec, t0, t1, dt),
        spec,
    )


def _check_outputs(book: _Book, base: str, outputs: list[str]) -> None:
    for name in dict.fromkeys(n for n in outputs if outputs.count(n) > 1):
        book.fail(base, f"two results would be called '{name}': rename a state, attribute or stage")


# -- processes -----------------------------------------------------------------------------


@dataclass(slots=True)
class _StagePlan:
    duration: _Formula
    patience: _Formula | None
    resource: int  # -1: none
    units: int
    routes: list[tuple[int, _Formula | None]]  # following stage (-1: exit) and share


@dataclass(slots=True)
class _ProcessSpec:
    owner: str
    process: Process
    slots: dict[str, int]
    reads: tuple[str, ...]
    arrivals: _Formula
    resources: list[_Formula]
    stages: list[_StagePlan]


class _Supply:
    """Values of one expression, one per customer.

    Without random functions the value is the same during a step. With them, values are drawn in
    blocks, because NumPy needs almost the same time for one as for many. Values that were not used
    stay valid until something that the expression reads changes.
    """

    __slots__ = ("block", "formula", "inputs", "runner", "stock", "value")

    def __init__(self, runner: _Runner, formula: _Formula) -> None:
        self.runner, self.formula = runner, formula
        self.inputs: list[Any] | None = None
        self.stock: list[float] = []
        self.value: float | None = None
        self.block = 1

    def refresh(self) -> None:
        inputs = [self.runner.model_values[slot] for slot in self.formula.slots]
        if self.formula.clock or inputs != self.inputs:
            self.inputs = inputs
            self.stock = []
            self.value = None
            self.block = max(1, self.block // 2)

    def take(self) -> float:
        """The next value, zero or positive."""
        if self.value is not None:
            return self.value
        if not self.stock:
            size = self.block if self.formula.random else 1
            drawn = self.runner.compute(self.formula, (), size)
            self.stock = np.broadcast_to(np.asarray(drawn, dtype=float), size).tolist()
            self.block = min(1024, 2 * self.block)
        value = self.stock.pop()
        if not 0 <= value < math.inf:
            self.runner.positive(self.formula, np.float64(value))
        if not self.formula.random:
            self.value = value
        return value


@dataclass(slots=True, eq=False)
class _Waiting:
    """A customer in a queue."""

    arrived: float
    stage: int
    since: float
    active: bool = True


class _Queueing(_Runner):
    def __init__(self, spec: _ProcessSpec, t0: float, t1: float, dt: float) -> None:
        super().__init__(spec.slots, t0, t1, dt)
        self.spec = spec
        stages, resources = len(spec.stages), len(spec.resources)
        self.supplies: list[_Supply] = []

        def supply(formula: _Formula) -> _Supply:
            self.supplies.append(_Supply(self, formula))
            return self.supplies[-1]

        self.durations = [supply(s.duration) for s in spec.stages]
        self.patience = [supply(s.patience) if s.patience else None for s in spec.stages]
        self.routes = [[(k, supply(f) if f else None) for k, f in s.routes] for s in spec.stages]
        self.resource = [s.resource for s in spec.stages]
        self.units = [s.units for s in spec.stages]
        # (time, 0 = end of service or 1 = end of patience, number, details). Service ends first,
        # so that a server which becomes free in time is still taken.
        self.events: list[tuple[float, int, int, Any]] = []
        self.scheduled = 0
        self.capacity = [0] * resources
        self.used = [0] * resources
        self.lines: list[deque[_Waiting]] = [deque() for _ in range(resources)]
        self.in_line = [0] * resources
        self.queue = [0] * stages
        self.busy = [0] * stages
        self.waited = [0.0] * stages
        self.waits = [0] * stages
        self.arrived = self.completed = self.abandoned = self.in_system = 0
        self.duration = 0.0
        self.unserved = spec.process.initial

    def start(self, values: Sequence[float], rng: np.random.Generator) -> tuple[float, ...]:
        self.rng = rng
        self.arrived = self.in_system = self.unserved
        if self.in_system > self.spec.process.max_in_system:
            self.too_many(float(self.t0))
        shown = self.queue if self.resource[0] >= 0 else self.busy
        shown[0] = self.unserved
        found = self.report()
        shown[0] = 0
        return found

    def too_many(self, t: float) -> NoReturn:
        raise SimulationError(
            f"processes.{self.spec.owner} has more than {self.spec.process.max_in_system:,} "
            f"customers at time {t:g} (max_in_system). Lower arrivals, add resources or patience, "
            "or raise max_in_system"
        )

    def step(self, values: Sequence[float], t: float) -> tuple[float, ...]:
        with np.errstate(all="ignore"):
            self.load(self.spec.reads, values, t)
            self.advance(float(t), float(t) + float(self.dt))
        return self.report()

    def advance(self, now: float, end: float) -> None:
        spec, events = self.spec, self.events
        for supply in self.supplies:
            supply.refresh()
        for r, formula in enumerate(spec.resources):
            # Rounded down, but 0.29 * 100 is 29 units.
            self.capacity[r] = math.floor(self.number(formula) + 1e-9)
            self.serve(r, now)
        for _ in range(self.unserved):
            self.join(0, now, now)
        self.unserved = 0

        # Given their number, the moments of a Poisson process are uniform.
        rate = self.number(spec.arrivals)
        if rate * (end - now) > MAX_ARRIVALS:
            spec.arrivals.fail(rate, now, f"more than {MAX_ARRIVALS:,} arrivals in one step")
        count = int(self.rng.poisson(rate * (end - now)))
        moments = (now + np.sort(self.rng.random(count)) * (end - now)).tolist()
        moments.append(math.inf)
        following = at_once = 0
        while True:
            arrival = moments[following]
            if events and events[0][0] <= arrival:
                if events[0][0] > end:
                    break
                moment, kind, _, details = heapq.heappop(events)
                at_once = at_once + 1 if moment <= now else 0
                if at_once > MAX_EVENTS_AT_ONCE:
                    raise SimulationError(
                        f"processes.{spec.owner} does not get past time {now:g}: customers go "
                        "round through stages without duration. Give one of them a duration"
                    )
                now = max(now, moment)  # the start of a step may differ from the last end by 1e-16
                if kind == 0:
                    stage, came = details
                    self.finish(stage, came, now)
                elif details.active:
                    self.give_up(details, now)
            elif arrival <= end:
                now = max(now, arrival)
                following += 1
                self.arrived += 1
                self.in_system += 1
                if self.in_system > spec.process.max_in_system:
                    self.too_many(now)
                self.join(0, now, now)
            else:
                break

    def schedule(self, moment: float, kind: int, details: Any) -> None:
        self.scheduled += 1  # equal times keep their order
        heapq.heappush(self.events, (moment, kind, self.scheduled, details))

    def join(self, stage: int, arrived: float, now: float) -> None:
        """Enter a stage: be served at once or wait."""
        r = self.resource[stage]
        if r < 0 or (not self.in_line[r] and self.capacity[r] - self.used[r] >= self.units[stage]):
            self.begin(stage, arrived, now, now)
            return
        waiting = _Waiting(arrived, stage, now)
        self.lines[r].append(waiting)
        self.in_line[r] += 1
        self.queue[stage] += 1
        patience = self.patience[stage]
        if patience is not None:
            self.schedule(now + patience.take(), 1, waiting)

    def begin(self, stage: int, arrived: float, since: float, now: float) -> None:
        self.waited[stage] += now - since
        self.waits[stage] += 1
        self.busy[stage] += 1
        r = self.resource[stage]
        if r >= 0:
            self.used[r] += self.units[stage]
        self.schedule(now + self.durations[stage].take(), 0, (stage, arrived))

    def serve(self, r: int, now: float) -> None:
        """Give free units to those at the front of the line."""
        line = self.lines[r]
        while line:
            waiting = line[0]
            if waiting.active:
                if self.capacity[r] - self.used[r] < self.units[waiting.stage]:
                    return
                self.leave_line(waiting)
                self.begin(waiting.stage, waiting.arrived, waiting.since, now)
            line.popleft()

    def leave_line(self, waiting: _Waiting) -> None:
        # Those who give up stay in the deque until they reach its front.
        waiting.active = False
        self.in_line[self.resource[waiting.stage]] -= 1
        self.queue[waiting.stage] -= 1

    def give_up(self, waiting: _Waiting, now: float) -> None:
        self.leave_line(waiting)
        self.waited[waiting.stage] += now - waiting.since
        self.waits[waiting.stage] += 1
        self.abandoned += 1
        self.in_system -= 1
        self.serve(self.resource[waiting.stage], now)  # the next in line may need fewer units

    def finish(self, stage: int, arrived: float, now: float) -> None:
        self.busy[stage] -= 1
        r = self.resource[stage]
        if r >= 0:
            self.used[r] -= self.units[stage]
            self.serve(r, now)
        following = self.choose(stage, now)
        if following >= 0:
            self.join(following, arrived, now)
            return
        self.completed += 1
        self.in_system -= 1
        self.duration += now - arrived

    def choose(self, stage: int, now: float) -> int:
        """The stage that follows, or -1."""
        routes = self.routes[stage]
        if routes[0][1] is None:
            return routes[0][0]
        shares = [supply.take() for _, supply in routes if supply is not None]
        total = sum(shares)
        if total <= 0:
            name = self.spec.process.stages[stage].name
            raise SimulationError(
                f"processes.{self.spec.owner}.stages.{stage}.next: all shares of '{name}' are 0 "
                f"at time {now:g}. At least one must be positive"
            )
        draw = float(self.rng.random()) * total if len(routes) > 1 else 0.0
        chosen = -1
        for (following, _), share in zip(routes, shares, strict=True):
            if share > 0:
                chosen = following
                draw -= share
                if draw < 0:
                    break
        return chosen

    def report(self) -> tuple[float, ...]:
        found: list[float] = [self.arrived, self.completed, self.abandoned, self.in_system]
        found.append(self.duration / self.completed if self.completed else 0.0)
        for i in range(len(self.queue)):
            mean = self.waited[i] / self.waits[i] if self.waits[i] else 0.0
            found += [self.queue[i], self.busy[i], mean]
        for used, capacity in zip(self.used, self.capacity, strict=True):
            found.append(min(1.0, used / capacity) if capacity else float(used > 0))
        return tuple(map(float, found))


def _plan_process(book: _Book, owner: str, process: Process) -> GroupPlan | None:
    base = f"processes.{owner}"
    before = len(book.issues)
    arrivals = book.formula(f"{base}.arrivals", process.arrivals)
    resources = [
        book.formula(f"{base}.resources.{name}", text) for name, text in process.resources.items()
    ]
    place = {stage.name: i for i, stage in enumerate(process.stages)} | {"exit": -1}
    numbers = {name: i for i, name in enumerate(process.resources)}
    stages: list[_StagePlan] = []
    formulas = [arrivals, *resources]
    for i, stage in enumerate(process.stages):
        path = f"{base}.stages.{i}"
        duration = book.formula(f"{path}.duration", stage.duration)
        patience = None
        if stage.patience is not None:
            patience = book.formula(f"{path}.patience", stage.patience)
        routes: list[tuple[int, _Formula | None]]
        if stage.next is None:
            routes = [(i + 1 if i + 1 < len(process.stages) else -1, None)]
        else:
            routes = [
                (place[name], book.formula(f"{path}.next.{name}", text))
                for name, text in stage.next.items()
            ]
            if not routes:
                book.fail(f"{path}.next", "give at least one stage, or exit")
        formulas += [duration, patience, *(f for _, f in routes)]
        if duration is not None:
            r = -1 if stage.resource is None else numbers[stage.resource]
            stages.append(_StagePlan(duration, patience, r, stage.units, routes))

    outputs = ["arrived", "completed", "abandoned", "in_system", "mean_duration"]
    outputs += [f"{s.name}_{kind}" for s in process.stages for kind in ("queue", "busy", "wait")]
    outputs += [f"{name}_use" for name in process.resources]
    _check_outputs(book, base, outputs)
    if len(book.issues) > before or arrivals is None:
        return None
    spec = _ProcessSpec(
        owner=owner,
        process=process,
        slots=book.slots,
        reads=book.reads(formulas),
        arrivals=arrivals,
        resources=[f for f in resources if f is not None],
        stages=stages,
    )
    return GroupPlan(
        owner,
        tuple(f"{owner}_{name}" for name in outputs),
        (),
        spec.reads,
        lambda t0, t1, dt: _Queueing(spec, t0, t1, dt),
        spec,
    )


def plan_groups(
    model: Model, dims_of: Mapping[str, list[str]]
) -> tuple[list[GroupPlan], list[Issue]]:
    """Check all populations and processes of a flat model.

    Returns the plans in the order of ``Model.hybrid_outputs`` and every problem found. Groups with
    problems have no plan.
    """
    issues: list[Issue] = []
    plans = [
        *(_plan_agents(_Book(model, dims_of, issues), k, v) for k, v in model.agents.items()),
        *(_plan_process(_Book(model, dims_of, issues), k, v) for k, v in model.processes.items()),
    ]
    return [plan for plan in plans if plan is not None], issues
