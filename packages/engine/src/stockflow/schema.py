"""The model document: typed structure and structural validation."""

from __future__ import annotations

import itertools
import keyword
import math
import re
from typing import Annotated, Any, Literal, Self

import numpy as np
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from .dates import as_text, calendar_unit, parse_date

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
MAX_STEPS = 2_000_000

Method = Literal["euler", "heun", "rk4", "rk45", "stiff"]
Interpolation = Literal["linear", "hold", "extrapolate"]


def _identifier(name: str) -> str:
    if not IDENTIFIER.match(name):
        raise ValueError(f"'{name}' is not a valid name: use letters, digits and underscores")
    if keyword.iskeyword(name):
        raise ValueError(f"'{name}' is a reserved word")
    return name


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    return value


def _expression(value: Any) -> Any:
    """Allow ``initial: 100`` as well as ``initial: "2 * target"``."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)
    return value


def _shorthand(key: str) -> Any:
    def expand(value: Any) -> Any:
        return {key: value} if isinstance(value, (int, float, str, list)) else value

    return BeforeValidator(expand)


def _reference(name: str) -> str:
    """The id of ``clinic.queue``, an output of a module, population or process."""
    return name.replace(".", "_")


def _date_text(value: str) -> str:
    try:
        parse_date(value)
    except ValueError as error:
        raise ValueError(f"'{value}' is not a date such as 2024-03-01: {error}") from error
    return value


Name = Annotated[str, AfterValidator(_identifier)]
Reference = Annotated[str, AfterValidator(_reference)]
FlowName = Annotated[str, AfterValidator(_reference), AfterValidator(_identifier)]
Finite = Annotated[float, AfterValidator(_finite)]
Expression = Annotated[str, BeforeValidator(_expression), Field(min_length=1, max_length=10_000)]


DateText = Annotated[str, BeforeValidator(as_text), AfterValidator(_date_text)]
#: A model time, or a date when the model has a ``time.origin``.
Moment = Finite | DateText


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TimeSpec(Strict):
    start: Finite = 0
    stop: Finite = 100
    step: Annotated[Finite, Field(gt=0)] = 1
    save_step: Annotated[Finite, Field(gt=0)] | None = None
    unit: str = ""
    method: Method = "euler"
    #: The calendar date at time 0. Needs a unit from second to year.
    origin: DateText | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.origin is not None and calendar_unit(self.unit) is None:
            raise ValueError("origin needs a unit of the calendar: second, minute, ..., year")
        if self.stop <= self.start:
            raise ValueError("stop must be greater than start")
        if (self.stop - self.start) / self.step > MAX_STEPS:
            raise ValueError(f"more than {MAX_STEPS:,} steps: increase step or shorten the run")
        if abs(self.steps * self.step - (self.stop - self.start)) > 1e-6 * self.step * self.steps:
            raise ValueError("stop - start must be a multiple of step")
        if self.save_step is not None:
            ratio = self.save_step / self.step
            if round(ratio) < 1 or abs(ratio - round(ratio)) > 1e-6 * ratio:
                raise ValueError("save_step must be a multiple of step")
        return self

    @property
    def steps(self) -> int:
        return round((self.stop - self.start) / self.step)

    @property
    def save_every(self) -> int:
        return 1 if self.save_step is None else round(self.save_step / self.step)

    @property
    def saved_times(self) -> np.ndarray:
        """Times of the saved values, to the last bit those of the simulation."""
        return (
            self.start + np.arange(self.steps // self.save_every + 1) * self.save_every * self.step
        )


class Described(Strict):
    label: str = ""
    unit: str = ""
    doc: str = ""


class ArrayVariable(Described):
    dims: list[Name] = []


ConstantValue = Finite | list[Any] | dict[str, Any]


class Constant(ArrayVariable):
    value: ConstantValue
    range: Annotated[list[Finite], Field(min_length=2, max_length=3)] | None = None


class Variable(ArrayVariable):
    equation: Expression


class Stock(ArrayVariable):
    initial: Expression = "0"
    inflows: list[FlowName] = []
    outflows: list[FlowName] = []
    net_flow: Expression | None = None
    non_negative: bool = False
    #: Random disturbance per square root of time: dx = flows dt + noise dW (Ito).
    noise: Expression | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.net_flow is not None and (self.inflows or self.outflows):
            raise ValueError("use either net_flow or inflows/outflows, not both")
        if self.net_flow is not None and self.non_negative:
            raise ValueError("non_negative needs named outflows, not net_flow")
        flows = self.inflows + self.outflows
        if len(set(flows)) != len(flows):
            raise ValueError("a flow is listed more than once")
        return self


Point = Annotated[list[Finite], Field(min_length=2, max_length=2)]


class Lookup(Described):
    points: Annotated[list[Point], Field(min_length=1)]
    mode: Interpolation = "linear"

    @model_validator(mode="after")
    def _check(self) -> Self:
        xs = [p[0] for p in self.points]
        if any(b < a for a, b in itertools.pairwise(xs)):
            raise ValueError("x values must be in increasing order")
        return self


class DataSeries(Described):
    times: Annotated[list[Finite] | list[DateText], Field(min_length=1)]
    values: list[Finite]
    mode: Interpolation = "linear"

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(self.times) != len(self.values):
            raise ValueError("times and values must have the same length")
        moments: list[Any] = [parse_date(t) if isinstance(t, str) else t for t in self.times]
        if any(b <= a for a, b in itertools.pairwise(moments)):
            raise ValueError("times must be strictly increasing")
        return self

    @property
    def numbers(self) -> list[float]:
        """The times of a series whose dates were already turned into numbers."""
        return [float(t) for t in self.times]


class Scenario(Strict):
    title: str = ""
    description: str = ""
    set: dict[Reference, Finite] = {}


class Chart(Strict):
    title: str
    kind: Literal["line", "area", "stacked", "phase"] = "line"
    x: Reference = "time"
    y: Annotated[list[Reference], Field(min_length=1)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.kind == "phase") == (self.x == "time"):
            raise ValueError("phase charts need x to be a variable; other charts use time")
        return self


class Uniform(Strict):
    distribution: Literal["uniform"] = "uniform"
    min: Finite
    max: Finite

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.max <= self.min:
            raise ValueError("max must be greater than min")
        return self


class Normal(Strict):
    distribution: Literal["normal"]
    mean: Finite
    sd: Annotated[Finite, Field(gt=0)]
    min: Finite | None = None
    max: Finite | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.min is not None and self.max is not None and self.max <= self.min:
            raise ValueError("max must be greater than min")
        return self


class LogNormal(Strict):
    distribution: Literal["lognormal"]
    mean: Finite
    sd: Annotated[Finite, Field(gt=0)]


class Triangular(Strict):
    distribution: Literal["triangular"]
    min: Finite
    mode: Finite
    max: Finite

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not (self.min <= self.mode <= self.max and self.min < self.max):
            raise ValueError("needs min <= mode <= max and min < max")
        return self


def _default_distribution(value: Any) -> Any:
    if isinstance(value, dict) and "distribution" not in value:
        return {"distribution": "uniform", **value}
    return value


Distribution = Annotated[
    Annotated[Uniform | Normal | LogNormal | Triangular, Field(discriminator="distribution")],
    BeforeValidator(_default_distribution),
]


class SensitivitySpec(Strict):
    #: ``sobol`` splits the variance of each output among the parameters and their interactions.
    #: It needs about ``runs * (parameters + 2)`` simulations.
    method: Literal["monte_carlo", "sobol"] = "monte_carlo"
    runs: Annotated[int, Field(ge=2, le=20_000)] = 200
    sampling: Literal["latin_hypercube", "random"] = "latin_hypercube"
    seed: Annotated[int, Field(ge=0)] = 1
    parameters: Annotated[dict[Reference, Distribution], Field(min_length=1)]
    outputs: list[Reference] = []


Bounds = Annotated[list[Finite], Field(min_length=2, max_length=2)]
Reduction = Literal["final", "mean", "min", "max", "integral"]


class OptimizationSpec(Strict):
    goal: Literal["maximize", "minimize", "fit"]
    variable: Reference
    reduce: Reduction = "final"
    data: str | None = None
    parameters: Annotated[dict[Reference, Bounds], Field(min_length=1)]
    max_evaluations: Annotated[int, Field(ge=10, le=20_000)] = 300
    seed: Annotated[int, Field(ge=0)] = 1

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.goal == "fit") != (self.data is not None):
            raise ValueError("data is required for goal 'fit' and only used there")
        for name, (low, high) in self.parameters.items():
            if high <= low:
                raise ValueError(f"{name}: upper bound must exceed lower bound")
        return self


def _ordered(parameters: dict[str, list[float]]) -> None:
    for name, (low, high) in parameters.items():
        if high <= low:
            raise ValueError(f"{name}: upper bound must exceed lower bound")


class Observation(Strict):
    """Measurements of a variable. Without ``sd``, the measurement error is estimated too."""

    variable: Reference
    data: Name
    error: Literal["normal", "lognormal"] = "normal"
    sd: Annotated[Finite, Field(gt=0)] | None = None


class CalibrationSpec(Strict):
    """Bayesian calibration: what the data say about the parameters, given what was known before."""

    observations: Annotated[list[Observation], Field(min_length=1)]
    parameters: Annotated[dict[Reference, Distribution], Field(min_length=1)]  # priors
    samples: Annotated[int, Field(ge=200, le=50_000)] = 4000
    seed: Annotated[int, Field(ge=0)] = 1


class Objective(Strict):
    variable: Reference
    goal: Literal["maximize", "minimize"]
    reduce: Reduction = "final"
    label: str = ""


class Constraint(Strict):
    variable: Reference
    reduce: Reduction = "final"
    min: Finite | None = None
    max: Finite | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.min is None and self.max is None:
            raise ValueError("give min, max or both")
        return self


class PolicySpec(Strict):
    """Policies that trade several goals off, optionally judged over many uncertain futures."""

    objectives: Annotated[list[Objective], Field(min_length=1, max_length=4)]
    constraints: list[Constraint] = []
    parameters: Annotated[dict[Reference, Bounds], Field(min_length=1)]
    uncertain: dict[Reference, Distribution] = {}
    futures: Annotated[int, Field(ge=2, le=1000)] = 50
    measure: Literal["mean", "worst", "p10"] = "mean"  # p10: the value that 90% of futures beat
    population: Annotated[int, Field(ge=8, le=400)] = 40
    generations: Annotated[int, Field(ge=1, le=500)] = 40
    seed: Annotated[int, Field(ge=0)] = 1

    @model_validator(mode="after")
    def _check(self) -> Self:
        _ordered(self.parameters)
        if shared := self.parameters.keys() & self.uncertain.keys():
            raise ValueError(f"both chosen and uncertain: {', '.join(sorted(shared))}")
        return self


class ModelTest(Strict):
    """A statement that must hold at every saved time, possibly under changed conditions."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = ""
    check: Expression
    scenario: str | None = None
    set: dict[Reference, Finite] = {}
    from_: Finite | None = Field(default=None, alias="from")
    to: Finite | None = None


