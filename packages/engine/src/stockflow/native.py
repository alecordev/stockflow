"""Machine code for the equations of a model, written as LLVM code.

Numba would need about a second for each model; LLVM compiles a small one in about ten
milliseconds. The time loop is the same for all models and lives in :mod:`stockflow.kernels`.

Only checked expression trees reach this module, and nothing but arithmetic on arrays of known
size is written, so a model cannot reach memory or functions that it should not.
"""

from __future__ import annotations

import ast
import ctypes
import ctypes.util
import struct
import sys
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from .expressions import PRODUCT, SUM, function_name

if TYPE_CHECKING:
    from .compiler import CompiledModel
    from .hybrid_native import GroupCode

# Compile time grows faster than the length of a function, so equations are split into functions.
_CHUNK = 120
_LIBRARY = {
    "exp": "exp",
    "ln": "log",
    "log10": "log10",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "arcsin": "asin",
    "arccos": "acos",
    "arctan": "atan",
}
_INTRINSICS = {"abs": "fabs", "sqrt": "sqrt", "floor": "floor", "integer": "trunc"}
_COMPARE = {
    ast.Lt: "olt",
    ast.LtE: "ole",
    ast.Gt: "ogt",
    ast.GtE: "oge",
    ast.Eq: "oeq",
    ast.NotEq: "une",
}
_ARITHMETIC = {ast.Add: "fadd", ast.Sub: "fsub", ast.Mult: "fmul"}
_MODES = {"linear": 0, "hold": 1, "extrapolate": 2}

_PRELUDE = """
define internal double @table(double %v, ptr %xs, ptr %ys, i64 %n, i64 %mode) {
entry:
  %last = sub i64 %n, 1
  %single = icmp eq i64 %n, 1
  br i1 %single, label %low, label %checked
checked:
  %nan = fcmp uno double %v, %v
  br i1 %nan, label %same, label %search
same:
  ret double %v
search:
  %lo = phi i64 [0, %checked], [%lo2, %next]
  %hi = phi i64 [%n, %checked], [%hi2, %next]
  %more = icmp slt i64 %lo, %hi
  br i1 %more, label %next, label %found
next:
  %both = add i64 %lo, %hi
  %mid = lshr i64 %both, 1
  %pm = getelementptr double, ptr %xs, i64 %mid
  %xm = load double, ptr %pm
  %left = fcmp olt double %v, %xm
  %up = add i64 %mid, 1
  %lo2 = select i1 %left, i64 %lo, i64 %up
  %hi2 = select i1 %left, i64 %mid, i64 %hi
  br label %search
found:
  %i = sub i64 %lo, 1
  %below = icmp slt i64 %i, 0
  %above = icmp sge i64 %i, %last
  %i0 = select i1 %below, i64 0, i64 %i
  %hold = icmp eq i64 %mode, 1
  br i1 %hold, label %at, label %notheld
notheld:
  %extend = icmp eq i64 %mode, 2
  br i1 %extend, label %line, label %bounded
bounded:
  br i1 %below, label %low, label %maybe
maybe:
  br i1 %above, label %high, label %line
low:
  %y0 = load double, ptr %ys
  ret double %y0
high:
  %ph = getelementptr double, ptr %ys, i64 %last
  %yh = load double, ptr %ph
  ret double %yh
at:
  %pa = getelementptr double, ptr %ys, i64 %i0
  %ya = load double, ptr %pa
  ret double %ya
line:
  %second = sub i64 %last, 1
  %j = select i1 %above, i64 %second, i64 %i0
  %j1 = add i64 %j, 1
  %px0 = getelementptr double, ptr %xs, i64 %j
  %px1 = getelementptr double, ptr %xs, i64 %j1
  %py0 = getelementptr double, ptr %ys, i64 %j
  %py1 = getelementptr double, ptr %ys, i64 %j1
  %x0 = load double, ptr %px0
  %x1 = load double, ptr %px1
  %yy0 = load double, ptr %py0
  %yy1 = load double, ptr %py1
  %w = fsub double %x1, %x0
  %dy = fsub double %yy1, %yy0
  %dx = fsub double %v, %x0
  %num = fmul double %dy, %dx
  %q = fdiv double %num, %w
  %r = fadd double %yy0, %q
  %flat = fcmp oeq double %w, 0.0
  %res = select i1 %flat, double %yy0, double %r
  ret double %res
}
"""
_ARGUMENTS = (
    "ptr noalias readonly %c, double %t, double %th, ptr noalias readonly %y, "
    "ptr noalias readonly %h, ptr noalias %v, ptr noalias %d, ptr noalias %x, ptr noalias %fault"
)
_PASSED = "ptr %c, double %t, double %th, ptr %y, ptr %h, ptr %v, ptr %d, ptr %x, ptr %fault"


