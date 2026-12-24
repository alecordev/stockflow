"""Equation language: a safe subset of Python expressions.

Equations are parsed with :mod:`ast` and checked against a whitelist. Nothing written by a
modeller is ever executed directly; :func:`emit` writes new code from the checked tree.
"""

from __future__ import annotations

import ast
import itertools
import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .errors import ExpressionError

# name -> (minimum, maximum) number of arguments
FUNCTIONS: dict[str, tuple[int, int]] = {
    **dict.fromkeys(
        ("abs", "sqrt", "exp", "ln", "log10", "sin", "cos", "tan", "arcsin", "arccos", "arctan"),
        (1, 1),
    ),
    **dict.fromkeys(("floor", "integer"), (1, 1)),
    "min": (2, 50),
    "max": (2, 50),
    "mod": (2, 2),
    "quantum": (2, 2),
    "zidz": (2, 2),
    "xidz": (3, 3),
    "if_then_else": (3, 3),
    "step": (2, 2),
    "pulse": (2, 2),
    "pulse_train": (4, 4),
    "ramp": (3, 3),
}
STATEFUL: dict[str, tuple[int, int]] = {
    "smooth": (2, 2),
    "smooth_i": (3, 3),
    "smooth3": (2, 2),
    "smooth3_i": (3, 3),
    "smooth_n": (4, 4),
    "delay1": (2, 2),
    "delay1_i": (3, 3),
    "delay3": (2, 2),
    "delay3_i": (3, 3),
    "delay_n": (4, 4),
    "delay_fixed": (3, 3),
    "sample_if_true": (3, 3),
    "latch": (3, 3),
    "trend": (3, 3),
    "forecast": (3, 3),
    "random_uniform": (2, 2),
    "random_normal": (4, 4),
    "random_exponential": (1, 1),
    "initial": (1, 1),
    "active_initial": (2, 2),
}
REDUCTIONS = {"sum", "prod", "vmin", "vmax"}
# name -> how generated Python code writes it
BUILTINS = {
    "time": "t",
    "time_step": "dt",
    "initial_time": "t0",
    "final_time": "t1",
    "pi": "3.141592653589793",
}
# ``sum`` and ``prod`` over elements become calls of these with one argument per element: a chain
# of additions would nest as deeply as the array is long. The names cannot clash with a variable.
SUM, PRODUCT = "#sum", "#prod"
# Python itself refuses about 200 nested brackets; code that walks a tree needs a limit as well.
MAX_DEPTH = 180
RESERVED = {*FUNCTIONS, *STATEFUL, *REDUCTIONS, *BUILTINS}

_BINARY = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%", ast.Pow: "**"}
_COMPARE = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
    ast.NotEq: "!=",
}


def parse(text: str) -> ast.expr:
    """Parse and whitelist-check an equation."""
    try:
        # Parentheses let equations span lines.
        tree = ast.parse(f"(\n{text}\n)", mode="eval").body
        _check(tree)
        if _depth(tree) > MAX_DEPTH:
            raise RecursionError
    except SyntaxError as error:
        raise ExpressionError(f"cannot parse '{_short(text)}': {error.msg}") from error
    except (RecursionError, MemoryError, ValueError) as error:
        raise ExpressionError(f"cannot parse '{_short(text)}': expression too complex") from error
    return tree


def _depth(tree: ast.expr) -> int:
    depth, level = 0, [tree]
    while level:
        depth += 1
        level = [c for n in level for c in ast.iter_child_nodes(n) if isinstance(c, ast.expr)]
    return depth


def size(tree: ast.AST) -> int:
    """Number of parts of an expression."""
    return sum(1 for _ in ast.walk(tree))


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 80 else text[:77] + "..."


def _check(node: ast.expr) -> None:
    match node:
        case ast.Constant(value=value):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ExpressionError(f"unsupported value {value!r}: only numbers are allowed")
            try:
                float(value)
            except OverflowError as error:
                raise ExpressionError("number too large") from error
        case ast.Name():
            pass
        case ast.BinOp(left=left, op=op, right=right):
            if isinstance(op, ast.BitXor):
                raise ExpressionError("use ** for powers, not ^")
            if type(op) not in _BINARY:
                raise ExpressionError(f"unsupported operator {type(op).__name__}")
            _check(left)
            _check(right)
        case ast.UnaryOp(op=ast.UAdd() | ast.USub() | ast.Not(), operand=operand):
            _check(operand)
        case ast.BoolOp(values=values):
            for item in values:
                _check(item)
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            if any(type(op) not in _COMPARE for op in ops):
                raise ExpressionError("unsupported comparison")
            # Generated code repeats what stands in the middle: a < b < c is a < b and b < c.
            for item in comparators[:-1]:
                if any(isinstance(n, ast.Compare) and len(n.ops) > 1 for n in ast.walk(item)):
                    message = "a chain such as a < b < c cannot stand inside another one"
                    raise ExpressionError(f"{message}: give it a variable of its own")
            for item in (left, *comparators):
                _check(item)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            for item in (test, body, orelse):
                _check(item)
        case ast.Call(func=ast.Name(), args=args, keywords=keywords):
            if keywords:
                raise ExpressionError("functions take positional arguments only")
            for item in args:
                _check(item)
        case ast.Subscript(value=ast.Name(), slice=index):
            for part in index.elts if isinstance(index, ast.Tuple) else [index]:
                empty_slice = isinstance(part, ast.Slice) and not any(
                    (part.lower, part.upper, part.step)
                )
                if not isinstance(part, ast.Name) and not empty_slice:
                    raise ExpressionError("subscripts must be a dimension, an element or ':'")
        case _:
            raise ExpressionError(f"unsupported syntax ({type(node).__name__})")


