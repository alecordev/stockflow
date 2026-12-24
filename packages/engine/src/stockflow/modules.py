"""Expand modules, rules and dates into ordinary variables and numbers.

A template used by a module becomes variables with a prefix. A rule becomes a variable that says
whether it is active, and one for the value in force of each constant that it sets.
Also turns references with a dot (``upper.water``, ``clinic.queue``) into ids (``upper_water``), so
the rest of the engine only knows one flat set of names.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .dates import parse_date, replace_dates, to_time
from .errors import Issue, ModelError
from .expressions import RESERVED
from .schema import Constant, Lookup, Model, Module, Stock, Template, Variable

_TOKEN = re.compile(
    r"(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
    r"|(?P<name>[^\W\d]\w*(?:\s*\.\s*[^\W\d]\w*)*)"
    r"|(?P<bracket>[\[\]])"
)
#: Characters that all modules together may expand to.
MAX_TEXT = 10_000_000
_SECTIONS = ("constants", "stocks", "flows", "auxiliaries", "lookups")
#: Sections with expressions.
_WRITTEN = (
    "stocks", "flows", "auxiliaries", "agents", "processes", "tests", "rules", "templates",
    "modules",
)  # fmt: skip
_WORDS = {"and", "or", "not", "if", "else"}


def rename(text: str, change: Callable[[str], str]) -> str:
    """Apply ``change`` to every variable or function name; the rest of the text stays as it is.

    Names inside ``[...]`` are dimensions and elements, not variables, and are left alone.
    """
    depth = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal depth
        found = match.group()
        if match.lastgroup == "bracket":
            depth += 1 if found == "[" else -1
        elif match.lastgroup == "name" and not depth and found not in _WORDS:
            return change(re.sub(r"\s+", "", found))
        return found

    return _TOKEN.sub(replace, text)


def flatten(model: Model) -> Model:
    """A model without templates, modules, rules and dates. Raises :class:`ModelError`."""
    model = _without_dates(model)
    owners = {*model.modules, *model.agents, *model.processes, *model.rules}
    dotted = any("." in text for text in _texts(model))
    if not (model.templates or model.modules or dotted):
        return _without_rules(model)
    issues: list[Issue] = []

    def outside(path: str) -> Callable[[str], str]:
        def change(name: str) -> str:
            owner, dot, _ = name.partition(".")
            if dot and owner not in owners:
                message = f"'{owner}' in '{name}' is not a module, a population or a process"
                if (issue := Issue(path, message)) not in issues:
                    issues.append(issue)
            return name.replace(".", "_")

        return change

    flat = _rewrite(model, outside)
    sections: dict[str, dict[str, Any]] = {s: dict(getattr(flat, s)) for s in _SECTIONS}
    taken = set(model.variables()) | set(model.dimensions)
    lengths = {name: len(item.model_dump_json()) for name, item in model.templates.items()}
    total = 0
    for name, module in model.modules.items():
        path = f"modules.{name}"
        total += lengths.get(module.use, 0)
        if total > MAX_TEXT:
            raise ModelError([*issues, Issue(path, "the modules expand to too much text")])
        template = model.templates.get(module.use)
        if template is None:
            issues.append(Issue(f"{path}.use", f"unknown template '{module.use}'"))
            continue
        if name in taken:
            issues.append(Issue(path, f"'{name}' is already used"))
        _check_use(path, module, template, issues)
        for section, items in _instance(name, module, template, outside(path)).items():
            for identifier, item in items.items():
                if identifier in taken:
                    issues.append(Issue(path, f"it would define '{identifier}' a second time"))
                taken.add(identifier)
                sections[section][identifier] = item
    if issues:
        raise ModelError(issues)
    return _without_rules(flat.model_copy(update={**sections, "modules": {}, "templates": {}}))


def _without_dates(model: Model) -> Model:
    """Dates become model times: in data, in cutoffs, and as ``date(2024, 3, 15)`` in equations."""
    time, issues = model.time, []

    def number(path: str, moment: float | str) -> float:
        if not isinstance(moment, str):
            return moment
        if time.origin is None:
            message = "dates need time.origin, the date at time 0"
            if (issue := Issue(path, message)) not in issues:
                issues.append(issue)
            return 0.0
        return to_time(parse_date(moment), time.origin, time.unit)

    def text(path: str, value: str) -> str:
        try:
            return replace_dates(value, time.origin, time.unit)
        except ValueError as error:
            issues.append(Issue(path, str(error)))
            return value

    update: dict[str, Any] = {}
    if any(isinstance(t, str) for d in model.data.values() for t in d.times):
        update["data"] = {
            name: d.model_copy(update={"times": [number(f"data.{name}", t) for t in d.times]})
            for name, d in model.data.items()
        }
    if any(isinstance(c, str) for f in model.forecasts.values() for c in f.cutoffs):
        update["forecasts"] = {
            name: f.model_copy(
                update={"cutoffs": [number(f"forecasts.{name}", c) for c in f.cutoffs]}
            )
            for name, f in model.forecasts.items()
        }
    if any("date" in t for t in _texts(model)):
        update |= {s: getattr(_map_texts(model, text), s) for s in _WRITTEN}
    if issues:
        raise ModelError(issues)
    return model.model_copy(update=update) if update else model


def _map_texts(model: Model, change: Callable[[str, str], str]) -> Model:
    """Change whole expressions; :func:`rename` changes names inside them."""
    written = model.model_dump(include=set(_WRITTEN), by_alias=True)

    def visit(path: str, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: visit(path, v) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(path, v) for v in value]
        return change(path, value) if isinstance(value, str) and "date" in value else value

    changed = {
        section: {name: visit(f"{section}.{name}", item) for name, item in items.items()}
        for section, items in written.items()
    }
    rest = model.model_dump(by_alias=True, exclude=set(_WRITTEN))
    return Model.model_validate({**rest, **changed})


_AGENT_NAMES = {"index", "time_in_state", "neighbors"}


def _without_rules(model: Model) -> Model:
    """Write each rule as ordinary variables, and use the values in force everywhere."""
    if not model.rules:
        return model
    issues: list[Issue] = []
    taken = {*model.variables(), *model.dimensions}
    targets: dict[str, list[str]] = {}
    for name, rule in model.rules.items():
        if name in RESERVED or name in taken:
            issues.append(Issue(f"rules.{name}", f"'{name}' is already used"))
        for target in rule.set:
            constant = model.constants.get(target)
            if constant is None or constant.dims:
                message = f"'{target}' is not a constant without dimensions"
                issues.append(Issue(f"rules.{name}.set", message))
            targets.setdefault(target, []).append(name)
    created = [f"{n}_active" for n in model.rules] + [f"{t}_in_force" for t in targets]
    for name in created:
        if name in taken:
            issues.append(Issue("rules", f"the rules would define '{name}' a second time"))
    if issues:
        raise ModelError(issues)

    def in_force(path: str) -> Callable[[str], str]:
        own: set[str] = set()
        section, _, owner = path.partition(".")
        if section == "agents":  # names of an agent hide those of the model
            group = model.agents[owner]
            states = {f"{p}_{s}" for p in ("in", "neighbors") for s in group.states}
            own = _AGENT_NAMES | set(group.attributes) | states
        return lambda name: f"{name}_in_force" if name in targets and name not in own else name

    changed = _rewrite(model, in_force)
    # Before the run starts no rule is active.
    stocks = {
        name: stock.model_copy(update={"initial": model.stocks[name].initial})
        for name, stock in changed.stocks.items()
    }
    change = in_force("")
    auxiliaries = dict(changed.auxiliaries)
    for name, rule in model.rules.items():
        when = rename(rule.when, change)
        until = f"not ({when})" if rule.until is None else rename(rule.until, change)
        auxiliaries[f"{name}_active"] = Variable(
            equation=f"latch({when}, {until}, {rename(rule.at_least, change)})",
            label=f"{rule.label or name.replace('_', ' ')}: active",
            unit="dimensionless",
            doc=rule.doc,
        )
    for target, rules in targets.items():
        equation = target
        for name in rules:  # a later rule goes before an earlier one
            value = rename(
                model.rules[name].set[target],
                lambda n, own=target: n if n == own else change(n),  # type: ignore[misc]
            )
            equation = f"(({value}) if {name}_active > 0 else {equation})"
        constant = model.constants[target]
        auxiliaries[f"{target}_in_force"] = Variable(
            equation=equation,
            label=f"{constant.label or target.replace('_', ' ')} in force",
            unit=constant.unit,
            doc=constant.doc,
        )
    return changed.model_copy(update={"stocks": stocks, "auxiliaries": auxiliaries, "rules": {}})


def _check_use(path: str, module: Module, template: Template, issues: list[Issue]) -> None:
    for missing in [i for i in template.inputs if i not in module.inputs]:
        issues.append(Issue(f"{path}.inputs", f"the template needs the input '{missing}'"))
    for extra in module.inputs.keys() - set(template.inputs):
        issues.append(Issue(f"{path}.inputs", f"the template has no input '{extra}'"))
    for target in module.set:
        constant = template.constants.get(target)
        if constant is None or constant.dims:
            message = f"'{target}' is not a constant (without dimensions) of the template"
            issues.append(Issue(f"{path}.set", message))
    names = [*template.inputs, *(n for s in _SECTIONS for n in getattr(template, s))]
    for name in dict.fromkeys(names):
        if names.count(name) > 1 or name in RESERVED:
            message = f"'{name}' is reserved or defined twice in the template"
            issues.append(Issue(f"templates.{module.use}", message))


def _instance(
    prefix: str, module: Module, template: Template, outside: Callable[[str], str]
) -> dict[str, dict[str, Any]]:
    local = {*template.inputs, *(n for s in _SECTIONS for n in getattr(template, s))}
    title = module.label or prefix.replace("_", " ")

    def inside(name: str) -> str:
        return f"{prefix}_{name}" if name in local else outside(name)

    def label(name: str, own: str) -> dict[str, str]:
        return {"label": f"{title}: {own or name.replace('_', ' ')}"}

    found: dict[str, dict[str, Any]] = {section: {} for section in _SECTIONS}
    for name in template.inputs:
        if name in module.inputs:
            text = rename(module.inputs[name], outside)
            found["auxiliaries"][inside(name)] = Variable(equation=text, **label(name, ""))
    for section in _SECTIONS:
        for name, item in getattr(template, section).items():
            update: dict[str, Any] = label(name, item.label)
            match item:
                case Constant() if name in module.set:
                    update["value"] = module.set[name]
                case Variable():
                    update["equation"] = rename(item.equation, inside)
                case Stock():
                    update |= _stock(item, inside)
                case Constant() | Lookup():
                    pass
            found[section][inside(name)] = item.model_copy(update=update)
    return found


def _optional(text: str | None, change: Callable[[str], str]) -> str | None:
    return None if text is None else rename(text, change)


def _stock(stock: Stock, change: Callable[[str], str]) -> dict[str, Any]:
    return {
        "initial": rename(stock.initial, change),
        "net_flow": _optional(stock.net_flow, change),
        "noise": _optional(stock.noise, change),
        "inflows": [change(f) for f in stock.inflows],
        "outflows": [change(f) for f in stock.outflows],
    }


def _expressions(value: Any, change: Callable[[str], str]) -> Any:
    """Rename in every expression of an agent or process definition."""
    if isinstance(value, dict):
        return {k: _expressions(v, change) for k, v in value.items()}
    return rename(value, change) if isinstance(value, str) else value


def _rewrite(model: Model, outside: Callable[[str], Callable[[str], str]]) -> Model:
    update: dict[str, Any] = {}
    for section in ("flows", "auxiliaries"):
        update[section] = {
            name: item.model_copy(
                update={"equation": rename(item.equation, outside(f"{section}.{name}"))}
            )
            for name, item in getattr(model, section).items()
        }
    update["stocks"] = {
        name: stock.model_copy(update=_stock(stock, outside(f"stocks.{name}")))
        for name, stock in model.stocks.items()
    }
    update["tests"] = {
        name: test.model_copy(update={"check": rename(test.check, outside(f"tests.{name}"))})
        for name, test in model.tests.items()
    }
    update["rules"] = {
        name: rule.model_copy(
            update={
                "when": rename(rule.when, outside(f"rules.{name}")),
                "until": _optional(rule.until, outside(f"rules.{name}")),
                "at_least": rename(rule.at_least, outside(f"rules.{name}")),
                "set": _expressions(rule.set, outside(f"rules.{name}")),
            }
        )
        for name, rule in model.rules.items()
    }
    agents = {}
    for name, group in model.agents.items():
        change = outside(f"agents.{name}")
        shares = group.initial_state
        agents[name] = group.model_copy(
            update={
                "count": rename(group.count, change),
                "arrivals": _optional(group.arrivals, change),
                "departures": _optional(group.departures, change),
                "initial_state": _expressions(shares, change)
                if isinstance(shares, dict)
                else shares,
                "attributes": {
                    key: a.model_copy(
                        update={
                            "initial": rename(a.initial, change),
                            "rate": _optional(a.rate, change),
                            "next": _optional(a.next, change),
                        }
                    )
                    for key, a in group.attributes.items()
                },
                "transitions": [
                    t.model_copy(
                        update={
                            "rate": _optional(t.rate, change),
                            "when": _optional(t.when, change),
                            "after": _optional(t.after, change),
                            "set": _expressions(t.set, change),
                        }
                    )
                    for t in group.transitions
                ],
            }
        )
    processes = {}
    for name, process in model.processes.items():
        change = outside(f"processes.{name}")
        processes[name] = process.model_copy(
            update={
                "arrivals": rename(process.arrivals, change),
                "resources": _expressions(process.resources, change),
                "stages": [
                    s.model_copy(
                        update={
                            "duration": rename(s.duration, change),
                            "patience": _optional(s.patience, change),
                            "next": _expressions(s.next, change),
                        }
                    )
                    for s in process.stages
                ],
            }
        )
    return model.model_copy(update={**update, "agents": agents, "processes": processes})


def _texts(model: Model) -> list[str]:
    found: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(model.model_dump(include=set(_WRITTEN)))
    return found