def _literal(value: float) -> str:
    return "0x" + struct.pack(">d", value).hex().upper()


class _Function:
    """Writes one function. Values are read from memory once and then kept in registers."""

    def __init__(self, name: str, places: dict[str, str], tables: dict[str, str]) -> None:
        self.name = name
        self.places = places  # variable -> "array index"
        self.tables = tables  # lookup or data series -> arguments after the value
        self.lines: list[str] = []
        self.values: dict[str, str] = {"time": "%t", "pi": _literal(3.141592653589793)}
        self.bad: list[str] = []
        self.guard = ""  # condition under which Python would evaluate the present expression
        self.count = 0

    def do(self, text: str) -> str:
        self.count += 1
        self.lines.append(f"  %r{self.count} = {text}")
        return f"%r{self.count}"

    def pointer(self, place: str) -> str:
        array, index = place.split()
        return self.do(f"getelementptr double, ptr %{array}, i64 {index}")

    def read(self, name: str) -> str:
        if name not in self.values:
            self.values[name] = self.do(f"load double, ptr {self.pointer(self.places[name])}")
        return self.values[name]

    def write(self, place: str, value: str) -> None:
        self.lines.append(f"  store double {value}, ptr {self.pointer(place)}")

    def finish(self) -> str:
        if self.bad:
            total = self.bad[0]
            for item in self.bad[1:]:
                total = self.do(f"or i1 {total}, {item}")
            old = self.do("load i64, ptr %fault")
            new = self.do(f"zext i1 {total} to i64")
            self.lines.append(f"  store i64 {self.do(f'or i64 {old}, {new}')}, ptr %fault")
        body = "\n".join(self.lines)
        return (
            f"define internal void @{self.name}({_ARGUMENTS}) noinline {{\n{body}\n  ret void\n}}"
        )

    # -- expressions -------------------------------------------------------------------

    def fail_if(self, condition: str) -> None:
        """Python would raise here. The caller then repeats the run in Python, which explains it."""
        self.bad.append(self.do(f"and i1 {self.guard}, {condition}") if self.guard else condition)

    def finite(self, value: str) -> str:
        size = self.do(f"call double @llvm.fabs.f64(double {value})")
        self.fail_if(self.do(f"fcmp ueq double {size}, {_literal(float('inf'))}"))
        return value

    def number(self, truth: str) -> str:
        return self.do(f"uitofp i1 {truth} to double")

    def select(self, test: str, yes: str, no: str) -> str:
        return self.do(f"select i1 {test}, double {yes}, double {no}")

    def under(self, condition: str, node: ast.expr, truth: bool = False) -> str:
        outer = self.guard
        self.guard = self.do(f"and i1 {outer}, {condition}") if outer else condition
        value = self.truth(node) if truth else self.emit(node)
        self.guard = outer
        return value

    def truth(self, node: ast.expr) -> str:
        match node:
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return self.do(f"xor i1 {self.truth(operand)}, true")
            case ast.BoolOp(op=op, values=values):
                both = isinstance(op, ast.And)
                total = self.truth(values[0])
                for item in values[1:]:
                    reached = total if both else self.do(f"xor i1 {total}, true")
                    part = self.under(reached, item, truth=True)
                    total = self.do(f"{'and' if both else 'or'} i1 {total}, {part}")
                return total
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                before, total = self.emit(left), ""
                for test, item in zip(ops, comparators, strict=True):
                    after = self.emit(item)
                    part = self.do(f"fcmp {_COMPARE[type(test)]} double {before}, {after}")
                    total = self.do(f"and i1 {total}, {part}") if total else part
                    before = after
                return total
        return self.do(f"fcmp une double {self.emit(node)}, 0.0")

    def choose(self, test: ast.expr, yes: ast.expr, no: ast.expr) -> str:
        condition = self.truth(test)
        a = self.under(condition, yes)
        b = self.under(self.do(f"xor i1 {condition}, true"), no)
        return self.select(condition, a, b)

    def divide(self, a: str, b: str) -> str:
        self.fail_if(self.do(f"fcmp oeq double {b}, 0.0"))
        return self.do(f"fdiv double {a}, {b}")

    def remainder(self, a: str, b: str) -> str:
        """The sign of the result is that of ``b``, as in Python."""
        self.fail_if(self.do(f"fcmp oeq double {b}, 0.0"))
        rest = self.do(f"call double @sf_fmod(double {a}, double {b})")
        some = self.do(f"fcmp une double {rest}, 0.0")
        left = self.do(f"fcmp olt double {rest}, 0.0")
        right = self.do(f"fcmp olt double {b}, 0.0")
        differ = self.do(f"xor i1 {left}, {right}")
        moved = self.do(f"fadd double {rest}, {b}")
        return self.select(self.do(f"and i1 {some}, {differ}"), moved, rest)

    def extreme(self, name: str, values: Sequence[str]) -> str:
        """Minimum or maximum. NaN is passed on, so that a failed run stays recognisable."""
        best = values[0]
        for value in values[1:]:
            better = self.do(f"fcmp {'ult' if name == 'min' else 'ugt'} double {value}, {best}")
            chosen = self.select(better, value, best)
            failed = self.do(f"fcmp uno double {best}, {best}")
            best = self.select(failed, best, chosen)
        return best

    def emit(self, node: ast.expr) -> str:
        match node:
            case ast.Constant(value=value):
                return _literal(float(value))  # type: ignore[arg-type]
            case ast.Name(id=name):
                return self.read(name)
            case ast.BinOp(left=left, op=op, right=right):
                a, b = self.emit(left), self.emit(right)
                if isinstance(op, ast.Div):
                    return self.divide(a, b)
                if isinstance(op, ast.Mod):
                    return self.remainder(a, b)
                if isinstance(op, ast.Pow):
                    return self.finite(self.do(f"call double @sf_pow(double {a}, double {b})"))
                return self.do(f"{_ARITHMETIC[type(op)]} double {a}, {b}")
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                return self.do(f"fneg double {self.emit(operand)}")
            case ast.UnaryOp(op=ast.UAdd(), operand=operand):
                return self.emit(operand)
            case ast.UnaryOp() | ast.BoolOp() | ast.Compare():
                return self.number(self.truth(node))
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return self.choose(test, body, orelse)
            case ast.Call(args=args):
                return self.call(function_name(node), args)
        raise AssertionError(f"unchecked node {node!r}")

    def call(self, name: str, args: list[ast.expr]) -> str:
        if name in self.tables:
            value = self.emit(args[0])
            return self.do(f"call double @table(double {value}, {self.tables[name]})")
        if name == "if_then_else":
            return self.choose(*args)
        if name == "step":
            on = self.do(f"fcmp ogt double %th, {self.emit(args[1])}")
            return self.select(on, self.under(on, args[0]), "0.0")
        values = [self.emit(a) for a in args]
        if name in (SUM, PRODUCT):
            word = "fadd" if name == SUM else "fmul"
            total = values[0]
            for value in values[1:]:
                total = self.do(f"{word} double {total}, {value}")
            return total
        if name in _LIBRARY:
            symbol = f"sf_{_LIBRARY[name]}"
            return self.finite(self.do(f"call double @{symbol}(double {values[0]})"))
        if name in _INTRINSICS:
            result = self.do(f"call double @llvm.{_INTRINSICS[name]}.f64(double {values[0]})")
            return result if name == "abs" else self.finite(result)
        if name in ("min", "max"):
            return self.extreme(name, values)
        if name == "mod":
            return self.remainder(values[0], values[1])
        return self.special(name, values)

    def special(self, name: str, v: list[str]) -> str:
        dt = self.read("time_step")
        if name in ("zidz", "xidz"):
            size = self.do(f"call double @llvm.fabs.f64(double {v[1]})")
            zero = self.do(f"fcmp ole double {size}, {_literal(1e-6)}")
            other = v[2] if name == "xidz" else "0.0"
            return self.select(zero, other, self.do(f"fdiv double {v[0]}, {v[1]}"))
        if name == "quantum":
            some = self.do(f"fcmp ogt double {v[1]}, 0.0")
            ratio = self.do(f"fdiv double {v[0]}, {v[1]}")
            whole = self.do(f"call double @llvm.trunc.f64(double {ratio})")
            return self.select(some, self.do(f"fmul double {v[1]}, {whole}"), v[0])
        if name == "ramp":
            end = self.extreme("min", ["%t", v[2]])
            length = self.extreme("max", ["0.0", self.do(f"fsub double {end}, {v[1]}")])
            return self.do(f"fmul double {v[0]}, {length}")
        after = self.do(f"fcmp ogt double %th, {v[0]}")
        width = self.extreme("max", [v[1], dt])
        if name == "pulse":
            end = self.do(f"fadd double {v[0]}, {width}")
            before = self.do(f"fcmp olt double %th, {end}")
            return self.number(self.do(f"and i1 {after}, {before}"))
        assert name == "pulse_train", name
        inside = self.do(f"and i1 {after}, {self.do(f'fcmp olt double %th, {v[3]}')}")
        periodic = self.do(f"fcmp ogt double {v[2]}, 0.0")
        period = self.select(periodic, v[2], _literal(1.0))
        since = self.do(f"fsub double %th, {v[0]}")
        rest = self.do(f"call double @sf_fmod(double {since}, double {period})")
        short = self.do(f"fcmp olt double {rest}, {width}")
        on = self.do(f"select i1 {periodic}, i1 {short}, i1 true")
        return self.number(self.do(f"and i1 {inside}, {on}"))