class ForecastSpec(Strict):
    """Would the model have predicted the data? Calibrate on the early part, score the rest."""

    title: str = ""
    calibration: str  # one of the model's calibrations: its data, parameters and priors
    #: Moments up to which the data are used, each a separate check.
    cutoffs: Annotated[list[Moment], Field(min_length=1, max_length=20)]
    horizon: Annotated[Finite, Field(gt=0)] | None = None  # default: to the end of the run


class DiscoverySpec(Strict):
    """Which combinations of conditions lead to an outcome, such as the failure of a policy."""

    title: str = ""
    #: A future is of interest when this holds.
    outcome: Constraint
    parameters: Annotated[dict[Reference, Distribution], Field(min_length=1)]
    set: dict[Reference, Finite] = {}  # the policy under test
    runs: Annotated[int, Field(ge=50, le=20_000)] = 1000
    seed: Annotated[int, Field(ge=0)] = 1

    @model_validator(mode="after")
    def _check(self) -> Self:
        if shared := self.parameters.keys() & self.set.keys():
            raise ValueError(f"both fixed and uncertain: {', '.join(sorted(shared))}")
        return self


class InformationSpec(Strict):
    """What knowing an uncertain constant would be worth for a choice between scenarios."""

    title: str = ""
    options: Annotated[list[str], Field(min_length=2, max_length=10)]  # scenarios, also "base"
    objective: Objective
    uncertain: Annotated[dict[Reference, Distribution], Field(min_length=1)]
    runs: Annotated[int, Field(ge=100, le=20_000)] = 2000
    seed: Annotated[int, Field(ge=0)] = 1

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(set(self.options)) != len(self.options):
            raise ValueError("an option is listed twice")
        return self


