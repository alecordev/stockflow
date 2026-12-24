"""Dimensional consistency checks (Vensim's "Units Check"). Findings are warnings."""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass

from .errors import Issue
from .expressions import function_name, parse
from .modules import flatten
from .schema import Model

_TOKEN = re.compile(r"\s*(?:(\*\*|[*/()^])|(\d+(?:\.\d+)?)|([^\W\d][^*/()^]*|\$|%))")
_DIMENSIONLESS = {"dimensionless", "dmnl", "fraction", "percent", "%", "unitless", "index"}
_SAME_AS_FIRST = {"abs", "smooth", "smooth3", "smooth_i", "smooth3_i", "smooth_n", "delay1",
                  "delay1_i", "delay3", "delay3_i", "delay_n", "delay_fixed", "initial",
                  "active_initial", "integer", "floor", "step", "forecast", "sum", "vmin", "vmax",
                  "random_uniform", "random_normal", "random_exponential", "mod",
                  "quantum"}  # fmt: skip
_PURE = {"exp", "ln", "log10", "sin", "cos", "tan", "arcsin", "arccos", "arctan"}

Dimension = Counter[str]


@dataclass(frozen=True, slots=True)
class Unit:
    powers: tuple[tuple[str, float], ...]
    literal: bool = False  # a bare number, compatible with anything when added

    @staticmethod
    def of(powers: dict[str, float], literal: bool = False) -> Unit:
        return Unit(tuple(sorted((k, v) for k, v in powers.items() if v)), literal)

    def combine(self, other: Unit, sign: int) -> Unit:
        powers = dict(self.powers)
        for name, power in other.powers:
            powers[name] = powers.get(name, 0) + sign * power
        return Unit.of(powers, self.literal and other.literal)

    def __str__(self) -> str:
        def show(items: list[tuple[str, float]]) -> str:
            return "*".join(n if p == 1 else f"{n}^{p:g}" for n, p in items)

        top = [(n, p) for n, p in self.powers if p > 0]
        bottom = [(n, -p) for n, p in self.powers if p < 0]
        if not bottom:
            return show(top) or "dimensionless"
        below = show(bottom) if len(bottom) == 1 else f"({show(bottom)})"
        return f"{show(top) or '1'}/{below}"


def _singular(name: str) -> str:
    name = " ".join(name.lower().split())
    if name.endswith("ies") and len(name) > 4:
        return name[:-3] + "y"
    return name[:-1] if len(name) > 3 and name.endswith("s") and not name.endswith("ss") else name


def parse_unit(text: str) -> Unit | None:
    """Read units such as ``widgets/(week*week)``; None when empty or not understood."""
    if not text.strip():
        return None
    tokens: list[str] = []
    position = 0
    while position < len(text.rstrip()):
        match = _TOKEN.match(text, position)
        if match is None:
            return None
        symbol, number, name = match.groups()
        tokens.append(symbol or number or _singular(name))
        position = match.end()
    tokens = ["^" if token == "**" else token for token in tokens]

    def product() -> Unit:
        unit = factor()
        while tokens and tokens[0] in "*/":
            sign = 1 if tokens.pop(0) == "*" else -1
            unit = unit.combine(factor(), sign)
        return unit

    def factor() -> Unit:
        token = tokens.pop(0)
        if token == "(":
            unit = product()
            if tokens.pop(0) != ")":
                raise ValueError
        elif token in ("*", "/", ")", "^"):
            raise ValueError
        elif token in _DIMENSIONLESS or token[0].isdigit():
            unit = Unit(())
        else:
            unit = Unit(((token, 1.0),))
        if tokens and tokens[0] == "^":
            tokens.pop(0)
            power = float(tokens.pop(0))
            unit = Unit.of({n: p * power for n, p in unit.powers})
        return unit

    try:
        unit = product()
    except (ValueError, IndexError):
        return None
    return None if tokens else unit


