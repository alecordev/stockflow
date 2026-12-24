"""Models as mathematics: readable equations, equilibria, and import of LaTeX.

LaTeX is written straight from the checked expression trees, because SymPy reorders terms and
modellers should recognise what they wrote. SymPy only differentiates and solves. It is imported
inside functions, since loading it takes longer than most requests.
"""

from __future__ import annotations

import ast
import keyword
import math
import re
import sys
import time as clock
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn

import numpy as np

from .compiler import CompiledModel, compile_model
from .errors import ExpressionError, Issue, ModelError, StockflowError
from .expressions import (
    BUILTINS,
    FUNCTIONS,
    PRODUCT,
    RESERVED,
    STATEFUL,
    SUM,
    Emitter,
    calls,
    function_name,
    names,
    parse,
)
from .graph import describe
from .loader import build_model
from .runtime import VECTOR, make_table
from .schema import Constant, DataSeries, Lookup, Model, Stock, TimeSpec, Variable
from .simulate import run, time_limit

if TYPE_CHECKING:
    import sympy

CLOCK_FUNCTIONS = {"step", "pulse", "pulse_train", "ramp"}

# -- LaTeX from expression trees -----------------------------------------------------------

GREEK = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta",
    "iota", "kappa", "lambda", "mu", "nu", "xi", "pi", "rho", "sigma", "tau", "upsilon", "phi",
    "varphi", "chi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
    "Upsilon", "Phi", "Psi", "Omega",
}  # fmt: skip

_COMPARE = {
    ast.Lt: "<",
    ast.LtE: r"\le",
    ast.Gt: ">",
    ast.GtE: r"\ge",
    ast.Eq: "=",
    ast.NotEq: r"\ne",
}
_NAMED = {
    "exp": r"\exp",
    "ln": r"\ln",
    "sin": r"\sin",
    "cos": r"\cos",
    "tan": r"\tan",
    "arcsin": r"\arcsin",
    "arccos": r"\arccos",
    "arctan": r"\arctan",
    "min": r"\min",
    "max": r"\max",
    "log10": r"\log_{10}",
}
_CLOCK_LATEX = {
    "time": "t",
    "time_step": r"\Delta t",
    "initial_time": r"t_{\mathrm{start}}",
    "final_time": r"t_{\mathrm{stop}}",
    "pi": r"\pi",
}
_SUM, _PRODUCT, _SIGN, _POWER, _ATOM = range(1, 6)  # how tightly a piece of LaTeX binds


def _upright(text: str) -> str:
    return rf"\mathrm{{{text.replace('_', r'\_')}}}"


def _word(text: str) -> str:
    """One symbol: digits and single letters as they are, Greek names as letters."""
    if text in GREEK:
        return "\\" + text
    return text if text.isdigit() or (len(text) == 1 and text.isalpha()) else _upright(text)


def name_latex(name: str, index: Sequence[str] = ()) -> str:
    """A variable as LaTeX: ``beta_1`` is a letter with a subscript, ``birth_rate`` a word.

    ``index`` holds the subscripts of an array, already written as LaTeX.
    """
    plain = name.rstrip("_") or name  # `lambda_` stands in for the reserved word
    base, _, rest = plain.partition("_")
    if rest and (len(base) == 1 or base in GREEK):
        symbol, parts = _word(base), [_word(rest), *index]
    else:
        symbol, parts = _word(plain), list(index)
    return f"{symbol}_{{{','.join(parts)}}}" if parts else symbol


def number_latex(value: float) -> str:
    """Shortest exact decimal, with a power of ten instead of ``1e-05``."""
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    mantissa, _, exponent = repr(float(value)).partition("e")
    mantissa = mantissa.removesuffix(".0")
    return rf"{mantissa} \cdot 10^{{{int(exponent)}}}" if exponent else mantissa


def function_latex(name: str) -> str:
    return _word(name) if len(name) == 1 else _upright(name).replace("mathrm", "operatorname", 1)


class LatexWriter:
    """Writes one expression, keeping the order and the grouping of the modeller."""

    def __init__(
        self, dims_of: Mapping[str, list[str]] | None = None, bound: Sequence[str] = ()
    ) -> None:
        self.dims_of = dims_of or {}
        self.bound = set(bound)  # dimensions of the variable itself
        self.running: dict[str, str] = {}  # dimension -> index of the enclosing sum

    def __call__(self, node: ast.expr, level: int = 0) -> str:
        text, own = self._write(node)
        return rf"\left({text}\right)" if own < level else text

    def condition(self, node: ast.expr) -> str:
        match node:
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                parts = [self(left, _SUM)]
                for op, item in zip(ops, comparators, strict=True):
                    parts += [_COMPARE[type(op)], self(item, _SUM)]
                return " ".join(parts)
            case ast.BoolOp(op=op, values=values):
                word = r" \wedge " if isinstance(op, ast.And) else r" \vee "
                return word.join(
                    rf"\left({self.condition(v)}\right)"
                    if isinstance(v, ast.BoolOp)
                    else self.condition(v)
                    for v in values
                )
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return rf"\neg \left({self.condition(operand)}\right)"
        return rf"{self(node, _SUM)} \ne 0"

    def _write(self, node: ast.expr) -> tuple[str, int]:
        match node:
            case ast.Constant(value=int() | float() as value):
                text = number_latex(value)
                return text, _PRODUCT if "cdot" in text else _ATOM
            case ast.Name(id=name):
                return _CLOCK_LATEX.get(name) or name_latex(name), _ATOM
            case ast.Subscript(value=ast.Name(id=name), slice=index):
                parts = index.elts if isinstance(index, ast.Tuple) else [index]
                dims = self.dims_of.get(name, [""] * len(parts))
                shown = [
                    _word(p.id) if isinstance(p, ast.Name) else self.running.get(dim, _word(dim))
                    for dim, p in zip(dims, parts, strict=False)
                ]
                return name_latex(name, shown), _ATOM
            case ast.BinOp(left=left, op=ast.Div(), right=right):
                return rf"\frac{{{self(left)}}}{{{self(right)}}}", _PRODUCT
            case ast.BinOp(left=left, op=ast.Mult(), right=right):
                a, b = self(left, _PRODUCT), self(right, _POWER if _is_sign(right) else _PRODUCT)
                return f"{a} {_times(a, b)} {b}", _PRODUCT
            case ast.BinOp(left=left, op=ast.Mod(), right=right):
                return rf"{self(left, _PRODUCT)} \bmod {self(right, _POWER)}", _PRODUCT
            case ast.BinOp(left=left, op=ast.Pow(), right=right):
                return f"{self(left, _ATOM)}^{{{self(right)}}}", _POWER
            case ast.BinOp(left=left, op=op, right=right):
                minus = isinstance(op, ast.Sub)
                second = self(right, _POWER if _is_sign(right) else _PRODUCT if minus else _SUM)
                return f"{self(left, _SUM)} {'-' if minus else '+'} {second}", _SUM
            case ast.UnaryOp(op=ast.Not()) | ast.BoolOp() | ast.Compare():
                return rf"\left[{self.condition(node)}\right]", _ATOM  # 1 when true, else 0
            case ast.UnaryOp(op=op, operand=operand):
                sign = "-" if isinstance(op, ast.USub) else "+"
                return f"{sign}{self(operand, _POWER if _is_sign(operand) else _PRODUCT)}", _SIGN
            case ast.IfExp():
                return self._cases(node), _ATOM
            case ast.Call(args=args):
                return self._call(node, function_name(node), args)
        raise ExpressionError(f"cannot write {type(node).__name__} as LaTeX")

    @staticmethod
    def _rows(rows: list[tuple[str, str]], other: str) -> str:
        lines = [f"{value} & {condition}" for value, condition in rows]
        lines.append(rf"{other} & \text{{otherwise}}")
        return rf"\begin{{cases}} {r' \\ '.join(lines)} \end{{cases}}"

    def _cases(self, node: ast.expr) -> str:
        rows: list[tuple[str, str]] = []
        while True:
            match node:
                case ast.IfExp(test=test, body=body, orelse=orelse):
                    pass
                case ast.Call(func=ast.Name(id="if_then_else"), args=[test, body, orelse]):
                    pass
                case _:
                    return self._rows(rows, self(node))
            rows.append((self(body), self.condition(test)))
            node = orelse

    def _call(self, node: ast.expr, name: str, args: list[ast.expr]) -> tuple[str, int]:
        if name in ("sum", "prod", "vmin", "vmax"):
            return self._reduction(name, args[0]), _SUM
        if name == "if_then_else":
            return self._cases(node), _ATOM
        if name == "sqrt":
            return rf"\sqrt{{{self(args[0])}}}", _ATOM
        if name == "abs":
            return rf"\left|{self(args[0])}\right|", _ATOM
        if name == "floor":
            return rf"\left\lfloor {self(args[0])} \right\rfloor", _ATOM
        if name == "mod":
            return rf"{self(args[0], _PRODUCT)} \bmod {self(args[1], _POWER)}", _PRODUCT
        if name in ("zidz", "xidz"):
            ratio = rf"\frac{{{self(args[0])}}}{{{self(args[1])}}}"
            other = self(args[2]) if name == "xidz" else "0"
            return self._rows([(ratio, rf"{self(args[1], _SUM)} \ne 0")], other), _ATOM
        if name == "step":
            return self._rows([(self(args[0]), rf"t \ge {self(args[1], _SUM)}")], "0"), _ATOM
        listed = ", ".join(self(a) for a in args)
        # A power of a call needs brackets, or the exponent seems to belong to the argument.
        return rf"{_NAMED.get(name) or function_latex(name)}\left({listed}\right)", _POWER

    def _reduction(self, name: str, body: ast.expr) -> str:
        dims: dict[str, None] = {}
        for sub in ast.walk(body):
            if isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name):
                parts = sub.slice.elts if isinstance(sub.slice, ast.Tuple) else [sub.slice]
                own = self.dims_of.get(sub.value.id, [])
                pairs = zip(own, parts, strict=False)
                dims |= {dim: None for dim, part in pairs if isinstance(part, ast.Slice)}
        outer = self.running
        # A prime tells the running index from the subscript of the variable itself.
        self.running = outer | {d: _word(d) + ("'" if d in self.bound else "") for d in dims}
        symbol = {"sum": r"\sum", "prod": r"\prod", "vmin": r"\min", "vmax": r"\max"}[name]
        text = rf"{symbol}_{{{','.join(self.running[d] for d in dims)}}} {self(body, _PRODUCT)}"
        self.running = outer
        return text