# -- rules and presentation ----------------------------------------------------------------


class Rule(Described):
    """An adaptive policy: while it is active, some constants have other values.

    Conditions are looked at once per step and act from the next one. ``until`` ends the rule; by
    default it ends when ``when`` no longer holds. ``at_least`` is the shortest time it stays on.
    """

    when: Expression
    until: Expression | None = None
    at_least: Expression = "0"
    set: Annotated[dict[Reference, Expression], Field(min_length=1)]


class Map(Strict):
    """A map of an array: one place or shape for each element of a dimension."""

    title: str = ""
    dimension: Name
    #: Position of each element: longitude and latitude, or any plane coordinates.
    places: Annotated[dict[Name, Point], Field(min_length=1)]
    shapes: dict[Name, list[Annotated[list[Point], Field(min_length=3)]]] = {}  # outlines (rings)
    coordinates: Literal["geographic", "plane"] = "geographic"
    color: Reference  # a variable with this dimension
    size: Reference | None = None  # the same, shown as the area of circles
    flows: Reference | None = None  # dimensions [from, to], both with places as elements


class Dashboard(Strict):
    """What the play page shows. ``charts`` are variables, or positions in the list of charts."""

    title: str = ""
    charts: list[str] = []
    numbers: list[Reference] = []
    decisions: list[Reference] = []  # constants
    every: Annotated[Finite, Field(gt=0)] | None = None  # length of a turn