def check_units(model: Model) -> list[Issue]:
    """Compare declared units with the units each equation produces."""
    model = flatten(model)
    declared = {name: parse_unit(item.unit) for name, (_, item) in model.variables().items()}
    clock = parse_unit(model.time.unit)
    for name in ("time", "time_step", "initial_time", "final_time"):
        declared[name] = clock
    issues: list[Issue] = []

    def infer(node: ast.expr, path: str) -> Unit | None:
        def same(nodes: list[ast.expr], action: str) -> Unit | None:
            found: Unit | None = None
            result: Unit | None = Unit((), literal=True)
            for item in nodes:
                unit = infer(item, path)
                if unit is None:
                    result = None
                elif not unit.literal:
                    if found is not None and found != unit:
                        issues.append(Issue(path, f"{action} '{found}' and '{unit}'"))
                        return None
                    found = unit
            return found if found is not None else result

        match node:
            case ast.Constant():
                return Unit((), literal=True)
            case ast.Name(id=name):
                return Unit((), literal=True) if name == "pi" else declared.get(name)
            case ast.Subscript(value=ast.Name(id=name)):
                return declared.get(name)
            case ast.UnaryOp(operand=operand):
                return infer(operand, path)
            case ast.BinOp(left=left, op=ast.Mult() | ast.Div() as op, right=right):
                a, b = infer(left, path), infer(right, path)
                if a is None or b is None:
                    return None
                return a.combine(b, 1 if isinstance(op, ast.Mult) else -1)
            case ast.BinOp(left=left, op=ast.Pow(), right=right):
                a, b = infer(left, path), infer(right, path)
                if a is not None and isinstance(right, ast.Constant):
                    power = float(right.value)  # type: ignore[arg-type]
                    return Unit.of({n: p * power for n, p in a.powers}, a.literal)
                return a if a is not None and not a.powers else None
            case ast.BinOp(left=left, op=op, right=right):
                verb = "adds" if isinstance(op, ast.Add) else "subtracts"
                return same(
                    [left, right], "takes the remainder of" if isinstance(op, ast.Mod) else verb
                )
            case ast.Compare(left=left, comparators=comparators):
                same([left, *comparators], "compares")
                return Unit(())
            case ast.BoolOp(values=values):
                for value in values:
                    infer(value, path)
                return Unit(())
            case ast.IfExp(test=test, body=body, orelse=orelse):
                infer(test, path)
                return same([body, orelse], "chooses between")
            case ast.Call(args=args):
                name = function_name(node)
                if name in ("min", "max"):
                    return same(args, f"{name} compares")
                if name == "if_then_else":
                    infer(args[0], path)
                    return same(args[1:], "chooses between")
                units = [infer(arg, path) for arg in args]
                if name in model.lookups:
                    return declared.get(name)
                if name in _PURE:
                    if units[0] is not None and units[0].powers:
                        issues.append(
                            Issue(path, f"{name} needs a dimensionless input, got '{units[0]}'")
                        )
                    return Unit(())
                if name in _SAME_AS_FIRST:
                    return units[0]
                if name == "sample_if_true":
                    return units[1]
                if name == "sqrt" and units[0] is not None:
                    return Unit.of({n: p / 2 for n, p in units[0].powers}, units[0].literal)
                if name in ("zidz", "xidz") and units[0] is not None and units[1] is not None:
                    return units[0].combine(units[1], -1)
                if name in ("pulse", "pulse_train", "latch"):
                    return Unit((), literal=True)
                return None
        return None

    def expect(path: str, unit: Unit | None, wanted: Unit | None) -> None:
        if unit is not None and wanted is not None and not unit.literal and unit != wanted:
            issues.append(Issue(path, f"declared '{wanted}' but the equation gives '{unit}'"))

    for section in ("flows", "auxiliaries"):
        for name, item in getattr(model, section).items():
            path = f"{section}.{name}"
            expect(path, infer(parse(item.equation), path), declared[name])
    for name, stock in model.stocks.items():
        path = f"stocks.{name}"
        unit = declared[name]
        expect(f"{path}.initial", infer(parse(stock.initial), f"{path}.initial"), unit)
        if unit is None or clock is None:
            continue
        rate = unit.combine(clock, -1)
        for flow in stock.inflows + stock.outflows:
            expect(path, declared[flow], rate)
        if stock.noise:
            half = Unit.of({n: p / 2 for n, p in clock.powers})
            found = infer(parse(stock.noise), f"{path}.noise")
            expect(f"{path}.noise", found, unit.combine(half, -1))
        if stock.net_flow:
            expect(f"{path}.net_flow", infer(parse(stock.net_flow), f"{path}.net_flow"), rate)
    return list(dict.fromkeys(issues))