def _is_sign(node: ast.expr) -> bool:
    return isinstance(node, ast.UnaryOp) and not isinstance(node.op, ast.Not)


def _times(left: str, right: str) -> str:
    """A thin space between letters; a dot where a space would be misread."""
    words = right.startswith((r"\mathrm", r"\operatorname")) or left.endswith("}")
    return r"\cdot" if words or right[:1].isdigit() else r"\,"


def terms(node: ast.expr) -> list[tuple[int, ast.expr]]:
    """The top-level summands of an expression with their signs."""
    found: list[tuple[int, ast.expr]] = []
    pending = [(1, node)]
    while pending:
        sign, item = pending.pop()
        match item:
            case ast.BinOp(left=left, op=ast.Add() | ast.Sub() as op, right=right):
                pending.append((sign if isinstance(op, ast.Add) else -sign, right))
                pending.append((sign, left))
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                pending.append((-sign, operand))
            case ast.Constant(value=0):
                pass
            case _:
                found.append((sign, item))
    return found


def stock_rate(stock: Stock) -> ast.expr:
    """Net flow of a stock as a tree with subscripts."""
    if stock.net_flow is not None:
        return parse(stock.net_flow)
    index = f"[{', '.join(stock.dims)}]" if stock.dims else ""
    text = "".join(f" + {f}{index}" for f in stock.inflows)
    text += "".join(f" - {f}{index}" for f in stock.outflows)
    return parse(text.removeprefix(" + ") or "0")


_MAX_SHOWN = 12


def _listed(items: list[str]) -> str:
    shown = items if len(items) <= _MAX_SHOWN else [*items[: _MAX_SHOWN - 1], r"\dots", items[-1]]
    return r",\ ".join(shown)


def _value_latex(value: Any) -> str:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return rf"\left({_listed([_value_latex(v) for v in value])}\right)"
    return number_latex(value)


def variable_latex(model: Model, name: str, item: object) -> str:
    """The defining equation of one variable of the document."""
    dims_of = {n: getattr(i, "dims", []) for n, (_, i) in model.variables().items()}
    dims = dims_of.get(name, [])
    write = LatexWriter(dims_of, dims)
    symbol = name_latex(name, [_word(d) for d in dims])
    match item:
        case Stock():
            rate = write(stock_rate(item))
            if item.noise is not None:
                rate += rf" + {write(parse(item.noise), _PRODUCT)} \cdot \frac{{dW}}{{dt}}"
            begin = number_latex(model.time.start)
            text = rf"\frac{{d}}{{dt}} {symbol} = {rate}, \quad "
            text += rf"{symbol}({begin}) = {write(parse(item.initial))}"
            return text + (rf", \quad {symbol} \ge 0" if item.non_negative else "")
        case Variable():
            return f"{symbol} = {write(parse(item.equation))}"
        case Constant():
            return f"{symbol} = {_value_latex(item.value)}"
        case Lookup():
            points = [rf"\left({number_latex(x)}, {number_latex(y)}\right)" for x, y in item.points]
            how = {
                "linear": "linear through",
                "hold": "steps at",
                "extrapolate": "linear, also outside, through",
            }[item.mode]
            head = rf"{function_latex(name)}\left(x\right)"
            return rf"{head} = \text{{{how} }} {_listed(points)}"
        case DataSeries():
            return rf"{symbol}\left(t\right) = \text{{data series of {len(item.times)} points}}"
    return rf"{symbol}\left(t\right) = \text{{simulated individually}}"


def equations(compiled: CompiledModel) -> list[dict[str, str]]:
    """Every variable of the document with its equation as text and as LaTeX."""
    model = compiled.model
    return [
        {
            "id": name,
            "label": item.label or name.replace("_", " "),
            "kind": kind,
            "unit": item.unit,
            "doc": item.doc,
            "text": describe(name, item),
            "latex": variable_latex(model, name, item),
        }
        for name, (kind, item) in model.variables().items()
    ]


# -- SymPy ---------------------------------------------------------------------------------


def to_sympy(node: ast.expr, symbol: Callable[[str], sympy.Expr]) -> sympy.Expr:
    """Translate a checked tree. Numbers become exact fractions of their decimal notation.

    Functions that SymPy does not know (lookups, test inputs) become named functions.
    """
    import sympy as sp

    simple: dict[str, Any] = {
        "sqrt": sp.sqrt,
        "exp": sp.exp,
        "ln": sp.log,
        "sin": sp.sin,
        "cos": sp.cos,
        "tan": sp.tan,
        "arcsin": sp.asin,
        "arccos": sp.acos,
        "arctan": sp.atan,
        "abs": sp.Abs,
        "floor": sp.floor,
        "min": sp.Min,
        "max": sp.Max,
        "mod": sp.Mod,
        SUM: sp.Add,
        PRODUCT: sp.Mul,
    }
    relations: dict[Any, Any] = {
        ast.Lt: sp.Lt,
        ast.LtE: sp.Le,
        ast.Gt: sp.Gt,
        ast.GtE: sp.Ge,
        ast.Eq: sp.Eq,
        ast.NotEq: sp.Ne,
    }

    def ratio(a: Any, b: Any) -> Any:
        if b == 0:
            raise ExpressionError("division by zero")
        return a / b

    def power(a: Any, b: Any) -> Any:
        # Exact powers of numbers can have billions of digits.
        long = a.is_Rational and b.is_Rational
        long = long and max(int(a.p).bit_length(), int(a.q).bit_length()) * abs(b) > _POWER_BITS
        if a.is_number and b.is_number and (long or not (b.is_Rational and abs(b) <= 64)):
            try:
                return sp.Float(math.pow(float(a), float(b)))
            except (ArithmeticError, ValueError, TypeError) as error:
                raise ExpressionError("a power of numbers cannot be computed") from error
        if a == 0 and b.is_negative:
            raise ExpressionError("division by zero")
        return a**b

    def truth(node: ast.expr) -> Any:
        match node:
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                items = [value(left), *(value(c) for c in comparators)]
                pairs = zip(items, ops, items[1:], strict=False)
                return sp.And(*(relations[type(op)](a, b) for a, op, b in pairs))
            case ast.BoolOp(op=op, values=values):
                return (sp.And if isinstance(op, ast.And) else sp.Or)(*(truth(v) for v in values))
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return sp.Not(truth(operand))
        return sp.Ne(value(node), 0)

    def call(name: str, args: list[ast.expr]) -> Any:
        if name == "if_then_else":
            return sp.Piecewise((value(args[1]), truth(args[0])), (value(args[2]), True))
        items = [value(a) for a in args]
        if name in simple:
            return simple[name](*items)
        if name == "log10":
            return sp.log(items[0]) / sp.log(10)
        if name in ("zidz", "xidz"):
            other = items[2] if name == "xidz" else sp.Integer(0)
            small = sp.Abs(items[1]) <= sp.Rational(1, 10**6)
            if small == True:  # noqa: E712 - a SymPy object, not a bool
                return other
            return sp.Piecewise((other, small), (items[0] / items[1], True))
        return sp.Function(name)(*items)

    def value(node: ast.expr) -> Any:
        match node:
            case ast.Constant(value=int() | float() as number):
                whole = float(number).is_integer()
                return sp.Integer(int(number)) if whole else sp.Rational(repr(number))
            case ast.Name(id=name):
                return symbol(name)
            case ast.BinOp(left=left, op=op, right=right):
                a, b = value(left), value(right)
                match op:
                    case ast.Add():
                        return a + b
                    case ast.Sub():
                        return a - b
                    case ast.Mult():
                        return a * b
                    case ast.Div():
                        return ratio(a, b)
                    case ast.Mod():
                        return sp.Mod(a, b)
                return power(a, b)
            case ast.UnaryOp(op=ast.Not()) | ast.BoolOp() | ast.Compare():
                return sp.Piecewise((1, truth(node)), (0, True))
            case ast.UnaryOp(op=op, operand=operand):
                return -value(operand) if isinstance(op, ast.USub) else value(operand)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return sp.Piecewise((value(body), truth(test)), (value(orelse), True))
            case ast.Call(args=args):
                return call(function_name(node), args)
        raise ExpressionError(f"{type(node).__name__} has no symbolic form; expand arrays first")

    result: sympy.Expr = value(node)
    return result


class _OutOfTime(BaseException):
    """Not an ``Exception``, so that handlers inside SymPy cannot swallow it."""


@contextmanager
def _deadline(seconds: float) -> Iterator[None]:
    """Interrupt pure Python code of this thread after ``seconds``, on every platform.

    Signals do not exist on Windows and threads cannot be stopped. A trace function runs at each
    Python call, and SymPy never goes long without one. Single operations of huge integers cannot
    be interrupted, so callers also limit the size of the problem.
    """
    end = clock.monotonic() + seconds
    before = sys.gettrace()

    def check(frame: Any, event: str, arg: Any) -> None:
        if clock.monotonic() > end:
            raise _OutOfTime

    sys.settrace(check)
    try:
        yield
    finally:
        sys.settrace(before)


# -- numeric evaluation, shared with `dominance` -------------------------------------------


def numeric_space(compiled: CompiledModel) -> dict[str, Any]:
    """What generated vector code may use: functions and lookups, no builtins."""
    space: dict[str, Any] = {"__builtins__": {}, **VECTOR}
    for name, lookup in compiled.model.lookups.items():
        xs, ys = zip(*lookup.points, strict=True)
        space[f"table_{name}"] = make_table(xs, ys, lookup.mode, True)
    return space