def _write(compiled: CompiledModel, groups: GroupCode | None) -> str:
    """``groups`` adds the expressions of agents and processes and the values that they read."""
    nodes = compiled.nodes
    stocks, held, observed = compiled.ids("stock"), compiled.held, compiled.observed
    known = [*compiled.constants, *compiled.fixed, "initial_time", "final_time", "time_step"]
    places = {name: f"c {i}" for i, name in enumerate(known)}
    places |= {name: f"v {i}" for i, name in enumerate(observed)}
    places |= {name: f"y {i}" for i, name in enumerate(stocks)}
    places |= {name: f"h {i}" for i, name in enumerate(held)}

    head = [_PRELUDE, "declare double @sf_pow(double, double)"]
    head.append("declare double @sf_fmod(double, double)")
    head += [f"declare double @sf_{name}(double)" for name in _LIBRARY.values()]
    head += [f"declare double @llvm.{name}.f64(double)" for name in _INTRINSICS.values()]
    tables: dict[str, str] = {}

    def table(name: str, xs: Sequence[float], ys: Sequence[float], mode: str) -> None:
        number = len(tables)
        for letter, values in (("x", xs), ("y", ys)):
            items = ", ".join(f"double {_literal(float(value))}" for value in values)
            size = f"[{len(xs)} x double]"
            head.append(f"@{letter}{number} = internal constant {size} [{items}]")
        tables[name] = f"ptr @x{number}, ptr @y{number}, i64 {len(xs)}, i64 {_MODES[mode]}"

    for name, lookup in compiled.model.lookups.items():
        xs, ys = zip(*lookup.points, strict=True)
        table(name, xs, ys, lookup.mode)
    for name, series in compiled.model.data.items():
        table(f"data {name}", series.numbers, series.values, series.mode)

    functions: list[str] = []

    def chunks(prefix: str, tasks: list[tuple[str, ast.expr | None, str]]) -> list[str]:
        """Write functions that compute (name, expression, extra place) and store the results."""
        made = []
        for start in range(0, len(tasks), _CHUNK):
            function = _Function(f"{prefix}{start}", places, tables)
            for name, tree, place in tasks[start : start + _CHUNK]:
                if tree is None:
                    arguments = tables[f"data {name}"]
                    value = function.do(f"call double @table(double %t, {arguments})")
                else:
                    value = function.emit(tree)
                if name:
                    function.values[name] = value
                function.write(place, value)
            functions.append(function.finish())
            made.append(function.name)
        return made

    data = set(compiled.ids("data"))
    changing = [*compiled.ids("data"), *compiled.order]
    wanted = compiled.derivative_inputs()

    def tasks(only: set[str] | None) -> list[tuple[str, ast.expr | None, str]]:
        return [
            (i, None if i in data else nodes[i].equation, places[i])
            for i in changing
            if only is None or i in only
        ]

    net = [("", nodes[i].equation, f"d {k}") for k, i in enumerate(stocks)]
    inputs: list[ast.expr] = []
    for i in compiled.ids("discrete"):
        node = nodes[i]
        assert node.equation is not None
        gate = node.condition
        inputs.append(
            node.equation if gate is None else ast.IfExp(gate, node.equation, ast.Name(i))
        )
    inputs += [shock for i in stocks if (shock := nodes[i].shock) is not None]
    if groups is not None:
        inputs += [ast.Name(name) for name in groups.reads]

    copy = _Function("copy", places, tables)
    for number, name in enumerate(observed):
        if name in stocks or name in held:
            copy.write(f"v {number}", copy.read(name))
    functions.append(copy.finish())
    entries = {
        "rhs": [*chunks("part", tasks(wanted)), *chunks("net", net)],
        "observe": [
            *chunks("all", tasks(None)),
            "copy",
            *chunks("input", [("", tree, f"x {k}") for k, tree in enumerate(inputs)]),
        ],
    }
    for name, called in entries.items():
        body = "\n".join(f"  call void @{function}({_PASSED})" for function in called)
        functions.append(f"define void @{name}({_ARGUMENTS}) {{\n{body}\n  ret void\n}}")
    if groups is not None:
        clock = {name: places[name] for name in ("initial_time", "final_time", "time_step")}
        functions += groups.write(clock, tables)
    return "\n".join([*head, *functions])