# -- modules -------------------------------------------------------------------------------


class Template(Strict):
    """A reusable part. ``inputs`` are names that every use must supply."""

    doc: str = ""
    inputs: list[Name] = []
    constants: dict[Name, Annotated[Constant, _shorthand("value")]] = {}
    stocks: dict[Name, Stock] = {}
    flows: dict[Name, Annotated[Variable, _shorthand("equation")]] = {}
    auxiliaries: dict[Name, Annotated[Variable, _shorthand("equation")]] = {}
    lookups: dict[Name, Annotated[Lookup, _shorthand("points")]] = {}


class Module(Strict):
    """One use of a template. Its variable ``x`` is written ``module.x`` elsewhere."""

    use: Name
    label: str = ""
    inputs: dict[Name, Expression] = {}
    set: dict[Name, Finite] = {}


# -- agents and processes ------------------------------------------------------------------


class Attribute(Described):
    """A number that each agent has. ``rate`` changes it continuously, ``next`` once per step."""

    initial: Expression = "0"
    rate: Expression | None = None
    next: Expression | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.rate is not None and self.next is not None:
            raise ValueError("use either rate or next, not both")
        return self


class Transition(Strict):
    """A change of state: at a ``rate``, ``when`` a condition holds, or ``after`` a time."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: Name = Field(alias="from")
    to: Name
    rate: Expression | None = None
    when: Expression | None = None
    after: Expression | None = None
    set: dict[Name, Expression] = {}

    @model_validator(mode="after")
    def _check(self) -> Self:
        if sum(v is not None for v in (self.rate, self.when, self.after)) != 1:
            raise ValueError("give exactly one of rate, when, after")
        return self


class Network(Strict):
    kind: Literal["random", "small_world", "scale_free"] = "random"
    degree: Annotated[int, Field(ge=1, le=1000)] = 6
    rewiring: Annotated[Finite, Field(ge=0, le=1)] = 0.1  # small_world only


class Population(Described):
    """Individuals simulated one by one."""

    count: Expression = "100"
    max_count: Annotated[int, Field(ge=1, le=1_000_000)] = 100_000
    attributes: dict[Name, Annotated[Attribute, _shorthand("initial")]] = {}
    states: list[Name] = []
    #: One state, or the share of agents that starts in each.
    initial_state: Name | dict[Name, Expression] | None = None
    transitions: list[Transition] = []
    arrivals: Expression | None = None  # new agents per unit of time
    departures: Expression | None = None  # rate per agent and unit of time
    network: Network | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(set(self.states)) != len(self.states):
            raise ValueError("a state is listed more than once")
        start = self.initial_state
        used = [start] if isinstance(start, str) else list(start or [])
        used += [s for t in self.transitions for s in (t.from_, t.to)]
        if unknown := sorted(set(used) - set(self.states)):
            raise ValueError(f"unknown state: {', '.join(unknown)}")
        targets = {a for t in self.transitions for a in t.set}
        if unknown := sorted(targets - self.attributes.keys()):
            raise ValueError(f"unknown attribute: {', '.join(unknown)}")
        if self.network is not None and (self.arrivals or self.departures):
            raise ValueError(
                "a network needs a fixed set of agents: remove arrivals and departures"
            )
        return self


class Stage(Strict):
    """One activity: wait for the resource, hold it for ``duration``, go on."""

    name: Name
    duration: Expression
    resource: Name | None = None
    units: Annotated[int, Field(ge=1)] = 1
    patience: Expression | None = None  # longest wait before giving up
    #: Shares by following stage; ``exit`` leaves. Default: the next in the list.
    next: dict[Name, Expression] | None = None


class Process(Described):
    """Discrete events: customers arrive, queue for resources and are served."""

    arrivals: Expression  # customers per unit of time, at random moments
    initial: Annotated[int, Field(ge=0, le=100_000)] = 0
    resources: dict[Name, Expression] = {}  # available units; may change during the run
    stages: Annotated[list[Stage], Field(min_length=1)]
    max_in_system: Annotated[int, Field(ge=1, le=1_000_000)] = 100_000

    @model_validator(mode="after")
    def _check(self) -> Self:
        names = [s.name for s in self.stages]
        if len(set(names)) != len(names) or "exit" in names:
            raise ValueError("stage names must differ from each other and from 'exit'")
        for stage in self.stages:
            if stage.resource is not None and stage.resource not in self.resources:
                raise ValueError(f"unknown resource '{stage.resource}'")
            if unknown := sorted((stage.next or {}).keys() - {*names, "exit"}):
                raise ValueError(f"unknown stage: {', '.join(unknown)}")
        return self


class Model(Strict):
    """A complete model document (format version 1)."""

    version: Literal[1] = 1
    name: str
    title: str = ""
    description: str = ""
    tags: list[str] = []
    time: TimeSpec = TimeSpec()
    seed: Annotated[int, Field(ge=0)] = 1
    dimensions: dict[Name, Annotated[list[Name], Field(min_length=1)]] = {}
    constants: dict[Name, Annotated[Constant, _shorthand("value")]] = {}
    stocks: dict[Name, Stock] = {}
    flows: dict[Name, Annotated[Variable, _shorthand("equation")]] = {}
    auxiliaries: dict[Name, Annotated[Variable, _shorthand("equation")]] = {}
    lookups: dict[Name, Annotated[Lookup, _shorthand("points")]] = {}
    data: dict[Name, DataSeries] = {}
    scenarios: dict[str, Scenario] = {}
    charts: list[Chart] = []
    sensitivity: dict[str, SensitivitySpec] = {}
    optimization: dict[str, OptimizationSpec] = {}
    calibration: dict[str, CalibrationSpec] = {}
    policies: dict[str, PolicySpec] = {}
    tests: dict[str, Annotated[ModelTest, _shorthand("check")]] = {}
    templates: dict[Name, Template] = {}
    modules: dict[Name, Module] = {}
    agents: dict[Name, Population] = {}
    processes: dict[Name, Process] = {}
    forecasts: dict[str, ForecastSpec] = {}
    discovery: dict[str, DiscoverySpec] = {}
    information: dict[str, InformationSpec] = {}
    rules: dict[Name, Rule] = {}
    maps: dict[str, Map] = {}
    dashboards: dict[str, Dashboard] = {}
    layout: dict[Reference, Bounds] = {}

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not SLUG.match(self.name):
            raise ValueError("name must be a slug such as 'predator-prey'")
        if "base" in self.scenarios or "custom" in self.scenarios:
            raise ValueError("scenario names 'base' and 'custom' are reserved")
        return self

    @property
    def display_title(self) -> str:
        return self.title or self.name.replace("-", " ").capitalize()

    def variables(self) -> dict[str, tuple[str, Described]]:
        """Every named object as ``name -> (kind, definition)``."""
        sections: list[tuple[str, dict[str, Any]]] = [
            ("stock", self.stocks),
            ("flow", self.flows),
            ("auxiliary", self.auxiliaries),
            ("constant", self.constants),
            ("lookup", self.lookups),
            ("data", self.data),
        ]
        found = {name: (kind, item) for kind, items in sections for name, item in items.items()}
        return {**found, **self.hybrid_outputs()}

    def hybrid_outputs(self) -> dict[str, tuple[str, Described]]:
        """What populations and processes report, as ``id -> (kind, description)``.

        The order of the ids of one population or process is the order of the values that its
        simulator returns.
        """
        found: dict[str, tuple[str, Described]] = {}

        def add(kind: str, owner: str, item: Described, name: str, text: str, unit: str) -> None:
            label = f"{item.label or owner.replace('_', ' ')}: {text}"
            found[f"{owner}_{name}"] = (kind, Described(label=label, unit=unit))

        per_time = f"1/{self.time.unit}" if self.time.unit else ""
        for owner, group in self.agents.items():
            add("agent", owner, group, "count", "number", group.unit)
            for state in group.states:
                add("agent", owner, group, state, state.replace("_", " "), group.unit)
            for name, attribute in group.attributes.items():
                text = attribute.label or name.replace("_", " ")
                add("agent", owner, group, f"mean_{name}", f"mean {text}", attribute.unit)
                add("agent", owner, group, f"total_{name}", f"total {text}", attribute.unit)
            for move in dict.fromkeys((t.from_, t.to) for t in group.transitions):
                text = f"{move[0]} to {move[1]}".replace("_", " ")
                add("agent", owner, group, f"{move[0]}_to_{move[1]}", text, per_time)
        for owner, process in self.processes.items():
            unit = process.unit
            for name in ("arrived", "completed", "abandoned", "in_system"):
                add("process", owner, process, name, name.replace("_", " "), unit)
            add("process", owner, process, "mean_duration", "mean duration", self.time.unit)
            for stage in process.stages:
                text = stage.name.replace("_", " ")
                add("process", owner, process, f"{stage.name}_queue", f"{text} queue", unit)
                add("process", owner, process, f"{stage.name}_busy", f"{text} in service", unit)
                add(
                    "process",
                    owner,
                    process,
                    f"{stage.name}_wait",
                    f"{text} mean wait",
                    self.time.unit,
                )
            for name in process.resources:
                text = f"{name.replace('_', ' ')} use"
                add("process", owner, process, f"{name}_use", text, "dimensionless")
        return found