def vector_code(compiled: CompiledModel, tree: ast.expr, resolve: Callable[[str], str]) -> str:
    tables = {name: f"table_{name}" for name in compiled.model.lookups}
    return Emitter(True, resolve, tables)(tree)


def visible_owner(compiled: CompiledModel, node_id: str) -> str:
    """The nearest visible variable that depends on a hidden node."""
    readers: dict[str, list[str]] = {}
    for node in compiled.nodes.values():
        for tree in (node.equation, node.condition, node.shock):
            for name in names(tree) if tree is not None else ():
                readers.setdefault(name, []).append(node.id)
    pending, seen = [node_id], {node_id}
    for current in pending:  # grows while it is read: breadth first
        if not current.startswith("#"):
            return current
        new = [r for r in dict.fromkeys(readers.get(current, [])) if r not in seen]
        seen.update(new)
        pending.extend(new)
    return node_id


# -- equilibria ----------------------------------------------------------------------------

_SMOOTH = {
    "sqrt", "exp", "ln", "log10", "sin", "cos", "tan", "arcsin", "arccos", "arctan", SUM, PRODUCT,
}  # fmt: skip
_EXACT_SECONDS = 4.0
_RUN_SECONDS = 5.0
_SLOPE_SECONDS = 10.0
_POWER_BITS = 4000
_SEARCH_SECONDS = 6.0
WIDER = 20.0  # typical sizes, for a second search far from the states of the run
_ZERO = ast.Constant(0)


def _refuse(path: str, reason: str) -> NoReturn:
    raise ModelError([Issue(path, f"the model has no steady state to look for: {reason}")])


@dataclass(slots=True)
class _System:
    """Net flows as a function of the stocks, with everything else held at its value."""

    compiled: CompiledModel
    stocks: list[str]
    order: list[str]  # changing equations that the net flows need
    fixed: dict[str, float]  # constants, and the values of the initial state
    first: np.ndarray
    last: np.ndarray
    typical: np.ndarray  # size of each stock during a run
    evaluate: Callable[[np.ndarray], tuple[Any, Any]]

    def rates(self, y: np.ndarray) -> np.ndarray:
        """Net flows for many states: ``(points, stocks) -> (points, stocks)``."""
        columns = [np.broadcast_to(c, len(y)) for c in self.evaluate(y)[0]]
        return np.stack(columns, axis=1).astype(float)

    def detail(self, y: np.ndarray) -> dict[str, float]:
        """Every quantity in one state."""
        inner = self.evaluate(y[None, :])[1]
        found = {n: float(np.ravel(v)[0]) for n, v in zip(self.order, inner, strict=True)}
        return self.fixed | found | {s: float(v) for s, v in zip(self.stocks, y, strict=True)}


def _check_autonomous(compiled: CompiledModel, order: Sequence[str]) -> None:
    for node_id in [*compiled.ids("stock"), *order]:
        node = compiled.nodes[node_id]
        shown = visible_owner(compiled, node_id)
        if node.shock is not None:
            _refuse(shown, f"'{shown}' is disturbed by noise all the time")
        if node.equation is None:
            continue
        read = set(names(node.equation))
        used = {function_name(c) for c in calls(node.equation)} & CLOCK_FUNCTIONS
        if "time" in read or used:
            what = f"{min(used)}()" if used else "time"
            _refuse(shown, f"'{shown}' depends on time directly ({what})")
        for name in sorted(read & compiled.nodes.keys()):
            reason = {
                "data": f"'{shown}' follows the data series '{name}'",
                "noise": f"'{shown}' contains random numbers",
                "discrete": f"'{shown}' uses delay_fixed or sample_if_true, whose memory changes "
                "in jumps",
                "hybrid": f"'{shown}' depends on simulated agents or processes ('{name}')",
            }.get(compiled.nodes[name].kind)
            if reason:
                _refuse(shown, reason)


def _system(compiled: CompiledModel, overrides: Mapping[str, float] | None) -> _System:
    nodes = compiled.nodes
    stocks = compiled.ids("stock")
    if not stocks:
        _refuse("stocks", "it has no stocks")
    wanted: set[str] = set()
    pending = {n for s in stocks for n in names(nodes[s].equation or _ZERO)}
    while pending:
        node_id = pending.pop()
        if node_id in nodes and node_id not in wanted:
            wanted.add(node_id)
            pending |= nodes[node_id].inputs()
    order = [i for i in compiled.order if i in wanted]
    _check_autonomous(compiled, order)

    span = compiled.model.time
    try:
        limit = time_limit(_RUN_SECONDS)
        frame = run(compiled, overrides, include_hidden=True, progress=limit).frame
    except ModelError:
        raise
    except StockflowError:
        # A run that diverges or takes too long does not rule out equilibria. One step gives the
        # initial state.
        short = TimeSpec(start=span.start, stop=span.start + span.step, step=span.step)
        frame = run(compiled, overrides, time=short, include_hidden=True).frame
    fixed = {str(c): float(v) for c, v in frame.iloc[0].items()}
    fixed |= {**compiled.constants, **{k: float(v) for k, v in (overrides or {}).items()}}
    values = frame[stocks].to_numpy()
    values = values[np.isfinite(values).all(axis=1)]
    typical = np.abs(values).max(axis=0)
    typical = np.where(typical > 0, typical, float(typical.max()) or 1.0)

    places = {s: f"y[:, {i}]" for i, s in enumerate(stocks)}
    variables = {n: f"v{i}" for i, n in enumerate(order)}

    def resolve(name: str) -> str:
        if name in BUILTINS:
            return BUILTINS[name]
        return places.get(name) or variables.get(name) or f"f[{name!r}]"

    lines = ["def rates(y, f, dt, t0, t1):"]
    for node_id in order:
        equation = nodes[node_id].equation or _ZERO
        lines.append(f"    {variables[node_id]} = {vector_code(compiled, equation, resolve)}")
    lines.append("    net = (")
    for stock in stocks:
        lines.append(f"        {vector_code(compiled, nodes[stock].equation or _ZERO, resolve)},")
    lines.append(f"    )\n    return net, ({''.join(v + ', ' for v in variables.values())})")
    space = numeric_space(compiled)
    # The text comes from the emitter, so it holds only generated names and numbers.
    exec(compile("\n".join(lines), "<equilibria>", "exec"), space)

    def evaluate(y: np.ndarray) -> tuple[Any, Any]:
        with np.errstate(all="ignore"):
            result: tuple[Any, Any] = space["rates"](y, fixed, span.step, span.start, span.stop)
        return result

    return _System(compiled, stocks, order, fixed, values[0], values[-1], typical, evaluate)


def _is_smooth(node: ast.expr | None) -> bool:
    return node is None or all(
        not isinstance(n, (ast.Compare, ast.BoolOp, ast.IfExp, ast.Not, ast.Mod))
        and (not isinstance(n, ast.Call) or function_name(n) in _SMOOTH)
        for n in ast.walk(node)
    )


class _Jacobian:
    """Derivatives of the net flows, by the chain rule along the causal order.

    Each equation is differentiated by itself with SymPy and the results are combined as numbers.
    Substituting everything into one formula first can grow exponentially.
    """

    def __init__(self, system: _System) -> None:
        self.system = system
        self.links: list[tuple[str, str, Callable[[dict[str, float]], float]]] | None = None
        with suppress(_OutOfTime, ValueError, ArithmeticError), _deadline(_SLOPE_SECONDS):
            self.links = self._derive()

    def _derive(self) -> list[tuple[str, str, Callable[[dict[str, float]], float]]] | None:
        """Exact slopes, or None: finite differences instead."""
        system = self.system
        nodes = system.compiled.nodes
        targets = [*system.order, *system.stocks]
        if len(targets) > 300 or not all(_is_smooth(nodes[t].equation) for t in targets):
            return None
        import sympy as sp

        moving = set(targets)
        links = []
        for target in targets:
            symbols: dict[str, Any] = {}

            def symbol(name: str, symbols: dict[str, Any] = symbols) -> Any:
                return sp.pi if name == "pi" else symbols.setdefault(name, sp.Dummy(real=True))

            try:
                expression = to_sympy(nodes[target].equation or _ZERO, symbol)
            except ExpressionError:
                return None
            for source in [s for s in symbols if s in moving]:
                slope = sp.diff(expression, symbols[source])
                function = sp.lambdify(list(symbols.values()), slope, "numpy")
                links.append((source, target, _slope(function, list(symbols))))
        return links

    @property
    def exact(self) -> bool:
        return self.links is not None

    def __call__(self, y: np.ndarray) -> np.ndarray:
        system = self.system
        if self.links is None:
            return self._differences(y)
        size = len(system.stocks)
        span = system.compiled.model.time
        at = system.detail(y)
        at |= {"time_step": span.step, "initial_time": span.start, "final_time": span.stop}
        nothing = np.zeros(size)
        rows: dict[str, np.ndarray] = dict(zip(system.stocks, np.eye(size), strict=True))
        place = {s: i for i, s in enumerate(system.stocks)}
        rate = np.zeros((size, size))
        for source, target, slope in self.links:
            part = slope(at) * rows.get(source, nothing)
            if target in place:
                rate[place[target]] += part
            else:
                rows[target] = rows.get(target, nothing) + part
        return rate if np.isfinite(rate).all() else self._differences(y)

    def _differences(self, y: np.ndarray) -> np.ndarray:
        step = 6e-6 * np.maximum(np.abs(y), 1e-3 * self.system.typical)
        shifts = np.diag(step)
        both = self.system.rates(np.concatenate([y + shifts, y - shifts]))
        result: np.ndarray = ((both[: len(y)] - both[len(y) :]) / (2 * step[:, None])).T
        # Many models divide by a stock or look up a ratio, and mean nothing below zero: do not ask
        # an empty stock what it would do there.
        empty = np.flatnonzero((y >= 0) & (y < step))
        if len(empty):
            up = shifts[empty]
            rates = self.system.rates(np.concatenate([y[None, :], y + up, y + 2 * up]))
            here, one, two = rates[0], rates[1 : len(empty) + 1], rates[len(empty) + 1 :]
            result[:, empty] = ((4 * one - two - 3 * here) / (2 * step[empty, None])).T
        return result