_P = ctypes.POINTER(ctypes.c_double)
SIGNATURE = ctypes.CFUNCTYPE(
    None, _P, ctypes.c_double, ctypes.c_double, _P, _P, _P, _P, _P, ctypes.POINTER(ctypes.c_int64)
)
# Which expression, constants, time, middle of the step, values of the model, columns of agents and
# their capacity, rows, their number, random numbers and their capacity, results.
FORMULA = ctypes.CFUNCTYPE(
    None, ctypes.c_int64, _P, ctypes.c_double, ctypes.c_double, _P, _P, ctypes.c_int64,
    ctypes.POINTER(ctypes.c_int64), ctypes.c_int64, _P, ctypes.c_int64, _P,
)  # fmt: skip
_lock = threading.Lock()
_ready = False


def _prepare() -> Any:
    """Start LLVM and give it the C library functions that Python's ``math`` uses too."""
    global _ready
    import llvmlite.binding as llvm

    if not _ready:
        llvm.initialize_native_target()
        llvm.initialize_native_asmprinter()
        windows = sys.platform == "win32"
        library = ctypes.CDLL("ucrtbase" if windows else ctypes.util.find_library("m"))
        for name in (*_LIBRARY.values(), "pow", "fmod"):
            address = ctypes.cast(getattr(library, name), ctypes.c_void_p).value
            llvm.add_symbol(f"sf_{name}", address)
        _ready = True
    return llvm