def names(node: ast.AST) -> Iterator[str]:
    """Variable names read by an expression (function names and subscripts excluded)."""
    match node:
        case ast.Name(id=name):
            yield name
        case ast.Call(args=args):
            for arg in args:
                yield from names(arg)
        case ast.Subscript(value=value):
            yield from names(value)
        case _:
            for child in ast.iter_child_nodes(node):
                yield from names(child)


def calls(node: ast.AST) -> Iterator[ast.Call]:
    return (n for n in ast.walk(node) if isinstance(n, ast.Call))


def function_name(call: ast.Call) -> str:
    assert isinstance(call.func, ast.Name)
    return call.func.id


def flat_id(name: str, elements: tuple[str, ...]) -> str:
    return f"{name}[{','.join(elements)}]" if elements else name


def base_name(identifier: str) -> str:
    return identifier.split("[", 1)[0]


def expand(
    node: ast.expr,
    dims_of: Mapping[str, list[str]],
    dimensions: Mapping[str, list[str]],
    bound: Mapping[str, str],
    share: Callable[[str, ast.expr], ast.expr] | None = None,
    spend: Callable[[int], None] = lambda size: None,
    shared: Mapping[str, ast.expr] = MappingProxyType({}),
) -> ast.expr:
    """Replace subscripts by scalar names, given the element bound to each dimension.

    ``share`` may replace a reduction over many elements by the name of a common variable. It gets
    a key that is equal for equal reductions, and ``shared`` holds what it returned for each key.
    ``spend`` hears how many parts a reduction is going to write, and may refuse by an exception.
    """

    def resolve(node: ast.AST, colon: Mapping[str, str] | None) -> ast.AST:
        if isinstance(node, ast.Call):
            name = function_name(node)
            if name in REDUCTIONS:
                if len(node.args) != 1:
                    raise ExpressionError(f"{name} takes one argument")
                return reduce(name, node.args[0])
            return ast.Call(node.func, [resolve(a, colon) for a in node.args], [])  # type: ignore[misc]
        if isinstance(node, ast.Subscript):
            assert isinstance(node.value, ast.Name)
            base = node.value.id
            index = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            dims = dims_of.get(base, [])
            if len(dims) != len(index):
                raise ExpressionError(f"{base} has {len(dims)} dimension(s), got {len(index)}")
            chosen = []
            for dim, part in zip(dims, index, strict=True):
                if isinstance(part, ast.Slice):
                    if colon is None:
                        raise ExpressionError("':' is only allowed inside sum, prod, vmin, vmax")
                    chosen.append(colon[dim])
                    continue
                assert isinstance(part, ast.Name)
                if part.id == dim and dim in bound:
                    chosen.append(bound[dim])
                elif part.id in dimensions[dim]:
                    chosen.append(part.id)
                elif part.id in bound and set(dimensions[part.id]) <= set(dimensions[dim]):
                    # `pop[destination]`, where destinations are regions too: flows between them.
                    chosen.append(bound[part.id])
                else:
                    raise ExpressionError(f"'{part.id}' cannot index {base}[{', '.join(dims)}]")
            return ast.Name(flat_id(base, tuple(chosen)))
        if isinstance(node, ast.Name):
            if dims_of.get(node.id):
                raise ExpressionError(f"{node.id} is an array: add [{', '.join(dims_of[node.id])}]")
            return node
        fields: dict[str, Any] = {}
        for name, value in ast.iter_fields(node):
            if isinstance(value, list):
                value = [resolve(v, colon) if isinstance(v, ast.expr) else v for v in value]
            elif isinstance(value, ast.expr):
                value = resolve(value, colon)
            fields[name] = value
        return type(node)(**fields)

    def reduce(name: str, body: ast.expr) -> ast.expr:
        dims: dict[str, None] = {}
        for sub in _open_subscripts(body):
            assert isinstance(sub.value, ast.Name)
            index = sub.slice.elts if isinstance(sub.slice, ast.Tuple) else [sub.slice]
            own = dims_of.get(sub.value.id, [])
            for dim, part in zip(own, index, strict=False):
                if isinstance(part, ast.Slice):
                    dims[dim] = None
        if not dims:
            raise ExpressionError(f"{name} needs a ':' subscript, for example {name}(x[:])")
        used = {n.id for n in ast.walk(body) if isinstance(n, ast.Name)}
        fixed = sorted((d, e) for d, e in bound.items() if d in used)
        key = f"{name} {fixed} {ast.dump(body)}"
        if key in shared:
            return shared[key]
        spend(math.prod(len(dimensions[d]) for d in dims) * size(body))
        combos = itertools.product(*(dimensions[d] for d in dims))
        terms = [resolve(body, dict(zip(dims, combo, strict=True))) for combo in combos]
        if len(terms) == 1:
            return terms[0]  # type: ignore[return-value]
        internal = {"sum": SUM, "prod": PRODUCT, "vmin": "min", "vmax": "max"}[name]
        total = ast.Call(ast.Name(internal), terms, [])  # type: ignore[arg-type]
        return total if share is None else share(key, total)

    return resolve(node, None)  # type: ignore[return-value]