def _slope(function: Callable[..., Any], inputs: list[str]) -> Callable[[dict[str, float]], float]:
    def evaluate(at: dict[str, float]) -> float:
        with np.errstate(all="ignore"):
            return float(np.real(function(*(np.float64(at[i]) for i in inputs))))

    return evaluate


def _conserved(system: _System) -> np.ndarray:
    """Rows ``w`` with ``w · rates = 0`` everywhere: totals that no flow can change.

    Found from the net flows at many random states. That is reliable for linear laws such as
    "people only move between stocks", and needs no analysis of the equations. Rows are orthonormal
    and refer to stocks divided by their typical size.
    """
    size = len(system.stocks)
    rng = np.random.default_rng(0)
    points = system.typical * rng.uniform(0.05, 2.0, (4 * size + 20, size))
    flows = system.rates(np.concatenate([[system.first, system.last], points])) / system.typical
    flows = flows[np.isfinite(flows).all(axis=1)]
    if len(flows) < 2 * size:
        return np.empty((0, size))
    norms = np.linalg.norm(flows, axis=1, keepdims=True)
    _, sizes, rows = np.linalg.svd(flows / np.where(norms > 0, norms, 1.0), full_matrices=True)
    rank = int((sizes > 1e-10 * sizes[0]).sum()) if sizes[0] > 0 else 0
    return np.asarray(rows[rank:])


def _starting_points(system: _System) -> np.ndarray:
    first, last = system.first, system.last
    size = len(first)
    rng = np.random.default_rng(1)
    count = 60 if size <= 30 else 12
    spread = system.typical * 10 ** rng.uniform(-2, 0.7, (count, size))
    signed = count // 4
    spread[-signed:] *= rng.choice([-1.0, 1.0], (signed, size))
    return np.concatenate([[first, last, np.zeros(size), (first + last) / 2], spread])


class _Search:
    """Roots of the net flows among the states that the conservation laws allow."""

    def __init__(self, system: _System, jacobian: _Jacobian | None = None) -> None:
        self.system = system
        self.scale = system.typical
        self.laws = _conserved(system)
        count = len(self.laws)
        # Orthonormal directions that keep every total, in units of the typical size.
        self.basis = np.linalg.svd(self.laws, full_matrices=True)[2][count:].T
        if not count:
            self.basis = np.eye(len(system.stocks))
        self.jacobian = jacobian or _Jacobian(system)
        self.found: list[tuple[np.ndarray, np.ndarray]] = []
        self.families = False  # some equilibria are not isolated
        # How fast the model reacts during a run: what "zero" means for an eigenvalue.
        places = [self.position(s) for s in (system.first, system.last)]
        self.pace = max(float(np.abs(self.slopes(p)).max(initial=0.0)) for p in places)

    def state(self, z: np.ndarray) -> np.ndarray:
        result: np.ndarray = self.system.first + self.scale * (self.basis @ z)
        return result

    def position(self, state: np.ndarray) -> np.ndarray:
        result: np.ndarray = self.basis.T @ ((state - self.system.first) / self.scale)
        return result

    def flows(self, z: np.ndarray) -> np.ndarray:
        rates = self.system.rates(self.state(z)[None, :])[0]
        # Finite numbers keep the solver going when it strays outside the domain.
        inward = (rates / self.scale) @ self.basis
        return np.asarray(np.nan_to_num(inward, nan=1e30, posinf=1e30, neginf=-1e30))

    def slopes(self, z: np.ndarray) -> np.ndarray:
        full = self.jacobian(self.state(z)) * self.scale[None, :] / self.scale[:, None]
        return np.asarray(np.nan_to_num(self.basis.T @ full @ self.basis))

    def explore(self, end: float) -> bool:
        """Search from many starting points. False if the clock stopped it at ``end``."""
        for index, start in enumerate(_starting_points(self.system)):
            self.solve(start, own=index < 2)
            if clock.monotonic() > end:
                return False
        return True

    def solve(self, start: np.ndarray, own: bool) -> None:
        from scipy.optimize import root

        try:
            with np.errstate(all="ignore"):
                solution = root(
                    self.flows,
                    self.position(start),
                    jac=self.slopes,
                    method="hybr",
                    options={"xtol": 1e-12},
                )
        except (ArithmeticError, ValueError, np.linalg.LinAlgError):
            return
        self.accept(np.asarray(solution.x), own)

    def has_neighbours(self, z: np.ndarray, matrix: np.ndarray) -> bool:
        """Tell a line of equilibria from a multiple root such as that of ``x' = x ** 2``.

        After a small move along the flat direction, Newton's method returns to a multiple root
        but stays where it is on a line.
        """
        moved = z + 1e-3 * np.linalg.svd(matrix)[2][-1]
        step = np.linalg.lstsq(self.slopes(moved), self.flows(moved), rcond=1e-9)[0]
        return bool(np.abs(step).max() < 1e-4)

    def accept(self, z: np.ndarray, own: bool) -> None:
        """Keep a genuine, new equilibrium. ``own``: reached from the model's own states."""
        if not np.isfinite(z).all():
            return
        rest, matrix = self.flows(z), self.slopes(z)
        step = np.linalg.lstsq(matrix, rest, rcond=1e-10)[0]
        size = max(1.0, float(np.abs(self.state(z) / self.scale).max()))
        # A small net flow alone proves nothing: exp(-x) is tiny far away but never zero.
        if np.abs(step).max() > 1e-6 * size:
            return
        if np.abs(rest).max() > 1e-6 * size * np.abs(matrix).max():
            return
        if np.abs(self.flows(z - step)).max() <= np.abs(rest).max():
            z = z - step
        state = self.state(z)
        state = np.where(np.abs(state) < 1e-9 * self.scale, 0.0, state)
        if not np.isfinite(self.system.rates(state[None, :])).all():
            return  # a limit such as 0 / 0 that the model itself cannot reach
        nodes = self.system.compiled.nodes
        if any(
            v < 0 and nodes[s].non_negative for s, v in zip(self.system.stocks, state, strict=True)
        ):
            return
        singular = np.linalg.svd(matrix, compute_uv=False)
        if singular[-1] <= 1e-7 * max(singular[0], self.pace) and self.has_neighbours(z, matrix):
            self.families = True
            if not own:
                return  # one of infinitely many, picked by chance
        if any(np.abs((state - s) / self.scale).max() < 1e-5 * size for s, _ in self.found):
            return
        self.found.append((state, np.linalg.eigvals(matrix)))


def equilibria(
    compiled: CompiledModel, overrides: Mapping[str, float] | None = None
) -> dict[str, Any]:
    """States in which every stock stays constant, and what happens near them.

    Totals that the flows cannot change (the population of an epidemic model) keep the value of
    the initial state. Each such law makes one eigenvalue zero. These zeros are listed, but they
    say nothing about stability and are left out of the classification.
    """
    system = _system(compiled, overrides)
    search = _Search(system)
    laws, free = len(search.laws), search.basis.shape[1]
    notes = []
    if laws:
        total = "total that never changes" if laws == 1 else "totals that never change"
        notes.append(
            f"The model has {laws} {total}: equilibria keep the initial value, and eigenvalues "
            "of zero that follow from it do not count for stability."
        )
    if free == 0:
        notes.append("No stock ever changes, so every state is an equilibrium.")
        point = _point(system, system.first, np.empty(0), laws, 0.0)
        return {"points": [point], "message": " ".join(notes)}

    end = clock.monotonic() + _SEARCH_SECONDS
    complete = search.explore(end)
    if complete:
        seen = system.typical
        system.typical = WIDER * seen
        wide = _Search(system, search.jacobian)
        complete = wide.explore(end)
        system.typical = seen
        for state, _ in wide.found:
            search.accept(search.position(state), own=False)
    if not complete:
        notes.append("The search stopped early because the model is large.")
    small = search.jacobian.exact and free <= 3 and len(system.stocks) <= 6
    exact = _exact(system, search.laws) if small else []
    for state, _ in exact:
        search.accept(search.position(state), own=False)

    points = []
    for state, eigenvalues in search.found:
        size = float(np.abs(eigenvalues).max(initial=0.0))
        limit = (1e-9 if search.jacobian.exact else 1e-6) * max(size, search.pace)
        point = _point(system, state, eigenvalues, laws, limit)
        size = max(1.0, float(np.abs(state / search.scale).max()))
        for candidate, formulas in exact:
            if np.abs((candidate - state) / search.scale).max() < 1e-6 * size:
                point["exact"] = formulas
                # The formula has no rounding of the search.
                shown = zip(system.stocks, candidate, strict=True)
                point["values"] = {s: float(v) for s, v in shown if not s.startswith("#")}
                break
        points.append(point)
    points.sort(key=lambda p: tuple(p["values"].values()))
    if search.families:
        notes.append(
            "Some equilibria are not isolated: neighbouring states are in equilibrium too. Shown "
            "are those reached from the initial state and from the end of the run."
        )
    if any(v < 0 for p in points for v in p["values"].values()):
        notes.append("Equilibria with negative stocks solve the equations but may mean nothing.")
    if not points:
        notes.append(
            "No equilibrium was found. Some stocks may grow or shrink forever, or the steady state "
            "lies far from the values of the run."
        )
    return {"points": points, "message": " ".join(notes)}