def _groups(compiled: CompiledModel) -> GroupCode | None:
    if not compiled.groups:
        return None
    from .hybrid_native import GroupCode, NotCompilable

    try:
        return GroupCode(compiled.groups)
    except NotCompilable:
        return None


class NativeProgram:
    """``rhs`` and ``observe`` of a model as C functions.

    Arguments: constants, time, middle of the step, stocks, held values, then the arrays to fill:
    values (as ``CompiledModel.observed``), net flows, inputs of delays followed by the random
    disturbances of the stocks and the values that groups read, and a flag that is set where Python
    would raise an error. ``formula`` computes the expressions of agents and processes.
    """

    def __init__(self, compiled: CompiledModel) -> None:
        self.groups = _groups(compiled)
        with _lock:
            llvm = _prepare()
            module = llvm.parse_assembly(_write(compiled, self.groups))
            level = 2 if len(compiled.nodes) < 2000 else 1
            machine = llvm.Target.from_default_triple().create_target_machine(
                opt=level,
                cpu=llvm.get_host_cpu_name(),
                features=llvm.get_host_cpu_features().flatten(),
            )
            options = llvm.create_pipeline_tuning_options(speed_level=level)
            builder = llvm.create_pass_builder(machine, options)
            builder.getModulePassManager().run(module, builder)
            self._engine = llvm.create_mcjit_compiler(module, machine)  # owns the code
            self._engine.finalize_object()
        self.rhs = SIGNATURE(self._engine.get_function_address("rhs"))
        self.observe = SIGNATURE(self._engine.get_function_address("observe"))
        if self.groups is not None:
            self.formula = FORMULA(self._engine.get_function_address("formula"))
        self.failed = False  # a single run met an error, so Python is the better first choice

    def constants(self, parameters: Sequence[Any], fixed: Sequence[Any], *times: float) -> Any:
        """The array ``c``, one row for each run."""
        columns = np.broadcast_arrays(*map(np.atleast_1d, [*parameters, *fixed, *times]))
        return np.ascontiguousarray(np.stack(columns, axis=1), dtype=float)