def _open_subscripts(node: ast.AST) -> Iterator[ast.Subscript]:
    if isinstance(node, ast.Subscript):
        yield node
    elif not (isinstance(node, ast.Call) and function_name(node) in REDUCTIONS):
        for child in ast.iter_child_nodes(node):
            yield from _open_subscripts(child)


@dataclass(slots=True)
class Emitter:
    """Writes executable code for a checked expression.

    ``vector`` selects NumPy code that evaluates many runs at once; otherwise the code works
    on plain floats, which is several times faster for a single run.
    """

    vector: bool
    resolve: Callable[[str], str]
    tables: Mapping[str, str] = field(default_factory=dict)

    def __call__(self, node: ast.expr) -> str:
        emit = self.__call__
        match node:
            case ast.Constant(value=value):
                return repr(float(value))  # type: ignore[arg-type]
            case ast.Name(id=name):
                return self.resolve(name)
            case ast.BinOp(left=left, op=ast.Pow(), right=right):
                return f"pow_({emit(left)}, {emit(right)})"
            case ast.BinOp(left=left, op=op, right=right):
                return f"({emit(left)} {_BINARY[type(op)]} {emit(right)})"
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                inner = emit(operand)  # once: twice would double the work at every level
                return self._truth(f"not_({inner})", f"not {inner}")
            case ast.UnaryOp(op=op, operand=operand):
                return f"({'-' if isinstance(op, ast.USub) else '+'}{emit(operand)})"
            case ast.BoolOp(op=op, values=values):
                word = "and" if isinstance(op, ast.And) else "or"
                parts = [emit(value) for value in values]
                return self._truth(f"{word}_({', '.join(parts)})", f" {word} ".join(parts))
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                operands = [emit(left), *(emit(c) for c in comparators)]
                parts = [
                    f"({a} {_COMPARE[type(op)]} {b})"
                    for a, op, b in zip(operands, ops, operands[1:], strict=False)
                ]
                if len(parts) == 1:
                    return self._truth(f"({parts[0]} * 1.0)", parts[0])
                return self._truth(f"and_({', '.join(parts)})", " and ".join(parts))
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return self._choose(emit(test), emit(body), emit(orelse))
            case ast.Call(args=args):
                return self._call(function_name(node), [emit(a) for a in args])
        raise AssertionError(f"unchecked node {node!r}")

    def _truth(self, vector: str, scalar: str) -> str:
        return vector if self.vector else f"(1.0 if {scalar} else 0.0)"

    def _choose(self, test: str, yes: str, no: str) -> str:
        return f"where({test}, {yes}, {no})" if self.vector else f"({yes} if {test} else {no})"

    def _call(self, name: str, args: list[str]) -> str:
        if name in (SUM, PRODUCT):
            return f"{name[1:]}_({', '.join(args)})"
        if name in self.tables:
            return f"{self.tables[name]}({args[0]})"
        if name == "if_then_else":
            return self._choose(*args)
        # Test inputs read th = start of the step + half a step, so that switching times are
        # robust to rounding and constant within a step for every integration method.
        if name == "step":
            return self._choose(f"(th > {args[1]})", args[0], "0.0")
        if name in ("pulse", "pulse_train"):
            return f"{name}_(th, dt, {', '.join(args)})"
        if name == "ramp":
            return f"ramp_(t, {', '.join(args)})"
        return f"{name}_({', '.join(args)})"