def classify(eigenvalues: np.ndarray, limit: float) -> tuple[list[complex], str]:
    """Eigenvalues, the fastest growing first, and the stability that follows from them.

    Parts within ``limit`` count as zero.
    """
    clean = [
        complex(0.0 if abs(v.real) <= limit else v.real, 0.0 if abs(v.imag) <= limit else v.imag)
        for v in map(complex, eigenvalues)
    ]
    clean.sort(key=lambda v: (-v.real, -v.imag))
    growing, shrinking = any(v.real > 0 for v in clean), any(v.real < 0 for v in clean)
    if growing:
        stability = "saddle" if shrinking else "unstable"
    else:
        stability = "stable" if clean and all(v.real < 0 for v in clean) else "neutral"
    return clean, stability


def _point(
    system: _System, state: np.ndarray, eigenvalues: np.ndarray, laws: int, limit: float
) -> dict[str, Any]:
    clean, stability = classify(eigenvalues, limit)
    turning = [v for v in clean if v.imag > 0]
    pairs = zip(system.stocks, state, strict=True)
    return {
        "values": {s: float(v) for s, v in pairs if not s.startswith("#")},
        "stability": stability,
        "oscillating": bool(turning),
        # Of several oscillations, the one that fades last is the one that is seen.
        "period": 2 * math.pi / turning[0].imag if turning else None,
        "eigenvalues": [{"real": v.real, "imaginary": v.imag} for v in clean]
        + [{"real": 0.0, "imaginary": 0.0}] * laws,
        "exact": None,
    }


def _exact(system: _System, laws: np.ndarray) -> list[tuple[np.ndarray, dict[str, str]]]:
    """Solve small rational models: with formulas in the constants, or else with their values."""
    if len(system.order) > 40:
        return []
    try:
        with _deadline(_EXACT_SECONDS):
            return _solve(system, laws, True) or _solve(system, laws, False)
    except (_OutOfTime, ValueError, ArithmeticError):  # numbers too long to write, for example
        return []


def _solve(
    system: _System, laws: np.ndarray, symbolic: bool
) -> list[tuple[np.ndarray, dict[str, str]]]:
    import sympy as sp

    nodes, static = system.compiled.nodes, system.compiled.static
    unknown = {s: sp.Dummy(f"s{i}") for i, s in enumerate(system.stocks)}
    known: dict[str, Any] = {}
    formulas: dict[str, Any] = {}
    span = system.compiled.model.time
    moments = {
        "time": span.start,
        "time_step": span.step,
        "initial_time": span.start,
        "final_time": span.stop,
    }

    def exact_number(value: float) -> Any:
        return sp.Rational(repr(float(value)))

    def symbol(name: str) -> Any:
        if name == "pi":
            return sp.pi
        if name in moments:
            return exact_number(moments[name])
        if name in unknown:
            return unknown[name]
        if name not in formulas:
            node = nodes[name]
            if node.kind in ("flow", "auxiliary") and _is_smooth(node.equation):
                formulas[name] = _bounded(to_sympy(node.equation or _ZERO, symbol))
            elif not symbolic or node.hidden:
                formulas[name] = exact_number(system.fixed[name])
            else:
                formulas[name] = known[name] = sp.Dummy(f"c{len(known)}", real=True)
        return formulas[name]

    def at_start(name: str) -> Any:
        """The initial value as a formula, for the totals of conservation laws."""
        node = nodes.get(name)
        if node is None or node.kind == "constant" or name in static:
            return symbol(name)
        source = node.start if node.start is not None else node.equation
        if source is None or not _is_smooth(source):
            return exact_number(system.fixed[name])
        return _bounded(to_sympy(source, at_start))

    try:
        rows = [to_sympy(nodes[s].equation or _ZERO, symbol) for s in system.stocks]
        for law in _whole_numbers(laws / system.typical):
            pairs = zip(law, system.stocks, strict=True)
            rows.append(sum(w * (unknown[s] - at_start(s)) for w, s in pairs if w))
        rows = [_bounded(sp.numer(sp.together(_bounded(r)))) for r in rows]
        rows = [r for r in rows if r != 0]
        symbols = list(unknown.values())
        if not rows or not all(r.is_polynomial(*symbols) for r in rows):
            return []
        if math.prod(max(1, sp.Poly(r, *symbols).total_degree()) for r in rows) > 64:
            return []
        solutions = sp.solve(rows, symbols, dict=True)
        values = {v: exact_number(system.fixed[k]) for k, v in known.items()}
        shown = {v: name_latex(*_split_id(k)) for k, v in known.items()}
        found = []
        for solution in solutions:
            if set(solution) != set(symbols) or any(
                e.free_symbols & set(symbols) for e in solution.values()
            ):
                continue  # a family of equilibria
            numbers = [complex(sp.N(solution[s].subs(values))) for s in symbols]
            state = np.array([n.real for n in numbers])
            real = all(abs(n.imag) <= 1e-9 * (1 + abs(n.real)) for n in numbers)
            if not real or not np.isfinite(state).all():
                continue
            texts = {
                name: sp.latex(
                    sp.factor_terms(sp.cancel(solution[s])), symbol_names=shown, mul_symbol="dot"
                )
                for name, s in unknown.items()
                if not name.startswith("#")
            }
            if all(len(t) <= 400 for t in texts.values()):
                found.append((state, texts))
    except (ExpressionError, NotImplementedError, ValueError, TypeError, ArithmeticError):
        return []  # the numeric result stands without a formula
    return found


def _split_id(identifier: str) -> tuple[str, list[str]]:
    name, _, index = identifier.partition("[")
    return name, [_word(e) for e in index.rstrip("]").split(",")] if index else []


def _bounded(expression: Any) -> Any:
    if expression.count_ops() > 200:
        raise ExpressionError("too large to solve exactly")
    return expression


def _whole_numbers(laws: np.ndarray) -> list[list[int]]:
    """Conservation laws with small whole weights, by elimination; an error if there are none."""
    rows = laws.copy()
    for i in range(len(rows)):
        column = int(np.abs(rows[i]).argmax())
        rows[i] /= rows[i, column]
        for j in range(len(rows)):
            if j != i:
                rows[j] -= rows[j, column] * rows[i]
    for factor in (1, 2, 3, 4, 5, 6, 10, 12):
        whole = np.round(rows * factor)
        if np.abs(rows * factor - whole).max(initial=0.0) < 1e-6:
            return [[int(v) for v in row] for row in whole]
    raise ExpressionError("no simple conservation law")


# -- import of LaTeX -----------------------------------------------------------------------
#
# SymPy's own LaTeX parsers do not fit: the grammar for lark returns ambiguous trees for I(1-S),
# takes dS/dt = ... for a false statement, and knows neither \dot nor \mathrm. This parser reads
# only what systems of differential equations need, in linear time, and builds expression trees
# directly, so nothing in the text is ever evaluated.

MAX_LATEX = 20_000
_MAX_NESTING = 60
_MAX_DEPTH = 150  # of an expression tree; also bounds the length of a sum

_TEXT_COMMANDS = (
    "mathrm|mathit|mathbf|mathsf|mathtt|mathnormal|textrm|textit|textbf|text|mbox|operatorname"
)
_LATEX_TOKEN = re.compile(
    rf"""(?P<br>\\\\(?:[ ]*\[[^\]\n]*\])?|\$+|\\\[|\\\]|\\\(|\\\))
    | (?P<label>\\(?:label|tag|vspace|hspace)\*?\s*\{{[^{{}}]*\}}|\\(?:left|right)\s*\.)
    | (?P<begin>\\begin\s*\{{(?P<open>[a-z]+)\*?\}}(?:\s*\{{[lcr|@ ]*\}})?)
    | (?P<end>\\end\s*\{{(?P<close>[a-z]+)\*?\}})
    | (?P<name>\\(?:{_TEXT_COMMANDS})\*?\s*
        (?:\{{(?P<text>(?:[^{{}}\\]|\\[_\ ,;-])*)\}}|(?P<letter>[A-Za-z])))
    | (?P<prime>\^\s*\{{\s*\\prime\s*\}}|\^\s*\\prime|')
    | (?P<cmd>\\(?:[A-Za-z]+|.))
    | (?P<num>\d+(?:\.\d+)?|\.\d+)
    | (?P<word>[A-Za-z]+)
    | (?P<nl>\n)
    | (?P<space>[^\S\n]+|~)
    | (?P<sym>:=|[-+*/^_=<>(){{}}\[\]|,;.&!:])""",
    re.VERBOSE,
)
_IGNORED = {
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "middle",
    "displaystyle", "textstyle", "limits", "nonumber", "notag", "allowbreak", "noindent",
    ",", ";", "!", ":", " ", "/", "hline", "centering",
}  # fmt: skip
_SAME = {
    "geq": "ge", "geqslant": "ge", "leq": "le", "leqslant": "le", "neq": "ne", "lt": "<",
    "gt": ">", "dfrac": "frac", "tfrac": "frac", "cfrac": "frac", "lor": "vee", "land": "wedge",
    "lnot": "neg", "times": "cdot", "ast": "cdot", "div": "/", "coloneqq": "=", "equiv": "=",
    "approx": "=", "lbrace": "{", "rbrace": "}", "lvert": "|", "rvert": "|", "vert": "|",
    "mid": "|", "lbrack": "[", "rbrack": "]", "mod": "bmod",
}  # fmt: skip
_SYMBOLS = {
    "−": "-", "–": "-", "·": r"\cdot ", "×": r"\cdot ", "⋅": r"\cdot ", "∙": r"\cdot ", "÷": "/",
    "≤": r"\le ", "≥": r"\ge ", "≠": r"\ne ", "′": "'", "’": "'", "²": "^2", "³": "^3",
    "√": r"\sqrt ", "∂": "d", "\u00a0": " ",
}  # fmt: skip
_LATEX_FUNCTIONS = {
    "exp": "exp", "ln": "ln", "log": "ln", "sin": "sin", "cos": "cos", "tan": "tan",
    "arcsin": "arcsin", "arccos": "arccos", "arctan": "arctan", "min": "min", "max": "max",
    "sinh": "sinh", "cosh": "cosh", "tanh": "tanh", "lg": "log10",
}  # fmt: skip
_CONNECTORS = {"and", "where", "with"}
_CONDITIONS = {"if", "for", "when", "otherwise", "else", "or", *_CONNECTORS}
_HYPERBOLIC = {
    "sinh": "(exp(x) - exp(-x)) / 2",
    "cosh": "(exp(x) + exp(-x)) / 2",
    "tanh": "1 - 2 / (exp(2 * x) + 1)",
}


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str  # num, word, name, cmd, sym, prime, key, sep, begin, end
    text: str
    line: int


class _LatexError(Exception):
    def __init__(self, message: str, line: int) -> None:
        super().__init__(message)
        self.line = line


def _plain_symbols(text: str) -> str:
    """Unicode mathematics as commands, so that pasted text works."""
    parts = []
    for char in text:
        if char in _SYMBOLS:
            parts.append(_SYMBOLS[char])
        elif "\u0370" <= char <= "\u03ff":
            words = unicodedata.name(char, "").split()
            name = words[-1].lower().replace("lamda", "lambda") if words else ""
            name = name.capitalize() if "CAPITAL" in words else name
            parts.append(f"\\{name} " if name in GREEK else char)
        else:
            parts.append(char)
    return "".join(parts)


def _tokenize(text: str) -> list[_Token]:
    text = re.sub(r"(?<!\\)%[^\n]*", "", text).replace("{,}", "")
    tokens: list[_Token] = []
    line, position = 1, 0
    while position < len(text):
        match = _LATEX_TOKEN.match(text, position)
        if match is None:
            raise _LatexError(f"unexpected character '{text[position]}'", line)
        kind, found = str(match.lastgroup), match.group()
        # `lastgroup` is the last named group that closed, here always the outer one.
        if kind == "br":
            tokens.append(_Token("sep", "br", line))
        elif kind == "nl":
            tokens.append(_Token("sep", "nl", line))
        elif kind in ("begin", "end"):
            tokens.append(_Token(kind, match["open"] or match["close"], line))
        elif kind == "name":
            tokens.append(_text_token(match["text"] or match["letter"] or "", line))
        elif kind == "prime":
            tokens.append(_Token("prime", "'", line))
        elif kind == "cmd":
            name = found[1:]
            if name in ("quad", "qquad"):
                tokens.append(_Token("sep", "quad", line))
            elif name not in _IGNORED:
                name = _SAME.get(name, name)
                symbol = name in ("<", ">", "/", "=", "|", "[", "]")
                tokens.append(_Token("sym" if symbol else "cmd", name, line))
        elif kind in ("num", "word"):
            tokens.append(_Token(kind, found, line))
        elif kind == "sym":
            tokens.append(_Token("sym", "=" if found == ":=" else found, line))
        line += found.count("\n")
        position = match.end()
    return tokens


def _text_token(text: str, line: int) -> _Token:
    plain = re.sub(r"\W+", "_", text.replace("\\", ""), flags=re.ASCII).strip("_")
    if plain.lower() in _CONDITIONS:
        return _Token("key", plain.lower(), line)
    if plain in ("d", "e"):  # upright d of a differential, upright base of exponentials
        return _Token("word", plain, line)
    return _Token("name", plain, line)


_OPENING = {("sym", "("), ("sym", "["), ("sym", "{"), ("cmd", "{"), ("cmd", "lfloor")}
_CLOSING = {("sym", ")"), ("sym", "]"), ("sym", "}"), ("cmd", "}"), ("cmd", "rfloor")}


def _statements(tokens: list[_Token]) -> list[list[_Token]]:
    """Split into equations at line breaks, commas, and wide spaces between equations."""
    pieces: list[tuple[_Token | None, list[_Token]]] = [(None, [])]
    depth, cases, wrappers = 0, 0, 0
    for token in tokens:
        if token.kind == "begin":
            # \begin{cases} after "=" is a function in pieces; elsewhere it only draws a brace.
            if token.text == "cases" and (cases or pieces[-1][1]):
                cases += 1
                pieces[-1][1].append(token)
            else:
                wrappers += token.text == "cases"
            continue
        if token.kind == "end":
            if token.text == "cases" and cases:
                cases -= 1
                pieces[-1][1].append(token)
            continue
        if cases:
            if not (token.kind == "sep" and token.text != "br"):
                pieces[-1][1].append(token)
            continue
        if token == _Token("sym", "&", token.line):
            continue
        depth += (token.kind, token.text) in _OPENING
        depth = max(0, depth - ((token.kind, token.text) in _CLOSING))
        joint = token.kind == "sep" or (token.kind == "key" and token.text in _CONNECTORS)
        if token.kind == "sep" and token.text == "br":
            depth = 0  # an unclosed bracket spoils one equation, not the rest
        if depth == 0 and (joint or (token.kind == "sym" and token.text in ",;")):
            pieces.append((token, []))
        elif token.kind != "sep":
            pieces[-1][1].append(token)

    found: list[list[_Token]] = []
    for joint_token, piece in pieces:
        while piece and piece[-1].kind == "sym" and piece[-1].text in (".", ",", ";"):
            piece.pop()
        if not piece:
            continue
        starts = piece[0].kind == "sym" and piece[0].text in "=+-*/"
        if found and (starts or not _has_equals(piece)):
            if joint_token is not None and joint_token.kind == "sym":
                found[-1].append(joint_token)  # a stray comma is reported, not ignored
            found[-1].extend(piece)
        else:
            found.append(piece)
    return found


def _has_equals(tokens: list[_Token]) -> bool:
    return bool(_equals(tokens))


def _equals(tokens: list[_Token]) -> list[int]:
    places, depth = [], 0
    for index, token in enumerate(tokens):
        key = (token.kind, token.text)
        depth += (key in _OPENING or token.kind == "begin") - (
            key in _CLOSING or token.kind == "end"
        )
        if depth == 0 and key == ("sym", "="):
            places.append(index)
    return places


class _Names:
    """Identifiers of the model for the symbols of the text."""

    def __init__(self) -> None:
        self.ids: dict[str, str] = {}
        self.defined: set[str] = set()  # symbols on a left-hand side
        self.letters: set[str] = set()  # letters that stand alone somewhere

    def identifier(self, symbol: str) -> str:
        if symbol not in self.ids:
            name = symbol if symbol[:1].isalpha() or symbol[:1] == "_" else f"x_{symbol}"
            while name in RESERVED or keyword.iskeyword(name) or name in self.ids.values():
                name += "_"
            self.ids[symbol] = name
        return self.ids[symbol]

    def split(self, word: str, suffix: str) -> list[str]:
        """Read ``SI`` as a product but ``rate`` as one name.

        Mathematics writes products of letters without a sign. A run is one name if an equation
        defines it, or if it has three or more letters and most of them mean nothing alone.
        """
        if len(word) == 1 or word + suffix in self.defined or word in self.defined:
            return [word]
        alone = sum(c in self.letters for c in word)
        return [word] if len(word) > 2 and 2 * alone < len(word) else list(word)


class _LatexParser:
    """Recursive descent over the tokens of one equation."""

    def __init__(self, tokens: list[_Token], names: _Names) -> None:
        self.tokens = tokens
        self.names = names
        self.place = 0
        self.nesting = 0
        self.bars = 0  # open |...|

    # -- tokens ------------------------------------------------------------------------

    @property
    def line(self) -> int:
        return self.tokens[min(self.place, len(self.tokens) - 1)].line

    def fail(self, message: str) -> NoReturn:
        raise _LatexError(message, self.line)

    def peek(self, ahead: int = 0) -> tuple[str, str]:
        place = self.place + ahead
        if place >= len(self.tokens):
            return "", ""
        token = self.tokens[place]
        return token.kind, token.text

    def take(self, kind: str, *texts: str) -> bool:
        found, text = self.peek()
        if found == kind and (not texts or text in texts):
            self.place += 1
            return True
        return False

    def expect(self, kind: str, text: str) -> None:
        if not self.take(kind, text):
            shown = self.peek()[1]
            self.fail(f"expected '{text}'" + (f" before '{shown}'" if shown else " at the end"))

    def finish(self) -> None:
        if self.place < len(self.tokens):
            self.fail(f"cannot read '{self.peek()[1]}' here")

    # -- names -------------------------------------------------------------------------

    def subscript(self) -> str:
        """``_1``, ``_{max}``, ``_{\\text{in}}`` as part of a name."""
        if not self.take("sym", "_"):
            return ""
        parts = []
        if self.take("sym", "{"):
            while not self.take("sym", "}"):
                kind, text = self.peek()
                if not kind:
                    self.fail("a subscript is not closed")
                self.place += 1
                if kind in ("num", "word", "name", "key") or text in GREEK:
                    parts.append(text.replace(".", "_"))
        else:
            kind, text = self.peek()
            if kind not in ("num", "word", "name", "cmd"):
                self.fail("a subscript is missing")
            self.place += 1
            if kind in ("num", "word") and len(text) > 1:  # x_12 is x_1 times 2 in LaTeX
                rest = _Token(kind, text[1:], self.tokens[self.place - 1].line)
                self.tokens.insert(self.place, rest)
                text = text[0]
            parts.append(text)
        return "_" + "_".join(p for p in parts if p) if parts else ""

    def left_name(self) -> str:
        """A symbol on a left-hand side, where a run of letters is always one name."""
        braced = self.take("sym", "{") or self.take("sym", "(")
        kind, text = self.peek()
        if kind not in ("word", "name") and not (kind == "cmd" and text in GREEK):
            self.fail("the left side must be a variable or its derivative")
        self.place += 1
        symbol = text + self.subscript()
        if braced and not (self.take("sym", "}") or self.take("sym", ")")):
            self.fail("the left side must be a variable or its derivative")
        return symbol

    def differential(self, close: bool) -> str | None:
        """``dS`` or ``d S`` or ``d\\beta``; an empty string for a bare ``d``."""
        kind, text = self.peek()
        if kind != "word" or not text.startswith("d"):
            return None
        if self.peek(1) == ("sym", "^"):
            self.fail("write derivatives of higher order as several equations of first order")
        if len(text) > 1:
            self.tokens[self.place] = _Token("word", text[1:], self.line)
        else:
            self.place += 1
            if close and self.peek() == ("sym", "}"):
                return ""
        symbol = self.left_name()
        self.argument()
        return symbol

    def argument(self) -> str | None:
        """The ``(t)`` or ``(0)`` after a name; None if there is none."""
        if self.peek() != ("sym", "("):
            return None
        end = self.place + 1
        while end < len(self.tokens) and self.tokens[end].text not in ("(", ")"):
            end += 1
        inside = self.tokens[self.place + 1 : end]
        text = "".join(t.text for t in inside)
        if end < len(self.tokens) and re.fullmatch(r"t(_\{?(0|start)\}?)?|-?[\d.]+", text):
            self.place = end + 1
            return text
        return None

    def left_side(self) -> tuple[str, str, str]:
        """(``rate`` | ``initial`` | ``value``, symbol, moment of an initial value)."""
        rate: str | None = None
        if self.take("cmd", "frac"):
            self.expect("sym", "{")
            rate = self.differential(close=True)
            if rate is None:
                self.fail("the left side must be a variable or its derivative")
            self.expect("sym", "}")
            self.expect("sym", "{")
            if self.differential(close=False) != "t":
                self.fail("only derivatives with respect to time t can be read")
            self.expect("sym", "}")
            symbol = rate or self.left_name()
            self.argument()
        elif self.take("cmd", "dot"):
            symbol = rate = self.left_name()
            self.argument()
        elif self.peek() in (("cmd", "ddot"), ("cmd", "dddot")):
            self.fail("write derivatives of higher order as several equations of first order")
        elif self.peek()[1][:1] == "d" and ("sym", "/") in [self.peek(i) for i in range(1, 9)]:
            symbol = rate = self.differential(close=False) or ""
            self.expect("sym", "/")
            if self.differential(close=False) != "t":
                self.fail("only derivatives with respect to time t can be read")
        else:
            symbol = self.left_name()
            if self.take("prime"):
                if self.peek()[0] == "prime":
                    self.fail(
                        "write derivatives of higher order as several equations of first order"
                    )
                rate = symbol
            moment = self.argument()
            if rate is None and moment not in (None, "t"):
                self.finish()
                return "initial", symbol, str(moment)
        self.finish()
        return "value" if rate is None else "rate", symbol, ""

    # -- expressions -------------------------------------------------------------------

    def right_side(self) -> ast.expr:
        self.split_words()
        node = self.condition()
        self.finish()
        return node

    def split_words(self) -> None:
        """Decide for each run of letters whether it is a name, a function or a product."""
        known = {**FUNCTIONS, **STATEFUL}
        result: list[_Token] = []
        for index, token in enumerate(self.tokens):
            if token.kind != "word" or (result and result[-1].text == "_"):
                result.append(token)
                continue
            following = self.tokens[index + 1 : index + 5]
            called = bool(following) and following[0].text == "("
            if called and token.text in {*known, *_LATEX_FUNCTIONS} - self.names.defined:
                result.append(_Token("name", token.text, token.line))
                continue
            suffix = ""
            if following and following[0].text == "_" and len(following) > 1:
                braced = following[1].text == "{" and len(following) > 2
                suffix = "_" + following[2 if braced else 1].text
            if token.text == "dt" and "dt" not in self.names.defined:
                raise _LatexError("derivatives can only stand on the left side", token.line)
            for part in self.names.split(token.text, suffix):
                result.append(_Token("word", part, token.line))
        self.tokens = result

    def condition(self) -> ast.expr:
        self.nesting += 1
        if self.nesting > _MAX_NESTING:
            self.fail("too many nested brackets")
        parts = [self.conjunction()]
        while self.take("cmd", "vee") or self.take("key", "or"):
            parts.append(self.conjunction())
        self.nesting -= 1
        return parts[0] if len(parts) == 1 else ast.BoolOp(ast.Or(), parts)

    def conjunction(self) -> ast.expr:
        parts = [self.relation()]
        while self.take("cmd", "wedge") or self.take("key", "and"):
            parts.append(self.relation())
        return parts[0] if len(parts) == 1 else ast.BoolOp(ast.And(), parts)

    def relation(self) -> ast.expr:
        if self.take("cmd", "neg"):
            return ast.UnaryOp(ast.Not(), self.atom())
        operators: dict[tuple[str, str], type[ast.cmpop]] = {
            ("sym", "<"): ast.Lt,
            ("sym", ">"): ast.Gt,
            ("sym", "="): ast.Eq,
            ("cmd", "le"): ast.LtE,
            ("cmd", "ge"): ast.GtE,
            ("cmd", "ne"): ast.NotEq,
        }
        left = self.sum()
        ops: list[ast.cmpop] = []
        items: list[ast.expr] = []
        while self.peek() in operators:
            ops.append(operators[self.peek()]())
            self.place += 1
            items.append(self.sum())
        return ast.Compare(left, ops, items) if ops else left

    def sum(self) -> ast.expr:
        node = self.signed()
        while self.peek() in (("sym", "+"), ("sym", "-")):
            op = ast.Add() if self.peek()[1] == "+" else ast.Sub()
            self.place += 1
            node = ast.BinOp(node, op, self.product())
        return node

    def signed(self) -> ast.expr:
        if self.take("sym", "-"):
            return ast.UnaryOp(ast.USub(), self.product())
        self.take("sym", "+")
        return self.product()

    def product(self) -> ast.expr:
        node = self.power()
        while True:
            op: ast.operator = ast.Mult()
            if self.take("cmd", "cdot") or self.take("sym", "*"):
                pass
            elif self.take("sym", "/"):
                op = ast.Div()
            elif self.take("cmd", "bmod"):
                op = ast.Mod()
            elif not self.starts_factor():
                return node
            elif self.peek()[0] == "num" and self.tokens[self.place - 1].kind == "num":
                self.fail("two numbers follow each other")
            negative = self.take("sym", "-")
            right = self.power()
            node = ast.BinOp(node, op, ast.UnaryOp(ast.USub(), right) if negative else right)

    def starts_factor(self) -> bool:
        kind, text = self.peek()
        if kind in ("num", "word", "name", "begin"):
            return True
        if kind == "cmd":
            return (
                text in GREEK
                or text in _LATEX_FUNCTIONS
                or text in ("frac", "sqrt", "lfloor", "{", "dot")
            )
        return kind == "sym" and (text in "([{" or (text == "|" and not self.bars))

    def power(self) -> ast.expr:
        base = self.atom()
        if self.take("sym", "^"):
            kind, text = self.peek()
            if kind == "num" and len(text) > 1:
                # TeX would raise only the first digit, which is hardly ever meant.
                self.fail(f"write ^{{{text}}} for a power with several digits")
            natural = isinstance(base, ast.Name) and base.id == "e"
            exponent = self.group()
            if natural and "e" not in self.names.defined:
                return _function("exp", exponent)
            base = ast.BinOp(base, ast.Pow(), exponent)
            if self.peek() == ("sym", "^"):
                self.fail("use braces for repeated powers")
        if self.peek() == ("sym", "!"):
            self.fail("factorials are not supported")
        return base

    def group(self) -> ast.expr:
        """An argument of a command: ``{...}`` or a single character."""
        if self.take("sym", "{"):
            node = self.condition()
            self.expect("sym", "}")
            return node
        kind, text = self.peek()
        if kind == "num" and len(text) > 1 and text.isdigit():
            line = self.line
            self.tokens[self.place : self.place + 1] = [
                _Token("num", text[0], line),
                _Token("num", text[1:], line),
            ]
            self.place += 1
            return ast.Constant(int(text[0]))
        return self.atom()

    def atom(self) -> ast.expr:
        kind, text = self.peek()
        if kind == "num":
            return self.number(text)
        if kind == "begin":
            return self.cases()
        if kind == "sym" and text in ("(", "[", "{", "|"):
            self.place += 1
            self.bars += text == "|"
            node = self.condition()
            self.bars -= text == "|"
            self.expect("sym", {"(": ")", "[": "]", "{": "}", "|": "|"}[text])
            return _function("abs", node) if text == "|" else node
        if kind == "cmd":
            if text == "{":
                self.place += 1
                node = self.condition()
                self.expect("cmd", "}")
                return node
            if text == "lfloor":
                self.place += 1
                node = self.condition()
                self.expect("cmd", "rfloor")
                return _function("floor", node)
            if text == "frac":
                self.place += 1
                over = self.group()
                return ast.BinOp(over, ast.Div(), self.group())
            if text == "sqrt":
                return self.root()
            if text in ("dot", "ddot"):
                self.fail("derivatives can only stand on the left side")
            if text in _LATEX_FUNCTIONS:
                self.place += 1
                return self.function(_LATEX_FUNCTIONS[text])
            if text not in GREEK:
                self.fail(f"the command \\{text} is not supported")
        if kind in ("word", "name", "cmd"):
            return self.variable()
        return self.fail(f"cannot read '{text}' here" if text else "the equation is incomplete")

    def number(self, text: str) -> ast.expr:
        self.place += 1
        value = float(text)
        if not math.isfinite(value):
            self.fail("the number is too large")
        exact = int(text) if text.isdigit() and value < 1e15 else value
        return ast.Constant(exact)

    def root(self) -> ast.expr:
        self.place += 1
        if not self.take("sym", "["):
            return _function("sqrt", self.group())
        degree = self.sum()
        self.expect("sym", "]")
        return ast.BinOp(self.group(), ast.Pow(), ast.BinOp(ast.Constant(1), ast.Div(), degree))

    def variable(self) -> ast.expr:
        kind, text = self.peek()
        known = {**FUNCTIONS, **STATEFUL}
        functions = {*known, *_LATEX_FUNCTIONS} - self.names.defined
        if kind == "name" and self.peek(1) == ("sym", "(") and text in functions:
            self.place += 1
            return self.function(text if text in known else _LATEX_FUNCTIONS[text])
        self.place += 1
        symbol = text + self.subscript()
        if not re.search(r"\w", symbol):
            self.fail("a name is empty")
        defined = symbol in self.names.defined
        if not defined:
            builtin = {
                "t": "time",
                "time": "time",
                "pi": "pi",
                "t_0": "initial_time",
                "t_start": "initial_time",
                "t_stop": "final_time",
            }.get(symbol)
            if symbol == "Delta" and self.take("word", "t"):
                builtin = "time_step"
            if builtin:
                return ast.Name(builtin)
        moment = self.argument() if defined or self.peek(1) == ("word", "t") else None
        name = ast.Name(self.names.identifier(symbol))
        if symbol == "e" and not defined:
            if self.peek() != ("sym", "^"):
                return _function("exp", ast.Constant(1))
            return ast.Name("e")
        return name if moment in (None, "t") else _function("initial", name)

    def function(self, name: str) -> ast.expr:
        exponent: ast.expr | None = None
        if name == "ln" and self.peek() == ("sym", "_"):
            if self.subscript() != "_10":
                self.fail("only logarithms with base e and 10 are supported")
            name = "log10"
        if self.take("sym", "^"):
            exponent = self.group()
            if isinstance(exponent, ast.UnaryOp):
                self.fail(f"write arc{name} instead of a negative power of {name}")
        closing = {("sym", "("): ")", ("sym", "["): "]", ("cmd", "{"): "}", ("sym", "{"): "}"}
        if self.peek() in closing:
            kind = self.peek()[0]
            end = closing[self.peek()]
            self.place += 1
            args = [self.condition()]
            while self.take("sym", ","):
                args.append(self.condition())
            self.expect(kind, end)
        else:  # \sin \omega t: everything up to the next sign or function
            args = [self.power()]
            while self.starts_factor() and self.peek()[1] not in _LATEX_FUNCTIONS:
                args = [ast.BinOp(args[0], ast.Mult(), self.power())]
        if name in _HYPERBOLIC:
            low, high = 1, 1
        else:
            low, high = {**FUNCTIONS, **STATEFUL}[name]
        if not low <= len(args) <= high:
            self.fail(f"{name} got {len(args)} argument(s)")
        node = _hyperbolic(name, args[0]) if name in _HYPERBOLIC else _function(name, *args)
        if sum(1 for _ in ast.walk(node)) > 5000:  # sinh repeats its argument
            self.fail("the equation is too long")
        return node if exponent is None else ast.BinOp(node, ast.Pow(), exponent)

    def cases(self) -> ast.expr:
        self.place += 1
        rows: list[tuple[ast.expr, ast.expr]] = []
        other: ast.expr = ast.Constant(0)
        while not self.take("end"):
            if self.take("sep"):
                continue
            value = self.condition()
            self.take("sym", ",")
            self.take("sym", "&")
            if self.take("key", "otherwise", "else"):
                other = value
            else:
                self.take("key", "if", "for", "when")
                if self.peek()[0] in ("sep", "end", ""):
                    self.fail(r"each row of cases needs a condition or \text{otherwise}")
                rows.append((value, self.condition()))
            self.take("sym", ",")
            if self.peek()[0] not in ("sep", "end"):
                self.fail(f"cannot read '{self.peek()[1]}' here")
        for value, test in reversed(rows):
            other = ast.IfExp(test, value, other)
        return other


def _function(name: str, *args: ast.expr) -> ast.expr:
    return ast.Call(ast.Name(name), list(args), [])


def _hyperbolic(name: str, argument: ast.expr) -> ast.expr:
    class Fill(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.expr:
            return argument if node.id == "x" else node

    result: ast.expr = Fill().visit(ast.parse(_HYPERBOLIC[name], mode="eval").body)
    return result


def _constant_value(node: ast.expr) -> float | None:
    """The value of an expression of plain numbers, such as ``3 / 4`` or ``2 * 10**-5``."""
    match node:
        case ast.Constant(value=int() | float() as value):
            return value
        case ast.Name(id="pi"):
            return math.pi
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            inner = _constant_value(operand)
            return None if inner is None else -inner
        case ast.BinOp(left=left, op=op, right=right):
            a, b = _constant_value(left), _constant_value(right)
            if a is None or b is None:
                return None
            match op:
                case ast.Add():
                    return a + b
                case ast.Sub():
                    return a - b
                case ast.Mult():
                    return a * b
                case ast.Div():
                    return a / b
                case ast.Pow():
                    return math.pow(a, b)
    return None


def _depth(node: ast.AST) -> int:
    deepest, level = 0, [node]
    while level:
        deepest += 1
        level = [child for item in level for child in ast.iter_child_nodes(item)]
    return deepest


def import_latex(text: str, name: str = "imported") -> Model:
    """Read a system of ordinary differential equations written in LaTeX.

    Accepted are derivatives in the notations of Leibniz, Newton and Lagrange, initial values
    ``S(0) = 100``, parameters ``\\beta = 0.3`` and auxiliary equations. Symbols without a value
    become constants of 1, stocks without an initial value start at 0; the description lists both.
    """
    if len(text) > MAX_LATEX:
        raise ModelError([Issue("", f"the text is longer than {MAX_LATEX:,} characters")])
    lines = text.splitlines()
    issues: list[Issue] = []

    def report(error: _LatexError) -> None:
        source = lines[error.line - 1].strip() if error.line <= len(lines) else ""
        source = source if len(source) <= 120 else source[:117] + "..."
        issues.append(Issue(f"line {error.line}", f"{error}: {source}"))

    symbols = _Names()
    found: list[tuple[str, str, str, list[_Token]]] = []
    seen: dict[tuple[str, str], int] = {}
    try:
        statements = _statements(_tokenize(_plain_symbols(text)))
    except _LatexError as error:
        report(error)
        raise ModelError(issues) from error
    for tokens in statements:
        symbols.letters |= {t.text for t in tokens if t.kind == "word" and len(t.text) == 1}
        places = _equals(tokens)
        try:
            if not places:
                raise _LatexError("this is not an equation", tokens[0].line)
            if len(places) > 1:
                raise _LatexError("write one equation at a time", tokens[places[1]].line)
            if not places[0] or places[0] == len(tokens) - 1:
                raise _LatexError("one side of the equation is empty", tokens[0].line)
            kind, symbol, moment = _LatexParser(tokens[: places[0]], symbols).left_side()
            group = "initial" if kind == "initial" else "definition"
            if (group, symbol) in seen:
                first = seen[group, symbol]
                raise _LatexError(f"'{symbol}' is already defined on line {first}", tokens[0].line)
        except _LatexError as error:
            report(error)
            continue
        seen[group, symbol] = tokens[0].line
        found.append((kind, symbol, moment, tokens[places[0] + 1 :]))
        if group == "definition":
            symbols.defined.add(symbol)
            symbols.letters |= {symbol} if len(symbol) == 1 else set()

    stocks = {symbol for kind, symbol, _, _ in found if kind == "rate"}
    document: dict[str, Any] = {"constants": {}, "stocks": {}, "auxiliaries": {}}
    initial: dict[str, str] = {}
    moments: set[float] = set()
    used: dict[str, None] = {}
    for kind, symbol, moment, tokens in found:
        try:
            if kind == "initial" and symbol not in stocks:
                message = f"'{symbol}' has an initial value but no equation for its derivative"
                raise _LatexError(message, tokens[0].line)
            try:
                tree = _LatexParser(tokens, symbols).right_side()
                if _depth(tree) > _MAX_DEPTH:
                    raise _LatexError("the equation is too long: split it", tokens[0].line)
                value = _constant_value(tree)
                expression = ast.unparse(tree)
            except (RecursionError, ArithmeticError, ValueError) as error:
                raise _LatexError("this cannot be computed", tokens[0].line) from error
            if len(expression) > 10_000 or (value is not None and not math.isfinite(value)):
                raise _LatexError("the equation is too long or too large", tokens[0].line)
        except _LatexError as error:
            report(error)
            continue
        used |= dict.fromkeys(names(tree))
        identifier = symbols.identifier(symbol)
        if kind == "initial":
            initial[identifier] = expression if value is None else repr(value)
            if re.fullmatch(r"-?[\d.]+", moment):
                moments.add(float(moment) if moment.count(".") <= 1 else 0.0)
        elif kind == "rate":
            document["stocks"][identifier] = {"net_flow": expression}
        elif value is not None:
            document["constants"][identifier] = {"value": value}
        else:
            document["auxiliaries"][identifier] = {"equation": expression}
    if not issues and not stocks:
        issues.append(Issue("", r"no differential equation found, such as \frac{dS}{dt} = -k S"))
    if len(moments) > 1:
        issues.append(Issue("", "initial values are given at different times"))
    if issues:
        raise ModelError(issues)

    defined = {n for section in document.values() for n in section}
    missing = [n for n in used if n not in defined and n not in BUILTINS]
    document["constants"] |= {n: {"value": 1} for n in missing}
    empty = [n for n in document["stocks"] if n not in initial]
    for identifier, stock in document["stocks"].items():
        stock["initial"] = initial.get(identifier, "0")
    for symbol, identifier in symbols.ids.items():
        for section in document.values():
            if identifier in section and identifier != symbol:
                section[identifier]["label"] = symbol.replace("_", " ")
    notes = ["Imported from LaTeX."]
    if missing:
        notes.append(f"Constants without a value were set to 1: {', '.join(missing)}.")
    if empty:
        notes.append(f"Stocks without an initial value start at 0: {', '.join(empty)}.")
    start = moments.pop() if moments else 0.0
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "imported"
    model = build_model(
        {
            "name": slug,
            "title": " ".join(name.split()) if slug != name else "",
            "description": " ".join(notes),
            "time": {"start": start, "stop": start + 100, "step": 0.125, "method": "rk4"},
            **document,
        }
    )
    try:
        compile_model(model)  # reports equations that depend on each other in a circle
    except RecursionError as error:
        raise ModelError([Issue("", "an equation is nested too deeply")]) from error
    return model
